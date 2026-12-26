# -*- coding: utf-8 -*-
"""抢关注页。独立页面类，由 App 统一导入（App.PAGE_CLASSES）。"""

import copy

from datetime import datetime, timedelta

import customtkinter as ctk

from .. import theme as T
from ...core import config as cfg_mod
from ...core.runner import TaskRunner
from ...tasks import get_task
from ..common import Card, load_thumb, bind_wraplength, Tooltip
from ..inline_windows import InlineWindowSelector


class SniperPage(ctk.CTkFrame):
    TASK_NAME = "sniper"
    LOG_SOURCE = "抢关注"

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.fonts = app.fonts
        self.runner = None
        self._wait_until = None      # 延迟执行：晚于该时刻才真正启动（None=不在等待）
        self._starting = False       # preflight 后台进行中标志（防重复点击起多个启动线程）
        self._cal_dialog = None
        self._thumbs = []  # 防止缩略图被 GC
        self._wl_vars = []  # 监控清单每行的开关变量，防被 GC

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._build_header()
        self._build_control()
        self._build_body()
        self.refresh()

    # ---- 头部：标题 + 状态 ----
    def _build_header(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=4, pady=(2, 14))
        bar.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(bar, text="抢关注", font=self.fonts["title"], text_color=T.TEXT).grid(
            row=0, column=0, sticky="w")

        sub = ctk.CTkLabel(bar, text="盯关注/市场列表，目标装备一出现立刻秒下单",
                           font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left", anchor="w")
        sub.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        bind_wraplength(sub)

    # ---- 控制区：三段式（运行按钮 + 横排工具 / 分隔线 / 模式开关），与其它任务页一致 ----
    def _build_control(self):
        card = Card(self)
        card.grid(row=1, column=0, sticky="ew", padx=4, pady=(0, 14))
        card.grid_columnconfigure(0, weight=1)

        # 第一行：开始按钮（左） + 工具按钮（右，横排）
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 10))
        top.grid_columnconfigure(1, weight=1)
        self.btn_run = ctk.CTkButton(top, text="▶  开始抢关注", font=self.fonts["btn"],
                                     height=46, width=200, corner_radius=T.RADIUS_SM,
                                     fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER, text_color=T.ON_ACCENT,
                                     command=self._toggle_run)
        self.btn_run.grid(row=0, column=0, sticky="w")
        tools = ctk.CTkFrame(top, fg_color="transparent")
        tools.grid(row=0, column=2, sticky="e")
        ctk.CTkButton(tools, text="标定 / 加装备", font=self.fonts["body"], height=36, width=104,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER, text_color=T.TEXT,
                      border_width=1, border_color=T.BORDER,
                      command=self._open_calibrate).pack(side="left", padx=(0, 8))
        ctk.CTkButton(tools, text="刷新配置", font=self.fonts["body"], height=36, width=104,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER, text_color=T.TEXT,
                      border_width=1, border_color=T.BORDER,
                      command=self.refresh).pack(side="left")

        # 第二行：抢关注专用窗口选择（仅存页面内存，每次运行前勾选；不写配置文件）
        # 直接在本页用文字复选框勾选检测到的窗口（号1/号2…），不弹对话框、不显示截图。
        winrow = ctk.CTkFrame(card, fg_color="transparent")
        winrow.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 12))
        self.win_selector = InlineWindowSelector(winrow, self.app, self.fonts,
                                                 on_change=self._on_windows_changed)
        self.win_selector.pack(side="left")

        # 第三行：延迟执行（点「开始」后先等设定时长，到点才真正启动）
        sch = ctk.CTkFrame(card, fg_color="transparent")
        sch.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 14))
        sched_lbl = ctk.CTkLabel(sch, text="延迟执行", font=self.fonts["body"], text_color=T.TEXT)
        sched_lbl.pack(side="left")
        self.var_delay_on = ctk.BooleanVar(value=False)
        ctk.CTkSwitch(sch, text="", variable=self.var_delay_on, width=44,
                      progress_color=T.ACCENT, fg_color=T.BTN, button_color=T.ON_ACCENT,
                      command=self._on_delay_toggle).pack(side="left", padx=(8, 0))
        self.var_delay_hours = ctk.StringVar(value="0")
        hours = ctk.CTkEntry(sch, textvariable=self.var_delay_hours, width=52,
                             font=self.fonts["body"], fg_color=T.SURFACE_2, border_color=T.BORDER)
        hours.pack(side="left", padx=(6, 0))
        ctk.CTkLabel(sch, text="小时", font=self.fonts["body"], text_color=T.TEXT_DIM).pack(side="left", padx=(4, 0))
        self.var_delay_minutes = ctk.StringVar(value="0")
        mins = ctk.CTkEntry(sch, textvariable=self.var_delay_minutes, width=52,
                            font=self.fonts["body"], fg_color=T.SURFACE_2, border_color=T.BORDER)
        mins.pack(side="left", padx=(6, 0))
        ctk.CTkLabel(sch, text="分钟", font=self.fonts["body"], text_color=T.TEXT_DIM).pack(side="left", padx=(4, 0))
        for w in (sched_lbl, hours, mins):
             Tooltip(w, "开启后，点「开始抢关注」不会立即执行，而是先等「小时 + 分钟」设定的时长，"
                       "到点才真正开始（如设 0小时5分钟＝等 5 分钟）。等待中再点一次按钮可取消。",
                    self.fonts)

    # ---- 主体：监控清单（铺满；日志已移到全局右栏）----
    def _build_body(self):
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew", padx=4)
        body.grid_columnconfigure(0, weight=1)   # 日志已移到全局右栏，主体内容独占整宽
        body.grid_rowconfigure(0, weight=1)

        # 监控清单卡片
        left = Card(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        left.grid_rowconfigure(1, weight=1)
        left.grid_columnconfigure(0, weight=1)
        head = ctk.CTkFrame(left, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 8))
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="监控清单", font=self.fonts["h2"], text_color=T.TEXT).grid(row=0, column=0, sticky="w")
        self.lbl_count = ctk.CTkLabel(head, text="", font=self.fonts["small"], text_color=T.TEXT_DIM)
        self.lbl_count.grid(row=0, column=1, sticky="e")
        self.list_frame = ctk.CTkScrollableFrame(left, fg_color="transparent")
        self.list_frame.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 12))
        self.list_frame.grid_columnconfigure(0, weight=1)
        T.tune_scroll_speed(self.list_frame)

        # 日志已统一到 App 右侧的全局日志面板，本页不再单独建日志框。

    # ------------------------------------------------------------------
    # 数据刷新
    # ------------------------------------------------------------------
    def refresh(self):
        self.app.cfg = cfg_mod.load_config()
        tc = cfg_mod.task_config(self.app.cfg, self.TASK_NAME)
        # 抢关注专用窗口选择（页面内存，不落盘）
        self.win_selector.refresh(force=True)
        # 清单
        self._render_watchlist(tc.get("watchlist", []))
        # 延迟执行（开关/时长取自 tasks.sniper.loop.delay_hours / delay_minutes）
        loopc = tc.get("loop", {}) or {}
        dh = loopc.get("delay_hours", 0) or 0
        dm = loopc.get("delay_minutes", 0) or 0
        if getattr(self, "var_delay_on", None) is not None:
            self.var_delay_on.set(bool(dh) or bool(dm))
            self.var_delay_hours.set(str(dh))
            self.var_delay_minutes.set(str(dm))

    def _render_watchlist(self, items):
        # 内容没变就别重建：切页时 refresh 会反复调到这里，整段拆了重画是「切页卡顿」的来源之一。
        sig = [(it.get("name"), it.get("template"), it.get("max_price"),
                bool(it.get("enabled", True))) for it in items]
        if sig == getattr(self, "_wl_sig", None):
            return
        self._wl_sig = sig
        for w in self.list_frame.winfo_children():
            w.destroy()
        self._thumbs.clear()
        self._wl_vars.clear()
        on_cnt = sum(1 for it in items if it.get("enabled", True))
        self.lbl_count.configure(text=f"共 {len(items)} 件 · 开启 {on_cnt} 件")

        if not items:
            empty = ctk.CTkLabel(self.list_frame,
                                 text="监控清单还是空的。\n点上方「标定 / 加装备」框选候选并点「加入监控」。",
                                 font=self.fonts["body"], text_color=T.TEXT_DIM, justify="left")
            empty.grid(row=0, column=0, sticky="ew", padx=12, pady=20)
            bind_wraplength(empty)
            return

        for i, it in enumerate(items):
            row = ctk.CTkFrame(self.list_frame, fg_color=T.SURFACE_2, corner_radius=T.RADIUS_SM)
            row.grid(row=i, column=0, sticky="ew", pady=4, padx=4)
            row.grid_columnconfigure(1, weight=1)

            thumb = self._load_thumb(it.get("template"))
            if thumb is not None:
                ctk.CTkLabel(row, text="", image=thumb).grid(row=0, column=0, padx=(10, 8), pady=8)
            else:
                ctk.CTkLabel(row, text="🗡", font=self.fonts["h2"]).grid(row=0, column=0, padx=(10, 8), pady=8)

            info = ctk.CTkFrame(row, fg_color="transparent")
            info.grid(row=0, column=1, sticky="w")
            ctk.CTkLabel(info, text=it.get("name", "?"), font=self.fonts["body_b"],
                         text_color=T.TEXT).pack(anchor="w")
            price = it.get("max_price")
            ptxt = "不限价（命中即抢）" if price is None else f"参考价 ≤ {price}"
            ctk.CTkLabel(info, text=ptxt, font=self.fonts["small"], text_color=T.TEXT_DIM).pack(anchor="w")

            var = ctk.BooleanVar(value=bool(it.get("enabled", True)))
            self._wl_vars.append(var)
            sw = ctk.CTkSwitch(row, text="启用", variable=var, width=44, font=self.fonts["small"],
                               progress_color=T.ACCENT, fg_color=T.BTN, button_color=T.ON_ACCENT,
                               command=lambda idx=i, v=var: self._toggle_item(idx, v))
            sw.grid(row=0, column=2, padx=(6, 0))
            Tooltip(sw, "打开：执行任务时监控这件装备；关闭：保留在监控清单但执行时不监控。", self.fonts)

            ctk.CTkButton(row, text="删除", font=self.fonts["small"], height=28, width=52,
                          corner_radius=T.RADIUS_SM, fg_color="transparent", hover_color=T.DANGER, text_color=T.TEXT,
                          border_width=1, border_color=T.BORDER,
                          command=lambda idx=i: self._delete_item(idx)).grid(row=0, column=3, padx=10)

    def _load_thumb(self, template_rel):
        # 逻辑已抽成模块级 load_thumb（多页共享）；保留本方法名兼容现有调用。
        return load_thumb(template_rel, self._thumbs)

    @staticmethod
    def _strip_shared(tc):
        """存盘前剥掉 task_config 叠加进来的公共区域/公共模板，避免抄进本任务命名空间。"""
        for k in cfg_mod.EXCLUSIVE_SHARED_REGIONS:
            (tc.get("regions") or {}).pop(k, None)
        for k in cfg_mod.SHARED_TPL_KEYS:
            (tc.get("templates") or {}).pop(k, None)
        return tc

    def _toggle_item(self, idx, var):
        """切换某件监控清单道具的开关（落盘 enabled；执行任务只监控开关打开的）。"""
        enabled = bool(var.get())
        tc = cfg_mod.task_config(self.app.cfg, self.TASK_NAME)
        wl = tc.get("watchlist", [])
        if not (0 <= idx < len(wl)):
            return
        wl[idx]["enabled"] = enabled
        self._strip_shared(tc)
        cfg_mod.set_task_config(self.app.cfg, self.TASK_NAME, tc)
        cfg_mod.save_config(self.app.cfg)
        name = wl[idx].get("name", "?")
        self._log_line(f"监控开关已{'打开' if enabled else '关闭'}：{name}"
                       + ("" if enabled else "（执行时不监控）"), "info")
        # 同步计数/清单缓存，但不重建整表（避免点开关时闪烁）
        on_cnt = sum(1 for it in wl if it.get("enabled", True))
        self.lbl_count.configure(text=f"共 {len(wl)} 件 · 开启 {on_cnt} 件")
        self._wl_sig = [(it.get("name"), it.get("template"), it.get("max_price"),
                         bool(it.get("enabled", True))) for it in wl]

    def _delete_item(self, idx):
        tc = cfg_mod.task_config(self.app.cfg, self.TASK_NAME)
        wl = tc.get("watchlist", [])
        if 0 <= idx < len(wl):
            removed = wl.pop(idx)
            self._strip_shared(tc)
            cfg_mod.set_task_config(self.app.cfg, self.TASK_NAME, tc)
            cfg_mod.save_config(self.app.cfg)
            self._log_line(f"已删除监控：{removed.get('name','?')}", "info")
            self._render_watchlist(wl)

    # ---- 抢关注专用窗口勾选（仅页面内存，启动时快照注入本次运行配置，不落盘）----
    def _on_windows_changed(self, idxs):
        if not idxs:
            self._log_line("抢关注窗口选择已清空（运行前请勾选要操作的号）。", "warn")
            return
        txt = "、".join(f"号{i + 1}" for i in idxs)
        self._log_line(f"抢关注窗口已选择：{txt}", "info")

    def _require_selection(self):
        if self.win_selector.has_selection():
            return True
        self._log_line("未选择窗口：请先在「选择窗口：」处勾选要操作的号，再点开始。", "error")
        return False

    def _targets_snapshot(self):
        """把页面当前勾选快照成 targets 结构（只注入本次运行配置，不写配置文件）。"""
        idxs = sorted(self.win_selector.selected_indices())
        return {
            "multi": len(idxs) > 1,
            "single_index": idxs[0] if len(idxs) == 1 else None,
            "multi_indices": idxs,
        }

    # ------------------------------------------------------------------
    # 运行控制
    # ------------------------------------------------------------------
    def _toggle_run(self):
        if getattr(self, "_starting", False):
            return
        if self.runner and self.runner.is_running():
            self.runner.stop()
            self._log_line("正在停止…", "warn")
            self.btn_run.configure(text="停止中…", state="disabled")
            return
        if self._wait_until is not None:
            # 正在等待延迟 → 再点一次=取消
            self._wait_until = None
            self.btn_run.configure(text="▶  开始抢关注", fg_color=T.ACCENT,
                                   hover_color=T.ACCENT_HOVER, state="normal")
            self._log_line("已取消延迟等待，本次不执行。", "warn")
            return
        if not self._require_selection():
            return
        # 正常启动路径：先把当前开关/时长落盘，再看有没有设置延迟执行
        self._save_delay()
        self.app.cfg = cfg_mod.load_config()
        tc = cfg_mod.task_config(self.app.cfg, self.TASK_NAME)
        loopc = tc.get("loop", {}) or {}
        dh = loopc.get("delay_hours", 0) or 0
        dm = loopc.get("delay_minutes", 0) or 0
        total_min = dh * 60 + dm
        if total_min > 0:
            # 设了延迟且还没到 → 进入等待
            self._wait_until = datetime.now() + timedelta(minutes=total_min)
            self._log_line(f"已设延迟执行：{dh:.0f} 小时 {dm:.0f} 分钟（约到 {self._wait_until:%H:%M:%S}）后开始（再点一次按钮可取消）。",
                           "warn")
            self._update_wait_button()
            return
        self._start_run()

    def _start_run(self):
        """真正启动抢关注 runner（供：立即执行 / 延迟到点执行）。
        异步：preflight 的窗口枚举放后台线程，结论回主线程，避免冻住整窗。"""
        if getattr(self, "_starting", False):
            return
        if not self._require_selection():
            self._on_runner_finished()
            return
        # 选择只注入本次运行配置的副本，不改全局 targets、不写配置文件。
        run_cfg = copy.deepcopy(self.app.cfg)
        tc = cfg_mod.task_config(run_cfg, self.TASK_NAME)
        tc["targets"] = self._targets_snapshot()
        cfg_mod.set_task_config(run_cfg, self.TASK_NAME, tc)
        task_cls = get_task(self.TASK_NAME)
        self.runner = TaskRunner(task_cls(), run_cfg)
        self._starting = True
        self.btn_run.configure(text="启动中…", state="disabled")

        def on_done(ok, problems):
            self._starting = False
            if not ok:
                for p in problems:
                    self._log_line("无法启动：" + p, "error")
                self.runner = None
                self.btn_run.configure(text="▶  开始抢关注", fg_color=T.ACCENT,
                                       hover_color=T.ACCENT_HOVER, state="normal")
                return
            self.btn_run.configure(text="■  停止", fg_color=T.DANGER,
                                   hover_color=T.DANGER_HOVER, state="normal")

        self.runner.start_async(on_done, ui_marshal=self.app.ui_call)

    @staticmethod
    def _fmt_remaining(secs):
        """把剩余秒数格式化成「x小时x分x秒」，用于等待中按钮的倒计时显示。"""
        secs = max(0, int(secs))
        h, rem = divmod(secs, 3600)
        m, s = divmod(rem, 60)
        if h:
            return f"{h}小时{m}分"
        if m:
            return f"{m}分{s}秒"
        return f"{s}秒"

    def _update_wait_button(self):
        """等待中：按钮实时显示剩余时长倒计时（再点一次=取消）。"""
        if self._wait_until is None or self.runner and self.runner.is_running():
            return
        rem = (self._wait_until - datetime.now()).total_seconds()
        if rem <= 0:
            return
        text = f"延迟 {self._fmt_remaining(rem)} 后开始…（再点取消）"
        if self.btn_run.cget("text") != text:
            self.btn_run.configure(text=text, fg_color=T.WARN, hover_color=T.WARN_HOVER, state="normal")

    def _save_delay(self):
        """把当前「延迟执行」开关/时长写入 tasks.sniper.loop（delay_hours / delay_minutes）。"""
        cfg = cfg_mod.load_config()
        tc = cfg_mod.task_config(cfg, self.TASK_NAME)
        loopc = tc.setdefault("loop", {})
        try:
            loopc["delay_hours"] = max(0, min(720, int(self.var_delay_hours.get() or 0)))
        except (ValueError, TypeError):
            loopc["delay_hours"] = 0
        try:
            loopc["delay_minutes"] = max(0, min(59, int(self.var_delay_minutes.get() or 0)))
        except (ValueError, TypeError):
            loopc["delay_minutes"] = 0
        if not self.var_delay_on.get():
            loopc["delay_hours"] = 0
            loopc["delay_minutes"] = 0
        self._strip_shared(tc)
        cfg_mod.set_task_config(cfg, self.TASK_NAME, tc)
        cfg_mod.save_config(cfg)
        self.app.cfg = cfg

    def _on_delay_toggle(self):
        self._save_delay()
        if self.var_delay_on.get():
            try:
                dh = int(self.var_delay_hours.get() or 0)
            except (ValueError, TypeError):
                dh = 0
            try:
                dm = int(self.var_delay_minutes.get() or 0)
            except (ValueError, TypeError):
                dm = 0
            self._log_line(f"已开启延迟执行：点「开始抢关注」会先等 {dh} 小时 {dm} 分钟后才真正执行。", "warn")
        else:
            self._log_line("已关闭延迟执行：点「开始抢关注」立即执行。", "info")

    def _on_runner_finished(self):
        self.btn_run.configure(text="▶  开始抢关注", fg_color=T.ACCENT,
                               hover_color=T.ACCENT_HOVER, state="normal")

    def _open_calibrate(self):
        # 全程在 GUI 内完成，不再开黑窗子进程
        if getattr(self, "_cal_dialog", None) is not None:
            try:
                if self._cal_dialog.winfo_exists():
                    self._cal_dialog.lift()
                    self._cal_dialog.focus_force()
                    return
            except Exception:
                pass
        from ..calibrate_dialog import CalibrateDialog

        def _after():
            self._cal_dialog = None
            self.refresh()
            self._log_line("标定完成，配置已更新。", "info")

        try:
            self._cal_dialog = CalibrateDialog(self.app, task_name=self.TASK_NAME, on_done=_after)
        except Exception as e:
            self._cal_dialog = None
            self._log_line(f"打开标定向导失败：{e}", "error")

    # ------------------------------------------------------------------
    # 日志与状态（由 App 的定时器驱动）
    # ------------------------------------------------------------------
    def pump(self):
        """被 App._tick 周期调用：抽干日志队列、检测运行结束、刷新游戏连接药丸。"""
        if self.winfo_ismapped():
            self.win_selector.refresh()
        if self.runner:
            for level, msg, _src in self.runner.drain_logs():
                self._log_line(msg, level)
            if (not self.runner.is_running() and not self.runner.is_starting()
                    and self.btn_run.cget("text") != "▶  开始抢关注"):
                self._on_runner_finished()
        elif self._wait_until is not None:
            # 延迟等待中：倒计时显示在按钮上，到点才启动
            if datetime.now() >= self._wait_until:
                self._wait_until = None
                self._log_line("⏰ 延迟时间到，开始抢关注…", "warn")
                self._start_run()
            else:
                self._update_wait_button()

    def stop_pending(self):
        """急停/全局停止钩子：取消正在进行的定时等待（尚未启动的任务也要能停）。"""
        if self._wait_until is not None:
            self._wait_until = None
            self.btn_run.configure(text="▶  开始抢关注", fg_color=T.ACCENT,
                                   hover_color=T.ACCENT_HOVER, state="normal")

    def _log_line(self, msg, level="info"):
        # 日志统一汇到 App 右侧全局面板，按本页 LOG_SOURCE 打来源标签。
        self.app.log_line(msg, level, getattr(self, "LOG_SOURCE", None))

    def _clear_log(self):
        self.app.clear_log()
