# -*- coding: utf-8 -*-
"""
主界面。深色简约风，左侧导航 + 中间分页 + 右侧常驻全局日志。
每个任务对应一个页面：以后加新任务，写个 *Page 并在 App.PAGE_CLASSES 注册即可。
页面实现已拆到 gui/pages/ 子包（每页一个文件）；跨页小组件与急停常量在 gui/common.py。
"""

import datetime
import os
import queue
import threading
import time

import customtkinter as ctk

from . import theme as T
from ..core import config as cfg_mod
from ..core.config import LOGS_DIR
from ..core import retention
from ..core import window as win_mod
from ..core.runner import TaskRunner, set_run_rejected_hook
from ..core.input import get_cursor
from .common import (DEFAULT_STOP_HOTKEY, DEFAULT_FAILSAFE, FAILSAFE_CORNERS,
                     _in_failsafe_corner, _parse_stop_hotkey, _vk_down)
from .pages import (StartPage, DailyPage, WeeklyPage, ConfigPage, ToolsPage,
                    SettingsPage)


# 日志级别 -> 中文简称（筛选开关上显示；与 theme.LEVEL_COLOR 的键一致）
LOG_LEVEL_LABELS = {"info": "信息", "hit": "命中", "warn": "警告", "error": "错误"}

# 本次会话日志文件名的前缀（日志-YYYYMMDD_HHMMSS.log）
LOG_FILE_PREFIX = "日志-"
_LOG_LEVEL_TAG = {"info": "INFO", "hit": "HIT", "warn": "WARN", "error": "ERROR", "debug": "DEBUG"}


def format_log_line(now, source, level, msg):
    """一行日志的落盘格式：`YYYY-MM-DD HH:MM:SS [LEVEL] [来源] 正文`（来源为空省略）。
    纯函数、不碰 GUI，可单测。now=datetime 对象。"""
    level_tag = _LOG_LEVEL_TAG.get(level, str(level).upper())
    src = f" [{source}]" if source else ""
    return f"{now.strftime('%Y-%m-%d %H:%M:%S')} [{level_tag}]{src} {msg}"


# ----------------------------------------------------------------------
# 主窗口
# ----------------------------------------------------------------------
class App(ctk.CTk):
    NAV = [("start", "🏠  起始"),
            ("daily", "🐉  日常"),
            ("weekly", "🗓  周常"),       # 内嵌 门派闯关/海底世界/迷魂塔（多人·自动组队·队长跑循环）
            ("config", "🎛  任务配置"),   # 内嵌 单人/多人任务的全局参数+标定（运行唯一入口在「日常」）
            ("tools", "🧰  工具"),        # 内嵌 商城(抢关注)/整理背包/拓印/窗口归一化
            ("settings", "⚙  设置")]
    # 可运行任务页（有 runner/pump），App 的定时器/热键/关闭钩子按此遍历。
    # weekly/tools 是分类页，App 下标只是顶层项；其内嵌任务页靠分类页的
    # pump() 下钻转发（见 pages/category.py）。config 虽是配置页，但其中组队卡可直接跑
    # 一键组队/一键解散，故也要纳入 pump 轮询。
    RUNNABLE_KEYS = ("start", "weekly", "daily", "tools", "config")


    def __init__(self):
        super().__init__()
        # 构造期先隐藏主窗：CTkScrollableFrame 等重控件在构造时会同步 update_idletasks，
        # 若主窗已可见，首屏会被「一个个控件刷出来」。改为先 withdraw，立刻用一个与主窗【同根】的
        # 无边框置顶 Toplevel 遮罩盖住整段构造（同根不会触发「双 Tk 根崩溃」，独立 OS 窗又不会被
        # 主窗内部控件的重绘/置顶穿透），首屏全部建完后一次性 deiconify 主窗并撤遮罩。
        try:
            self.withdraw()
        except Exception:
            pass
        self._startup_cover = None
        win_w, win_h = 1310, 700
        pos_x = max(0, (self.winfo_screenwidth() - win_w) // 2)
        pos_y = max(0, (self.winfo_screenheight() - win_h) // 2)
        # 尽早弹遮罩，连 load_config/build_fonts 这段也盖住，与前置启动页(splash)之间几乎无空档。
        self._show_startup_cover(pos_x, pos_y, win_w, win_h)

        self.cfg = cfg_mod.load_config()
        # 全局窗口识别按进程名过滤（避免把终端/编辑器等同名标题窗口当游戏号）；GUI 各窗口操作据此生效。
        win_mod.set_game_process(self.cfg.get("window_process", "MyGame_x64r.exe"))
        mode = self.cfg.get("appearance", "dark")
        ctk.set_appearance_mode(mode if mode in ("dark", "light") else "dark")
        self.title("梦幻 · 时空 助手")
        # 主界面默认尺寸启动（1310x700），不再设最小尺寸限制，可拖到任意大小
        self.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.configure(fg_color=T.BG)

        self.fonts = T.build_fonts()
        self.game_win = win_mod.GameWindow(self.cfg.get("window_title", "梦幻西游"))
        self._tick_count = 0
        self._game_connected = None   # 缓存连接状态，只在变化时刷新药丸
        self._locating = False        # 防止多个后台定位线程叠加

        self.grid_columnconfigure(1, weight=1)   # 中间内容区随窗口拉伸
        self.grid_columnconfigure(2, weight=0)   # 右侧全局日志列固定宽
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_log_panel()   # 先建日志面板：各页 _log_line 都往这写，必须先于建页
        self._build_pages()
        self._show("start")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._hotkey_down = False
        # 用户最后操作时刻：预建页面只在「确实空闲」时才跑，避免刚打开就抢占 UI 线程（见 _prebuild_idle）。
        # bind_all 覆盖所有子控件；add="+" 不覆盖控件自身的绑定。只记时间戳，开销可忽略。
        self._last_input = time.monotonic()
        for seq in ("<ButtonPress>", "<KeyPress>", "<MouseWheel>", "<Motion>"):
            try:
                self.bind_all(seq, self._mark_user_input, add="+")
            except Exception:
                pass

        # 首屏（起始页）已全部构建：先做一次布局计算，再 deiconify 主窗，并在【遮罩仍盖着】时
        # update() 强制主窗真正映射+绘制，最后才撤遮罩——用户看到完整界面直接出现，而非逐控件刷出。
        try:
            self.update_idletasks()
            self.deiconify()
            self.update()
        except Exception:
            pass
        self._dismiss_startup_cover()

        # 定时器/运行锁在「主窗已显示、遮罩已撤」之后才注册：构造耗时数秒，若在构造中途 after()，
        # 到这里这些定时器早已到期，上面的 update() 会立刻把它们（含 _prebuild_idle 建重页）触发掉，
        # 等于又在亮窗前建页、卡顿回归。此刻起计时，预建/轮询都在窗口可见后才开始。
        self.after(150, self._tick)
        self.after(60, self._poll_hotkey)
        # 界面显示后先给用户一小段纯净交互时间，再趁空闲逐个预建其余页面（首次切过去即秒开）。
        # 第一次推迟到 3s；真正开建还要过 _prebuild_idle 的空闲判断，用户一直在操作就会继续让路。
        self.after(3000, self._prebuild_idle)
        # 全局唯一运行锁：某页「开始」被已有任务挡住时，这里弹醒目红 toast 提醒。
        set_run_rejected_hook(self._toast_task_rejected)

    def _show_startup_cover(self, x, y, w, h):
        """构造期显示在主窗位置上的无边框置顶遮罩（与主窗同根 Toplevel，非第二个 Tk 根）。"""
        import tkinter as tk
        try:
            cover = tk.Toplevel(self)
            cover.overrideredirect(True)
            try:
                cover.attributes("-topmost", True)
            except Exception:
                pass
            # 叠在尚未显示的主窗同一位置/尺寸；主窗 deiconify 时被它整个盖住。
            cover.geometry(f"{w}x{h}+{x}+{y}")
            bg = T.resolve(T.BG)
            cover.configure(bg=bg)
            tk.Frame(cover, bg=bg).place(relx=0, rely=0, relwidth=1, relheight=1)
            tk.Label(cover, text="梦幻 · 时空 助手", bg=bg, fg=T.resolve(T.TEXT),
                     font=("Microsoft YaHei UI", 17, "bold")
                     ).place(relx=0.5, rely=0.44, anchor="center")
            tk.Label(cover, text="正在准备界面…", bg=bg, fg=T.resolve(T.TEXT_DIM),
                     font=("Microsoft YaHei UI", 11)
                     ).place(relx=0.5, rely=0.53, anchor="center")
            # 主窗处于 withdrawn：新建的 overrideredirect Toplevel 仅 update_idletasks 不会真正
            # 映射上屏（实测要等到构造末尾）。必须用一次完整 update() 强制处理 Map/Expose 事件，
            # 遮罩才会立刻出现并盖住接下来的整段构建。
            cover.update_idletasks()
            cover.update()
            self._startup_cover = cover
        except Exception:
            self._startup_cover = None

    def _dismiss_startup_cover(self):
        cover = getattr(self, "_startup_cover", None)
        if cover is None:
            return
        try:
            cover.destroy()
        except Exception:
            pass
        self._startup_cover = None

    def _build_sidebar(self):
        bar = ctk.CTkFrame(self, fg_color=T.SIDEBAR, corner_radius=0, width=180)
        bar.grid(row=0, column=0, sticky="nsew")
        bar.grid_propagate(False)
        bar.grid_rowconfigure(99, weight=1)

        ctk.CTkLabel(bar, text="梦幻 · 时空", font=self.fonts["title"], text_color=T.TEXT).grid(
            row=0, column=0, sticky="w", padx=22, pady=(24, 0))
        ctk.CTkLabel(bar, text="辅助助手", font=self.fonts["small"], text_color=T.TEXT_DIM).grid(
            row=1, column=0, sticky="w", padx=22, pady=(0, 22))

        # 运行状态：无任务=「空闲」；有任务=「正在执行[xxx]任务」，跟随 _tick 实时刷新
        self.lbl_run_status = ctk.CTkLabel(
            bar, text="空闲", font=self.fonts["small"], text_color=T.SUCCESS,
            fg_color=T.PILL_OK_BG, corner_radius=T.RADIUS_SM, padx=10, pady=2)
        self.lbl_run_status.grid(row=2, column=0, sticky="w", padx=12, pady=(0, 8))
        self._last_run_status = ""

        self.nav_buttons = {}
        for i, (key, label) in enumerate(self.NAV):
            b = ctk.CTkButton(bar, text=label, font=self.fonts["nav"], anchor="w",
                              height=42, corner_radius=T.RADIUS_SM,
                              fg_color="transparent", hover_color=T.SURFACE,
                              text_color=T.TEXT_DIM, command=lambda k=key: self._show(k))
            b.grid(row=3 + i, column=0, sticky="ew", padx=12, pady=3)
            self.nav_buttons[key] = b

        # 明暗切换按钮（置于风险提示之上，随侧栏底部对齐）
        self.btn_appearance = ctk.CTkButton(
            bar, text="", font=self.fonts["nav"], anchor="w", height=42,
            corner_radius=T.RADIUS_SM, fg_color="transparent", hover_color=T.SURFACE,
            text_color=T.TEXT_DIM, command=self._toggle_appearance)
        self.btn_appearance.grid(row=100, column=0, sticky="ew", padx=12, pady=(8, 4))
        self._render_appearance_btn()

        # 连接状态（原各任务页 header 药丸，现统一收敛到这里）：浅底 + 彩字。
        # 未检测到=白/深灰底(SURFACE)+黄字(WARN)，已连接=绿底(PILL_OK_BG)+绿字(SUCCESS)；描边同字色。
        # 做成带描边的按钮样式：点在连接状态上即打开「选择窗口」对话框（换号/选窗口一步到位）。
        self.btn_game_status = ctk.CTkButton(
            bar, text="○ 未检测到目标窗口", font=self.fonts["small"], height=34,
            corner_radius=T.RADIUS_SM, fg_color=T.SURFACE, hover_color=T.BORDER,
            border_width=1, border_color=T.WARN,
            text_color=T.WARN, command=lambda: self.open_window_picker(captain_ns="teaming"))
        self.btn_game_status.grid(row=101, column=0, sticky="ew", padx=12, pady=(4, 2))

        ctk.CTkLabel(bar, text="⚠ 脚本有封号风险\n请用小号测试", font=self.fonts["small"],
                     text_color=T.WARN, justify="left").grid(row=102, column=0, sticky="sw",
                                                             padx=22, pady=18)

    # ---------------- 全局日志面板（常驻右侧，所有功能共用一处）----------------
    LOG_LEVEL_ORDER = ("info", "hit", "warn", "error")
    LOG_CAP = 2000          # 内存缓冲上限：超过就裁掉最旧一批（保留 LOG_TRIM_KEEP 行）
    LOG_TRIM_KEEP = 1800    # 裁行滞后阈值：保最后 1800 行，避免每行都触发整体重绘

    def _build_log_panel(self):
        """右侧常驻日志列：各页面/任务的日志统一汇到这里，按来源（抢关注/组队/整理背包…）打标签，
        并支持【关键字/级别/来源】三种筛选——筛选即时作用于历史与新进日志。
        以前每个页面各有一个日志框，功能一多就散乱；现在收敛成这一处，谁产生的日志靠行首来源标签区分。"""
        # 筛选状态：日志先进内存缓冲（约 2000 行封顶），筛选变化时用缓冲整体重绘
        self._log_entries = []                      # [(ts, source, level, msg), ...]
        self._log_shown = 0                         # 当前显示行数（供计数角标）
        self._log_sources_seen = []                 # 本次会话见过的来源（去重，喂来源下拉）
        self._log_filter_text = ""                  # 关键字（小写，同时匹配正文与来源名）
        self._log_filter_levels = set(self.LOG_LEVEL_ORDER)   # 启用的级别，默认全开
        self._log_filter_source = None              # None = 全部来源
        self._log_level_btns = {}
        # 日志写盘：本次会话一个文件，路径在首次打开时生成。
        # 关键：写盘放后台守护线程 + 队列消费，主线程 log_line 只入队、绝不做磁盘 I/O。
        # 旧实现每条日志在 Tk 主线程同步 write+flush、首条还同步 rglob 清理旧日志，
        # 磁盘忙/杀软扫描/网络盘时会直接冻住事件循环（整窗未响应），现全部移出纳管线程。
        self._log_fh = None
        self._log_path = None
        self._log_file_disabled = False             # 写盘出错后置 True（不再重试）
        self._log_file_warned = False               # 写盘失败只提示一次
        self._log_write_q = queue.Queue()           # 待写盘条目：(datetime, source, level, msg)
        self._log_writer_stop = threading.Event()
        self._log_writer_thread = threading.Thread(
            target=self._log_writer_loop, name="log-writer", daemon=True)
        self._log_writer_thread.start()
        # 启动后后台清理一次过期数据（日志/截图/调试图/录屏，按 data_keep_days 天），不阻塞界面。
        self._startup_prune()

        panel = ctk.CTkFrame(self, fg_color=T.SIDEBAR, corner_radius=0, width=340)
        panel.grid(row=0, column=2, sticky="nsew")
        panel.grid_propagate(False)
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(4, weight=1)   # 日志正文占满剩余高度

        head = ctk.CTkFrame(panel, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=14, pady=(16, 6))
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="运行日志", font=self.fonts["h2"], text_color=T.TEXT).grid(
            row=0, column=0, sticky="w")
        self.log_count_lbl = ctk.CTkLabel(head, text="", font=self.fonts["small"],
                                          text_color=T.TEXT_DIM)
        self.log_count_lbl.grid(row=0, column=1, sticky="e", padx=(0, 8))
        ctk.CTkButton(head, text="清空", font=self.fonts["small"], height=26, width=56,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER, text_color=T.TEXT,
                      border_width=1, border_color=T.BORDER,
                      command=self.clear_log).grid(row=0, column=2, sticky="e")
        ctk.CTkButton(head, text="📂 日志夹", font=self.fonts["small"], height=26, width=74,
                      corner_radius=T.RADIUS_SM, fg_color=T.BTN, hover_color=T.BTN_HOVER, text_color=T.TEXT,
                      border_width=1, border_color=T.BORDER,
                      command=self.open_logs_dir).grid(row=0, column=3, sticky="e", padx=(6, 0))

        # ① 关键字筛选
        self.log_search = ctk.CTkEntry(panel, height=28, font=self.fonts["small"],
                                       placeholder_text="筛选日志：关键字 / 来源…",
                                       fg_color=T.SURFACE_2, border_color=T.BORDER, text_color=T.TEXT)
        self.log_search.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 6))
        self.log_search.bind("<KeyRelease>", lambda _e: self._on_log_filter_change())

        # ② 级别筛选：四个小开关，默认全亮=全部显示；关掉某档即只看其余档
        chips = ctk.CTkFrame(panel, fg_color="transparent")
        chips.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 6))
        for i, lvl in enumerate(self.LOG_LEVEL_ORDER):
            b = ctk.CTkButton(chips, text=LOG_LEVEL_LABELS[lvl], font=self.fonts["small"],
                              height=26, width=64, corner_radius=T.RADIUS_SM, border_width=1,
                              command=lambda l=lvl: self._toggle_log_level(l))
            b.grid(row=0, column=i, padx=(0, 6) if i < len(self.LOG_LEVEL_ORDER) - 1 else 0, sticky="w")
            self._log_level_btns[lvl] = b
        self._render_log_level_chips()

        # ③ 来源筛选：动态收集本次会话出现的来源
        self.log_src_menu = ctk.CTkOptionMenu(panel, values=["全部来源"], height=28,
                                              font=self.fonts["small"],
                                              fg_color=T.SURFACE_2, button_color=T.BTN,
                                              button_hover_color=T.BTN_HOVER,
                                              dropdown_fg_color=T.SURFACE,
                                              dropdown_hover_color=T.BTN_HOVER,
                                              text_color=T.TEXT,
                                              command=self._on_log_source_filter)
        self.log_src_menu.grid(row=3, column=0, sticky="ew", padx=14, pady=(0, 8))

        self.log = ctk.CTkTextbox(panel, font=self.fonts["mono"], fg_color=T.SURFACE_2,
                                  text_color=T.TEXT, corner_radius=T.RADIUS_SM, wrap="word")
        self.log.grid(row=4, column=0, sticky="nsew", padx=12, pady=(0, 14))
        T.apply_log_tags(self.log._textbox)
        # 贴底跟随开关 + 滚动条用户操作的监听（两者配合说明见 _on_log_text_resize）。
        # 必须在首条日志之前装好：滚动条是这个日志框唯一能让用户滚动的入口
        # （文本 state=disabled 吃不了键，也没绑鼠标滚轮），所以包住它的 command 就够了。
        self._log_follow = True
        self._log_sb_cmd = None
        try:
            self._log_sb_cmd = self.log._y_scrollbar._command
            self.log._y_scrollbar._command = self._on_log_user_scroll
        except Exception:
            pass
        self.log.bind("<Configure>", self._on_log_text_resize)
        self.log.configure(state="disabled")

    def log_line(self, msg, level="info", source=None):
        """统一日志出口（所有页面/任务都调它）。source 非空时在行首加暗色来源标签，如「抢关注 ›」。
        日志先写入内存缓冲（约 2000 行封顶），再按当前筛选决定是否上屏；筛选变动时用缓冲整体重绘，
        历史与新进日志都被同套筛选过滤。debug 级别只在全局「调试日志」开关（config.debug_log，
        设置页可勾）打开时才进入缓冲。"""
        if level == "debug" and not getattr(self, "cfg", {}).get("debug_log", False):
            return
        if getattr(self, "log", None) is None:
            return
        # 落盘：config.log_to_file 打开才写。只【入队】，由后台 log-writer 线程统一写，
        # 主线程绝不碰磁盘（避免 flush/rglob 在磁盘忙时冻住 UI）。失败降级也在后台线程处理。
        if (bool(getattr(self, "cfg", {}).get("log_to_file", True))
                and not self._log_file_disabled):
            self._log_write_q.put((datetime.datetime.now(), source, level, msg))
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        entry = (ts, source, level, msg)
        # 首次见到某来源时加进来源下拉（只是补选项，不影响当前选择）
        if source and source not in self._log_sources_seen:
            self._log_sources_seen.append(source)
            try:
                self.log_src_menu.configure(values=["全部来源"] + self._log_sources_seen)
            except Exception:
                pass
        self._log_entries.append(entry)
        # 超过上限：裁掉最旧一批（滞后 200 行再触发一次整体重绘，避免每行都重绘）
        if len(self._log_entries) > self.LOG_CAP:
            del self._log_entries[:-self.LOG_TRIM_KEEP]
            self._refresh_log_view()
            return
        if self._log_passes(entry):
            self._append_log_entry(entry)

    # ---- 日志写盘（后台 log-writer 线程：队列消费 + 批量落盘，主线程零磁盘 I/O）----
    def _log_writer_loop(self):
        """守护线程：阻塞等待日志条目，攒一批后一次性 write+flush，而不是每行刷一次盘。
        建文件、清理旧日志(rglob)、写盘这些可能阻塞的活全在本线程，绝不进 Tk 事件循环。
        任何异常都降级为「本次不再写盘」，并经 after(0) 回主线程提示一次（不直接碰控件）。"""
        poll = 0.25          # 空闲时最多攒 0.25s 即落盘，兼顾实时性与刷盘频率
        while not self._log_writer_stop.is_set():
            try:
                first = self._log_write_q.get(timeout=poll)
            except queue.Empty:
                continue
            batch = [first]
            # 顺手把队列里已就绪的条目一并取走（有界，避免单批无限大长期占着线程）
            while len(batch) < 256:
                try:
                    batch.append(self._log_write_q.get_nowait())
                except queue.Empty:
                    break
            try:
                self._drain_log_batch(batch)
            except Exception:
                self._disable_log_file()
                if not self._log_file_warned:
                    self._log_file_warned = True
                    try:
                        self.after(0, lambda: self.log_line(
                            "日志写盘失败：本次会话不再写文件，仅上屏（可检查 logs/ 目录权限）。", "warn"))
                    except Exception:
                        pass
        # 关闭流程：停止信号到了，把残余条目尽力刷完再关句柄
        self._flush_remaining_logs()

    def _drain_log_batch(self, batch):
        """把一批 (now, source, level, msg) 落盘。log_to_file 关着或已禁用则直接丢弃。"""
        if self._log_file_disabled:
            return
        fh = self._ensure_log_file()
        if fh is None:
            return
        for now, source, level, msg in batch:
            fh.write(format_log_line(now, source, level, msg) + "\n")
        fh.flush()

    def _flush_remaining_logs(self):
        """关闭时兜底：把队列里没写完的条目刷盘。任何异常都吞掉（进程都要退了）。"""
        leftover = []
        while True:
            try:
                leftover.append(self._log_write_q.get_nowait())
            except queue.Empty:
                break
        if leftover:
            try:
                self._drain_log_batch(leftover)
            except Exception:
                pass
        try:
            if self._log_fh is not None:
                self._log_fh.close()
        except Exception:
            pass

    def _ensure_log_file(self):
        """按需打开本次会话的日志文件（UTF-8 追加）。仅由后台 log-writer 线程调用。
        log_to_file 关着返回 None（不建文件不写）；打开失败抛异常由消费循环统一禁用+提示。
        首次打开顺带按保留天数清理过期日志（统一规则见 core.retention，全量清理在启动时另跑一次）。"""
        if self._log_fh is not None:
            return self._log_fh
        if not bool(getattr(self, "cfg", {}).get("log_to_file", True)):
            return None
        if self._log_path is None:
            day = datetime.datetime.now().strftime("%Y-%m-%d")
            day_dir = LOGS_DIR / day
            self._log_path = day_dir / (LOG_FILE_PREFIX
                                        + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + ".log")
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self._log_path, "a", encoding="utf-8", newline="")
        fh.write("===== 本次运行开始 %s =====\n" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        fh.flush()
        self._log_fh = fh
        # 按保留天数清理过期日志（best-effort，后台线程内执行不卡 UI）。
        try:
            retention.prune_files_older_than(LOGS_DIR, self._keep_days())
        except Exception:
            pass
        return fh

    def _keep_days(self):
        """统一数据保留天数（data_keep_days，默认 3）；非数/<=0 表示关闭自动清理。"""
        try:
            return int(getattr(self, "cfg", {}).get("data_keep_days", 3))
        except (TypeError, ValueError):
            return 3

    def _startup_prune(self):
        """启动后在后台守护线程跑一次全量按天清理（日志/截图/调试图/录屏），绝不阻塞 Tk 事件循环。
        任何异常都吞掉——清理是辅助功能，不能影响启动。"""
        def _work():
            try:
                days = self._keep_days()
                if days <= 0:
                    return
                stats = retention.prune_all(days)
                deleted = sum(v for v in stats.values() if isinstance(v, int))
                if deleted:
                    detail = "、".join(f"{k} {v}" for k, v in stats.items() if v)
                    self.log_line(f"已按保留 {days} 天清理过期数据（{detail}）。", "info")
            except Exception:
                pass
        threading.Thread(target=_work, name="startup-prune", daemon=True).start()

    def _disable_log_file(self):
        """写盘出问题：关句柄、停写（后续 log_line 只入队后被消费循环丢弃/不再入队）。"""
        self._log_file_disabled = True
        try:
            if self._log_fh is not None:
                self._log_fh.close()
        except Exception:
            pass
        self._log_fh = None

    def open_logs_dir(self):
        """在资源管理器打开 logs/ 目录（只读，不影响运行）。"""
        try:
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(LOGS_DIR))
        except Exception as e:
            self.log_line(f"打开日志文件夹失败：{e}", "warn")

    def _log_passes(self, entry):
        """单条日志是否通过当前筛选：级别(开关组) → 来源(下拉) → 关键字(搜索框)。"""
        _ts, source, level, msg = entry
        if level in self.LOG_LEVEL_ORDER:
            if level not in self._log_filter_levels:
                return False
        else:
            # 未列成开关的级别（如 debug 调试日志）只在「没收紧级别筛选」时才显示
            if len(self._log_filter_levels) != len(self.LOG_LEVEL_ORDER):
                return False
        if self._log_filter_source is not None and (source or "") != self._log_filter_source:
            return False
        kw = self._log_filter_text
        if kw and kw not in f"{source or ''} {msg}".lower():
            return False
        return True

    def _log_at_bottom(self):
        """视口是否已贴着底部（= 最新一条日志正显示在面板里）。

        原判断是 log.yview()[1] >= 0.999 这种浮点阈值：yview 是按**整段文本**折算的比例，
        行数一多，滚到底常落在 0.99x，阈值稍一踩不准就再也不吸底——日志照样在追加，但最新那几行
        始终停在可视区外看不见。改成按行号精确比较：取「视口底部像素处所在的行」与「文本总行数」
        比，到底则 >= 总行数；往上翻看历史则严格小于，不抢滚动。
        """
        tb = self.log._textbox
        total = int(tb.index("end-1c").split(".")[0])
        h = tb.winfo_height()
        if h <= 1 or total <= 0:
            return True               # 还没布局出真实高度/空文本 → 当作到底，别拦着吸底
        return int(tb.index("@0,%d" % (h - 1)).split(".")[0]) >= total

    def _on_log_user_scroll(self, *args):
        """用户拖/点/滚滚动条（原样转发给 ctk 的 yview，再据此更新贴底跟随开关）。

        用户是唯一会走这条路的人：`_log_follow` 在这里是唯一的「用户主动离开底部」信号，
        拖到底=重新跟随，拖离底部=停止跟随。我们自己贴底走的是 `log.see()`，不经过这里。
        """
        cmd = getattr(self, "_log_sb_cmd", None)
        if cmd is not None:
            try:
                cmd(*args)
            except Exception:
                pass
        try:
            self._log_follow = self._log_at_bottom()
        except Exception:
            self._log_follow = False

    def _on_log_text_resize(self, _event=None):
        """文本区尺寸变了（最典型：滚动条被 ctk 延迟显示出来、收窄了文本区）时按需补一次贴底。

        为什么需要：滚动条的显隐不是插日志时同步发生的——customtkinter 每 200ms 才检查一次
        是否需要滚动条，它一出现就收窄文本区，`wrap="word"` 随之重新换行成更多行，于是刚才
        `see("end")` 贴好的底立刻被顶出可视区；更糟的是 `_log_at_bottom()` 从此判为「不在底部」，
        后面的日志一条都不再自动跟随，只能手动滚回去——「滚动条刚出现时就卡在半截」的根因。
        宽度/高度一变文本区就会收到 `<Configure>` 事件（含窗口缩放，视口变矮同样会把底顶出去），
        在这里再贴一次底，正好卡在重新换行之后。只在跟随状态贴，用户正看历史时不打扰。
        """
        if not getattr(self, "_log_follow", False):
            return
        log = getattr(self, "log", None)
        if log is None:
            return
        try:
            log.see("end")
        except Exception:
            pass

    def _append_log_entry(self, entry, force_scroll=False):
        """把一条新日志增量插进文本框（只在通过筛选时走这里）；阅读时不在底部就不抢滚动。"""
        log = self.log
        ts, source, level, msg = entry
        scroll = force_scroll
        try:
            scroll = force_scroll or self._log_at_bottom()
        except Exception:
            scroll = True
        # 贴底跟随开关：在底部=继续跟，用户上翻了=不跟（用户自己拖滚动条时另有一路更新，
        # 见 _on_log_user_scroll；尺寸变化要不要补贴底就看这个开关，见 _on_log_text_resize）
        self._log_follow = bool(scroll)
        log.configure(state="normal")
        try:
            log._textbox.insert("end", f"[{ts}] ")
            if source:
                log._textbox.insert("end", f"{source} › ", "src")
            log._textbox.insert("end", f"{msg}\n", level)
        except Exception:
            prefix = f"{source} › " if source else ""
            try:
                log.insert("end", f"[{ts}] {prefix}{msg}\n")
            except Exception:
                pass
        log.configure(state="disabled")
        self._log_shown += 1
        self._update_log_count()
        if scroll:
            try:
                log.see("end")
            except Exception:
                pass

    def _refresh_log_view(self):
        """按当前筛选用内存缓冲整体重绘文本框（筛选变化 / 裁行时调用）。"""
        log = getattr(self, "log", None)
        if log is None:
            return
        log.configure(state="normal")
        shown = 0
        try:
            log._textbox.delete("1.0", "end")
            for entry in self._log_entries:
                if self._log_passes(entry):
                    log._textbox.insert("end", f"[{entry[0]}] ")
                    if entry[1]:
                        log._textbox.insert("end", f"{entry[1]} › ", "src")
                    log._textbox.insert("end", f"{entry[3]}\n", entry[2])
                    shown += 1
        except Exception:
            pass
        log.configure(state="disabled")
        self._log_shown = shown
        self._update_log_count()
        # 整体重绘会重排滚动条（显隐切换→文本区变宽窄→重新换行），所以贴底后置跟随态，
        # 让紧随其后的 <Configure> 认出「还在跟」并补一次贴底
        self._log_follow = True
        try:
            log.see("end")
        except Exception:
            pass

    def clear_log(self):
        log = getattr(self, "log", None)
        self._log_entries.clear()
        self._log_shown = 0
        if log is not None:
            log.configure(state="normal")
            log.delete("1.0", "end")
            log.configure(state="disabled")
        self._update_log_count()

    # ---- 日志筛选控件回调 ----
    def _on_log_filter_change(self):
        """搜索框内容变化：关键字即时刷新（同时匹配正文与来源名，不区分大小写）。"""
        self._log_filter_text = self.log_search.get().strip().lower()
        self._refresh_log_view()

    def _toggle_log_level(self, level):
        """级别开关翻转：点亮=显示该级别；四个全亮=不筛级别（含调试日志）。"""
        if level in self._log_filter_levels:
            self._log_filter_levels.discard(level)
        else:
            self._log_filter_levels.add(level)
        self._render_log_level_chips()
        self._refresh_log_view()

    def _render_log_level_chips(self):
        """按启用状态刷新级别开关外观：点亮=主色底白字，熄灭=透明底灰字带描边。"""
        for lvl, b in self._log_level_btns.items():
            on = lvl in self._log_filter_levels
            b.configure(fg_color=T.ACCENT if on else "transparent",
                        text_color=T.ON_ACCENT if on else T.TEXT_DIM,
                        border_color=T.ACCENT if on else T.BORDER,
                        hover_color=T.ACCENT_HOVER if on else T.BTN_HOVER)

    def _on_log_source_filter(self, choice):
        """来源下拉：选「全部来源」或某个具体来源。"""
        self._log_filter_source = None if choice == "全部来源" else choice
        self._refresh_log_view()

    def _update_log_count(self):
        """头部计数角标：筛选生效时「显示/总数 条」，未筛选只显示总数，空日志不显示。"""
        m = len(self._log_entries)
        n = self._log_shown
        lbl = getattr(self, "log_count_lbl", None)
        if lbl is None:
            return
        lbl.configure(text=f"{n}/{m} 条" if n != m else (f"{m} 条" if m else ""))

    # 各顶层面（对应 NAV 每一项）对应的类。懒加载：启动只建默认页，其余等第一次切到才建——
    # 一次性建全部页面会瞬间绘制几百个 CTk 画布控件，正是启动「一块块慢慢刷出来」的根因。
    # 任务配置页（config）内嵌各任务的「配置/标定」卡，由 ConfigPage 直接组装（见 pages/config_page.py）；
    # 工具/周常等分类页内部懒建子页（见 pages/category.py），这里只登记顶层导航页。
    PAGE_CLASSES = {
        "start": StartPage,
        "daily": DailyPage,
        "weekly": WeeklyPage,
        "config": ConfigPage,
        "tools": ToolsPage,
        "settings": SettingsPage,
    }

    def _build_pages(self):
        self.container = ctk.CTkFrame(self, fg_color="transparent")
        self.container.grid(row=0, column=1, sticky="nsew", padx=24, pady=20)
        self.container.grid_rowconfigure(0, weight=1)
        self.container.grid_columnconfigure(0, weight=1)
        self.pages = {}   # 懒加载：key -> 页面实例，按需创建

    def _ensure_page(self, key):
        """返回页面实例，不存在则即时创建（懒加载）。返回 (page, just_created)。"""
        p = self.pages.get(key)
        if p is not None:
            return p, False
        p = self.PAGE_CLASSES[key](self.container, self)
        p.grid(row=0, column=0, sticky="nsew")
        self.pages[key] = p
        return p, True

    def refresh_leader_thumb(self):
        """广播刷新所有含行内队长ID缩略图/状态的页（刷副本页、工具页/配置页等），无论从哪个改了「队长ID 库」都同步。"""
        for p in self._iter_pages():
            for meth in ("_refresh_leader_btn", "_refresh_leader_status"):
                fn = getattr(p, meth, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:
                        pass

    def _iter_pages(self):
        """产出所有顶层页 + 各分类页已建成的内嵌子页（**递归**，支持分类页内再嵌分类页，
        如「工具 → 商城 → 抢关注」）。急停/广播/查运行都要扫到任意层子页里的 runner。"""
        for page in self.pages.values():
            yield from self._iter_page_tree(page)

    def _iter_page_tree(self, page):
        """深度优先产出一页及其所有内嵌子页（沿 .sub_pages 递归）。"""
        yield page
        for sub in getattr(page, "sub_pages", {}).values():
            yield from self._iter_page_tree(sub)

    # 启动后后台空闲预建的页面顺序：起始页由 __init__ 立即建好（不在此列），这里按日常使用频率
    # 把最常用的页面先补（日常→任务配置→周常→工具→设置），让用户大概率在切过去前就已就绪。
    PRELOAD_ORDER = ("daily", "config", "weekly", "tools", "settings")

    # 预建的空闲门控（秒/毫秒）：用户最后一次操作后静置 IDLE 秒才建一页；建完隔 GAP 毫秒再检查。
    # 刚开始操作时不断让路，所以「刚打开就点」不会撞上建页；停手后才会在后台补齐。
    PREBUILD_IDLE = 2.0
    PREBUILD_GAP = 500
    PREBUILD_DEFER = 500

    def _mark_user_input(self, _event=None):
        """记录用户最后一次鼠标/键盘操作时刻（bind_all 绑定，见 __init__）。"""
        self._last_input = time.monotonic()

    def _prebuild_idle(self):
        """启动后趁空闲把尚未创建的页面按 PRELOAD_ORDER 逐个预建，首次切过去即秒开。

        关键：每次只建一个页面、再 after 调度下一个——CTk 的 ScrollableFrame 在构造时会同步
        update_idletasks（实测单页构造要 0.2~2.3s），一次建多个会把 UI 卡死、日志/急停都不响应；
        拆成单页 + 间隔后，每个页面在自己那一拍承担耗时，其余拍 UI 照常响应。用户已手动切到某页时
        该页经 _ensure_page 即时建好，这里跳过即可。

        但仅靠间隔还不够：刚打开窗口时用户往往就在点按钮，任一页的 1~2s 构造都会表现为「点了没反应」。
        故这里是**空闲门控**——用户最近 PREBUILD_IDLE 秒内有操作、或有任务在跑、或开着模态弹窗，都先推迟，
        等真正停手后再补页；不会在用户操作时抢占 UI 线程。"""
        if time.monotonic() - getattr(self, "_last_input", 0.0) < self.PREBUILD_IDLE:
            self.after(self.PREBUILD_DEFER, self._prebuild_idle)
            return
        # 有任务在跑时别建页（建页会冻住日志刷新/停止按钮）；有模态弹窗时不建，避免弹窗卡住。
        try:
            busy = bool(TaskRunner.active_titles()) or self.grab_current() is not None
        except Exception:
            busy = False
        if busy:
            self.after(self.PREBUILD_DEFER, self._prebuild_idle)
            return
        for key in self.PRELOAD_ORDER:
            if key not in self.pages:
                self._ensure_page(key)
                # 新建的页默认叠在最上、会盖住当前可见页，立刻把当前页重新置顶。
                cur = getattr(self, "_current_key", None)
                if cur in self.pages:
                    self.pages[cur].tkraise()
                self.after(self.PREBUILD_GAP, self._prebuild_idle)
                return
        # 全部建完，停止调度。

    def _show(self, key):
        self._current_key = key   # 记当前可见页，全局热键只控它
        # 首次切到某页要同步构造（0.2~2.3s）。预建还没轮到它时，至少用等待光标告诉用户「在加载」，
        # 而不是看起来像死机；构造期间新页尚未 grid，不会出现控件逐个刷出的画面。
        need_build = key not in self.pages
        if need_build:
            try:
                self.configure(cursor="watch")
                self.update_idletasks()
            except Exception:
                pass
        try:
            page, _just_created = self._ensure_page(key)
        finally:
            if need_build:
                try:
                    self.configure(cursor="")
                except Exception:
                    pass

        # 关键修正：所有页面都放在同一 grid 位置，切页时必须先把旧页移出布局，
        # 再显示新页，避免 Tk 在同一帧里同时绘制两个页面、造成几帧错乱混合。
        for k, p in self.pages.items():
            if k == key:
                if not p.winfo_ismapped():
                    p.grid(row=0, column=0, sticky="nsew")
                p.tkraise()
            else:
                p.grid_remove()

        # 总是 refresh：部分页（如任务配置页/工具页）刻意把内容填充放在 refresh 里、__init__ 不填，靠这里驱动。
        # 重复 refresh 的代价已被各页的「内容签名守卫」摊薄（数据没变就不重画列表）。
        if hasattr(page, "refresh"):
            page.refresh()
        for k, b in self.nav_buttons.items():
            if k == key:
                b.configure(fg_color=T.SURFACE, text_color=T.TEXT)
            else:
                b.configure(fg_color="transparent", text_color=T.TEXT_DIM)

    def _render_appearance_btn(self):
        """按当前外观刷新切换按钮文案：夜间显示「🌙 夜间」、白天显示「☀ 白天」。"""
        if ctk.get_appearance_mode() == "Light":
            self.btn_appearance.configure(text="☀  白天模式")
        else:
            self.btn_appearance.configure(text="🌙  夜间模式")

    def _toggle_appearance(self):
        """在夜间/白天之间切换，写回配置，并补刷不随外观自动变的部分（日志级别色）。"""
        new = "light" if ctk.get_appearance_mode() == "Dark" else "dark"
        ctk.set_appearance_mode(new)
        self._render_appearance_btn()
        # 写回配置（读盘再改，避免覆盖别处刚写入的配置）
        cfg = cfg_mod.load_config()
        cfg["appearance"] = new
        cfg_mod.save_config(cfg)
        self.cfg = cfg
        # 日志框走底层 tk tag_config，不随 set_appearance_mode 自动变，需手动重刷这一个全局面板
        log = getattr(self, "log", None)
        if log is not None:
            try:
                T.apply_log_tags(log._textbox)
            except Exception:
                pass
        # 起始页日常卡的执行链三态着色同样走底层 tag_config，切明暗后手动重刷（页面可能尚未懒加载）
        start_page = self.pages.get("start")
        card = getattr(start_page, "daily_card", None) if start_page is not None else None
        if card is not None and hasattr(card, "_apply_chain_tags"):
            try:
                card._apply_chain_tags()
            except Exception:
                pass

    def ui_call(self, fn):
        """把 fn 投递到 Tk 主线程执行（线程安全）。供后台线程（如 TaskRunner.start_async 的
        preflight 线程）在拿到结论后安全操作控件。主窗正在/已经销毁时静默丢弃回调
        （此时操作控件必抛 TclError，且进程即将退出，回调已无意义），避免后台线程报错刷屏。"""
        try:
            if self.winfo_exists():
                self.after(0, fn)
        except Exception:
            pass

    def toast(self, msg, color=None):
        """右下角浮层提示；color 指定背景色（默认主色），传 T.DANGER 显红。"""
        fg = color or T.ACCENT
        lbl = ctk.CTkLabel(self, text=msg, font=self.fonts["body"], fg_color=fg,
                           text_color=T.ON_ACCENT, corner_radius=T.RADIUS_SM, padx=16, pady=8)
        lbl.place(relx=0.99, rely=0.97, anchor="se")
        self.after(1600, lbl.destroy)

    def _toast_task_rejected(self, msg):
        """全局唯一运行锁拒绝启动的醒目提示：红色浮层 + 更久停留。"""
        self.toast(msg, T.DANGER)

    def _refresh_run_status(self):
        """按当前活跃任务刷新侧边栏运行状态药丸：空闲=绿底「空闲」，运行中=蓝底「正在执行[xxx]任务」。"""
        titles = TaskRunner.active_titles()
        status = "空闲" if not titles else f"正在执行[{titles[0]}]任务"
        if status != self._last_run_status:
            self._last_run_status = status
            self.lbl_run_status.configure(
                text=status,
                fg_color=T.PILL_OK_BG if not titles else T.ACCENT,
                text_color=T.SUCCESS if not titles else T.ON_ACCENT)

    def _tick(self):
        # 关键：after 重注册放 finally，任何一页 pump()/刷新抛异常都不能打断定时链——
        # 否则 _tick 一旦中断，日志不再刷新、窗口检测停摆，外观就是「整窗卡死只能杀进程」。
        try:
            # 抽日志：所有可运行任务页
            for k in self.RUNNABLE_KEYS:
                p = self.pages.get(k)
                if p:
                    try:
                        p.pump()
                    except Exception as e:
                        # 单页 pump 出错只记一次，不让它拖垮其它页与全局定时链
                        self._log_swallowed("pump", k, e)
            self._refresh_run_status()
            # 每约 1.2s 检测一次游戏窗口（放后台线程，避免阻塞 UI 造成滑动卡顿）
            self._tick_count += 1
            if self._tick_count % 8 == 0:
                self._kick_locate()
        finally:
            self.after(150, self._tick)

    def _log_swallowed(self, where, key, exc):
        """定时回调里吞掉的异常：限频写一条警告，便于排查且不刷屏。"""
        now = time.monotonic()
        last = getattr(self, "_swallow_ts", {})
        sig = f"{where}:{key}:{type(exc).__name__}"
        if now - last.get(sig, 0.0) < 5.0:
            return
        last[sig] = now
        self._swallow_ts = last
        try:
            self.log_line(f"内部定时任务异常（已自动恢复，不影响运行）：{where}/{key} -> {exc}", "warn")
        except Exception:
            pass

    def _kick_locate(self):
        """在后台线程枚举窗口找游戏；getAllWindows 较慢，绝不能在主线程跑。"""
        if self._locating:
            return
        self._locating = True
        title = self.cfg.get("window_title", "梦幻西游")
        offset = self.cfg.get("window_offset", [0, 0])
        targets = self.cfg.get("targets", {})
        # 多开时药丸显示「队长:号y」：captain_index 是所选窗口列表里的序号（0 起），
        # 这里先读出来，后台线程里由 _compute_target_state 映射回绝对窗口号。
        try:
            captain_index = int((((self.cfg.get("tasks") or {}).get("teaming") or {})
                                 .get("captain_index", 0)) or 0)
        except (TypeError, ValueError):
            captain_index = 0

        def work():
            try:
                all_wins = win_mod.locate_all(title, offset)
                found, summary = self._compute_target_state(all_wins, targets, captain_index)
            except Exception:
                found, summary = False, ""
            # 回主线程更新（after 由 Tk 在主线程执行，线程安全）
            try:
                self.after(0, lambda: self._apply_game_state(found, summary))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _compute_target_state(all_wins, targets, captain_index=0):
        """据「已枚举的窗口 + targets 选择」算出药丸要显示的 (是否连上, 摘要串)。
        纯函数，跑在后台线程，不碰 Tk。

        摘要文案（user 2026-12-16 拍板；分隔点用全角「・」）：
          · 单选：`单开・号N`（N=所选窗口的绝对号数，1 起）
          · 多选：`x开・队长:号Y`（x=所选号数；Y=队长在全部窗口里的绝对号数，1 起）
        captain_index 是队长在所选窗口列表里的序号（0 起，存 tasks.teaming.captain_index）。"""
        if not all_wins:
            return False, ""
        if targets.get("multi"):
            idxs = targets.get("multi_indices") or list(range(len(all_wins)))
            sel = [i for i in idxs if 0 <= i < len(all_wins)]
            if not sel:                       # 选中列表全越界 → 退回全部
                sel = list(range(len(all_wins)))
            n = len(sel)
            try:
                ci = int(captain_index or 0)
            except (TypeError, ValueError):
                ci = 0
            ci = min(max(0, ci), n - 1)       # 越界/旧配置兜底到第一个所选号
            cap_no = sel[ci] + 1
            return True, f"{n}开・队长:号{cap_no}"
        i = targets.get("single_index", 0)
        if not (isinstance(i, int) and 0 <= i < len(all_wins)):
            i = 0
        return True, f"单开・号{i + 1}"

    def _apply_game_state(self, found, summary=""):
        self._locating = False
        state = (found, summary)
        if state == self._game_connected:
            return  # 状态没变就不动控件，省掉无谓重绘
        self._game_connected = state
        self._render_game_status(found, summary)

    def _render_game_status(self, found, summary=""):
        """刷新侧边栏底部的连接状态按钮：浅底 + 彩字，描边同字色。
        未检测到=底 SURFACE + 黄字 WARN；已连接=底 PILL_OK_BG + 绿字 SUCCESS。点它会打开「选择窗口」对话框。"""
        if found:
            self.btn_game_status.configure(text=(summary or "目标窗口已连接"),
                                           text_color=T.SUCCESS, fg_color=T.PILL_OK_BG,
                                           hover_color=T.BORDER, border_color=T.SUCCESS)
        else:
            self.btn_game_status.configure(text="○ 未检测到目标窗口",
                                           text_color=T.WARN, fg_color=T.SURFACE,
                                           hover_color=T.BORDER, border_color=T.WARN)

    def open_window_picker(self, after=None, captain_ns=None):
        """打开「选择窗口」对话框（各任务页共用）。关闭后刷新配置并强制刷新药丸。
        captain_ns: 传入则卡片常驻「队长」单选、被选为队长的卡显示「选择队长ID」按钮，
        写入 tasks.<captain_ns>.captain_index。"""
        from .window_picker import WindowPickerDialog

        def _done():
            self.cfg = cfg_mod.load_config()
            self._game_connected = None   # 选择可能变了，强制下次 tick 刷新药丸
            if callable(after):
                try:
                    after()
                except Exception:
                    pass

        try:
            WindowPickerDialog(self, on_done=_done, captain_ns=captain_ns)
        except Exception:
            pass

    def restore_window_size(self, after=None):
        """把选中的号窗口还原到标定时记录的基准尺寸（被手操拉大后一键复位）。"""
        targets = self.cfg.get("targets", {})
        base = targets.get("base_size")
        if not base or len(base) < 2:
            self.toast("请先标定一次，标定时会自动记录基准尺寸")
            return
        title = self.cfg.get("window_title", "梦幻西游")
        offset = self.cfg.get("window_offset", [0, 0])
        ok, total, actual = win_mod.restore_targets_size(title, offset, targets, base)
        if total == 0:
            self.toast(f"没找到/没选中目标窗口（标题含「{title}」），请先「选择窗口」")
            return
        w, h = int(base[0]), int(base[1])
        if ok == total:
            self.toast(f"已还原 {ok}/{total} 个号到 {w}×{h}")
        else:
            # 有号没还原成功——多半是游戏锁了分辨率档位，resize 被忽略
            self.toast(f"还原 {ok}/{total} 个号；部分窗口可能不支持自由缩放")
        self._game_connected = None   # 尺寸变了，强制下次 tick 刷新药丸
        if callable(after):
            try:
                after()
            except Exception:
                pass

    # ---- 全局急停轮询：鼠标甩到屏幕左上角 或 急停组合键 → 停止一切任务 ----
    def _poll_hotkey(self):
        # 同 _tick：重注册放 finally，急停轮询绝不能因单次异常而永久停摆（否则热键/甩角急停失效，
        # 任务失控时只能杀进程）。
        try:
            # ① 物理急停：鼠标甩到所选屏幕角（默认右上角，设置里可改/可关）。注意——默认 sendinput 后端走
            #    SendInput 底层注入，【不经过 pyautogui，没有内置 FAILSAFE】，故必须在这里用真实光标位置自己兜
            #    （覆盖所有后端）。仅在有任务跑时生效，避免空触发；任务停了 _any_running 转 False 不再重复触发。
            corner = self.cfg.get("failsafe_corner", DEFAULT_FAILSAFE)
            if corner != "off":
                try:
                    cx, cy = get_cursor()
                except Exception:
                    cx, cy = None, None
                if _in_failsafe_corner(cx, cy, corner) and self._any_running():
                    self._emergency_stop(f"鼠标甩到{FAILSAFE_CORNERS.get(corner, '角落')}")
            # ② 急停组合键（默认 Ctrl+Alt+F12）：所有修饰键+主键同时按下的瞬间触发一次。
            mods, key_vk = _parse_stop_hotkey(self.cfg.get("hotkey_stop", DEFAULT_STOP_HOTKEY))
            if key_vk is not None:
                down = all(_vk_down(m) for m in mods) and _vk_down(key_vk)
                if down and not self._hotkey_down:
                    self._emergency_stop()
                self._hotkey_down = down
            else:
                self._hotkey_down = False
        finally:
            self.after(60, self._poll_hotkey)

    def _emergency_stop(self, reason=None):
        """急停：停掉所有页面正在跑的后台任务，弹提示。reason 标明来源（甩角/热键）。"""
        tag = reason or f"[{self.cfg.get('hotkey_stop', DEFAULT_STOP_HOTKEY)}]"
        n = self.stop_all_tasks()
        if n:
            self.toast(f"{tag} 急停：已停止 {n} 个运行中的任务")
        else:
            self.toast(f"{tag} 急停（当前没有正在跑的任务）")

    def _any_running(self):
        """是否有任意后台任务在跑（供甩角失控急停判断，避免空触发）。含分类页内嵌子页。"""
        for page in self._iter_pages():
            for v in vars(page).values():
                if isinstance(v, TaskRunner) and v.is_running():
                    return True
        return False

    def stop_all_tasks(self):
        """停掉所有页面上任意正在运行的 TaskRunner（runner / runner_ob 等都覆盖到；含分类页内嵌子页）。
        返回停了几个。顺带取消各页「未启动的待办」（如日常的定时等待——急停也要让它停得住）。"""
        n = 0
        for page in self._iter_pages():
            if hasattr(page, "stop_pending") and callable(page.stop_pending):
                try:
                    page.stop_pending()
                except Exception:
                    pass
            for v in list(vars(page).values()):
                if isinstance(v, TaskRunner) and v.is_running():
                    try:
                        v.stop()
                        n += 1
                    except Exception:
                        pass
        return n

    def _on_close(self):
        self.stop_all_tasks()
        # 通知后台日志写线程收尾：刷完队列残余再关句柄（daemon 线程，join 设上限防极端磁盘卡死）
        try:
            self._log_writer_stop.set()
            if self._log_writer_thread.is_alive():
                self._log_writer_thread.join(timeout=2.0)
        except Exception:
            pass
        self.destroy()


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
