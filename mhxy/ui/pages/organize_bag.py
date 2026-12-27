# -*- coding: utf-8 -*-
"""整理背包页：跨任务共享能力的独立入口（随工具页启用后迁到这里）。
独立页面类，由 App 统一导入（App.PAGE_CLASSES）。"""

import copy

import customtkinter as ctk

from .. import theme as T
from ...core import config as cfg_mod
from ...core.runner import TaskRunner
from ...tasks import get_task
from ...tasks.organize_bag import OrganizeBagTask
from ..common import Card, bind_wraplength, param_entry
from ..inline_windows import InlineWindowSelector

# 完成度统计用的模板清单 = 「标定（整理背包）」窗口展示的同一份 spec（唯一事实源，二者永不漂移）。
# 只统计【必需】模板（可选模板第4元=True，如「更多按钮」不参与分数线），避免出现「9/10 却已就绪」。
_CAL_TPLS = [(it[0], it[1], bool(len(it) > 3 and it[3])) for it in
             OrganizeBagTask.CALIBRATION.get("templates", [])]
_REQ_TPLS = [(k, n) for k, n, opt in _CAL_TPLS if not opt]


class OrganizeBagPage(ctk.CTkFrame):
    """整理背包：跨任务共享能力，任何任务流程都可穿插调用；这里作为工具可单独一键运行。
    标定/物品/参数存共享命名空间 tasks.organize_bag。"""

    TASK_NAME = "organize_bag"
    LOG_SOURCE = "整理背包"

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.fonts = app.fonts
        self.runner = None
        self._starting = False            # preflight 后台进行中标志（防重复点击起多个启动线程）
        self._ob_cal_dialog = None        # 「标定（整理背包）」去重槽
        self.btn_action = None            # 「一键整理」按钮（build_body 后填充）

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._build_header()
        self._build_control()
        self._build_body()
        self.refresh()

    # ---- 头部 ----
    def _build_header(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=4, pady=(2, 14))
        bar.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(bar, text="整理背包", font=self.fonts["title"], text_color=T.TEXT).grid(
            row=0, column=0, sticky="w")
        sub = ctk.CTkLabel(bar, text="翻包裹找到标定的物品，逐个使用 / 丢弃 / 出售；是跨任务共享能力，任何任务流程"
                                     "都可穿插调用，这里可单独一键运行。配置、标定、物品清单都存这份共享命名空间。",
                           font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left", anchor="w")
        sub.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        bind_wraplength(sub)

    # ---- 控制区：运行按钮 + 工具（选择窗口/刷新），与其它任务页一致 ----
    def _build_control(self):
        card = Card(self)
        card.grid(row=1, column=0, sticky="ew", padx=4, pady=(0, 14))
        card.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(card, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 10))
        top.grid_columnconfigure(1, weight=1)
        self.btn_run = ctk.CTkButton(top, text="▶  一键整理", font=self.fonts["btn"],
                                     height=46, width=200, corner_radius=T.RADIUS_SM,
                                     fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER, text_color=T.ON_ACCENT,
                                     command=self._toggle_run)
        self.btn_run.grid(row=0, column=0, sticky="w")
        tools = ctk.CTkFrame(top, fg_color="transparent")
        tools.grid(row=0, column=2, sticky="e")
        ctk.CTkButton(tools, text="标定", font=self.fonts["body"], height=36, width=104,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER, text_color=T.TEXT,
                      border_width=1, border_color=T.BORDER,
                      command=self._open_organize_calibrate).pack(side="left", padx=(0, 8))
        ctk.CTkButton(tools, text="管理物品", font=self.fonts["body"], height=36, width=104,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER, text_color=T.TEXT,
                      border_width=1, border_color=T.BORDER,
                      command=self._open_organize_items).pack(side="left", padx=(0, 8))
        ctk.CTkButton(tools, text="刷新配置", font=self.fonts["body"], height=36, width=104,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER, text_color=T.TEXT,
                      border_width=1, border_color=T.BORDER,
                      command=self.refresh).pack(side="left")

        # 第二行：整理背包专用窗口选择（仅存页面内存，每次运行前勾选；不写配置文件）。
        # 只影响本页「一键整理」，不写入全局 targets，也不影响日常任务链里的整理背包步骤。
        winrow = ctk.CTkFrame(card, fg_color="transparent")
        winrow.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 12))
        self.win_selector = InlineWindowSelector(winrow, self.app, self.fonts,
                                                 on_change=self._on_windows_changed)
        self.win_selector.pack(side="left")

    # ---- 主体：完成度 + 运行说明 ----
    def _build_body(self):
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew", padx=4)
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)

        c = Card(body)
        c.grid(row=0, column=0, sticky="nsew")
        c.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(c, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(14, 4))
        head.grid_columnconfigure(0, weight=1)
        txt = ctk.CTkFrame(head, fg_color="transparent")
        txt.grid(row=0, column=0, sticky="ew")
        self.lbl_ready = ctk.CTkLabel(txt, text="", font=self.fonts["body"], text_color=T.TEXT_DIM, anchor="w")
        self.lbl_ready.pack(fill="x", anchor="w", pady=(4, 0))
        bind_wraplength(self.lbl_ready)
        sub = ctk.CTkLabel(txt, text="完成度只统计「标定」窗口里列出的模板（不含物品清单）——还没加物品时不会显示"
                                     " 0/0 误以为已就绪。点「管理物品」框选要整理的道具并设动作，点「标定」框选按钮。",
                           font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left")
        sub.pack(fill="x", anchor="w", pady=(2, 0))
        bind_wraplength(sub)

        ctk.CTkFrame(c, fg_color=T.BORDER, height=1).pack(fill="x", padx=16, pady=(10, 0))
        self.var_stall_attempts, _ = param_entry(
            c, self.fonts, "摆摊出售尝试次数（0 或负数=一直尝试到上架成功）", "0",
            self._on_stall_attempts,
            tooltip="每次点「本服上架」后不关摆摊界面，会在整窗继续识别该道具图：\n"
                    "仍能识别到=上架失败，自动点道具图→再点「本服上架」重试；\n"
                    "识别不到=上架成功，收尾关窗。\n"
                    "0 或负数：一直重试直到某次点完「本服上架」后识别不到道具图；\n"
                    "正数：最多尝试这么多次「本服上架」（初始那一次算第 1 次）。")
        ctk.CTkFrame(c, fg_color="transparent", height=12).pack()

    # ------------------------------------------------------------------
    # 刷新 / 渲染
    # ------------------------------------------------------------------
    def refresh(self):
        self.app.cfg = cfg_mod.load_config()
        # 整理背包专用窗口选择（页面内存，不落盘）
        self.win_selector.refresh(force=True)
        ob_tc = cfg_mod.task_config(self.app.cfg, "organize_bag")
        items = ob_tc.get("items", []) or []
        tpl = ob_tc.get("templates", {}) or {}
        loopc = ob_tc.get("loop", {}) or {}
        try:
            attempts = int(loopc.get("stall_sell_max_attempts", 0))
        except (TypeError, ValueError):
            attempts = 0
        if getattr(self, "var_stall_attempts", None) is not None:
            try:
                self.var_stall_attempts.set(str(attempts))
            except Exception:
                pass

        # 完成度 = 运行真正需要的【必需】模板已标定的数（可选模板不卡就绪，但单独提示还有几项可标）。
        done = sum(1 for k, _n in _REQ_TPLS if tpl.get(k))
        total = len(_REQ_TPLS)
        missing = [n for _k, n in _REQ_TPLS if not tpl.get(_k)]
        ready = not missing
        opt_missing = [n for k, n, o in _CAL_TPLS if o and not tpl.get(k)]
        if ready:
            tail = "　✓ 已就绪"
            if opt_missing:
                tail = f"（还有 {len(opt_missing)} 项可选项待标定）　✓ 已就绪"
        else:
            tail = "　（还需标定：" + "、".join(missing) + "）"
        self.lbl_ready.configure(
            text=f"物品 {len(items)} 件；动作按钮 {done}/{total} 已标定" + tail,
            text_color=T.SUCCESS if ready else T.WARN)

    def _on_stall_attempts(self, raw):
        """保存摆摊出售尝试次数 → tasks.organize_bag.loop.stall_sell_max_attempts。
        <=0=一直尝试到点「本服上架」后识别不到道具图；>0=最多尝试该次数。非法输入回退已存值。"""
        try:
            val = int(float(str(raw).strip()))
        except (TypeError, ValueError):
            val = None
        cfg = cfg_mod.load_config()
        loopc = (cfg.setdefault("tasks", {}).setdefault("organize_bag", {})
                    .setdefault("loop", {}))
        if val is None:
            try:
                val = int(loopc.get("stall_sell_max_attempts", 0))
            except (TypeError, ValueError):
                val = 0
            loopc.setdefault("stall_sell_max_attempts", val)
        else:
            loopc["stall_sell_max_attempts"] = val
        cfg_mod.save_config(cfg)
        self.app.cfg = cfg
        try:
            self.var_stall_attempts.set(str(val))
        except Exception:
            pass

    def _open_organize_calibrate(self):
        """打开整理背包标定（共享命名空间 organize_bag），按 _ob_cal_dialog 去重。"""
        existing = self._ob_cal_dialog
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.lift()
                    existing.focus_force()
                    return
            except Exception:
                pass
        from ..calibrate_dialog import CalibrateDialog

        def _after():
            self._ob_cal_dialog = None
            self.refresh()

        try:
            self._ob_cal_dialog = CalibrateDialog(self.app, task_name="organize_bag", on_done=_after)
        except Exception as e:
            self._ob_cal_dialog = None
            self.app.toast(f"打开整理背包标定失败：{e}")

    def _open_organize_items(self):
        """打开「管理物品」弹窗：增删物品、改每件的动作（使用/丢弃/出售）。关闭后刷新完成度。"""
        from ..inventory_items_dialog import InventoryItemsDialog
        try:
            InventoryItemsDialog(self.app, on_done=self.refresh)
        except Exception as e:
            self.app.toast(f"打开物品管理失败：{e}")

    # ---- 整理背包专用窗口勾选（仅页面内存，启动时快照注入本次运行配置，不落盘）----
    def _on_windows_changed(self, idxs):
        if not idxs:
            self._log_line("整理背包窗口选择已清空（运行前请勾选要操作的号）。", "warn")
            return
        txt = "、".join(f"号{i + 1}" for i in idxs)
        self._log_line(f"整理背包窗口已选择：{txt}", "info")

    def _require_selection(self):
        if self.win_selector.has_selection():
            return True
        self._log_line("未选择窗口：请先在「选择窗口：」处勾选要操作的号，再点一键整理。", "error")
        return False

    def _targets_snapshot(self):
        """把页面当前勾选快照成 targets 结构（只注入本次运行配置，不写配置文件）。"""
        idxs = sorted(self.win_selector.selected_indices())
        return {
            "multi": len(idxs) > 1,
            "single_index": idxs[0] if len(idxs) == 1 else None,
            "multi_indices": idxs,
        }

    # ---- 运行控制 ----
    def _toggle_run(self):
        if getattr(self, "_starting", False):
            return
        if self.runner and self.runner.is_running():
            self.runner.stop()
            self._log_line("正在停止整理…", "warn")
            self.btn_run.configure(text="停止中…", state="disabled")
            return
        if not self._require_selection():
            return
        # 只读最新配置开跑，运行时直接整理。
        cfg = cfg_mod.load_config()
        self.app.cfg = cfg
        task_cls = get_task(self.TASK_NAME)
        if task_cls is None:
            self._log_line("找不到整理背包任务。", "error")
            return
        # 专用窗口选择只注入本次运行配置的副本，不改全局 targets、不写配置文件。
        run_cfg = copy.deepcopy(self.app.cfg)
        tc = cfg_mod.task_config(run_cfg, self.TASK_NAME)
        tc["targets"] = self._targets_snapshot()
        cfg_mod.set_task_config(run_cfg, self.TASK_NAME, tc)
        # 异步启动：preflight 的窗口枚举放后台，避免冻住 UI。
        self.runner = TaskRunner(task_cls(), run_cfg)
        self._starting = True
        self.btn_run.configure(text="启动中…", state="disabled")

        def on_done(ok, problems):
            self._starting = False
            if not ok:
                for p in problems:
                    self._log_line("无法开始整理：" + p, "error")
                self.runner = None
                self.btn_run.configure(text="▶  一键整理", fg_color=T.ACCENT,
                                       hover_color=T.ACCENT_HOVER, state="normal")
                return
            self._log_line("开始一键整理背包…", "hit")
            self.btn_run.configure(text="■  停止整理", fg_color=T.DANGER,
                                   hover_color=T.DANGER_HOVER, state="normal")

        self.runner.start_async(on_done, ui_marshal=self.app.ui_call)

    def pump(self):
        """被 App._tick 周期调用：抽干日志队列、检测运行结束。"""
        if self.winfo_ismapped():
            self.win_selector.refresh()
        if self.runner:
            for level, msg, _src in self.runner.drain_logs():
                self._log_line(msg, level)
            if (not self.runner.is_running() and not self.runner.is_starting()
                    and self.btn_run.cget("text") != "▶  一键整理"):
                self.btn_run.configure(text="▶  一键整理", fg_color=T.ACCENT,
                                       hover_color=T.ACCENT_HOVER, state="normal")

    def _log_line(self, msg, level="info"):
        # 日志统一汇到 App 右侧全局面板，按本页 LOG_SOURCE 打来源标签。
        self.app.log_line(msg, level, getattr(self, "LOG_SOURCE", None))
