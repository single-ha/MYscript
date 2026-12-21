# -*- coding: utf-8 -*-
"""页面内联窗口选择器（纯文字复选框，不写入配置文件）。

供「抢关注」「抢非珍品」这类任务页使用：直接在页面上列出当前检测到的游戏窗口
（号1/号2…，按屏幕左→右），每次运行前勾选即可；选择只保存在控件内存中，
由页面启动任务时快照注入本次 TaskRunner 的运行配置，不落盘，也不影响侧栏全局选择。
"""
import threading
import time

import customtkinter as ctk

from . import theme as T
from ..core import window as win_mod
from .common import Tooltip


class InlineWindowSelector(ctk.CTkFrame):
    ENUM_INTERVAL_SEC = 1.5     # 周期枚举窗口的节流间隔

    def __init__(self, master, app, fonts, on_change=None):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.fonts = fonts
        self.on_change = on_change
        self._selected = []          # 已勾选窗口序号（0 起，仅内存，不落盘）
        self._vars = {}              # 窗口序号 -> BooleanVar
        self._count = None           # 上次渲染的窗口数
        self._enum_running = False
        self._enum_ts = 0.0
        self._build()

    def _build(self):
        self.lbl = ctk.CTkLabel(self, text="选择窗口：", font=self.fonts["body"],
                                text_color=T.TEXT)
        self.lbl.pack(side="left")
        self.box = ctk.CTkFrame(self, fg_color="transparent")
        self.box.pack(side="left", padx=(2, 0))
        tip = ("直接勾选本任务要操作的窗口（号按屏幕从左到右编号），可多选。只影响当前任务，"
               "与侧栏「选择窗口」互相独立；不写入配置文件，每次运行前勾选一下即可。"
               "未勾选任何窗口时无法启动。")
        Tooltip(self.lbl, tip, self.fonts)
        Tooltip(self.box, tip, self.fonts)

    # ---- 供页面读取的选择快照 ----
    def selected_indices(self):
        return list(self._selected)

    def has_selection(self):
        return bool(self._selected)

    # ---- 后台枚举检测到的窗口并渲染为文字复选框 ----
    def refresh(self, force=False):
        if self._enum_running:
            return
        now = time.monotonic()
        if not force and now - self._enum_ts < self.ENUM_INTERVAL_SEC:
            return
        self._enum_ts = now
        self._enum_running = True
        cfg = self.app.cfg or {}
        title = cfg.get("window_title", "梦幻西游")
        offset = cfg.get("window_offset", [0, 0])

        def work():
            try:
                count = len(win_mod.locate_all(title, offset))
            except Exception:
                count = 0

            def done():
                self._enum_running = False
                self._apply_count(count)

            try:
                self.app.ui_call(done)
            except Exception:
                self._enum_running = False

        threading.Thread(target=work, daemon=True).start()

    def _apply_count(self, count):
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        count = max(0, int(count))
        pruned = [i for i in self._selected if i < count]
        if pruned != self._selected:
            self._selected = pruned
            self._notify_change()
        if count == self._count:
            self._sync_vars()
            return
        self._count = count
        for w in self.box.winfo_children():
            w.destroy()
        self._vars = {}
        if count <= 0:
            ctk.CTkLabel(self.box, text="未检测到游戏窗口", font=self.fonts["small"],
                         text_color=T.TEXT_DIM).pack(side="left")
            return
        sel = set(self._selected)
        for i in range(count):
            var = ctk.BooleanVar(value=(i in sel))
            cb = ctk.CTkCheckBox(self.box, text=f"号{i + 1}", variable=var,
                                 font=self.fonts["body"], text_color=T.TEXT,
                                 fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
                                 command=self._on_toggle)
            cb.pack(side="left", padx=(0, 14))
            self._vars[i] = var

    def _sync_vars(self):
        sel = set(self._selected)
        for i, var in self._vars.items():
            var.set(i in sel)

    def _on_toggle(self):
        new = sorted(i for i, v in self._vars.items() if v.get())
        if new == self._selected:
            return
        self._selected = new
        self._notify_change()

    def _notify_change(self):
        if callable(self.on_change):
            try:
                self.on_change(list(self._selected))
            except Exception:
                pass
