# -*- coding: utf-8 -*-
"""
任务运行上下文。把“窗口、鼠标、配置、日志、停止信号”打包传给任务，
任务只依赖这个 ctx，不直接碰 GUI，从而保证可在后台线程安全运行。
"""

import time
import threading
import datetime

from . import config as cfg_mod
from . import window as win_mod
from . import vision
from .config import CAPTURES_DEBUG_DIR
from .window import GameWindow
from .input import Mouse


class TaskContext:
    def __init__(self, cfg, log_fn=None, stop_event=None, window=None, label=None):
        self.cfg = cfg
        # 任务运行期共享态（仅内存）：同一 runner 内各子上下文共享，用于「本趟只做一次」类开关。
        self.runtime = {}
        # 按 config 设定「只认游戏进程的窗口」，避免把终端/编辑器等同名标题窗口当成游戏号去点击。
        win_mod.set_game_process(cfg.get("window_process", "MyGame_x64r.exe"))
        # 识别抓图前先确保前台（用户拍板）；多开嫌前台切换频繁可在配置里关掉回到「只抓不激活」。
        win_mod.set_grab_auto_activate(bool(cfg.get("grab_auto_activate", True)))
        # window 非空（多开派生子上下文）则绑定指定窗口；否则按标题建一个待 locate 的窗口。
        self.window = window or GameWindow(cfg.get("window_title", "梦幻西游"),
                                           cfg.get("window_offset", [0, 0]))
        self.mouse = Mouse(cfg.get("input_backend", "sendinput"),
                           cfg.get("humanize", {}))
        self._install_click_debug_hooks()
        # 键盘动作（按键/组合键）也在同一个拟人化输入对象上，导航/复位靠它发快捷键。
        self.keyboard = self.mouse
        self.hotkeys = cfg.get("hotkeys", {})   # 键名映射，任务用 ctx.send_hotkey(动作名) 发
        self.label = label                      # 多开时标识「号1/号2…」，单开为 None
        self._log_fn = log_fn or (lambda msg, level="info": None)
        # 把日志出口接给底层 vision：匹配失败留证（_save_match_diagnostic）在无 ctx 的底层触发，
        # 经此钩子也能进 GUI 日志面板，而不是只 print 到控制台。
        vision.set_diag_logger(self._log_fn)
        self.stop_event = stop_event or threading.Event()
        self._last_bag_check = 0.0              # 「自动整理背包」节流：上次检测背包满的时刻（每号独立）

    # ---- 日志：任务调用 ctx.log(...)，GUI 通过 log_fn 收 ----
    def log(self, msg, level="info"):
        # 点击调试截图不单独打一条日志，而是追加到紧随其后的点击日志行尾
        # （鼠标 click 钩子/点击辅助函数在点下时记下 pending，调用方接着 log 点击动作）。
        pending = getattr(self, "_pending_click_dbg", None)
        if pending:
            self._pending_click_dbg = []
            msg = f"{msg}{''.join(pending)}"
        if self.label:                          # 多开：给日志加「[号N] 」前缀，三个号共用一个面板也能分清
            msg = f"[{self.label}] {msg}"
        self._log_fn(msg, level)

    # ---- 多开：派生绑定指定窗口的子上下文（共享鼠标/日志/停止/配置）----
    def make_child(self, window, label):
        """基于本上下文派生一个绑定指定窗口的子上下文：
        共享日志出口、停止信号与配置，只是窗口与标签不同。"""
        child = TaskContext(self.cfg, log_fn=self._log_fn,
                            stop_event=self.stop_event, window=window, label=label)
        child.runtime = self.runtime            # 共享本趟运行态（如尺寸归一化 once 标记）
        return child

    def _debug_on(self):
        try:
            return bool((self.cfg or {}).get("debug_log", False))
        except Exception:
            return False

    def _next_click_dbg_name(self, kind):
        rt = self.runtime if isinstance(self.runtime, dict) else {}
        rt["click_dbg_seq"] = int(rt.get("click_dbg_seq", 0)) + 1
        seq = rt["click_dbg_seq"]
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        return f"click_{kind}_{ts}_{seq:06d}.png"

    def _next_dbg_name(self, tag):
        rt = self.runtime if isinstance(self.runtime, dict) else {}
        rt["dbg_seq"] = int(rt.get("dbg_seq", 0)) + 1
        seq = rt["dbg_seq"]
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        return f"dbg_{tag}_{ts}_{seq:06d}.png"

    def debug_snapshot(self, tag, scene=None, rect=None, note="", card_xy=None,
                       hits=None, tpl_wh=None, col_x0=None, col_x1=None,
                       click_kind=None, filename=None, row_y0=None, row_y1=None,
                       ocr_x0=None, ocr_x1=None, ocr_y0=None, ocr_y1=None,
                       defer_log=False):
        """统一非点击/点击调试截图入口。返回 (ok, filename_or_None)。"""
        if not self._debug_on():
            return False, None
        try:
            r = rect if rect is not None else self.window.rect()
            if r is None:
                return False, None
            sc = scene if scene is not None else self.window.grab_screen(r)
            if sc is None:
                return False, None
            fname = filename or self._next_dbg_name(tag)
            ok = vision.save_debug_image(
                sc,
                str(CAPTURES_DEBUG_DIR / fname),
                col_x0=col_x0,
                col_x1=col_x1,
                row_y0=row_y0,
                row_y1=row_y1,
                ocr_x0=ocr_x0,
                ocr_x1=ocr_x1,
                ocr_y0=ocr_y0,
                ocr_y1=ocr_y1,
                card_xy=card_xy,
                hits=hits,
                tpl_wh=tpl_wh,
                note=note,
                click_kind=click_kind,
            )
            if ok:
                day = datetime.datetime.now().strftime("%Y-%m-%d")
                line = f"[调试] 已存诊断截图 captures_debug/{day}/{fname}"
                if defer_log:
                    self._pending_click_dbg = list(getattr(self, "_pending_click_dbg", []) or []) + [line]
                else:
                    self.log(line, level="debug")
            return ok, fname
        except Exception:
            return False, None

    def debug_click_snapshot(self, kind, x, y, scene=None, rect=None, note="", hits=None, tpl_wh=None):
        """统一点击调试截图入口：单击/双击/右击都走这里，颜色与命名统一。返回是否已存图。"""
        if not self._debug_on():
            return False
        try:
            r = rect if rect is not None else self.window.rect()
            if r is None:
                return False
            sc = scene if scene is not None else self.window.grab_screen(r)
            if sc is None:
                return False
            local = None
            if x is not None and y is not None:
                local = (int(x - r[0]), int(y - r[1]))
            fname = self._next_click_dbg_name(kind)
            tip = note or (f"click:{kind} screen=({int(x)},{int(y)}) local=({local[0]},{local[1]})"
                           if local is not None else f"click:{kind} (no-hit)")
            ok, _ = self.debug_snapshot(
                f"click_{kind}",
                scene=sc,
                rect=r,
                note=tip,
                card_xy=local,
                hits=hits,
                tpl_wh=tpl_wh,
                click_kind=kind,
                filename=fname,
                defer_log=True,
            )
            return bool(ok)
        except Exception:
            return False

    def _install_click_debug_hooks(self):
        """给鼠标 click/double_click/right_click 加统一调试截图钩子。"""
        m = self.mouse
        if getattr(m, "_dbg_click_wrapped", False):
            return

        _orig_click = m.click
        _orig_double = m.double_click
        _orig_right = m.right_click

        def _wrapped_click(x, y, *args, **kwargs):
            # 调用方自行存过诊断图时置 _click_dbg_skip，避免同一次点击存两张。
            if not getattr(self, "_click_dbg_skip", False):
                self.debug_click_snapshot("left", x, y)
            return _orig_click(x, y, *args, **kwargs)

        def _wrapped_double(x, y, *args, **kwargs):
            self.debug_click_snapshot("double", x, y)
            return _orig_double(x, y, *args, **kwargs)

        def _wrapped_right(x, y, *args, **kwargs):
            self.debug_click_snapshot("right", x, y)
            return _orig_right(x, y, *args, **kwargs)

        m.click = _wrapped_click
        m.double_click = _wrapped_double
        m.right_click = _wrapped_right
        m._dbg_click_wrapped = True

    # ---- 基础特性：按 targets 配置选出要操作的窗口列表 ----
    def select_windows(self, targets=None):
        """单开→[选中的那个窗口]；多开→[选中的多个窗口]；找不到返回 []。

        targets 不传=用全局 cfg["targets"]；传入自定义 targets 块（如抢关注专用
        tasks.sniper.targets）时按那份选择解析，不改动全局选择。"""
        if targets is None:
            targets = self.cfg.get("targets", {})
        return win_mod.resolve_targets(self.cfg.get("window_title", "梦幻西游"),
                                       self.cfg.get("window_offset", [0, 0]),
                                       targets)

    # ---- 基础特性：取「大检测区」的屏幕矩形（整窗检测核心）----
    def detection_rect(self, region):
        """region 为空 → 用整个窗口当检测区（返回窗口屏幕矩形）；
        否则按窗口内 [x,y,w,h] 换算成屏幕绝对矩形。窗口未定位返回 None。"""
        if region:
            return self.window.region_to_screen_rect(region)
        return self.window.rect()

    # ---- 停止控制 ----
    def should_stop(self):
        return self.stop_event.is_set()

    def stop(self):
        self.stop_event.set()

    # ---- 便捷：按动作名发配置里的快捷键（如 send_hotkey("open_bag")）----
    def send_hotkey(self, action):
        """查 cfg.hotkeys[action] 得到键名列表（如 ["alt","e"]）并发出。
        返回是否成功（动作未配置或键名为空则返回 False，调用方可降级为点坐标）。"""
        keys = self.hotkeys.get(action)
        if not keys:
            return False
        return self.keyboard.send_hotkey(keys)

    # ---- 便捷：取本任务的配置块 ----
    def task_cfg(self, task_name):
        return cfg_mod.task_config(self.cfg, task_name)

    # ---- 整理背包 / 自动整理背包 ----
    # · 旧结构链交接点「自动整理背包」：daily._organize_between 调用 maybe_auto_organize()
    #   （受 auto_organize 开关 + 节流门控，检测到背包满图标才整理）；
    # · 新结构链显式「整理背包」步骤：daily._run_organize_step 调用
    #   maybe_auto_organize(force=True, stall_sell_max_attempts=日常步骤自己的值)
    #   （不检测背包满、不看不节流，走到该步就直接整理；摆摊尝试次数与工具→整理背包页隔离）。
    def maybe_auto_organize(self, force=False, stall_sell_max_attempts=None):
        """整理背包。两种模式：

        - force=False：旧版「自动整理背包」（任务交接处触发）——要开 tasks.organize_bag.auto_organize，
          按节流间隔触发；先检测「背包满图标」(bag_full_icon)，命中（背包已满）才整理，没满只打调试日志跳过。
        - force=True：日常流程里的「整理背包」步骤——无视开关与节流，也不检测背包是否已满，直接整理。
        stall_sell_max_attempts 非 None 时仅覆盖本次传入 InventoryOrganizer 的
        loop.stall_sell_max_attempts（日常整理步骤用自己的值），不改写 tasks.organize_bag 配置；
        None 时沿用 tasks.organize_bag.loop.stall_sell_max_attempts（工具页/旧版自动整理）。
        窗口未定位时跳过；未标定可整理物品等由 InventoryOrganizer 内部提示并跳过。"""
        ob = self.task_cfg("organize_bag")
        if not force and not ob.get("auto_organize"):
            self.log("自动整理·跳过：开关未开", level="debug")
            return
        loop = ob.get("loop", {}) or {}
        interval = loop.get("auto_check_interval_sec", 20)
        now = time.time()
        if not force:
            if now - self._last_bag_check < interval:
                self.log(f"自动整理·节流：距上次 {now - self._last_bag_check:.0f}s < {interval}s", level="debug")
                return
            self._last_bag_check = now
        rect = self.window.rect()
        if rect is None:
            self.log("自动整理·跳过：窗口未定位", level="debug")
            return
        if force:
            self.log("整理背包：不检测背包满，直接整理。", level="hit")
        else:
            tpl_path = (ob.get("templates", {}) or {}).get("bag_full_icon")
            tpl = vision.load_template(tpl_path) if tpl_path else None
            if tpl is None:
                self.log("自动整理·跳过：未标定「背包满图标」模板", level="debug")
                return
            scene = self.window.grab_screen(rect)
            if scene is None:
                self.log("自动整理·跳过：抓屏失败", level="debug")
                return
            threshold = cfg_mod.match_threshold(self.cfg)   # 全局唯一识别阈值
            if vision.match(scene, tpl, threshold) is None:
                score, pos = vision.best_score(scene, tpl)
                self.log(f"自动整理·未满（best={score:.3f}，阈值={threshold}，位置={pos}），跳过整理。",
                         level="debug")
                return
            self.log("检测到背包已满 → 自动整理背包。", level="hit")
        try:
            self.window.activate()       # 整理要点击，先确保在前台（单开 rotation 不会 activate）
        except Exception:
            pass
        from .inventory import InventoryOrganizer   # 延迟导入，避免 core 内循环依赖
        if stall_sell_max_attempts is not None:
            # 只覆盖本次运行副本的 loop 值，绝不回写 self.cfg / tasks.organize_bag。
            try:
                attempts = int(float(stall_sell_max_attempts))
            except (TypeError, ValueError):
                attempts = 0
            ob = dict(ob)
            loop_copy = dict(loop)
            loop_copy["stall_sell_max_attempts"] = attempts
            ob["loop"] = loop_copy
        try:
            InventoryOrganizer(self, ob, dry_run=False).organize()
        except Exception as e:
            self.log(f"自动整理背包异常：{e}", level="error")
        self._last_bag_check = time.time()   # 整理耗时较久，以结束时刻重新计节流
