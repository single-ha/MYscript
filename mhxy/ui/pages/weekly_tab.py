# -*- coding: utf-8 -*-
"""周常任务子页基类（门派闯关 / 海底世界 / 迷魂塔共用同一页骨架）。

流程（见 mhxy/tasks/weekly_base.py）：多人任务先自动组队（「已组队」开关卡在「周常」页顶层、
队长在左下角连接状态按钮里选），组好后只驱动队长窗口循环跑
「领任务 → 做任务 → 判完成 → 再开新一轮」，直到 中止（活动不可参加/已参加）或时间上限或急停。

本页 = 运行按钮 + 「标定」+「刷新配置」+ 时间上限参数 + 标定就绪状态。
子类只写：TASK_NAME / LOG_SOURCE / RUN_LABEL / PAGE_TITLE / PAGE_SUB。"""

import customtkinter as ctk

from .. import theme as T
from ...core import config as cfg_mod
from ...core.runner import TaskRunner
from ...tasks import get_task
from ..common import Card, bind_wraplength, calib_status, required_regions, required_templates


class WeeklyTabPage(ctk.CTkFrame):
    TASK_NAME = None
    LOG_SOURCE = None
    RUN_LABEL = "▶  开始"
    PAGE_TITLE = ""
    PAGE_SUB = ""

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.fonts = app.fonts
        self.runner = None
        self._cal_dialog = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        self._build_header()
        self._build_control()
        self._build_body()
        self.refresh()

    def _build_header(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=4, pady=(2, 14))
        bar.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(bar, text=self.PAGE_TITLE, font=self.fonts["title"], text_color=T.TEXT).grid(
            row=0, column=0, sticky="w")
        sub = ctk.CTkLabel(bar, text=self.PAGE_SUB, font=self.fonts["small"],
                           text_color=T.TEXT_DIM, justify="left", anchor="w")
        sub.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        bind_wraplength(sub)

    def _build_control(self):
        card = Card(self)
        card.grid(row=1, column=0, sticky="ew", padx=4, pady=(0, 14))
        card.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(card, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 10))
        top.grid_columnconfigure(1, weight=1)
        self.btn_run = ctk.CTkButton(top, text=self.RUN_LABEL, font=self.fonts["btn"],
                                     height=46, width=200, corner_radius=T.RADIUS_SM,
                                     fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER, text_color=T.ON_ACCENT,
                                     command=self._toggle_run)
        self.btn_run.grid(row=0, column=0, sticky="w")
        tools = ctk.CTkFrame(top, fg_color="transparent")
        tools.grid(row=0, column=2, sticky="e")
        ctk.CTkButton(tools, text="标定", font=self.fonts["body"], height=36, width=104,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER, text_color=T.TEXT,
                      border_width=1, border_color=T.BORDER,
                      command=self._open_calibrate).pack(side="left", padx=(0, 8))
        ctk.CTkButton(tools, text="刷新配置", font=self.fonts["body"], height=36, width=104,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER, text_color=T.TEXT,
                      border_width=1, border_color=T.BORDER,
                      command=self.refresh).pack(side="left")

    def _build_body(self):
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew", padx=4)
        body.grid_columnconfigure(0, weight=1)   # 日志已移到全局右栏，主体内容独占整宽
        body.grid_rowconfigure(0, weight=1)

        left = Card(body)
        left.grid(row=0, column=0, sticky="nsew")
        left.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(left, text="运行参数", font=self.fonts["h2"], text_color=T.TEXT).grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 6))

        lim = ctk.CTkFrame(left, fg_color="transparent")
        lim.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 6))
        ctk.CTkLabel(lim, text="时间上限(分钟，0=不限)", font=self.fonts["body"],
                     text_color=T.TEXT).pack(side="left")
        self.var_limit = ctk.StringVar(value="60")
        ctk.CTkEntry(lim, textvariable=self.var_limit, width=70, font=self.fonts["body"],
                     fg_color=T.SURFACE_2, border_color=T.BORDER).pack(side="left", padx=(8, 0))

        hint = ctk.CTkLabel(left,
                            text="多人任务：先自动组队（「已组队」开关在「周常」页顶部；队长在左下角连接状态按钮里选），"
                                 "组好后只驱动队长窗口，逻辑：\n"
                                 "领任务：开活动 → 找到活动卡片 → 点「参加」→ 自动寻路到 NPC → 点「参加活动」。\n"
                                  "海底世界没有「参加活动」按钮：点完「参加」自动寻路后直接弹「选择玩法」→ "
                                  "点玩法 → 点公共「确定按钮」确认"
                                  "（本页标「选择玩法」+ 公共标定里标「确定按钮」，缺一不可）。\n"
                                 "做任务：战斗中=等；「进入战斗」=点它开战；小闹钟=点它寻路；"
                                 "三种迹象全消失满 12 秒=本轮完成，自动再开新一轮。\n"
                                 "中止（自然收尾）：活动列表翻完找不到卡片 / 认出卡片没「参加」/ "
                                 "NPC 按钮超时 / 点完确认进不去——会截图存证并停止。时间上限只是安全网。\n"
                                 "鼠标甩到屏幕右上角可紧急停止。",
                            font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left")
        hint.grid(row=2, column=0, sticky="ew", padx=16, pady=(4, 8))
        bind_wraplength(hint)

        self.lbl_calib = ctk.CTkLabel(left, text="", font=self.fonts["small"], text_color=T.TEXT_DIM,
                                      justify="left")
        self.lbl_calib.grid(row=3, column=0, sticky="ew", padx=16, pady=(2, 14))
        bind_wraplength(self.lbl_calib)

        # 日志已统一到 App 右侧的全局日志面板，本页不再单独建日志框。

    # ---- 刷新 / 状态 ----
    def refresh(self):
        self.app.cfg = cfg_mod.load_config()
        tc = cfg_mod.task_config(self.app.cfg, self.TASK_NAME)
        loopc = tc.get("loop", {})
        self.var_limit.set(str(loopc.get("time_limit_min", 60)))
        regions = tc.get("regions", {})
        templates = tc.get("templates", {})
        spec = getattr(get_task(self.TASK_NAME), "CALIBRATION", None) or {}
        need_r = required_regions(spec)   # scene 可留空、活动列表区在「任务配置」页统一标定
        need_t = required_templates(spec)
        _ready, txt, color = calib_status(regions=regions, templates=templates, task_name=self.TASK_NAME,
                                          region_keys=need_r, tpl_keys=need_t)
        self.lbl_calib.configure(text=txt, text_color=color)

    # ---- 运行控制 ----
    def _toggle_run(self):
        if getattr(self, "_starting", False):
            return
        if self.runner and self.runner.is_running():
            self.runner.stop()
            self._log_line("正在停止…", "warn")
            self.btn_run.configure(text="停止中…", state="disabled")
            return
        self._apply_params()
        self.app.cfg = cfg_mod.load_config()
        task_cls = get_task(self.TASK_NAME)
        # 异步启动：preflight 的窗口枚举放后台，避免冻住 UI。
        self.runner = TaskRunner(task_cls(), self.app.cfg)
        self._starting = True
        self.btn_run.configure(text="启动中…", state="disabled")

        def on_done(ok, problems):
            self._starting = False
            if not ok:
                for p in problems:
                    self._log_line("无法启动：" + p, "error")
                self.runner = None
                self.btn_run.configure(text=getattr(self, "RUN_LABEL", "▶  开始"),
                                       fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER, state="normal")
                return
            self.btn_run.configure(text="■  停止", fg_color=T.DANGER,
                                   hover_color=T.DANGER_HOVER, state="normal")

        self.runner.start_async(on_done, ui_marshal=self.app.ui_call)

    def _apply_params(self):
        cfg = cfg_mod.load_config()
        tc = cfg_mod.task_config(cfg, self.TASK_NAME)
        loopc = tc.setdefault("loop", {})
        try:
            loopc["time_limit_min"] = max(0.0, round(float(self.var_limit.get()), 1))
        except (TypeError, ValueError):
            pass
        cfg_mod.set_task_config(cfg, self.TASK_NAME, tc)
        cfg_mod.save_config(cfg)
        self.app.cfg = cfg

    def _on_runner_finished(self):
        self.btn_run.configure(text=self.RUN_LABEL, fg_color=T.ACCENT,
                               hover_color=T.ACCENT_HOVER, state="normal")

    def _open_calibrate(self):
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

    # ---- 日志（由 App._tick 驱动）----
    def pump(self):
        if self.runner:
            for level, msg, _src in self.runner.drain_logs():
                self._log_line(msg, level)
            if (not self.runner.is_running() and not self.runner.is_starting()
                    and self.btn_run.cget("text") != self.RUN_LABEL):
                self._on_runner_finished()

    def _log_line(self, msg, level="info"):
        # 日志统一汇到 App 右侧全局面板，按本页 LOG_SOURCE 打来源标签。
        self.app.log_line(msg, level, getattr(self, "LOG_SOURCE", None))

    def _clear_log(self):
        self.app.clear_log()
