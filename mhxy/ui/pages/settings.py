# -*- coding: utf-8 -*-
"""设置页：基础项 + 「速度与节奏（手速）」一组滑块。独立页面类，由 App 统一导入（App.PAGE_CLASSES）。"""

import copy
import threading

import customtkinter as ctk

from .. import theme as T
from ... import __version__ as APP_VERSION
from ...core import config as cfg_mod
from ...core import updater
from ..common import (
    Card, bind_wraplength,
    HOTKEY_NAMES, FAILSAFE_CORNERS, FAILSAFE_LABELS, FAILSAFE_VALUE_OF,
    DEFAULT_STOP_HOTKEY, DEFAULT_FAILSAFE,
    _split_stop_hotkey, _compose_stop_hotkey,
)


# 「速度与节奏」滑块里 loop 那组落在抢关注（sniper）命名空间；避免再 import SniperPage（跨页引用已移除）。
_SNIPER_TASK = "sniper"


# 账号库 / 队长ID 库是「本机私有标定」，不随配置包导出、导入也不覆盖（user 2026-12-09 拍板）：
#   · 账号库：templates/tm_login_account{slot}.png      + tm_login_account_pick.png
#             templates/tm_login_char{slot}_{char}.png  + tm_login_char_pick.png
#   · 队长ID 库：templates/tm_leader_id.png + tm_leader_id_slot0..3.png
# 这些图与使用者本机的账号/角色/队长一一对应，换机或分享配置包时没有意义，还会泄露截图。
_LOCAL_LIB_TPL_PREFIXES = ("tm_login_account", "tm_login_char", "tm_leader_id")


def _is_local_lib_tpl(fname):
    """templates/ 下的文件名是否属于账号库/队长ID 库的私有标定图。"""
    return fname.endswith(".png") and fname.startswith(_LOCAL_LIB_TPL_PREFIXES)


def _strip_local_lib_meta(cfg):
    """导出用副本：清空账号库/队长ID 库的元数据，避免包内留下指向未打包图片的悬空引用。
    只改传入的 dict 副本，不写回磁盘上的真实 config.json。"""
    tasks = cfg.get("tasks")
    if not isinstance(tasks, dict):
        return
    login = tasks.get("login")
    if isinstance(login, dict):
        login["account_library"] = []
        login["login_targets"] = []
        login.pop("accounts", None)
    teaming = tasks.get("teaming")
    if isinstance(teaming, dict):
        teaming["leader_id_history"] = []
        teaming["leader_id_active"] = 0
        tpl = teaming.get("templates")
        if isinstance(tpl, dict):
            tpl["leader_id"] = None


def _keep_local_lib_meta(old_cfg, new_cfg):
    """导入用：配置包不带账号库/队长ID 库，导入后把本机原有元数据写回，避免被包里的空值覆盖。"""
    old_tasks = old_cfg.get("tasks") or {}
    new_tasks = new_cfg.get("tasks")
    if not isinstance(new_tasks, dict):
        return
    old_login = old_tasks.get("login") or {}
    new_login = new_tasks.get("login")
    if isinstance(new_login, dict):
        for k in ("account_library", "login_targets"):
            if k in old_login:
                new_login[k] = old_login[k]
        new_login.pop("accounts", None)
    old_team = old_tasks.get("teaming") or {}
    new_team = new_tasks.get("teaming")
    if isinstance(new_team, dict):
        for k in ("leader_id_history", "leader_id_active"):
            if k in old_team:
                new_team[k] = old_team[k]
        old_tpl = old_team.get("templates") or {}
        new_tpl = new_team.get("templates")
        if isinstance(new_tpl, dict) and "leader_id" in old_tpl:
            new_tpl["leader_id"] = old_tpl["leader_id"]


# 恢复默认设置时「已有标定」的范围：
#   · 各任务的 regions / templates（含公共标定 tasks.shared、拓印/组队/登录等）
#   · 各任务的附加标定清单：抢关注候选/监控清单、整理背包道具模板、登录账号库与队列、队长ID 库
_TASK_CALIB_DICT_KEYS = ("regions", "templates")
_TASK_CALIB_OTHER_KEYS = ("candidates", "watchlist", "items",
                          "account_library", "login_targets",
                          "leader_id_history", "leader_id_active")


def _preserve_calibration(old_cfg, new_cfg):
    """把 old_cfg 里的已有标定数据搬到 new_cfg（恢复默认设置但「不清除已有标定」时用）。"""
    old_tasks = (old_cfg or {}).get("tasks") or {}
    new_tasks = new_cfg.setdefault("tasks", {})
    if not isinstance(old_tasks, dict) or not isinstance(new_tasks, dict):
        return
    for tname, old_tc in old_tasks.items():
        if not isinstance(old_tc, dict):
            continue
        new_tc = new_tasks.get(tname)
        # 只保留当前默认配置里仍存在的任务，已移除的旧任务命名空间随恢复默认一并丢弃。
        if not isinstance(new_tc, dict):
            continue
        for key in _TASK_CALIB_DICT_KEYS:
            old_val = old_tc.get(key)
            if not isinstance(old_val, dict):
                continue
            base = new_tc.get(key)
            if isinstance(base, dict):
                merged = copy.deepcopy(base)
                merged.update(copy.deepcopy(old_val))
                new_tc[key] = merged
            else:
                new_tc[key] = copy.deepcopy(old_val)
        for key in _TASK_CALIB_OTHER_KEYS:
            if key in old_tc:
                new_tc[key] = copy.deepcopy(old_tc[key])


def _clear_template_images():
    """清除已有标定：删除 templates/ 下所有模板图，返回删除的文件数。"""
    tpl_dir = cfg_mod.DATA_ROOT / "templates"
    removed = 0
    if not tpl_dir.is_dir():
        return removed
    try:
        files = [p for p in tpl_dir.rglob("*") if p.is_file()]
    except OSError:
        return removed
    for p in files:
        try:
            p.unlink()
            removed += 1
        except OSError:
            pass
    return removed


class SettingsPage(ctk.CTkFrame):
    """设置页：基础项 + 「速度与节奏（手速）」一组滑块，全部可在界面里调。"""

    # 速度/节奏滑块定义：(存储位置, 键, 标签, 下限, 上限, 步数, 小数位, 说明)
    #   loc: "humanize" 存到 cfg["humanize"]；"loop" 存到 tasks.sniper.loop
    SPEED_FIELDS = [
        ("humanize", "speed", "整体速度倍率", 0.5, 3.0, 25, 2,
         "总开关：越大鼠标移动/点击越快(按比例缩短拟人化延迟)。想抢得快先调它。1.0=原速。"),
        ("humanize", "snipe_speed", "命中下单极速倍率", 1.0, 6.0, 25, 1,
         "命中后「下单那一下」的额外提速：只在抢的瞬间生效，巡航不受影响。越大越抢得到、也越不像人。建议 3~5。"),
        ("humanize", "px_per_step", "鼠标移动步长(px)", 6, 40, 34, 0,
         "每步移动的像素。越大步数越少→移动越快，但轨迹越不平滑(略更像机器)。"),
        ("loop", "shelf_load_wait_sec", "货架加载最长等待(秒)", 0.2, 3.0, 28, 2,
         "等货架刷出的上限/超时。自适应：画面一静止就提前识别，不会傻等满。只有慢机/慢网才需调大。"),
        ("loop", "shelf_load_min_sec", "货架加载最短等待(秒)", 0.0, 1.5, 30, 2,
         "再快也至少等这么久给画面起步。太小可能没开始加载就截图、偶发漏识别，那就调大一点。"),
        ("loop", "refresh_interval_sec", "两轮间隔(秒)", 0.0, 3.0, 30, 2,
         "两轮重进货架之间的停顿(带抖动)。想最快就调到接近 0，但完全无间隔更像机器。"),
        ("loop", "after_buy_cooldown_sec", "购买后冷却(秒)", 0.3, 5.0, 47, 2,
         "命中下单后的等待。给购买弹窗收尾用，太小可能下一轮误点。"),
        ("humanize", "idle_chance", "走神概率", 0.0, 0.10, 20, 3,
         "每轮随机“发呆”的概率，越像真人但会拖慢节奏。专心抢货时设 0。"),
        ("humanize", "click_radius", "落点随机半径(px)", 0, 12, 12, 0,
         "点击落点在目标周围随机偏移的范围。0=每次点正中心(更准但更机械)。"),
        ("humanize", "interval_jitter", "间隔抖动比例", 0.0, 0.8, 16, 2,
         "各种等待时间的随机浮动幅度。越大越不规律(更像人)，越小越稳定。"),
    ]

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.fonts = app.fonts
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(self, text="设置", font=self.fonts["title"], text_color=T.TEXT).grid(
            row=0, column=0, sticky="w", padx=4, pady=(2, 14))

        # 分页签：基础 / 速度与节奏（用户拍板 2026-09-20 改为页签展示）。
        self._value_labels = {}   # key -> 数值显示 Label
        self.speed_vars = {}      # key -> DoubleVar

        self.tabs = ctk.CTkTabview(
            self, fg_color="transparent", anchor="w",
            segmented_button_fg_color=T.SURFACE_2,
            segmented_button_selected_color=T.ACCENT,
            segmented_button_selected_hover_color=T.ACCENT_HOVER,
            segmented_button_unselected_color=T.SURFACE_2,
            segmented_button_unselected_hover_color=T.SURFACE,
            text_color=T.TEXT_DIM, text_color_disabled=T.TEXT_DIM,
            command=self._paint_tab_selection)
        self.tabs.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 12))

        self._tab_scrolls = {}
        for name, builder in (("基础", self._build_basic_card),
                               ("速度与节奏", self._build_speed_card),
                               ("关于", self._build_about_card)):
            tab = self.tabs.add(name)
            tab.grid_columnconfigure(0, weight=1)
            tab.grid_rowconfigure(0, weight=1)
            scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
            scroll.grid(row=0, column=0, sticky="nsew", padx=0, pady=0)
            scroll.grid_columnconfigure(0, weight=1)
            T.tune_scroll_speed(scroll)
            builder(scroll)
            self._tab_scrolls[name] = scroll
        # 页签按钮靠左对齐（anchor="w"）+ 等宽（用户拍板 2026-09-20）：
        # CTkSegmentedButton 不提供统一宽度参数，直接给每个 segment 设相同 width。
        try:
            sb = getattr(self.tabs, "_segmented_button", None)
            if sb is not None:
                for value, btn in (getattr(sb, "_buttons_dict", None) or {}).items():
                    btn.configure(width=112)
        except Exception:
            pass
        # 初始选中第一个 tab（CTkTabview 初建无高亮，须手动补一次字色）
        self._paint_tab_selection()
        # 所有设置项改动即自动保存（不再有单独的手动保存按钮）

    # ---- 基础卡片 ----
    def _build_basic_card(self, parent):
        card = Card(parent)
        card.grid(row=0, column=0, sticky="ew", padx=4, pady=(0, 14))
        card.grid_columnconfigure(1, weight=1)

        cfg = self.app.cfg
        self.var_title = ctk.StringVar(value=cfg.get("window_title", "梦幻西游"))
        self.var_backend = ctk.StringVar(value=cfg.get("input_backend", "sendinput"))
        sc, sa, ss, sk = _split_stop_hotkey(cfg.get("hotkey_stop", DEFAULT_STOP_HOTKEY))
        self.var_hk_ctrl = ctk.BooleanVar(value=sc)
        self.var_hk_alt = ctk.BooleanVar(value=sa)
        self.var_hk_shift = ctk.BooleanVar(value=ss)
        self.var_hk_key = ctk.StringVar(value=sk)
        fc = cfg.get("failsafe_corner", DEFAULT_FAILSAFE)
        self.var_failsafe = ctk.StringVar(value=FAILSAFE_CORNERS.get(fc, "右上角"))
        self.var_debug = ctk.BooleanVar(value=bool(cfg.get("debug_log", False)))
        self.var_record = ctk.BooleanVar(value=bool(cfg.get("record_screen", False)))
        self.var_record_fps = ctk.StringVar(value=str(cfg.get("record_fps", 5)))
        self.var_logfile = ctk.BooleanVar(value=bool(cfg.get("log_to_file", True)))
        self.var_keepdays = ctk.StringVar(value=str(cfg.get("data_keep_days", 3)))
        self.var_match_threshold = ctk.StringVar(
            value=str(cfg.get("match_threshold", cfg_mod.DEFAULT_MATCH_THRESHOLD)))

        ctk.CTkLabel(card, text="基础", font=self.fonts["h2"], text_color=T.TEXT).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(14, 4))
        self.ent_title = ctk.CTkEntry(card, textvariable=self.var_title, font=self.fonts["body"],
                                      fg_color=T.SURFACE_2, border_color=T.BORDER, width=240)
        self._bind_entry_commit(self.ent_title, self._on_title_commit)
        self._row(card, 1, "游戏窗口标题关键字", self.ent_title)
        self.opt_backend = ctk.CTkOptionMenu(card, variable=self.var_backend,
                                             values=["sendinput", "pyautogui", "pydirectinput"],
                                             font=self.fonts["body"], fg_color=T.SURFACE_2,
                                             button_color=T.BORDER, button_hover_color=T.ACCENT,
                                             text_color=T.TEXT, dropdown_text_color=T.TEXT,
                                             width=240, command=self._on_backend_change)
        self._row(card, 2, "鼠标输入后端", self.opt_backend)
        self._row(card, 3, "急停 快捷键（停止一切）", self._build_hotkey(card), sticky="ew")
        self._row(card, 4, "失控急停（甩鼠标到屏幕角）", self._build_failsafe(card), sticky="ew")
        self.var_debug_sw = ctk.CTkSwitch(card, text="", variable=self.var_debug,
                                          font=self.fonts["body"], text_color=T.TEXT,
                                          progress_color=T.ACCENT, fg_color=T.BTN,
                                          button_color=T.ON_ACCENT,
                                          command=self._on_debug_toggle)
        self._row(card, 5, "调试日志", self.var_debug_sw)
        self._sync_debug_text()
        # 录屏开关：开启后每个任务自动录整个屏幕；每次「运行」归一个 run_时间戳 文件夹，仅留最近 3 次运行
        rec_box = ctk.CTkFrame(card, fg_color="transparent")
        self.var_record_sw = ctk.CTkSwitch(rec_box, text="", variable=self.var_record,
                                           font=self.fonts["body"], text_color=T.TEXT,
                                           progress_color=T.ACCENT, fg_color=T.BTN,
                                           button_color=T.ON_ACCENT,
                                           command=self._on_record_toggle)
        self.var_record_sw.pack(side="left")
        self.ent_record_fps = ctk.CTkEntry(rec_box, textvariable=self.var_record_fps,
                                           font=self.fonts["body"],
                                           fg_color=T.SURFACE_2, border_color=T.BORDER, width=64)
        self.ent_record_fps.pack(side="left", padx=(12, 6))
        self._bind_entry_commit(self.ent_record_fps, self._on_record_fps_commit)
        ctk.CTkLabel(rec_box, text="fps（屏幕录像 5 已够，越大越占空间）", font=self.fonts["small"],
                     text_color=T.TEXT_DIM).pack(side="left")
        self._row(card, 6, "任务录屏", rec_box)
        self._sync_record_text()
        self.var_logfile_sw = ctk.CTkSwitch(card, text="", variable=self.var_logfile,
                                            font=self.fonts["body"], text_color=T.TEXT,
                                            progress_color=T.ACCENT, fg_color=T.BTN,
                                            button_color=T.ON_ACCENT,
                                            command=self._on_logfile_toggle)
        self._row(card, 7, "日志写入文件", self.var_logfile_sw)
        self._sync_logfile_text()
        keep_box = ctk.CTkFrame(card, fg_color="transparent")
        self.ent_keepdays = ctk.CTkEntry(keep_box, textvariable=self.var_keepdays,
                                         font=self.fonts["body"],
                                         fg_color=T.SURFACE_2, border_color=T.BORDER, width=72)
        self.ent_keepdays.pack(side="left")
        self._bind_entry_commit(self.ent_keepdays, self._on_keepdays_commit)
        ctk.CTkLabel(keep_box, text="天（0=不自动清理；日志/截图/录屏统一按天删）", font=self.fonts["small"],
                     text_color=T.TEXT_DIM).pack(side="left", padx=(6, 0))
        self._row(card, 8, "数据保留天数", keep_box)

        # 全局识别阈值：所有图片模板匹配统一读这一个参数（默认 0.9）。
        thr_box = ctk.CTkFrame(card, fg_color="transparent")
        self.ent_match_threshold = ctk.CTkEntry(thr_box, textvariable=self.var_match_threshold,
                                                font=self.fonts["body"],
                                                fg_color=T.SURFACE_2, border_color=T.BORDER, width=72)
        self.ent_match_threshold.pack(side="left")
        self._bind_entry_commit(self.ent_match_threshold, self._on_match_threshold_commit)
        ctk.CTkLabel(thr_box, text="（0.5~0.99，所有图片识别共用，默认 0.9；越高越严越不漏认、越低越宽松易误认）",
                     font=self.fonts["small"], text_color=T.TEXT_DIM).pack(side="left", padx=(6, 0))
        self._row(card, 9, "识别阈值（全局）", thr_box)

        # 配置迁移：导出 / 导入（zip 打包 config.json + templates/，换机/换号搬标定）——用户拍板 2026-09-20。
        box = ctk.CTkFrame(card, fg_color="transparent")
        box.grid(row=10, column=0, columnspan=2, sticky="ew", padx=16, pady=(4, 14))
        box.grid_columnconfigure(0, weight=1)
        btns = ctk.CTkFrame(box, fg_color="transparent")
        btns.grid(row=0, column=0, sticky="w")
        ctk.CTkButton(btns, text="导出配置", font=self.fonts["body"], height=32, width=104,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER,
                      text_color=T.TEXT, border_width=1, border_color=T.BORDER,
                      command=self._export_config).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btns, text="导入配置", font=self.fonts["body"], height=32, width=104,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER,
                      text_color=T.TEXT, border_width=1, border_color=T.BORDER,
                      command=self._import_config).pack(side="left")
        hint = ctk.CTkLabel(box, text="导出把 config.json 和 templates/（各任务标定模板图）打成 zip；导入用 zip 覆盖还原，"
                                      "换机/换号搬标定就靠它。账号库、队长ID库等本机私有标定不随包导出。导入会覆盖当前配置。",
                            font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left")
        hint.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        bind_wraplength(hint)

        # 恢复默认设置（放在基础卡片最下方）：点击弹三选一询问是否同时清除已有标定。
        reset_box = ctk.CTkFrame(card, fg_color="transparent")
        reset_box.grid(row=11, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 14))
        reset_box.grid_columnconfigure(1, weight=1)
        self.btn_reset_defaults = ctk.CTkButton(
            reset_box, text="恢复默认设置", font=self.fonts["body"], height=32, width=120,
            corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER,
            text_color=T.TEXT, border_width=1, border_color=T.BORDER,
            command=self._confirm_reset_defaults)
        self.btn_reset_defaults.grid(row=0, column=0, sticky="w")
        reset_hint = ctk.CTkLabel(
            reset_box, text="把所有设置恢复为默认值；会询问是否同时清除已有标定。",
            font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left", anchor="w")
        reset_hint.grid(row=0, column=1, sticky="ew", padx=(12, 0))
        bind_wraplength(reset_hint)

    def _sync_debug_text(self):
        """把调试开关右侧文字同步成当前状态（开/关），toggle 时即时更新。"""
        state = "已开启" if bool(self.var_debug.get()) else "已关闭"
        self.var_debug_sw.configure(text=f"{state}（显示 debug 级日志）")

    def _sync_record_text(self):
        """把「任务录屏」开关右侧文字同步成当前状态（开/关），toggle 时即时更新。"""
        state = "已开启" if bool(self.var_record.get()) else "已关闭"
        self.var_record_sw.configure(
            text=f"{state}（每任务一个视频，仅留最近 3 次运行，存 recordings/）")

    def _sync_logfile_text(self):
        """把「日志写入文件」开关右侧文字同步成当前状态，toggle 时即时更新。"""
        state = "已开启" if bool(self.var_logfile.get()) else "已关闭"
        self.var_logfile_sw.configure(text=f"{state}（每次启动一个，逐行落盘）")

    def _build_hotkey(self, parent):
        box = ctk.CTkFrame(parent, fg_color="transparent")
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(anchor="w")
        for txt, var in (("Ctrl", self.var_hk_ctrl), ("Alt", self.var_hk_alt), ("Shift", self.var_hk_shift)):
            ctk.CTkCheckBox(row, text=txt, variable=var, font=self.fonts["body"],
                            text_color=T.TEXT, fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
                            checkbox_width=20, checkbox_height=20,
                            command=self._on_hotkey_change).pack(side="left", padx=(0, 14))
        ctk.CTkOptionMenu(row, variable=self.var_hk_key, values=HOTKEY_NAMES,
                          font=self.fonts["body"], fg_color=T.SURFACE_2,
                          button_color=T.BORDER, button_hover_color=T.ACCENT, text_color=T.TEXT,
                          dropdown_text_color=T.TEXT, width=120,
                          command=self._on_hotkey_change).pack(side="left")
        hint = ctk.CTkLabel(box, text="全局急停：游戏在前台也能按，按一下立刻停止所有正在跑的任务（鼠标被脚本"
                                      "拉着失控时随时叫停）。默认 Ctrl+Alt+F12；建议带修饰键，避免和游戏内按键误撞。改动即自动保存。",
                            font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left")
        hint.pack(fill="x", pady=(4, 0))
        bind_wraplength(hint)
        return box

    def _build_failsafe(self, parent):
        box = ctk.CTkFrame(parent, fg_color="transparent")
        ctk.CTkOptionMenu(box, variable=self.var_failsafe, values=FAILSAFE_LABELS,
                          font=self.fonts["body"], fg_color=T.SURFACE_2,
                          button_color=T.BORDER, button_hover_color=T.ACCENT, text_color=T.TEXT,
                          dropdown_text_color=T.TEXT, width=160,
                          command=self._on_failsafe_change).pack(anchor="w")
        hint = ctk.CTkLabel(box, text="任务运行时，把鼠标猛甩到所选屏幕角（撞到角落）立刻急停。独立于鼠标后端、"
                                      "始终生效。选「关闭」则只靠停止按钮 / 急停热键。改动即自动保存。",
                            font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left")
        hint.pack(fill="x", pady=(4, 0))
        bind_wraplength(hint)
        return box

    # ---- 关于卡片 ----
    def _build_about_card(self, parent):
        card = Card(parent)
        card.grid(row=0, column=0, sticky="ew", padx=4, pady=(0, 14))
        card.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 4))
        ctk.CTkLabel(head, text="关于", font=self.fonts["h2"], text_color=T.TEXT).pack(anchor="w")

        text = (
            "梦幻西游 · 时空  辅助助手\n\n"
            "· 原理：截屏 + 图像识别 + 拟人化模拟点击，不读内存、不注入进程。\n"
            "· 输入走 Windows SendInput 底层接口，配合贝塞尔移动/随机抖动，尽量不像机器。\n"
            "· 模块化架构：core 基础设施 / tasks 任务 / gui 界面，便于后续扩展。\n\n"
            "⚠ 风险提示：使用任何第三方脚本都违反《梦幻西游》用户协议，可能被封号（含永封）。\n"
            "   请务必用小号测试，自负风险。本工具仅供学习交流。"
        )
        lbl = ctk.CTkLabel(card, text=text, font=self.fonts["body"], text_color=T.TEXT,
                           justify="left")
        lbl.grid(row=1, column=0, sticky="ew", padx=16, pady=(4, 16))
        bind_wraplength(lbl, padding=32)

        self._build_update_card(card, row=2)

    # ---- 检查更新（源码环境 git 拉取；阻塞操作放后台线程）----
    def _build_update_card(self, parent, row):
        """关于卡里的「检查更新」区：版本号 + 按钮 + 状态文字。git 操作慢，点击后禁用按钮、
        后台线程跑 updater.check_for_update，结果经 app.after(0,...) 回主线程刷新。"""
        box = ctk.CTkFrame(parent, fg_color=T.SURFACE_2, corner_radius=T.RADIUS_SM)
        box.grid(row=row, column=0, sticky="ew", padx=16, pady=(0, 16))
        box.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(box, text=f"当前版本：v{APP_VERSION}", font=self.fonts["body"],
                     text_color=T.TEXT).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 6))

        # 按钮与状态同一行：按钮固定宽，状态文字占满余下宽度并自动换行
        self.btn_update = ctk.CTkButton(
            box, text="检查更新", font=self.fonts["btn"], height=36, width=120,
            corner_radius=T.RADIUS_SM, fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
            text_color=T.ON_ACCENT, command=self._check_update)
        self.btn_update.grid(row=1, column=0, sticky="w", padx=14, pady=(0, 12))

        self.lbl_update_status = ctk.CTkLabel(
            box, text="源码环境点击后用 git 拉取最新代码。", font=self.fonts["small"],
            text_color=T.TEXT_DIM, justify="left", anchor="w")
        self.lbl_update_status.grid(row=1, column=1, sticky="ew", padx=(4, 14), pady=(0, 12))
        bind_wraplength(self.lbl_update_status, padding=48)

        self._updating = False

    def _check_update(self):
        """点击「检查更新」：防重入 + 后台线程跑 git，绝不在 Tk 主线程做阻塞 subprocess。"""
        if self._updating:
            return
        self._updating = True
        self.btn_update.configure(state="disabled", text="检查中…")
        self._set_update_status("正在用 git 检查并拉取更新，请稍候…", T.TEXT_DIM)

        def work():
            result = updater.check_for_update()
            # 回主线程刷新 UI（after 由 Tk 在主线程执行，线程安全）
            try:
                self.app.after(0, lambda: self._on_update_done(result))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _on_update_done(self, result):
        """更新检查结束（主线程）：恢复按钮、按状态着色展示，并 toast 提醒。"""
        self._updating = False
        try:
            self.btn_update.configure(state="normal", text="检查更新")
        except Exception:
            pass
        color = {
            updater.UPDATED: T.SUCCESS,
            updater.UP_TO_DATE: T.TEXT,
            updater.DIRTY: T.DANGER,
            updater.DIVERGED: T.DANGER,
            updater.FAILED: T.DANGER,
            updater.UNSUPPORTED: T.TEXT_DIM,
        }.get(result.status, T.TEXT)
        shown = result.message if not result.detail else f"{result.message}\n{result.detail}"
        self._set_update_status(shown, color)
        # toast 只放结论一行（detail 较长，完整内容看按钮旁状态文字）
        toast_color = T.DANGER if result.status in (updater.DIRTY, updater.DIVERGED,
                                                     updater.FAILED) else None
        self.app.toast(result.message, toast_color)
        if getattr(result, "need_restart", False) or result.status == updater.UPDATED:
            self._ask_restart_after_update()

    def _ask_restart_after_update(self):
        """更新成功后的重启确认弹窗：是=立即重启程序，否=只关闭弹窗。"""
        from tkinter import messagebox
        running = False
        fn_running = getattr(self.app, "_any_running", None)
        if callable(fn_running):
            try:
                running = bool(fn_running())
            except Exception:
                running = False
        msg = ("更新已完成，需要重启程序后新版本才会生效。\n\n"
               "是否立即重启程序？\n\n"
               "是：立即重启程序\n"
               "否：关闭弹窗（稍后可手动重启）")
        if running:
            msg += "\n\n注意：当前有任务正在运行，立即重启会停止这些任务。"
        if messagebox.askyesno("更新完成", msg):
            self._restart_app()

    def _restart_app(self):
        """停掉任务 → 启动新实例 → 关闭当前窗口。自动重启失败则提示手动重启。"""
        from tkinter import messagebox
        app = self.app
        stop_fn = getattr(app, "stop_all_tasks", None)
        if callable(stop_fn):
            try:
                stop_fn()
            except Exception:
                pass
        try:
            updater.restart_process()
        except Exception as e:
            messagebox.showerror(
                "重启失败",
                f"自动重启失败：{e}\n请手动关闭并重新打开程序。")
            return False
        try:
            close_fn = getattr(app, "_on_close", None)
            if callable(close_fn):
                close_fn()
            else:
                app.destroy()
        except Exception:
            pass
        return True

    def _set_update_status(self, text, color):
        try:
            self.lbl_update_status.configure(text=text, text_color=color)
        except Exception:
            pass

    # ---- 速度与节奏卡片 ----
    def _build_speed_card(self, parent):
        card = Card(parent)
        card.grid(row=0, column=0, sticky="ew", padx=4, pady=(0, 14))
        card.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 2))
        ctk.CTkLabel(head, text="速度与节奏（手速）", font=self.fonts["h2"],
                     text_color=T.TEXT).pack(anchor="w")
        warn = ctk.CTkLabel(head, text="抢不过别人就往「快」调；但越快越规律越像机器、封号风险越高。先用小号试。",
                     font=self.fonts["small"], text_color=T.WARN, justify="left")
        warn.pack(fill="x", pady=(2, 0))
        bind_wraplength(warn)

        for i, (loc, key, label, lo, hi, steps, dec, hint) in enumerate(self.SPEED_FIELDS):
            self._slider_row(card, i + 1, loc, key, label, lo, hi, steps, dec, hint)

    def _slider_row(self, parent, row, loc, key, label, lo, hi, steps, dec, hint):
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.grid(row=row, column=0, sticky="ew", padx=16, pady=(10, 6))
        box.grid_columnconfigure(1, weight=1)

        # 第一行：标签 + 滑块 + 数值
        ctk.CTkLabel(box, text=label, font=self.fonts["body_b"], text_color=T.TEXT,
                     width=150, anchor="w").grid(row=0, column=0, sticky="w")

        var = ctk.DoubleVar(value=self._get_value(loc, key))
        self.speed_vars[key] = var
        fmt = f"{{:.{dec}f}}"
        val_lbl = ctk.CTkLabel(box, text=fmt.format(var.get()), font=self.fonts["body_b"],
                               text_color=T.ACCENT, width=56, anchor="e")
        val_lbl.grid(row=0, column=2, sticky="e", padx=(8, 0))
        self._value_labels[key] = (val_lbl, fmt)

        slider = ctk.CTkSlider(box, from_=lo, to=hi, number_of_steps=steps, variable=var,
                               command=lambda v, k=key: self._on_slider(k, v),
                               progress_color=T.ACCENT, button_color=T.ACCENT,
                               button_hover_color=T.ACCENT_HOVER)
        slider.grid(row=0, column=1, sticky="ew", padx=10)

        # 第二行：说明文字（整行单独占一行，不再和滑块重叠）
        hint_lbl = ctk.CTkLabel(box, text=hint, font=self.fonts["small"], text_color=T.TEXT_DIM,
                     justify="left")
        hint_lbl.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        bind_wraplength(hint_lbl)

    def _on_slider(self, key, val):
        lbl, fmt = self._value_labels[key]
        lbl.configure(text=fmt.format(float(val)))
        self._save_speed_field(key, val)

    # ---- 改动即自动保存（每次重新读盘再改，避免覆盖标定向导刚写入的标定）----
    def _bind_entry_commit(self, entry, callback):
        """输入框失焦/回车时提交保存（与其他配置页 param_entry 同一套交互）。"""
        entry.bind("<FocusOut>", callback)
        entry.bind("<Return>", callback)

    def _persist_basic(self, **updates):
        """把基础设置项改动写入 config.json（只改传入的键；返回是否有改动）。"""
        cfg = cfg_mod.load_config()
        changed = {}
        for key, value in updates.items():
            if cfg.get(key) != value:
                cfg[key] = value
                changed[key] = value
        if not changed:
            self.app.cfg = cfg
            return False
        cfg_mod.save_config(cfg)
        self.app.cfg = cfg
        if "data_keep_days" in changed and cfg.get("data_keep_days", 0) > 0:
            self._start_retention_prune(cfg["data_keep_days"])
        return True

    def _start_retention_prune(self, keep_days):
        """保留天数改动后立刻按新规则全量清理一次（后台线程不卡界面）。"""
        from ...core import retention

        def _prune():
            try:
                retention.prune_all(keep_days)
            except Exception:
                pass
        threading.Thread(target=_prune, daemon=True).start()

    def _on_title_commit(self, _e=None):
        val = self.var_title.get().strip() or "梦幻西游"
        if self.var_title.get() != val:
            self.var_title.set(val)
        self._persist_basic(window_title=val)

    def _on_backend_change(self, _value=None):
        self._persist_basic(input_backend=self.var_backend.get())

    def _on_hotkey_change(self, _value=None):
        self._persist_basic(hotkey_stop=_compose_stop_hotkey(
            self.var_hk_ctrl.get(), self.var_hk_alt.get(),
            self.var_hk_shift.get(), self.var_hk_key.get()))

    def _on_failsafe_change(self, _value=None):
        self._persist_basic(failsafe_corner=FAILSAFE_VALUE_OF.get(
            self.var_failsafe.get(), DEFAULT_FAILSAFE))

    def _on_debug_toggle(self):
        self._sync_debug_text()
        self._persist_basic(debug_log=bool(self.var_debug.get()))

    def _on_record_toggle(self):
        self._sync_record_text()
        self._persist_basic(record_screen=bool(self.var_record.get()))

    def _on_logfile_toggle(self):
        self._sync_logfile_text()
        self._persist_basic(log_to_file=bool(self.var_logfile.get()))

    def _on_record_fps_commit(self, _e=None):
        try:
            val = max(1, min(30, int(str(self.var_record_fps.get()).strip() or "5")))
        except (TypeError, ValueError):
            val = 5
        self.var_record_fps.set(str(val))
        self._persist_basic(record_fps=val)

    def _on_keepdays_commit(self, _e=None):
        try:
            val = int(str(self.var_keepdays.get()).strip() or "0")
        except (TypeError, ValueError):
            val = 3
        val = max(0, val)
        self.var_keepdays.set(str(val))
        self._persist_basic(data_keep_days=val)

    def _on_match_threshold_commit(self, _e=None):
        try:
            val = float(str(self.var_match_threshold.get()).strip()
                        or cfg_mod.DEFAULT_MATCH_THRESHOLD)
        except (TypeError, ValueError):
            val = cfg_mod.DEFAULT_MATCH_THRESHOLD
        val = min(0.99, max(0.5, val))
        self.var_match_threshold.set(str(val))
        self._persist_basic(match_threshold=val)

    def _save_speed_field(self, key, val):
        """速度/节奏滑块改动即写回对应来源（humanize 或 tasks.sniper.loop）。"""
        loc = None
        for field in self.SPEED_FIELDS:
            if field[1] == key:
                loc = field[0]
                break
        if loc is None:
            return False
        try:
            num = float(val)
        except (TypeError, ValueError):
            return False
        if key in ("px_per_step", "click_radius"):
            num = int(round(num))
        else:
            num = round(num, 3)
        cfg = cfg_mod.load_config()
        if loc == "humanize":
            block = cfg.setdefault("humanize", {})
        else:
            # 只改原始 tasks.sniper.loop，避免 task_config 把公共标定叠加抄进 sniper 命名空间。
            block = (cfg.setdefault("tasks", {}).setdefault(_SNIPER_TASK, {})
                     .setdefault("loop", {}))
        if block.get(key) == num:
            self.app.cfg = cfg
            return False
        block[key] = num
        cfg_mod.save_config(cfg)
        self.app.cfg = cfg
        return True

    def _paint_tab_selection(self, _=None):
        """选中页签白字（T.ON_ACCENT），未选中回到 TEXT_DIM。
        CTkSegmentedButton 选中态只变背景不变字色，这里手动补字色（同 category.py 先例）。"""
        cur = self.tabs.get()
        bd = getattr(self.tabs._segmented_button, "_buttons_dict", None)
        if not bd:
            return
        for value, btn in bd.items():
            try:
                btn.configure(text_color=T.ON_ACCENT if value == cur else T.TEXT_DIM)
            except Exception:
                pass

    # ---- 取值/存值助手 ----
    def _get_value(self, loc, key):
        if loc == "humanize":
            src = self.app.cfg.get("humanize", {})
            default = cfg_mod.DEFAULT_CONFIG["humanize"].get(key, 0)
        else:  # loop
            src = cfg_mod.task_config(self.app.cfg, _SNIPER_TASK).get("loop", {})
            default = cfg_mod.DEFAULT_CONFIG["tasks"]["sniper"]["loop"].get(key, 0)
        try:
            v = src.get(key, default)
            return float(default if v is None else v)
        except (TypeError, ValueError):
            return float(default)

    def _row(self, parent, r, label, widget, sticky="w"):
        ctk.CTkLabel(parent, text=label, font=self.fonts["body"], text_color=T.TEXT).grid(
            row=r, column=0, sticky="w", padx=16, pady=12)
        widget.grid(row=r, column=1, sticky=sticky, padx=16, pady=12)

    # ---- 配置迁移：导出 / 导入（整体备份 config.json + templates/，换机/换号搬标定）----
    # 账号库/队长ID 库的私有标定（截图 + 库元数据）不参与导出/导入，见文件顶部说明。
    def _export_config(self):
        from tkinter import filedialog
        import json
        import zipfile
        path = filedialog.asksaveasfilename(
            title="导出配置", defaultextension=".zip",
            initialfile="mhxy_config.zip",
            filetypes=[("压缩包", "*.zip")])
        if not path:
            return
        cfg_file = cfg_mod.DATA_ROOT / "config.json"
        if not cfg_file.exists():
            self.app.toast("没有可导出的配置（config.json 不存在）。", T.WARN)
            return
        try:
            # 直接读原始文件再剔除私有库元数据（不 load_config，避免顺手触发迁移写盘）。
            cfg_out = json.loads(cfg_file.read_text(encoding="utf-8"))
            if not isinstance(cfg_out, dict):
                raise ValueError("config.json 结构异常")
            _strip_local_lib_meta(cfg_out)
            tpl_dir = cfg_mod.DATA_ROOT / "templates"
            tpl_count = 0
            skipped_acct = 0
            skipped_leader = 0
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("config.json", json.dumps(cfg_out, ensure_ascii=False, indent=2))
                if tpl_dir.is_dir():
                    for p in sorted(tpl_dir.rglob("*")):
                        if not p.is_file():
                            continue
                        name = p.name
                        if _is_local_lib_tpl(name):
                            if name.startswith("tm_leader_id"):
                                skipped_leader += 1
                            else:
                                skipped_acct += 1
                            continue
                        zf.write(str(p), arcname="templates/" + p.relative_to(tpl_dir).as_posix())
                        tpl_count += 1
        except Exception as e:
            self.app.toast(f"导出配置失败：{e}", T.DANGER)
            return
        parts = [f"模板图 {tpl_count} 张"]
        skipped = []
        if skipped_acct:
            skipped.append(f"账号库 {skipped_acct} 张")
        if skipped_leader:
            skipped.append(f"队长ID 库 {skipped_leader} 张")
        if skipped:
            parts.append("未含" + "、".join(skipped))
        self.app.toast(f"已导出配置 → {path} （{'；'.join(parts)}）", T.SUCCESS)

    def _import_config(self):
        from tkinter import filedialog, messagebox
        import zipfile
        path = filedialog.askopenfilename(title="导入配置", filetypes=[("压缩包", "*.zip")])
        if not path:
            return
        ok, detail = self._probe_config_zip(path)
        if not ok:
            self.app.toast("选中的文件不是配置文件", T.WARN)
            return
        if not messagebox.askyesno("导入配置",
                                    f"该压缩包是工具配置包：{detail}\n导入会用它覆盖当前 config.json 与标定模板；"
                                    "账号库/队长ID 库属于本机私有标定，不会被导入覆盖。是否继续？"):
            return
        try:
            old_cfg = cfg_mod.load_config()   # 先记住本机账号库/队长ID 库元数据
            tpl_count = 0
            skipped_acct = 0
            skipped_leader = 0
            with zipfile.ZipFile(path, "r") as zf:
                for info in zf.infolist():
                    name = info.filename.replace("\\", "/")
                    if name.startswith("templates/") and not info.is_dir():
                        fname = name.split("/")[-1]
                        if _is_local_lib_tpl(fname):
                            if fname.startswith("tm_leader_id"):
                                skipped_leader += 1
                            else:
                                skipped_acct += 1
                            continue
                        tpl_count += 1
                self._extract_safely(zf, cfg_mod.DATA_ROOT)
        except Exception as e:
            self.app.toast(f"导入配置失败：{e}", T.DANGER)
            return
        new_cfg = cfg_mod.load_config()
        _keep_local_lib_meta(old_cfg, new_cfg)
        cfg_mod.save_config(new_cfg)
        self.app.cfg = new_cfg
        try:
            self.refresh()
        except Exception:
            pass
        # 刷新账号库弹窗（如果开着）
        if hasattr(self.app, "_account_gallery"):
            try:
                self.app._account_gallery._render()
            except Exception:
                pass
        parts = [f"模板图 {tpl_count} 张"]
        if skipped_acct or skipped_leader:
            parts.append("包内账号库/队长ID 库标定已忽略")
        else:
            parts.append("账号库/队长ID 库保持本机不变")
        self.app.toast(f"已导入配置 （{'；'.join(parts)}）", T.SUCCESS)

    def _probe_config_zip(self, path):
        """校验 zip 是不是本工具配置文件包：内含 config.json 且 JSON 为 dict 且带 tasks 键。
        返回 (True, 描述) 或 (False, 原因)。""" 
        import json, zipfile
        try:
            with zipfile.ZipFile(path, "r") as zf:
                names = [n for n in zf.namelist() if n.split("/")[-1] == "config.json"]
                for name in names:
                    try:
                        data = json.loads(zf.read(name).decode("utf-8"))
                    except Exception:
                        continue
                    if isinstance(data, dict) and (isinstance(data.get("tasks"), dict)
                                                   or "targets" in data):
                        has_tpl = any(n.startswith("templates/") for n in zf.namelist())
                        return True, ("config.json" + (" + templates/" if has_tpl else ""))
                return False, "无本工具 config.json"
        except Exception as e:
            return False, str(e)

    def _extract_safely(self, zf, dest):
        """把 zip 内容安全解压到 dest（过滤路径穿越，防 zip slip）。"""
        import shutil
        for info in zf.infolist():
            rel = info.filename.replace("\\", "/")
            if rel.startswith("/") or ".." in rel.split("/"):
                continue
            # 账号库/队长ID 库是本机私有标定：老配置包里即使带了也不落盘，避免冲掉本机槽位图。
            if rel.startswith("templates/") and _is_local_lib_tpl(rel.split("/")[-1]):
                continue
            target = dest / rel
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)

    # ---- 恢复默认设置（三选一弹窗：是=恢复默认+清标定 / 否=只恢复默认 / 取消=关闭）----
    def _confirm_reset_defaults(self):
        from tkinter import messagebox
        choice = messagebox.askyesnocancel(
            "恢复默认设置",
            "是否同时清除已有标定？\n\n"
            "是：恢复默认设置，并清除已有标定（各任务标定数据与 templates/ 下的模板图都会删除，不可恢复）\n"
            "否：只恢复默认设置，保留已有标定\n"
            "取消：关闭弹窗，不做任何修改")
        if choice is None:
            return
        self._reset_defaults(clear_calibration=bool(choice))

    def _reset_defaults(self, clear_calibration=False):
        """恢复默认设置。clear_calibration=True 时同时清空标定配置并删除模板图；
        False 时保留旧配置里的全部标定数据与模板图（只把其它设置还原为默认）。"""
        old_cfg = cfg_mod.load_config()
        new_cfg = copy.deepcopy(cfg_mod.DEFAULT_CONFIG)
        if not clear_calibration:
            _preserve_calibration(old_cfg, new_cfg)
        cfg_mod.save_config(new_cfg)
        self.app.cfg = new_cfg
        removed = 0
        if clear_calibration:
            removed = _clear_template_images()
        try:
            from ...core import vision
            vision.clear_template_cache()
        except Exception:
            pass
        # 外观 / 窗口进程过滤等运行时状态随新配置同步
        try:
            mode = new_cfg.get("appearance", "dark")
            ctk.set_appearance_mode(mode if mode in ("dark", "light") else "dark")
            fn = getattr(self.app, "_render_appearance_btn", None)
            if callable(fn):
                fn()
        except Exception:
            pass
        try:
            from ...core import window as win_mod
            win_mod.set_game_process(new_cfg.get("window_process", "MyGame_x64r.exe"))
        except Exception:
            pass
        # 刷新所有已建页面 + 弹窗库
        self._refresh_all_pages()
        try:
            self.refresh()
        except Exception:
            pass
        for attr in ("_account_gallery", "_leader_gallery"):
            g = getattr(self.app, attr, None)
            if g is not None:
                try:
                    g._render()
                except Exception:
                    pass
        toast = getattr(self.app, "toast", None)
        if callable(toast):
            if clear_calibration:
                toast(f"已恢复默认设置，并清除已有标定（删除模板图 {removed} 张）", T.SUCCESS)
            else:
                toast("已恢复默认设置（保留已有标定）", T.SUCCESS)

    def _refresh_all_pages(self):
        app = self.app
        pages = []
        fn_iter = getattr(app, "_iter_pages", None)
        if callable(fn_iter):
            try:
                pages = list(fn_iter())
            except Exception:
                pages = []
        if not pages:
            pages = list((getattr(app, "pages", {}) or {}).values())
        for p in pages:
            fn = getattr(p, "refresh", None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    pass
        fn = getattr(app, "refresh_leader_thumb", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass

    def refresh(self):
        self.var_title.set(self.app.cfg.get("window_title", "梦幻西游"))
        self.var_backend.set(self.app.cfg.get("input_backend", "sendinput"))
        sc, sa, ss, sk = _split_stop_hotkey(self.app.cfg.get("hotkey_stop", DEFAULT_STOP_HOTKEY))
        self.var_hk_ctrl.set(sc)
        self.var_hk_alt.set(sa)
        self.var_hk_shift.set(ss)
        self.var_hk_key.set(sk)
        fc = self.app.cfg.get("failsafe_corner", DEFAULT_FAILSAFE)
        self.var_failsafe.set(FAILSAFE_CORNERS.get(fc, "右上角"))
        self.var_debug.set(bool(self.app.cfg.get("debug_log", False)))
        self._sync_debug_text()
        self.var_record.set(bool(self.app.cfg.get("record_screen", False)))
        self.var_record_fps.set(str(self.app.cfg.get("record_fps", 5)))
        self._sync_record_text()
        self.var_logfile.set(bool(self.app.cfg.get("log_to_file", True)))
        self.var_keepdays.set(str(self.app.cfg.get("data_keep_days", 3)))
        self.var_match_threshold.set(
            str(self.app.cfg.get("match_threshold", cfg_mod.DEFAULT_MATCH_THRESHOLD)))
        self._sync_logfile_text()
        for loc, key, *_ in self.SPEED_FIELDS:
            if key in self.speed_vars:
                v = self._get_value(loc, key)
                self.speed_vars[key].set(v)
                lbl, fmt = self._value_labels[key]
                lbl.configure(text=fmt.format(v))
