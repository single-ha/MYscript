# -*- coding: utf-8 -*-
"""
账号库弹窗（登录游戏用）：标定账号卡片/头像图 + 给账号添加多个角色卡 + 挑最多 5 条
「账号+角色」目标进登录队列。一个窗口干三件事。

为什么是弹窗：登录区（日常页顶部）只留一个「账号库」小按钮点开本窗口，标定与挑选的复杂度
全收在这里，主界面不拥挤。数据逻辑全在 core/account_history.py（纯函数），本文件只是薄壳+画面。
用法与队长ID 库（ui/leader_gallery.py）一致：框选期间本窗隐身（保证截图里只有游戏画面），
所有操作改写同一份 app.cfg + 同一批物理文件，变更后回调 on_done 广播刷新登录区。

规矩（与 core/account_history 同源，别在这里另写一套）：
  · 库最多 10 个账号（MAX_SLOTS），每账号只标一张账号卡；每个账号下最多 10 个角色卡。
  · 登录队列最多 5 条（MAX_PICK），按**点选的先后**决定登录先后；满了再点会提示先移掉一个。
  · 框选时账号在客户端「选择账号」列表里对着那张卡片/头像框；角色在「更换角色→已有角色」
    列表里对着该角色的角色卡框（要独特、别框到会变的部分）。
"""

import customtkinter as ctk
from tkinter import messagebox

from . import theme as T
from .common import OrderThumbs, Tooltip
from ..core import account_history as ah
from ..core import config as cfg_mod


class AccountGallery(ctk.CTkToplevel):
    @classmethod
    def open(cls, app, on_done=None):
        """打开（去重：已开则前置，避免两个库窗同时写 config 打架）。"""
        existing = getattr(app, "_account_gallery", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.lift()
                    existing.focus_force()
                    return existing
            except Exception:
                pass
        g = cls(app, on_done=on_done)
        app._account_gallery = g
        return g

    def __init__(self, app, on_done=None):
        super().__init__(app)
        self.app = app
        self.fonts = app.fonts
        self.on_done = on_done
        self._thumbs = []                 # 防缩略图被 GC（每次 _render 先清空再重建）
        self._acc_name_vars = {}          # slot -> 账号名输入框的 StringVar（改名失焦即存）
        self._char_name_vars = {}         # (slot, char_id) -> 角色名输入框的 StringVar
        self._suspend = False             # 改名重建卡片时别把「失焦即存」打成递归

        # 以磁盘为准 reload：账号库刚在别的窗里改过，别被旧内存对象覆盖回去
        self.app.cfg = cfg_mod.load_config()

        self.title("账号库")
        self.geometry("780x680")
        self.minsize(660, 560)
        self.configure(fg_color=T.BG)
        self.transient(app)

        self._build()
        self._render()
        self.after(120, self._center)
        self.protocol("WM_DELETE_WINDOW", self._close)

    # ------------------------------------------------------------------
    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 4))
        top.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(top, text="账号库", font=self.fonts["title"], text_color=T.TEXT).grid(
            row=0, column=0, sticky="w")
        sub = ctk.CTkLabel(top, text="每个账号只标一张账号卡（最多 %d 个账号），账号下可添加多个角色卡"
                                     "（每账号最多 %d 个）；登录流程：切换账号→点账号卡→进入游戏→"
                                     "更换角色→选「已有角色」里该角色的角色卡。点角色行的「加入登录」"
                                     "挑最多 %d 条账号+角色目标，按点选先后依次登录（同一账号可多选）。"
                                     % (ah.MAX_SLOTS, ah.MAX_CHARS, ah.MAX_PICK),
                           font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left")
        sub.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        T.bind_wraplength(sub)

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", padx=18, pady=(8, 4))
        bar.grid_columnconfigure(0, weight=1)
        self.btn_add = ctk.CTkButton(bar, text="＋ 标定新账号", font=self.fonts["btn"], height=38,
                                     corner_radius=T.RADIUS_SM, fg_color=T.ACCENT,
                                     hover_color=T.ACCENT_HOVER, text_color=T.ON_ACCENT,
                                     command=self._add)
        self.btn_add.pack(side="left")
        ctk.CTkButton(bar, text="清空登录队列", font=self.fonts["body"], height=38, width=132,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER,
                      text_color=T.TEXT, border_width=1, border_color=T.BORDER,
                      command=self._clear).pack(side="right")

        self.grid_frame = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.grid_frame.grid(row=2, column=0, sticky="nsew", padx=12, pady=(4, 4))
        for c in range(2):
            self.grid_frame.grid_columnconfigure(c, weight=1, uniform="col")
        T.tune_scroll_speed(self.grid_frame)

        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.grid(row=3, column=0, sticky="ew", padx=18, pady=(4, 14))
        bottom.grid_columnconfigure(0, weight=1)
        # 登录顺序用**角色卡缩略图**排（图比名字更认得出是哪张卡），账号/角色名写在缩略图下
        self.order = OrderThumbs(bottom, self.fonts, empty_text="还没挑要登录的角色", thumb_h=40)
        self.order.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.status_lbl = ctk.CTkLabel(bottom, text="", font=self.fonts["small"], text_color=T.TEXT_DIM)
        # sticky="ew" 是铁律：bind_wraplength 靠 label 自身槽宽算 wraplength，sticky="w" 会让标签
        # 只占「换行后自己要的宽度」= 越换越窄，最终每个字一行（竖排）。同 CLAUDE.md 约束 8。
        self.status_lbl.grid(row=1, column=0, sticky="ew")
        T.bind_wraplength(self.status_lbl)
        ctk.CTkButton(bottom, text="完成", font=self.fonts["btn"], width=100, height=36,
                      corner_radius=T.RADIUS_SM, fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
                      text_color=T.ON_ACCENT, command=self._close).grid(row=1, column=1, sticky="e")

    # ------------------------------------------------------------------
    def _render(self):
        from .common import load_thumb   # 延迟导入避免循环依赖
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self._thumbs.clear()
        self._acc_name_vars.clear()
        self._char_name_vars.clear()

        self.app.cfg = cfg_mod.load_config()
        lib = ah.get_library(self.app.cfg)
        queue = ah.get_selection(self.app.cfg)
        by_slot = {it["slot"]: it for it in lib}
        pos_map = {(t["account"], t["char"]): i + 1 for i, t in enumerate(queue)}

        if ah.is_full(self.app.cfg):
            self.btn_add.configure(state="disabled", text="账号库已满（%d 个）" % ah.MAX_SLOTS)
        else:
            self.btn_add.configure(state="normal", text="＋ 标定新账号")

        # 已标定的账号排在前面，其余留空槽（空槽提示"标一个"）
        order = [it["slot"] for it in lib] + [s for s in range(ah.MAX_SLOTS) if s not in by_slot]
        for i, slot in enumerate(order):
            r, col = divmod(i, 2)
            if slot in by_slot:
                self._card(r, col, by_slot[slot], pos_map, load_thumb)
            else:
                self._empty_slot(r, col)
        # 底部缩略图条：登录顺序（点选先后）用角色卡缩略图排，名字显示「账号/角色」
        self.order.set_items([(i + 1, ah.target_label(self.app.cfg, t),
                               ah.char_slot_rel(t["account"], t["char"]))
                              for i, t in enumerate(queue)])
        miss_acc = sum(1 for t in queue if not ah.slot_exists(t["account"]))
        miss_char = sum(1 for t in queue if not ah.char_slot_exists(t["account"], t["char"]))
        status = "账号库 %d/%d 个　已选 %d/%d 个角色（下图即登录顺序）" % (
            len(lib), ah.MAX_SLOTS, len(queue), ah.MAX_PICK)
        if miss_acc:
            status += "　⚠ 账号卡缺 %d" % miss_acc
        if miss_char:
            status += "　⚠ 角色卡缺 %d" % miss_char
        self._toast(status, (T.WARN if (miss_acc or miss_char)
                             else T.ACCENT if queue else T.TEXT_DIM))

    def _card(self, r, col, item, pos_map, load_thumb):
        slot = item["slot"]
        chars = item.get("characters") or []
        selected = [pos_map[(slot, c["id"])] for c in chars if (slot, c["id"]) in pos_map]
        card = ctk.CTkFrame(self.grid_frame, fg_color=T.SURFACE_2, corner_radius=T.RADIUS_SM,
                            border_width=2, border_color=(T.SUCCESS if selected else T.BORDER))
        card.grid(row=r, column=col, sticky="nsew", padx=6, pady=6)
        card.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 0))
        head.grid_columnconfigure(0, weight=1)
        if selected:
            ctk.CTkLabel(head, text="● 已选 %d 个角色（登录序 %s）"
                         % (len(selected), "、".join(str(p) for p in selected)),
                         font=self.fonts["small"], text_color=T.SUCCESS).grid(row=0, column=0, sticky="w")
        else:
            ctk.CTkLabel(head, text="未选角色", font=self.fonts["small"],
                         text_color=T.TEXT_DIM).grid(row=0, column=0, sticky="w")

        thumb = load_thumb(ah.slot_rel(slot), self._thumbs, max_h=54)
        if thumb is not None:
            ctk.CTkLabel(card, text="", image=thumb).grid(row=1, column=0, padx=10, pady=8)
        else:
            miss = ctk.CTkLabel(card, text="（账号卡丢失，请重标）", font=self.fonts["small"],
                                text_color=T.WARN, justify="left")
            miss.grid(row=1, column=0, sticky="ew", padx=10, pady=14)
            T.bind_wraplength(miss)

        var = ctk.StringVar(value=item["name"])
        self._acc_name_vars[slot] = var
        ent = ctk.CTkEntry(card, textvariable=var, height=28, font=self.fonts["small"],
                           fg_color=T.SURFACE, border_color=T.BORDER, justify="left")
        ent.grid(row=2, column=0, sticky="ew", padx=10)
        ent.bind("<FocusOut>", lambda e, s=slot: self._rename(s))
        ent.bind("<Return>", lambda e, s=slot: self._rename(s))
        Tooltip(ent, "账号名（只用于日志显示；登录时按账号卡图识别，与名字无关）", self.fonts)

        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.grid(row=3, column=0, sticky="ew", padx=8, pady=(6, 2))
        btns.grid_columnconfigure(0, weight=1)
        btns.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(btns, text="＋ 添加角色", font=self.fonts["small"], height=28,
                      corner_radius=T.RADIUS_SM, fg_color=T.ACCENT,
                      hover_color=T.ACCENT_HOVER, text_color=T.ON_ACCENT,
                      command=lambda s=slot: self._add_char(s)).grid(
            row=0, column=0, sticky="ew", padx=(0, 4))
        ctk.CTkButton(btns, text="重标账号卡", font=self.fonts["small"], height=28,
                      corner_radius=T.RADIUS_SM, fg_color="transparent",
                      hover_color=T.BTN_HOVER, text_color=T.TEXT, border_width=1, border_color=T.BORDER,
                      command=lambda s=slot: self._recal(s)).grid(
            row=0, column=1, sticky="ew", padx=(4, 0))

        del_row = ctk.CTkFrame(card, fg_color="transparent")
        del_row.grid(row=4, column=0, sticky="ew", padx=8, pady=(0, 4))
        ctk.CTkButton(del_row, text="删除该账号", font=self.fonts["small"], height=24,
                      corner_radius=T.RADIUS_SM, fg_color="transparent", hover_color=T.DANGER,
                      text_color=T.TEXT_DIM, border_width=1, border_color=T.BORDER,
                      command=lambda s=slot: self._delete(s)).pack(fill="x")

        # 角色列表（登录流程「选择角色」一步按角色卡识别；同一账号下可添加多个）
        ctk.CTkFrame(card, fg_color=T.BORDER, height=1).grid(row=5, column=0, sticky="ew",
                                                              padx=10, pady=(2, 4))
        chars_wrap = ctk.CTkFrame(card, fg_color="transparent")
        chars_wrap.grid(row=6, column=0, sticky="ew", padx=10, pady=(0, 8))
        chars_wrap.grid_columnconfigure(0, weight=1)
        if not chars:
            hint = ctk.CTkLabel(chars_wrap,
                                text="还没有角色 —— 点上面「＋ 添加角色」框选该账号在「更换角色→已有角色」"
                                     "列表里的角色卡",
                                font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left")
            hint.grid(row=0, column=0, sticky="ew", pady=(2, 4))
            T.bind_wraplength(hint)
        else:
            for ri, ch in enumerate(chars):
                self._char_row(chars_wrap, ri, slot, ch, pos_map, load_thumb)

    def _char_row(self, parent, r, slot, ch, pos_map, load_thumb):
        cid = ch["id"]
        pos = pos_map.get((slot, cid), 0)
        row = ctk.CTkFrame(parent, fg_color=T.SURFACE, corner_radius=T.RADIUS_SM,
                           border_width=1, border_color=(T.SUCCESS if pos else T.BORDER))
        row.grid(row=r, column=0, sticky="ew", pady=(0, 4))
        row.grid_columnconfigure(1, weight=1)

        img = load_thumb(ah.char_slot_rel(slot, cid), self._thumbs, max_h=32)
        cbtn = ctk.CTkButton(row, corner_radius=T.RADIUS_SM, fg_color=T.BTN,
                             hover_color=T.BTN_HOVER, text_color=T.TEXT,
                             border_width=1, border_color=T.BORDER, width=64, height=36,
                             command=lambda s=slot, c=cid: self._recal_char(s, c))
        if img is not None:
            cbtn.configure(text="", image=img, width=img.cget("size")[0] + 14,
                           height=img.cget("size")[1] + 6)
            Tooltip(cbtn, "该角色已标角色卡；点击可重标", self.fonts)
        else:
            # 未标/丢图时用实底强调色，确保从外观上就是「可点击的按钮」而不是一段提示文字
            cbtn.configure(text="缺角色卡", fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
                           text_color=T.ON_ACCENT)
            Tooltip(cbtn, "还没标/丢失该角色的角色卡：点击框选它在「更换角色→已有角色」里的角色卡"
                          "（登录流程最后一步用）", self.fonts)
        cbtn.grid(row=0, column=0, padx=(6, 4), pady=4)

        var = ctk.StringVar(value=ch["name"])
        self._char_name_vars[(slot, cid)] = var
        ent = ctk.CTkEntry(row, textvariable=var, height=28, width=64, font=self.fonts["small"],
                           fg_color=T.SURFACE_2, border_color=T.BORDER, justify="left")
        ent.grid(row=0, column=1, sticky="ew")
        ent.bind("<FocusOut>", lambda e, s=slot, c=cid: self._rename_char(s, c))
        ent.bind("<Return>", lambda e, s=slot, c=cid: self._rename_char(s, c))
        Tooltip(ent, "角色名（只用于日志显示；登录时按角色卡图识别，与名字无关）", self.fonts)

        sbtn = ctk.CTkButton(row, text=(f"第{pos}个·移出" if pos else "加入登录"),
                             font=self.fonts["small"], height=28, width=78,
                             corner_radius=T.RADIUS_SM,
                             fg_color=(T.SUCCESS if pos else T.BTN),
                             hover_color=(T.SUCCESS_HOVER if pos else T.BTN_HOVER),
                             text_color=T.TEXT, border_width=1, border_color=T.BORDER,
                             command=lambda s=slot, c=cid: self._toggle(s, c))
        sbtn.grid(row=0, column=2, padx=(4, 4), pady=4)
        Tooltip(sbtn, ("已加入登录队列（第 %d 个）——点击移出" % pos) if pos
                else "加入登录队列（按点选先后依次登录；最多 %d 条）" % ah.MAX_PICK, self.fonts)

        dbtn = ctk.CTkButton(row, text="删", font=self.fonts["small"], height=28, width=30,
                             corner_radius=T.RADIUS_SM, fg_color="transparent",
                             hover_color=T.DANGER, text_color=T.TEXT_DIM,
                             border_width=1, border_color=T.BORDER,
                             command=lambda s=slot, c=cid: self._delete_char(s, c))
        dbtn.grid(row=0, column=3, padx=(0, 6), pady=4)
        Tooltip(dbtn, "删除该角色（连同角色卡图，不可恢复）", self.fonts)

    def _empty_slot(self, r, col):
        ph = ctk.CTkFrame(self.grid_frame, fg_color="transparent", corner_radius=T.RADIUS_SM,
                          border_width=1, border_color=T.BORDER)
        ph.grid(row=r, column=col, sticky="nsew", padx=6, pady=6)
        ctk.CTkLabel(ph, text="（空槽）", font=self.fonts["small"], text_color=T.TEXT_DIM).pack(
            expand=True, padx=10, pady=34)

    # ------------------------------------------------------------------
    # 标定（框选期间整窗隐身，只留游戏画面）
    # ------------------------------------------------------------------
    def _pick(self, prompt, stage_rel):
        """框选一张图：写进 stage_rel 暂存路径（账号卡片 ah.PICK_REL / 角色卡片 ah.CHAR_PICK_REL，
        不写 config 的 templates——账号/角色图由 core/account_history 自管物理槽）。

        框选期间本窗与主窗口一起设**透明度 0**（与标定对话框同款机制，alpha_windows=(app, self)
        全量隐身），保证冻结截图里只剩游戏画面；不 withdraw——CTk 弹窗 withdraw 在某些环境下
        不彻底、窗口仍会被收进截图里（已踩）。

        require_window=False：账号/角色图只是**像素模板**、不存相对坐标，所以不该要求「先找到游戏
        窗口」——否则窗口没在前台/标题对不上时只会界面闪一下、框选层不弹（已踩）。"""
        from .calibrate_dialog import calibrate_template_direct
        self._pick_error = None
        ok = False
        try:
            ok = calibrate_template_direct(self.app, ah.TASK, "login_pick",
                                           "卡片/角色图", toast=self._toast,
                                           out_rel=stage_rel, prompt=prompt,
                                           require_window=False,
                                           alpha_windows=(self.app, self))
        except Exception as e:
            # 绝不静默：回调里抛异常在 GUI 里没人看得见，用户只会觉得「点了没反应」
            ok = False
            self._pick_error = f"框选失败：{e}"
        if not ok:
            self._toast(getattr(self, "_pick_error", None) or "已取消（框选层里按 Esc 或松开即可）",
                        T.WARN)
        return ok

    def _reload_cfg(self):
        """calibrate 自己写过盘，必须 reload 再收编，避免用旧内存配置覆盖别处改动。"""
        self.app.cfg = cfg_mod.load_config()

    # ---- 账号：新增 / 重标 / 改名 / 删除 ----
    def _add(self):
        if ah.is_full(self.app.cfg):
            self._toast("账号库已满（最多 %d 个），先删一个再标定。" % ah.MAX_SLOTS, T.WARN)
            return
        if not self._pick("请框选要加入账号库的**账号卡片**（「选择账号」列表里那张卡/头像，"
                          "要独特，别框会变的部分；同一账号只需标一次）", ah.PICK_REL):
            return
        self._reload_cfg()
        ok, msg = ah.add_account(self.app.cfg)
        self._after_change(msg, T.SUCCESS if ok else T.WARN)

    def _recal(self, slot):
        name = ah.get_names(self.app.cfg).get(slot, "")
        if not self._pick("请框选「%s」的新**账号卡片**（保持与库里同一个账号）" % name, ah.PICK_REL):
            return
        self._reload_cfg()
        ok, msg = ah.recalibrate(self.app.cfg, slot)
        self._after_change(msg, T.SUCCESS if ok else T.WARN)

    def _rename(self, slot):
        if self._suspend:
            return
        var = self._acc_name_vars.get(slot)
        if var is None:
            return
        if ah.get_names(self.app.cfg).get(slot) == var.get().strip():
            return
        ah.rename(self.app.cfg, slot, var.get())
        self._suspend = True
        try:
            self._reload_cfg()
        finally:
            self._suspend = False
        self._after_change("已改账号名。", T.TEXT_DIM)

    def _delete(self, slot):
        name = ah.get_names(self.app.cfg).get(slot, "该账号")
        try:
            if not messagebox.askyesno("删除账号", f"删除账号「{name}」？\n"
                                                "它会连同该账号下所有角色卡、以及从登录队列里移出"
                                                "（图也删掉，不可恢复）。", parent=self):
                return
        except Exception:
            pass
        ok, msg = ah.delete_account(self.app.cfg, slot)
        self._after_change(msg, T.SUCCESS if ok else T.WARN)

    # ---- 角色：添加 / 重标 / 改名 / 删除 / 加入登录 ----
    def _add_char(self, slot):
        acc = ah.get_account(self.app.cfg, slot)
        if acc is None:
            self._toast("这个账号不在库里，请刷新后重试。", T.WARN)
            return
        if not ah.free_char_ids(acc):
            self._toast("该账号角色已达上限（最多 %d 个），先删一个不用的角色再标定。" % ah.MAX_CHARS,
                        T.WARN)
            return
        if not self._pick("请框选账号「%s」的**角色卡片**：点「进入游戏」后点「更换角色」、"
                          "点「已有角色」，列表里那张角色卡（每个角色各标一张，账号卡不用再标）"
                          % acc["name"], ah.CHAR_PICK_REL):
            return
        self._reload_cfg()
        ok, msg = ah.add_character(self.app.cfg, slot)
        self._after_change(msg, T.SUCCESS if ok else T.WARN)

    def _recal_char(self, slot, cid):
        label = ah.target_label(self.app.cfg, {"account": slot, "char": cid})
        if not self._pick("请框选「%s」的新**角色卡片**（保持与该角色同一个角色）" % label,
                          ah.CHAR_PICK_REL):
            return
        self._reload_cfg()
        ok, msg = ah.recalibrate_character(self.app.cfg, slot, cid)
        self._after_change(msg, T.SUCCESS if ok else T.WARN)

    def _rename_char(self, slot, cid):
        if self._suspend:
            return
        var = self._char_name_vars.get((slot, cid))
        if var is None:
            return
        cur = ah.get_character(self.app.cfg, slot, cid)
        cur_name = cur["name"] if cur else ""
        if cur_name == var.get().strip():
            return
        if not ah.rename_character(self.app.cfg, slot, cid, var.get()):
            return
        self._suspend = True
        try:
            self._reload_cfg()
        finally:
            self._suspend = False
        self._after_change("已改角色名。", T.TEXT_DIM)

    def _delete_char(self, slot, cid):
        label = ah.target_label(self.app.cfg, {"account": slot, "char": cid})
        try:
            if not messagebox.askyesno("删除角色", f"删除角色「{label}」？\n"
                                                 "它会从登录队列里移出（角色卡图也删掉，不可恢复）。",
                                       parent=self):
                return
        except Exception:
            pass
        ok, msg = ah.delete_character(self.app.cfg, slot, cid)
        self._after_change(msg, T.SUCCESS if ok else T.WARN)

    def _toggle(self, slot, cid):
        ok, msg, _queue = ah.toggle_selected(self.app.cfg, slot, cid)
        self._after_change(msg, T.SUCCESS if ok else T.WARN)

    def _clear(self):
        ah.clear_selection(self.app.cfg)
        self._after_change("已清空登录队列（账号库里的账号/角色都还在）。", T.SUCCESS)

    def _after_change(self, msg, color):
        self._render()
        self._toast(msg, color)
        if callable(self.on_done):
            try:
                self.on_done()
            except Exception:
                pass

    # ------------------------------------------------------------------
    def _toast(self, msg, color=T.TEXT_DIM):
        try:
            self.status_lbl.configure(text=msg, text_color=color)
        except Exception:
            pass

    def _center(self):
        try:
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _close(self):
        try:
            if getattr(self.app, "_account_gallery", None) is self:
                self.app._account_gallery = None
        except Exception:
            pass
        self.destroy()
