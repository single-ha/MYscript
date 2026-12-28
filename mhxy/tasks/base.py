# -*- coding: utf-8 -*-
"""
任务基类与注册表。

约定：每个任务继承 Task，实现 _run(ctx)（run 由基类统一：先确保目标窗口回到主界面，再进 _run；
若任务启动需要非主界面状态，覆盖 ENSURE_MAIN_ON_START=False 跳过那步），并在 _run 的循环里频繁检查
ctx.should_stop()。任务通过 ctx.log() 输出日志、ctx.window/ctx.mouse 操作游戏，绝不直接引用 GUI。

Task 基类还提供一组「与玩法无关」的纯工具方法（可被停止的等待、帧差判静止、点区域、
存截图、抖动、管理员检测），供所有任务复用，避免每个任务各抄一份。
"""

import time
import ctypes
import datetime
import random
import re

import numpy as np

from ..core import vision
from ..core import window as win_mod
from ..core import rotation
from ..core import recorder
from ..core import scan
from ..core import ocr as ocr_mod
from ..core.config import (CAPTURES_DIR, ACTIVITY_UI_TPL_KEY, DAILY_ACTIVITY_TAB_TPL_KEY,
                          GG_NEXT_TPL_KEY, BUY_BUTTON_TPL_KEY, MARKET_UI_TPL_KEY,
                          HPMP_POPUP_TPL_KEY, HPMP_SHOP_FLAG_TPL_KEY,
                          HP_POTION_TPL_KEY,
                          HPMP_POTION_TPL_KEYS, JOIN_BUTTON_TPL_KEY, match_threshold)

_REGISTRY = {}

# 活动列表「参加」按钮 OCR 兜底默认参数（可被 loop.join_ocr_min_conf / join_ocr_x_range 覆盖）：
# 只认卡片所属列右侧按钮区（列宽 0.72~1.0），避开左侧状态文字（如「活跃0/20」右缘约在 0.70）与
# 卡片标题，再按卡片几何裁固定窄横条直接送 rec 模型精确匹配「参加」二字。
JOIN_OCR_KEYWORD = "参加"
JOIN_OCR_MIN_CONF = 0.6
JOIN_OCR_X_RANGE = (0.72, 1.0)
JOIN_OCR_WARN_COOLDOWN = 20.0
# OCR 兜底只裁卡片中心附近一条固定窄横条直接送 rec 模型（跳过 Otsu/切行/连通域）：
# 行带含大片卡片浅色背景（上排卡片还会带上邻排横幅），二值化偶发把亮背景/按钮面当整块前景切歪。
# 按卡片几何直接裁条，背景亮度/颜色怎么变都不影响识别。实测「参加」按钮在卡片中下部：
# 中心下移 0.12×卡高、半高 0.28×卡高（86 卡高时约 48px 高）4 个真实场景置信度均 0.99+，
# 且能兼容各任务 entry 模板改为框左侧图标后的纵向偏移。未标卡片回退 dy=10、half=24。
JOIN_OCR_BAND_DY_FRAC = 0.12
JOIN_OCR_BAND_HALF_FRAC = 0.28
JOIN_OCR_BAND_DY_FALLBACK = 10.0
JOIN_OCR_BAND_HALF_FALLBACK = 24.0


def register(cls):
    """类装饰器：把任务登记进注册表。"""
    _REGISTRY[cls.name] = cls
    return cls


def get_task(name):
    return _REGISTRY.get(name)


def all_tasks():
    """按注册顺序返回任务类列表。"""
    return list(_REGISTRY.values())


def dungeon_tasks():
    """按注册顺序返回所有「副本」任务类（is_dungeon=True）。
    刷副本页据此自动列出可选副本——新增副本只需在任务类上标 is_dungeon=True 即自动出现，
    GUI 不用改。以后做「连续刷多个副本」时也以此为候选清单。"""
    return [c for c in _REGISTRY.values() if getattr(c, "is_dungeon", False)]


_DUN_RE = re.compile(r"dt_(\d+)_([a-z]+?)(\d*)$")


def _dun_sort_key(name):
    """副本名解析成 (等级, 序号)：60 普通1 < 60 普通2 < 70 普通1；解析失败垫底。"""
    m = _DUN_RE.match(name)
    if not m:
        return (0, 0)
    return (int(m.group(1)), int(m.group(3) or 0))


def dungeon_cats():
    """副本标签区顺序（侠士本 → 普通本），与游戏画面分区一致。"""
    return ["xiashi", "common"]


def dungeon_display_layout():
    """副本统一展示基准：按类别分组的名字列表（类内等级低→高）。
    GUI 勾选区、进副本点「进入」的序号都以它为唯一基准——各副本长得像/「进入」按钮长得一样，
    必须靠「该副本在其标签区展示顺序里的第几个」来定位，两处不一致就会进错本。"""
    layout = {}
    for t in dungeon_tasks():
        layout.setdefault(getattr(t, "cat", "common"), []).append(t.name)
    for names in layout.values():
        names.sort(key=_dun_sort_key)
    return layout


def dungeon_cat_order():
    """副本类别的展示顺序：游戏画面分区顺序（侠士本→普通本）在前，将来新增的类别接后面。"""
    layout = dungeon_display_layout()
    known = dungeon_cats()
    return known + [c for c in layout if c not in known]


def dungeon_display_names():
    """全部副本的**展示顺序**扁平列表（侠士本在前，类内等级低→高）。

    唯一顺序基准，GUI 勾选区排列、运行时「刷哪些/按什么顺序刷」、进副本点第几个「进入」
    三处都以它为准——三处不一致就会进错本。
    勾选框只决定「刷不刷」，**不决定顺序**：运行时按本列表过滤勾选结果，所以 config 里
    `tasks.dungeon.selected` 的存放顺序无关紧要（历史遗留/手改的乱序也不会影响跑的顺序）。"""
    layout = dungeon_display_layout()
    return [n for cat in dungeon_cat_order() for n in layout[cat]]


def enter_target_for(name):
    """某副本进本时应点的「同标签区第几个」进入 → {cat, pos}；未收录返回 None。
    由日常/单跑引擎在开跑某副本前写入 tasks.dungeon.enter_target，dungeon_base._click_enter_multi 读取。"""
    for cat, names in dungeon_display_layout().items():
        if name in names:
            return {"cat": cat, "pos": names.index(name)}
    return None


class Task:
    name = "base"          # 唯一标识（英文，作为 config.tasks 的键）
    title = "基础任务"      # 界面显示名
    description = ""        # 一句话说明
    is_dungeon = False      # True=可在「刷副本」页被当作一个副本选中运行（见 dungeon_tasks）
    # True=支持「日常·多开每窗口独立链」：实现 make_chain_driver(wctx) 暴露
    #   「每窗口一份 record + 单步推进函数」，与本任务自己的 run()/轮转共用同一套状态机。
    #   需跨窗口协作的任务（如组队副本）保持 False，由日常当「集体屏障」处理。
    CHAINS_PER_WINDOW = False
    # True=在「日常·多开」里该任务按【逐号顺序执行】：一个号把它从头到尾做完
    # （record done）才轮到下一个号做，不做跨号轮转——配合 daily 的 _drive_chain_until_yield(blocking=True)。
    #   适合「短而快、频繁切号反而低效/凌乱」的任务（三界奇缘/趣味鉴赏/刮刮乐）；
    #   只影响日常的链推进，任务自己单独跑的行为不变（见各任务 _run）。
    CHAIN_SEQUENTIAL = False
    # True=开跑前先把目标窗口带回主界面（run() 入口统一做；找不到主界面只打日志不拦任务）。
    #   特殊任务（如拓印单跑需拓印临摹界面已在前台）覆盖为 False，启动时绝不 ESC 关它。
    ENSURE_MAIN_ON_START = True
    # True=挂起弹窗守卫（_defuse_popup 直接跳过）：任务的主画面本身就是「带×的弹窗式界面」
    #   （如抢关注停在商城/摆摊，右上角就有「×」），守卫会把界面自带的×误当弹窗点掉。该类任务置 True。
    POPUP_GUARD_OFF = False
    # True=本任务作为「叶子任务」参与自动录屏（config.record_screen 开时在 run() 里按任务名各录一个视频）。
    #   日常编排器 DailyTask 覆盖为 False——它本身只是串联各子任务，不该再录一个把整条龙包进去的大文件
    #   （日常的每个子任务各自录）。日常链里绕过 run() 的单步任务由 daily._begin_step/_end_step 单独接线。
    RECORD_RUN = True

    # 标定向导（calibrate_dialog）按此 spec 驱动渲染。子类覆盖：
    #   {"regions":  [(key, 显示名, 说明), ...],     # 框选区域，写入 tc["regions"][key]
    #    "templates":[(key, 显示名, 说明), ...],     # 框选裁图存模板，写入 tc["templates"][key]
    #    "watchlist": bool}                          # 是否显示「装备清单」卡片（抢关注专用）
    CALIBRATION = {"regions": [], "templates": [], "watchlist": False}

    def run(self, ctx):
        """任务入口（子类不要覆盖它）：开跑前先把目标窗口带回主界面（ENSURE_MAIN_ON_START=False 除外），
        再进 self._run(ctx) 干正事。子类实现 _run 而不是 run。

        录屏（config.record_screen 开且本类 RECORD_RUN）：按 self.name 引用计数录一个视频，
        多窗口/重复进入同一任务只录一路（见 core.recorder）；编排器 DailyTask 置 RECORD_RUN=False 跳过。"""
        recording = False
        if self.RECORD_RUN:
            try:
                recording = recorder.acquire(ctx.cfg, self.name, self.title)
                if recording:
                    rec_path = recorder.current_path(self.name)
                    extra = f" → {rec_path}" if rec_path else ""
                    ctx.log(f"录屏开启：{self.title}（整个屏幕{extra}）", level="info")
            except Exception as e:
                ctx.log(f"录屏启动异常（已忽略，继续任务）：{e}", level="warn")
        try:
            # 开局后台预热 OCR（识别引擎 + 检测兜底引擎）：所有任务共用，避免运行到中途
            # 首次调用 OCR 时才同步加载模型（冷启动可达数秒），卡住同一拍的小闹钟/读价/点击。
            ocr_mod.preload_async()
            ocr_mod.preload_det_async()
            # 显式红/蓝补充检查（所有已选窗口）：放在「确保主界面」之前，
            # 避免红/蓝不足弹窗被回主界面的 Esc/右键误关；任务正常完成后（未急停）再查一次。
            self._poll_hpmp_all_windows(ctx, reason="任务开始前", force=True)
            if self.ENSURE_MAIN_ON_START:
                try:
                    self._ensure_main_screen(ctx)
                except Exception as e:
                    ctx.log(f"启动前确保主界面异常（已忽略，继续）：{e}", level="warn")
            try:
                result = self._run(ctx)
            finally:
                if not ctx.should_stop():
                    try:
                        self._poll_hpmp_all_windows(ctx, reason="任务完成后", force=True)
                    except Exception as e:
                        ctx.log(f"任务结束后红/蓝补充检查异常（已忽略）：{e}", level="warn")
            return result
        finally:
            if recording:
                try:
                    rec_path = recorder.current_path(self.name)
                    recorder.release(self.name)
                    extra = f" → {rec_path}" if rec_path else ""
                    ctx.log(f"录屏结束：{self.title}{extra}", level="info")
                except Exception:
                    pass

    def _run(self, ctx):
        """任务主体。会在后台线程里执行；需自行在循环中检查 ctx.should_stop()。"""
        raise NotImplementedError

    def _ensure_main_screen(self, ctx):
        """启动前把选中/已绑定的目标窗口带回主界面：已绑定直接用；没绑定先选一个（_acquire_target_window），
        切前台后走 ui_state.back_to_main_screen 逐层 ESC 关面板直到主界面。失败只打日志，不拦任务。"""
        from ..ui import ui_state
        if ctx.window.rect() is None and not self._acquire_target_window(ctx):
            ctx.log("启动前没有可用窗口，先不确保主界面，任务自行处理。", level="warn")
            return
        if not ctx.window.activate():
            ctx.log("启动前切前台失败，本次跳过确保主界面（任务流程仍继续）。", level="warn")
            return
        self._interruptible_sleep(ctx, self._jitter(0.3, ctx))
        st = ui_state.back_to_main_screen(ctx.cfg, ctx.window)
        if st is True:
            # 副本内也有商城图标：单凭 shop_icon 会把副本内误判成主界面（见 2026-12-26 60普通1 号3 日志）。
            # 认出副本内标识时不再报「已确认在主界面」，改为告警 + 留证截图，按任务原流程继续。
            in_dungeon = None
            try:
                in_dungeon = ui_state.is_in_dungeon(ctx.cfg, ctx.window)
            except Exception:
                in_dungeon = None
            if in_dungeon is True:
                try:
                    rect = ctx.window.rect()
                    scene = ctx.window.grab_screen(rect) if rect is not None else None
                    if scene is not None:
                        self._save_capture(ctx, scene, "main_screen_in_dungeon")
                except Exception:
                    pass
                ctx.log("识别到副本内标识：当前仍在副本内（副本内也有商城图标，不能据此判主界面），"
                        "未确认回到主界面，按任务原流程继续。", level="warn")
                return
            # 调试开关开时留一张「已确认主界面」现场截图，路径追加到本行日志尾
            if self._debug_on(ctx):
                try:
                    rect = ctx.window.rect()
                    scene = ctx.window.grab_screen(rect) if rect is not None else None
                    if scene is not None:
                        ctx.debug_snapshot(
                            "main_screen_ok", scene=scene, rect=rect,
                            note="main_screen_confirmed", defer_log=True,
                        )
                except Exception:
                    pass
            ctx.log("已确认在主界面，开跑。", level="info")
        elif st is None:
            ctx.log("无法判断主界面（大概率没标定「商城图标」）——可在「任务配置」页「全局共享标定」卡补标，本次照旧开跑。",
                    level="warn")
        else:
            # 回不去：存一张现场截图，方便核对到底是「面板真没关掉」还是「其实已主界面但商城图标没认到」。
            rect = ctx.window.rect()
            scene = ctx.window.grab_screen(rect) if rect is not None else None
            cap = self._save_capture(ctx, scene, "main_screen_fail") if scene is not None else None
            ctx.log(f"未能回到主界面（面板没关掉或商城图标没认到），截图 {cap} 供核对，按任务原流程继续。",
                    level="warn")

    def preflight(self, ctx):
        """启动前自检。返回 (ok: bool, problems: list[str])。默认通过。"""
        return True, []

    # ------------------------------------------------------------------
    # 与玩法无关的共享工具（抢关注/刷副本等都用）
    # ------------------------------------------------------------------
    def _is_admin(self):
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return True  # 非 Windows 或查询失败时不打扰

    @staticmethod
    def _window_no(w, fallback):
        """窗口的真实号数（1 起）：优先用全局序号（单开选了号2→报'号2'），拿不到退回 fallback+1。
        标签统一入口，避免日志里把选中列表当号数。"""
        return win_mod.global_no(w, fallback)

    def _acquire_target_window(self, ctx):
        """基础特性：把 ctx.window 指向「选择窗口」里选中的目标窗口，并保持有效。

        - 已绑定且窗口仍有效 → 直接返回 True（快路径，不重复枚举）。
        - 否则按 targets 配置重新选择并绑定（单开=选中那个号；多开暂取第一个，
          多号顺序跑后续支持）。找不到任何目标窗口返回 False。

        供有状态任务（运镖/宝图）替代原来每轮 `ctx.window.locate()`（那会自动选最大、
        无法指定号），让它们也走「选择窗口」这条基础路径。"""
        if ctx.window.rect() is not None:
            return True
        wins = ctx.select_windows()
        if not wins:
            return False
        ctx.window = wins[0]
        return ctx.window.rect() is not None

    def _jitter(self, base, ctx):
        r = ctx.cfg.get("humanize", {}).get("interval_jitter", 0.4)
        return max(0.05, base * (1 + random.uniform(-r, r)))

    def _jitter_at_least(self, base, ctx):
        """同 _jitter，但**只往上抖、绝不低于 base**（结果落在 base ~ base*(1+r)）。

        用于「必须至少等这么久」的场景：_jitter 是 ±r 对称抖动，基准 1s 可能被压到 0.6s，
        而这类等待的基准本身就是「游戏需要落定的最小时间」（如鉴赏点完心形图案要停 1s 再点下一个），
        抖短了就不是基准想要的效果了。仍保留向上的随机性，不破坏拟人化。
        """
        r = ctx.cfg.get("humanize", {}).get("interval_jitter", 0.4)
        return max(0.05, base, base * (1 + random.uniform(-r, r)))

    # ------------------------------------------------------------------
    # 识别到要点击的模板 → 立即点击（已去掉原先 0.5~1.5s 的点击前停顿）
    # ------------------------------------------------------------------
    def click_after_hit(self, ctx, x, y, mouse=None, speed=None, delay=None,
                        scene=None, rect=None):
        """识别命中后立即点击（已去掉点击前 0.5~1.5s 停顿；delay 仅保留兼容旧调用，不再生效）。
        急停后不再发出点击；mouse 用来点别的窗口（如轮询队员窗时的 wctx.mouse）。

        scene/rect（可选）：识别命中时的场景帧及其屏幕矩形（两者配套）。
        调试点击截图用命中帧（没传则现场抓一帧），保证诊断图与识别命中的业务日志对应同一目标。"""
        if ctx.should_stop():
            return
        m = mouse or ctx.mouse
        dbg_fn = getattr(ctx, "debug_click_snapshot", None)
        dbg_on = getattr(ctx, "_debug_on", None)
        if dbg_fn is not None and callable(dbg_on) and m is getattr(ctx, "mouse", None):
            try:
                on = bool(dbg_on())
            except Exception:
                on = False
            if on:
                r = rect
                if r is None:
                    try:
                        r = ctx.window.rect()
                    except Exception:
                        r = None
                sc = scene
                if sc is None and r is not None:
                    try:
                        sc = ctx.window.grab_screen(r)
                    except Exception:
                        sc = None
                if sc is not None and r is not None:
                    saved = dbg_fn("left", x, y, scene=sc, rect=r)
                    if saved:
                        prev_skip = getattr(ctx, "_click_dbg_skip", False)
                        ctx._click_dbg_skip = True
                        try:
                            m.click(x, y, speed=speed)
                        finally:
                            ctx._click_dbg_skip = prev_skip
                        return
        m.click(x, y, speed=speed)

    def _wait_activity_ui(self, ctx, threshold, timeout=3.0, rect_region=None):
        """确认「活动」界面已真正打开：发完 open_activity 快捷键后等共享模板 activity_ui_flag 出现。
        等待与日志都在本函数内完成，调用方无需再自行等待：

        - 已标定 activity_ui_flag：最多等 timeout*3 秒，识别到打印「活动界面已就绪」即继续；超时打印日志后继续。
        - 未标定 activity_ui_flag：固定等 timeout 秒后继续，并打印日志。

        activity_ui_flag 是「任务配置」页「全局共享标定」卡里的可选共享模板（tasks.shared.templates）：
        选中「活动」界面后独有的画面元素（面板标题/顶栏等），能区分「活动真的弹好了」和「还在主界面/别的面板」。
        之所以要这一步：open_activity 快捷键发出后界面可能有延迟、或被公告弹窗挡着，此时直接开始滚轮翻找
        就是在空画面上白翻，还可能误点。
        """
        shared = ((ctx.cfg or {}).get("tasks", {}) or {}).get("shared", {}) or {}
        tpl_path = ((shared.get("templates") or {}).get(ACTIVITY_UI_TPL_KEY))
        tpl = vision.load_template(tpl_path) if tpl_path else None
        try:
            base_sec = float(timeout if timeout is not None else 3.0)
        except (TypeError, ValueError):
            base_sec = 3.0
        base_sec = max(0.1, base_sec)
        if tpl is None:
            ctx.log(f"_wait_activity_ui 未标定,按固定时长({base_sec:g}秒)继续", level="warn")
            self._interruptible_sleep(ctx, base_sec)
            return
        region = rect_region
        deadline = time.time() + base_sec * 3
        while time.time() < deadline:
            if ctx.should_stop():
                return
            rect = ctx.window.region_to_screen_rect(region) if region else ctx.window.rect()
            scene = ctx.window.grab_screen(rect) if rect is not None else None
            if scene is not None and vision.match(scene, tpl, threshold, template_name=ACTIVITY_UI_TPL_KEY, task_name=self.name, window_rect=rect) is not None:
                ctx.log("活动界面已就绪")
                return
            self._interruptible_sleep(ctx, self._jitter(0.2, ctx))
        ctx.log(f"已打开活动，等活动界面就绪超时({base_sec * 3:g}秒)继续执行任务", level="warn")

    def _click_daily_activity_tab(self, ctx, threshold):
        """点击「日常活动」标签页。未标定/匹配失败静默跳过。"""
        shared = ((ctx.cfg or {}).get("tasks", {}) or {}).get("shared", {}) or {}
        tpl_path = ((shared.get("templates") or {}).get(DAILY_ACTIVITY_TAB_TPL_KEY))
        tpl = vision.load_template(tpl_path) if tpl_path else None
        if tpl is None:
            return False  # 未标定，静默跳过
        rect = ctx.window.rect()
        if rect is None:
            return False
        deadline = time.time() + 3.0  # 找标签最多等 3s
        while time.time() < deadline:
            if ctx.should_stop():
                return False
            scene = ctx.window.grab_screen(rect)
            if scene is not None:
                hit = vision.match(scene, tpl, threshold, template_name="daily_activity_tab", task_name=self.name, window_rect=rect)
                if hit is not None:
                    cx, cy = hit[0], hit[1]
                    self.click_after_hit(ctx, rect[0] + cx, rect[1] + cy)
                    ctx.log("点击「日常活动」标签", level="info")
                    self._interruptible_sleep(ctx, 0.5)  # 固定等待 0.5s 列表刷新
                    return True
            self._interruptible_sleep(ctx, 0.2)
        return False  # 超时，静默跳过

    def _interruptible_sleep(self, ctx, seconds):
        """可被停止打断的等待。等待期间顺带跑全窗口红/蓝补充显式检查（全局节流）与弹窗守卫（节流）。"""
        end = time.time() + seconds
        while time.time() < end:
            if ctx.should_stop():
                return
            self._poll_hpmp_all_windows(ctx, reason="等待期")
            if ctx.should_stop():
                return
            if end - time.time() >= 0.25:
                self._defuse_popup(ctx)
            time.sleep(min(0.05, max(0.0, end - time.time())))

    def _defuse_popup(self, ctx):
        """弹窗守卫：任务等待期自动点掉挡画面的活动/公告类弹窗。

        挂在 _interruptible_sleep 里节流调用（popup_guard.interval_sec 内最多扫一次）。仅在
        「可选共享模板 popup_close 已标定」+「总开关 popup_guard.enabled 开」+「目标窗口确在前台」三者
        同时满足才动手——未标/关闭/后台号一律静默（多开轮转绝不在后台号瞎点，见 window.is_foreground）。
        命中「×」就拟人点掉；同一弹窗累计连点 max_clicks 次仍未消失 → 升级按 Esc 兜底（esc_fallback 开关，
        Esc 也封顶 max_esc 次），仍不消失则告警一次并放弃，避免在同一个弹窗上死循环。
        拓印临摹这类「看似弹窗实为正常界面、不应按关闭钮」的场合，置 self._trace_active=True 挂起守卫。"""
        # 临时挂起（拓印临摹期间）
        if getattr(self, "_trace_active", False):
            return
        # 任务画面本身是「带×的弹窗式界面」时整个挂起（见 POPUP_GUARD_OFF 类属性）。
        if getattr(self, "POPUP_GUARD_OFF", False):
            return
        # 红/蓝不足「补充」弹窗（确定→购买→关商城→开背包找药双击→关背包）优先处理：它是有序多步流程，
        # 处理期间直接返回，免得下面的「点×」守卫把补充弹窗/购买窗口当普通公告弹窗关掉。
        # 全窗口显式检查见 _poll_hpmp_all_windows（任务起止/等待期/日常边界/抓鬼脱战）；这里再兜底当前前台窗，
        # 防止显式检查节流期间普通关窗守卫误点补充弹窗或购买窗口。
        if self._handle_hpmp_purchase(ctx):
            return
        cfg = ctx.cfg or {}
        pg = cfg.get("popup_guard") or {}
        if not pg.get("enabled", True):
            return
        window = ctx.window
        if window is None or window.rect() is None:
            return
        now = time.time()
        settle = float(pg.get("click_settle_sec", 0.6))
        if now - getattr(self, "_popup_last_action", 0.0) < settle:
            return
        if now - getattr(self, "_popup_last_scan", 0.0) < float(pg.get("interval_sec", 2.0)):
            return
        self._popup_last_scan = now
        if not window.is_foreground():
            return
        from ..ui import ui_state
        point = ui_state.find_popup_close(cfg, window)
        if point is None:
            self._popup_episode = {}
            return
        ep = getattr(self, "_popup_episode", None) or {}
        if not ep:
            ep = {"clicks": 0, "esc": 0}
            self._popup_episode = ep
        max_clicks = int(pg.get("max_clicks", 3))
        if ep["clicks"] < max_clicks:
            ep["clicks"] += 1
            ctx.mouse.human_move(point[0], point[1])
            ctx.mouse.click(point[0], point[1])
            self._popup_last_action = now
            ctx.log(f"弹窗守卫：发现弹窗「×」→ 点击关闭（第 {ep['clicks']}/{max_clicks} 次）。", level="hit")
            return
        if pg.get("esc_fallback", True) and ep["esc"] < int(pg.get("max_esc", 2)):
            ep["esc"] += 1
            ctx.mouse.press_key("esc")
            self._popup_last_action = now
            ctx.log(f"弹窗守卫：「×」点不掉 → 按 Esc 兜底（第 {ep['esc']}/{pg.get('max_esc', 2)} 次）。",
                    level="warn")
            return
        if not ep.get("warned"):
            ep["warned"] = True
            scene = ctx.window.grab_screen(window.rect()) if window.rect() else None
            cap = self._save_capture(ctx, scene, "popup_stuck") if scene is not None else None
            ctx.log(f"弹窗守卫：同一弹窗「×」+Esc 都关不掉，已放弃（截图 {cap} 供核对，任务照常继续）。",
                    level="warn")

    # ------------------------------------------------------------------
    # 红/蓝不足「补充」弹窗：确定 → 购买 → 关商城 → 开背包找红/蓝药双击 → 关背包（全任务共用）
    #   user 2026-11-24 改：点「购买」后不再点购买窗里的「使用」，改为关掉商城、开背包在背包列表区
    #   翻找药水图标（hp_potion 红药 / mp_potion 蓝药），各双击一瓶，找不到的那种跳过，最后关背包。
    # ------------------------------------------------------------------
    def _hpmp_guard_info(self, ctx):
        """校验红/蓝补充守卫的启用条件并加载所需模板（被动守卫与显式全窗口检查共用）。

        返回 None=未启用/标定不齐（静默跳过）；否则返回 dict:
          hg, cfg, threshold, stpl, popup_tpl, shop_flag_tpl, gg_next_tpl, buy_tpl,
          popup_ok, shop_flag_ok。
        启用条件：hpmp_guard.enabled 开 + buy_button 可加载 + 红/蓝药水至少一个可加载 +
        hpmp_popup / hpmp_shop_flag 至少一个专属标识可加载（绝不只凭通用按钮触发）。"""
        cfg = getattr(ctx, "cfg", None) or {}
        hg = cfg.get("hpmp_guard") or {}
        if not hg.get("enabled", True):
            return None
        shared = (cfg.get("tasks", {}) or {}).get("shared", {}) or {}
        stpl = shared.get("templates") or {}

        def _load(key):
            path = stpl.get(key)
            return vision.load_template(path) if path else None

        buy_tpl = _load(BUY_BUTTON_TPL_KEY)
        if buy_tpl is None:
            return None
        if not any(_load(k) is not None for k in HPMP_POTION_TPL_KEYS):
            return None
        popup_tpl = _load(HPMP_POPUP_TPL_KEY)
        shop_flag_tpl = _load(HPMP_SHOP_FLAG_TPL_KEY)
        if popup_tpl is None and shop_flag_tpl is None:
            return None   # 两个红/蓝场景标识都没有 → 无法安全识别，整个守卫静默
        return {
            "cfg": cfg,
            "hg": hg,
            "threshold": match_threshold(cfg),
            "stpl": stpl,
            "popup_tpl": popup_tpl,
            "shop_flag_tpl": shop_flag_tpl,
            "gg_next_tpl": _load(GG_NEXT_TPL_KEY),
            "buy_tpl": buy_tpl,
            "popup_ok": popup_tpl is not None,
            "shop_flag_ok": shop_flag_tpl is not None,
        }

    @staticmethod
    def _hpmp_scene_hit(scene, rect, info):
        """只读识别红/蓝补充专属标识；返回 (kind, (screen_x, screen_y, score)) 或 None。
        kind="popup"=补充提示框 hpmp_popup；"shop"=直接弹出购买界面 hpmp_shop_flag。
        只看专属标识，绝不看通用 gg_next/buy_button。"""
        if scene is None or rect is None or not info:
            return None
        threshold = info["threshold"]
        for kind, key in (("popup", "popup_tpl"), ("shop", "shop_flag_tpl")):
            tpl = info.get(key)
            if tpl is None:
                continue
            hit = vision.match(scene, tpl, threshold)
            if hit is not None:
                return kind, (rect[0] + hit[0], rect[1] + hit[1], hit[2])
        return None

    def _activate_window(self, wctx, tries=2):
        """把指定上下文对应的窗口切到前台并校验；成功返回 True。"""
        win = getattr(wctx, "window", None)
        if win is None:
            return False
        for _ in range(max(1, int(tries))):
            try:
                if win.is_foreground():
                    return True
                if win.activate() and win.is_foreground():
                    return True
            except Exception:
                pass
            try:
                if wctx is not None and hasattr(wctx, "should_stop"):
                    self._hpmp_sleep(wctx, self._jitter(0.2, wctx))
                else:
                    time.sleep(0.2)
            except Exception:
                pass
        try:
            return bool(win.is_foreground())
        except Exception:
            return False

    def _activate_for_click(self, wctx, tries=2):
        """把指定号窗口切到前台并校验（点击前用）；失败返回 False。"""
        return self._activate_window(wctx, tries=tries)

    def _poll_hpmp_all_windows(self, ctx, wctxs=None, reason="", force=False, restore_focus=True):
        """显式全窗口红/蓝补充检查（所有任务共用）。

        调用点：任务开始/结束（Task.run 强制）、日常链每窗口子任务开始/结束与整理背包前后、
        抓鬼脱战后；_interruptible_sleep 等待期按 hpmp_guard.interval_sec 跨任务实例全局节流调用。
        先只读抓图识别各目标窗口的专属标识（hpmp_popup / hpmp_shop_flag）；命中才把该窗口切到前台，
        重置单窗节流后复用 _handle_hpmp_purchase 走完整补充流程，结束后恢复原前台窗口（restore_focus）。
        只读扫描绝不因遮挡而 activate 窗口：被其它窗口遮挡的目标本轮跳过（遮挡画面属于别的窗口，
        抓来识别会误判；不跳过就得抢焦点，导致多开窗口来回切）。
        开关/模板不齐、POPUP_GUARD_OFF、_trace_active、正在处理（_hpmp_busy）、停止中一律跳过。
        返回本次实际处理命中的窗口数。"""
        if ctx is None or ctx.should_stop():
            return 0
        if getattr(self, "_trace_active", False) or getattr(self, "POPUP_GUARD_OFF", False):
            return 0
        if getattr(self, "_hpmp_busy", False):
            return 0
        info = self._hpmp_guard_info(ctx)
        if info is None:
            return 0
        hg = info["hg"]
        rt = ctx.runtime if isinstance(getattr(ctx, "runtime", None), dict) else {}
        now = time.time()
        if not force:
            try:
                interval = max(0.0, float(hg.get("interval_sec", 2.0)))
            except (TypeError, ValueError):
                interval = 2.0
            if now - float(rt.get("_hpmp_all_last_scan", 0.0)) < interval:
                return 0
        rt["_hpmp_all_last_scan"] = now

        if wctxs is None:
            try:
                wins = ctx.select_windows()
            except Exception:
                wins = []
            if not wins and getattr(ctx, "window", None) is not None:
                wins = [ctx.window]
            if not wins:
                return 0
            wctxs = []
            single_main = getattr(ctx, "label", None) is None and len(wins) == 1
            for i, w in enumerate(wins):
                if single_main:
                    # 单开用无前缀子上下文，保留主 ctx 日志风格且不覆盖调用方 ctx.window
                    wctxs.append(ctx.make_child(w, None))
                else:
                    wctxs.append(ctx.make_child(w, f"号{self._window_no(w, i)}"))
        else:
            wctxs = list(wctxs)

        # 记录原前台窗口（目标窗口之一）：命中切前台/抓图遮挡激活后恢复
        restore_ctx = None
        if restore_focus:
            for wc in wctxs:
                try:
                    win = getattr(wc, "window", None)
                    if win is not None and win.is_foreground():
                        restore_ctx = wc
                        break
                except Exception:
                    continue

        handled = 0
        try:
            for wc in wctxs:
                if ctx.should_stop():
                    break
                win = getattr(wc, "window", None)
                if win is None:
                    continue
                try:
                    rect = win.rect()
                    if rect is None:
                        continue
                    # 被别的窗口挡住的本轮直接跳过：既不 activate 抢焦点，也不用遮挡画面去识别
                    occ = getattr(win, "is_occluded", None)
                    if occ is not None:
                        try:
                            if occ(rect):
                                continue
                        except Exception:
                            pass
                    scene = win.grab_screen(rect, activate=False)
                    if scene is None:
                        continue
                    hit = self._hpmp_scene_hit(scene, rect, info)
                except Exception as e:
                    wc.log(f"红/蓝补充检查（{reason or '显式检查'}）抓图/识别异常（已忽略）：{e}",
                           level="warn")
                    continue
                if hit is None:
                    continue
                if ctx.should_stop():
                    break
                if not self._activate_for_click(wc):
                    wc.log(f"红/蓝补充检查（{reason or '显式检查'}）：识别到专属标识，但无法切到前台，跳过本号。",
                           level="warn")
                    continue
                if reason:
                    wc.log(f"红/蓝补充检查（{reason}）：识别到专属标识 → 切前台处理。", level="info")
                # 显式命中：清掉本任务单窗节流，确保马上进入完整补充流程
                self._hpmp_last_scan = 0.0
                self._hpmp_last_action = 0.0
                try:
                    if self._handle_hpmp_purchase(wc):
                        handled += 1
                except Exception as e:
                    wc.log(f"红/蓝补充处理异常（已忽略，继续检查其余号）：{e}", level="warn")
        finally:
            if restore_focus and restore_ctx is not None:
                try:
                    cur_win = getattr(restore_ctx, "window", None)
                    if cur_win is not None and not cur_win.is_foreground():
                        self._activate_for_click(restore_ctx, tries=1)
                except Exception:
                    pass
        return handled

    def _hpmp_sleep(self, ctx, seconds):
        """红/蓝补充流程内部用的可中断短睡（不回调守卫，避免递归）。"""
        end = time.time() + seconds
        while time.time() < end:
            if ctx.should_stop():
                return
            time.sleep(min(0.05, max(0.0, end - time.time())))

    def _hpmp_click(self, ctx, point, label):
        """拟人移动+点击一个屏幕绝对坐标。"""
        ctx.mouse.human_move(point[0], point[1])
        ctx.mouse.click(point[0], point[1])
        ctx.log(f"红/蓝补充：点「{label}」。", level="hit")

    def _hpmp_wait(self, ctx, window, cfg, key, threshold, timeout, settle):
        """等到屏幕上出现 tasks.shared.templates[key] 按钮，返回屏幕绝对坐标；超时/停止返回 None。
        先 settle 一拍让界面切换，再在 timeout 内轮询。"""
        from ..ui import ui_state
        self._hpmp_sleep(ctx, settle)
        end = time.time() + timeout
        while time.time() < end and not ctx.should_stop():
            point = ui_state.find_shared_template(cfg, window, key, threshold)
            if point is not None:
                return point
            self._hpmp_sleep(ctx, 0.25)
        return None

    def _hpmp_close_shop(self, ctx, cfg, window, threshold, settle):
        """点「购买」后关掉商城/购买窗口，给开背包让出干净画面。优先点面板「×」(panel_close)；
        没找到「×」时，仅当购买窗口仍在（还能识别到「购买」按钮）才按一次 Esc 兜底；
        已自动关掉就不盲按 Esc，避免误关任务正在用的背包/活动面板。"""
        from ..ui import ui_state
        self._hpmp_sleep(ctx, settle)
        close_pt = ui_state.find_panel_close(cfg, window, threshold)
        if close_pt is not None:
            self._hpmp_click(ctx, close_pt, "关闭购买窗口(×)")
            self._hpmp_sleep(ctx, settle)
            return
        if ui_state.find_shared_template(cfg, window, BUY_BUTTON_TPL_KEY, threshold) is not None:
            ctx.mouse.press_key("esc")
            ctx.log("红/蓝补充：没找到面板「×」，按 Esc 关闭购买窗口。", level="hit")
            self._hpmp_sleep(ctx, settle)
        else:
            ctx.log("红/蓝补充：购买窗口已自动关闭，无需再关。", level="info")

    def _hpmp_open_bag_and_use(self, ctx, cfg, hg, stpl, threshold):
        """开背包 → 在背包列表区滚轮翻找红/蓝药水图标，各双击一瓶 → 关背包。
        返回 True=流程跑完（哪怕一瓶都没找到，也算本拍归它处理）；False=打不开背包/被急停。
        药水图标至少要标一个（启用条件已在调用方保证），找不到的那种静默跳过、不报错。"""
        window = ctx.window
        # 开背包前先确保目标窗口在前台（键盘快捷键只发给前台窗口）
        try:
            window.activate()
        except Exception:
            pass
        if not ctx.send_hotkey("open_bag"):
            ctx.log("红/蓝补充：打不开背包（缺 open_bag 快捷键），放弃本次用药。", level="warn")
            return False
        ctx.log("红/蓝补充：已打开背包，翻找红/蓝药水…", level="hit")
        self._hpmp_sleep(ctx, float(hg.get("bag_open_settle_sec", 0.8)))
        if ctx.should_stop():
            return False

        shared_regions = (cfg.get("tasks", {}) or {}).get("shared", {}).get("regions") or {}
        bag_region = shared_regions.get("bag_list")

        def grab_rect():
            return window.region_to_screen_rect(bag_region) if bag_region else window.rect()

        used_any = False
        for key in HPMP_POTION_TPL_KEYS:
            if ctx.should_stop():
                break
            tpl_path = stpl.get(key)
            tpl = vision.load_template(tpl_path) if tpl_path else None
            if tpl is None:
                continue   # 这种药水没标定 → 跳过（另一种标了仍会处理）
            label = "红药" if key == HP_POTION_TPL_KEY else "蓝药"

            def probe(scene, rect, _tpl=tpl, _label=label):
                if scene is None:
                    return scan.SCROLL, None
                hit = vision.match(scene, _tpl, threshold)
                if hit is None:
                    return scan.SCROLL, None
                sx, sy, score = rect[0] + hit[0], rect[1] + hit[1], hit[2]
                # 识别命中后立即双击（双击一次=用掉一瓶）
                if ctx.should_stop():
                    return scan.ACCEPT, (sx, sy, score)
                ctx.mouse.double_click(sx, sy)
                ctx.log(f"红/蓝补充：背包里双击使用{_label}（{score:.3f}）。", level="hit")
                self._hpmp_sleep(ctx, float(hg.get("double_click_gap_sec", 0.3)))
                return scan.ACCEPT, (sx, sy, score)

            res = scan.scroll_search(
                grab_rect=grab_rect, probe=probe, mouse=ctx.mouse,
                grab_fn=window.grab_screen, should_stop=ctx.should_stop,
                sleep=lambda s: self._hpmp_sleep(ctx, s),
                scroll_step=hg.get("scroll_step", -3),
                max_tries=max(1, int(hg.get("scroll_max_tries", 12))),
                settle_sec=hg.get("scroll_settle_sec", 0.35),
                reset_to_top=True,
                end_diff=hg.get("scroll_end_diff", 2.0),
                reset_max=hg.get("scroll_reset_max", 20),
                log=ctx.log, label=f"{label}背包")
            if res.found:
                used_any = True
            elif res.stopped:
                break
            else:
                ctx.log(f"红/蓝补充：背包翻完没找到{label}，跳过。", level="info")

        # 关背包：优先点面板「×」；没标/找不到则发 close_panel(Esc) 兜底
        from ..ui import ui_state
        close_pt = ui_state.find_panel_close(cfg, window, threshold)
        if close_pt is not None:
            self._hpmp_click(ctx, close_pt, "关闭背包(×)")
        else:
            ctx.send_hotkey("close_panel")
            ctx.log("红/蓝补充：没找到面板「×」，按 Esc 关闭背包。", level="hit")
        if not used_any:
            ctx.log("红/蓝补充：背包里两种药水都没找到（请检查红/蓝药图标标定）。", level="warn")
        return True

    def _handle_hpmp_purchase(self, ctx):
        """红/蓝不足补充守卫。返回 True=本拍已归它处理（无论成功/失败，调用方应跳过「点×」守卫）；
        False=当前没有补充弹窗、也没在处理，交回普通「点×」守卫。

        触发与节流独立于 popup_guard（hpmp_guard 块）：开关开 + 公共模板
        （购买 buy_button / 红药 hp_potion 或蓝药 mp_potion 至少一个 / 弹窗标识 hpmp_popup 或直购界面
        hpmp_shop_flag 至少一个）都标定 + 目标窗口在前台，才会动手；多开绝不在后台号点。
        必须先认出红/蓝专属标识才走流程，不能只看「确定」——那是抓鬼每轮结束都会出现的按钮，
        单凭它会把正常画面误当补充弹窗。认出后串行：确定→购买→关商城→开背包找药水双击→关背包；
        购买按钮等不到就放弃本次，下次扫描重来。显式全窗口检查见 _poll_hpmp_all_windows。"""
        # 重入保护：处理流程内部的短睡不再触发守卫
        if getattr(self, "_hpmp_busy", False):
            return False
        info = self._hpmp_guard_info(ctx)
        if info is None:
            return False
        hg = info["hg"]
        cfg = info["cfg"]
        window = ctx.window
        if window is None or window.rect() is None:
            return False
        now = time.time()
        if now - getattr(self, "_hpmp_last_action", 0.0) < float(hg.get("step_settle_sec", 0.8)):
            return False
        if now - getattr(self, "_hpmp_last_scan", 0.0) < float(hg.get("interval_sec", 2.0)):
            return False
        self._hpmp_last_scan = now
        if not window.is_foreground():
            return False

        from ..ui import ui_state
        threshold = info["threshold"]
        stpl = info["stpl"]
        popup_ok = info["popup_ok"]
        shop_flag_ok = info["shop_flag_ok"]

        # 分流（user 2026-11-24）：两种红/蓝不足形态都要接。
        #   形态① 先认「补充」提示框标识 hpmp_popup → 点确定(gg_next) 进购买界面；
        #   形态② 没有提示框、直接弹购买界面 → 认 hpmp_shop_flag，跳过确定直接买。
        # 绝不只凭通用 gg_next/buy_button 触发（它们也是抓鬼/抢关注的按钮，会误点正常画面）。
        direct_shop = False
        confirm = None
        if popup_ok and ui_state.find_shared_template(cfg, window, HPMP_POPUP_TPL_KEY, threshold) is not None:
            confirm = ui_state.find_shared_template(cfg, window, GG_NEXT_TPL_KEY, threshold)
            if confirm is None:
                # 提示框标识在、但「确定」还没渲染出来：本拍不动，下次扫描再看
                return False
        elif shop_flag_ok and ui_state.find_shared_template(
                cfg, window, HPMP_SHOP_FLAG_TPL_KEY, threshold) is not None:
            direct_shop = True
        else:
            # 当前画面两个红/蓝标识都没认到 → 不是补充场景，交回普通守卫
            return False

        # 命中红/蓝场景：本拍起归红/蓝流程处理
        self._hpmp_busy = True
        settle = float(hg.get("step_settle_sec", 0.8))
        timeout = float(hg.get("step_timeout_sec", 12.0))
        try:
            if direct_shop:
                ctx.log("检测到红/蓝不足购买界面（无提示弹窗）→ 直接购买→开背包找药双击。", level="hit")
            else:
                ctx.log("检测到红/蓝不足「补充」弹窗 → 自动 确定→购买→开背包找药双击。", level="hit")
                # 形态①第 1 步：点「确定」(gg_next)，打开购买（商城）窗口
                self._hpmp_click(ctx, confirm, "确定")
                self._hpmp_last_action = time.time()
            # 等购买界面的「购买」按钮出现（形态①刚点完确定要等界面切换；形态②界面已在，通常一拍即中）
            buy = self._hpmp_wait(ctx, window, cfg, BUY_BUTTON_TPL_KEY, threshold, timeout,
                                  0.0 if direct_shop else settle)
            if buy is None:
                ctx.log("红/蓝补充：未出现「购买」按钮，放弃本次（下次扫描重来）。", level="warn")
                return True
            # 点「购买」(buy_button)，道具进背包
            self._hpmp_click(ctx, buy, "购买")
            self._hpmp_last_action = time.time()
            self._hpmp_sleep(ctx, settle)
            if ctx.should_stop():
                return True
            # 关掉商城购买窗口（背包列表区标定的是纯背包画面，不能让商城叠在上面）
            self._hpmp_close_shop(ctx, cfg, window, threshold, settle)
            if ctx.should_stop():
                return True
            # 开背包 → 找红/蓝药水各双击一瓶 → 关背包
            self._hpmp_open_bag_and_use(ctx, cfg, hg, stpl, threshold)
            self._hpmp_last_action = time.time()
            ctx.log("红/蓝补充处理完成。", level="hit")
        finally:
            self._hpmp_busy = False
        return True

    def _activity_card_size(self, ctx):
        """公共标定里的活动列表整卡宽高 (w, h)；未标定/非法返回 None。
        存于 tasks.shared.regions.activity_card（[x,y,w,h]，只取 w/h）。"""
        shared = (((getattr(ctx, "cfg", None) or {}).get("tasks", {}) or {}).get("shared", {}) or {})
        reg = (shared.get("regions") or {}).get("activity_card")
        try:
            if reg and len(reg) >= 4:
                w, h = float(reg[2]), float(reg[3])
                if w > 0 and h > 0:
                    return w, h
        except (TypeError, ValueError):
            pass
        return None

    def _activity_scroll_step(self, ctx, list_region, loop):
        """活动列表每次只滚 1 格（更细、不易滚漏卡片）；方向沿用旧 scroll_step 的符号
        （负=向下翻）。卡片大小只用于找「参加」的行带/列宽/贴边判定，不参与滚动步数。"""
        fallback = int(loop.get("scroll_step", -3))
        return -1 if fallback <= 0 else 1

    def _join_row_half(self, ctx, loop):
        """找「参加/完成」允许的纵向行带半高：已标卡片大小按 card_h×0.55 计算，
        未标定回退旧配置 join_same_row_px。"""
        card = self._activity_card_size(ctx)
        if card is not None:
            return max(10.0, card[1] * 0.55)
        return max(10.0, float(loop.get("join_same_row_px", 55)))

    def _activity_col_geom(self, ctx, list_w, loop):
        """活动列表的 (列数, 列宽)：已标卡片大小按「列表宽 ÷ 卡片宽」取整算列数、均分列宽；
        未标定回退旧配置 activity_columns。"""
        try:
            w = float(list_w)
        except (TypeError, ValueError):
            w = 0.0
        if w <= 0:
            return 1, 1.0
        card = self._activity_card_size(ctx)
        if card is not None:
            cols = max(1, int(round(w / card[0])))
        else:
            cols = max(1, int(loop.get("activity_columns", 2)))
        return cols, w / cols

    def _find_join_ready(self, ctx, rec, list_region, entry_xy, threshold, loop, entry_tpl=None):
        """找「参加」按钮（优先公共 join_button 模板在条目所属列内匹配；模板未标定或未命中时
        用 OCR 兜底精确识别「参加」）。认出卡片但按钮没识别到，最常见原因是卡片贴着
        列表区域上/下缘只露了半张、按钮那半在裁剪线外（或按钮与条目中心有纵向错位、没进查找条带）。
        别猜精确几何：只要没找到按钮，就朝「让被裁那半滚进来」的方向微滚一格再找（方向按条目在
        区域上/下半区粗判），返回 "nudged" 让调用方原地重试；卡片贴/裁在列表上下缘时先微滚把整张卡
        露全，再判共享模板「完成标识」(join_done)（命中返回 "completed"）；连续微滚 nudge_max 次后仍
        「参加/完成」都找不到 → 留证截图(captures/)并返回 None 交由调用方告警一次+
        原地重试（scroll_search 的 STAY）。微滚计数记在 rec['_nudges']，命中/切到新屏即归零。
        默认走 base.Task._find_join_on_row（模板优先 + OCR 兜底）；返回：命中=(x,y,score)；
        微滚过="nudged"；否则 None。"""
        rec.setdefault("_join_warned", False)
        join = self._find_join_on_row(ctx, list_region, entry_xy, threshold, loop)
        if join is not None:
            rec["_nudges"] = 0
            return join
        # 卡片贴/裁在列表上下缘时，先微滚把整张卡滚进来，再判「完成」：
        # 半张卡可能只露出标题而「参加」按钮在裁剪线外，残留画面上的图标/文字又可能让
        # 「完成」模板误命中——先微滚露出完整按钮区，避免把未完成的卡误判成已完成。
        dirn = self._join_clip_dir(ctx, list_region, entry_xy, entry_tpl)
        if dirn is not None and rec.setdefault("_nudges", 0) < loop.get("nudge_max", 4):
            rec["_nudges"] += 1
            self._nudge_list(ctx, list_region, dirn, loop)
            return "nudged"
        if dirn is None:
            rec["_nudges"] = 0
        done = self._find_done_on_row(ctx, list_region, entry_xy, threshold, loop, entry_tpl=entry_tpl)
        if done is not None:
            rec["_nudges"] = 0
            rec["_join_warned"] = False
            ctx.log(f"认出卡片且识别到「完成」标识（{done[2]:.3f}）→ 该任务本号已完成。", level="hit")
            return "completed"
        self._capture_join_unknown(ctx, list_region, entry_xy, loop)
        return None

    @staticmethod
    def _join_ocr_params(loop):
        """OCR「参加」参数：(min_conf, x_range)；loop 可覆盖，非法值回退默认。"""
        try:
            min_conf = float(loop.get("join_ocr_min_conf", JOIN_OCR_MIN_CONF))
        except (TypeError, ValueError):
            min_conf = JOIN_OCR_MIN_CONF
        x_range = JOIN_OCR_X_RANGE
        xr = loop.get("join_ocr_x_range")
        try:
            if xr and len(xr) >= 2:
                lo, hi = float(xr[0]), float(xr[1])
                if 0.0 <= lo < hi <= 1.0:
                    x_range = (lo, hi)
        except (TypeError, ValueError):
            pass
        return min_conf, x_range

    def _join_ocr_geom(self, ctx, scene, entry_screen_xy, rect, loop):
        """计算 OCR 兜底找「参加」的 scene 局部几何：条目所在列 x0/x1、按钮区 bx0/bx1（列宽比例）、
        本行带 ry0/ry1（卡片行中心 ± _join_row_half，用于距离判定/标注）、OCR 固定窄横条 oy0/oy1
        （卡片中心下移 0.12×卡高、半高 0.28×卡高，覆盖不同 entry 模板的按钮纵向偏移；该条直接送
        rec 模型，不再走 Otsu/切行）及卡片中心局部坐标。
        scene 非法返回 None。"""
        if scene is None or rect is None or getattr(scene, "shape", None) is None:
            return None
        if len(scene.shape) < 2:
            return None
        sh, sw = int(scene.shape[0]), int(scene.shape[1])
        if sh < 1 or sw < 1:
            return None
        try:
            rx, ry = int(rect[0]), int(rect[1])
            ex_local = int(entry_screen_xy[0] - rx)
            ey_local = int(entry_screen_xy[1] - ry)
        except (TypeError, ValueError, IndexError):
            return None
        cols, col_w = self._activity_col_geom(ctx, sw, loop)
        col_idx = min(cols - 1, max(0, int(ex_local // col_w))) if col_w else 0
        x0 = max(0, int(round(col_idx * col_w)))
        x1 = min(sw, int(round((col_idx + 1) * col_w)))
        if x1 - x0 < 1:
            return None
        _min_conf, x_range = self._join_ocr_params(loop)
        cw = float(x1 - x0)
        bx0 = max(0, min(sw - 1, int(round(x0 + cw * float(x_range[0])))))
        bx1 = max(bx0 + 1, min(sw, int(round(x0 + cw * float(x_range[1])))))
        if bx1 - bx0 < 1:
            return None
        half = self._join_row_half(ctx, loop)
        ry0 = max(0, int(round(ey_local - half)))
        ry1 = min(sh - 1, int(round(ey_local + half)))
        if ry1 < ry0:
            return None
        card = self._activity_card_size(ctx)
        if card is not None:
            card_h = float(card[1])
            ocr_dy = card_h * JOIN_OCR_BAND_DY_FRAC
            ocr_half = card_h * JOIN_OCR_BAND_HALF_FRAC
        else:
            ocr_dy = JOIN_OCR_BAND_DY_FALLBACK
            ocr_half = JOIN_OCR_BAND_HALF_FALLBACK
        ocr_half = max(12.0, min(half, ocr_half))
        ocr_cy = ey_local + ocr_dy
        oy0 = max(0, int(round(ocr_cy - ocr_half)))
        oy1 = min(sh - 1, int(round(ocr_cy + ocr_half)))
        if oy1 < oy0:
            return None
        return {
            "x0": x0, "x1": x1, "bx0": bx0, "bx1": bx1,
            "ry0": ry0, "ry1": ry1,
            "oy0": oy0, "oy1": oy1,
            "col_idx": col_idx, "cols": cols, "col_w": col_w,
            "ex_local": ex_local, "ey_local": ey_local,
            "scene_w": sw, "scene_h": sh,
        }

    @staticmethod
    def _join_ocr_box_size(geom):
        """诊断标注用的 OCR 文字框近似宽高（scene 局部像素）。"""
        cw = max(1, int(geom.get("x1", 1)) - int(geom.get("x0", 0)))
        rh = max(1, int(geom.get("ry1", 0)) - int(geom.get("ry0", 0)) + 1)
        return (max(16, int(round(cw * 0.14))), max(10, int(round(rh * 0.16))))

    def _find_join_on_row(self, ctx, list_region, entry_screen_xy, threshold, loop):
        """找「参加」：优先用公共标定模板 join_button 在条目所属列内匹配（命中须在本行带容差
        内，防点到隔壁行）；模板未标定或未命中时，用 OCR 兜底（固定窄横条直接送 rec 识别）。
        子类不必再覆写。"""
        max_follow = self._join_row_half(ctx, loop)
        tpl = self._shared_template(ctx, JOIN_BUTTON_TPL_KEY)
        if tpl is not None:
            hit = self._find_join_in_column(
                ctx, list_region, entry_screen_xy, threshold, loop,
                tpl, max_follow_cap=max_follow,
                template_name=JOIN_BUTTON_TPL_KEY, label="参加",
                warn_out_of_row=False, diag_on_miss=False,
            )
            if hit is not None:
                return hit
        return self._find_join_ocr(ctx, list_region, entry_screen_xy, loop,
                                   max_follow_cap=max_follow)

    def _warn_join_ocr_problem(self, ctx, list_region, entry_screen_xy, loop, reason):
        """OCR 不可用/异常：告警约每 20s 一次并留证（captures/），返回 None 交由上层微滚/重试。"""
        now = time.time()
        if now - getattr(self, "_join_ocr_warn_ts", 0.0) < JOIN_OCR_WARN_COOLDOWN:
            return
        self._join_ocr_warn_ts = now
        ctx.log(f"活动列表「参加」OCR 不可用/异常（{reason}），无法识别「参加」按钮；"
                "请检查 OCR 依赖（rapidocr / onnxruntime）是否安装完整。", level="warn")
        self._capture_join_unknown(ctx, list_region, entry_screen_xy, loop, force=True)

    def _find_join_ocr(self, ctx, list_region, entry_screen_xy, loop, max_follow_cap=None):
        """OCR 兜底识别「参加」：按卡片几何裁条目所在列右侧按钮区 + 固定窄横条，直接送 rec
        模型精确匹配「参加」（跳过 Otsu/切行/连通域）→ 取条带中心作为点击点并转屏幕坐标。
        仍校验距卡片行中心最近且在行带容差内；未命中走调试诊断，OCR 不可用/异常节流告警并留证。
        命中返回屏幕 (x, y, score)，否则 None。"""
        if not ocr_mod.is_available():
            self._warn_join_ocr_problem(ctx, list_region, entry_screen_xy, loop, "OCR 依赖不可用")
            return None
        rect = (ctx.window.region_to_screen_rect(list_region)
                if list_region else ctx.window.rect())
        if rect is None:
            return None
        geom = None
        cx = cy = 0.0
        try:
            scene = ctx.window.grab_screen(rect)
            if scene is None:
                return None
            geom = self._join_ocr_geom(ctx, scene, entry_screen_xy, rect, loop)
            if geom is None:
                return None
            crop = scene[geom["oy0"]:geom["oy1"] + 1, geom["bx0"]:geom["bx1"]]
            if crop is None or crop.size == 0:
                return None
            min_conf, _x_range = self._join_ocr_params(loop)
            hits = ocr_mod.find_line_text(crop, JOIN_OCR_KEYWORD,
                                          min_conf=min_conf, exact=True)
            cx = geom["bx0"] + (geom["bx1"] - geom["bx0"]) / 2.0
            cy = geom["oy0"] + (geom["oy1"] - geom["oy0"] + 1) / 2.0
        except Exception as e:
            self._warn_join_ocr_problem(ctx, list_region, entry_screen_xy, loop, f"识别异常: {e}")
            return None
        accepted = []
        for item in (hits or []):
            try:
                text = str(item[0])
                score = float(item[1])
            except (TypeError, ValueError, IndexError):
                continue
            accepted.append((text, score, cx, cy))
        max_follow = (float(max_follow_cap) if max_follow_cap is not None
                      else float(self._join_row_half(ctx, loop)))
        best, best_d = None, None
        for _text, score, sx, sy in accepted:
            d = abs(sy - geom["ey_local"])
            if d > max_follow:
                continue
            if (best is None or d < best_d - 1e-6
                    or (abs(d - best_d) <= 1e-6 and score > best[2])):
                best, best_d = (sx, sy, score), d
        min_conf, _x_range = self._join_ocr_params(loop)
        if best is None:
            self._diag_join_ocr_miss(ctx, scene, rect, geom, loop, min_conf,
                                     accepted, max_follow)
            return None
        self._join_dbg_n = 0        # 命中一次即重置诊断截图计数（下次失败重新计数）
        return (rect[0] + best[0], rect[1] + best[1], best[2])

    def _shared_template(self, ctx, key):
        """读 tasks.shared.templates 的模板（实例缓存，缺失返回 None）。"""
        cache = getattr(self, "_shared_tpl_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._shared_tpl_cache = cache
        if key in cache:
            return cache[key]
        shared = (((ctx.cfg or {}).get("tasks", {}) or {}).get("shared", {}) or {})
        tpl_path = ((shared.get("templates") or {}) or {}).get(key)
        tpl = vision.load_template(tpl_path) if tpl_path else None
        cache[key] = tpl
        return tpl

    def _on_market_ui(self, ctx, threshold=None):
        """判断当前窗口是否在摆摊界面：整窗匹配公共标定「摆摊界面标识」
        （tasks.shared.templates.market_ui）。命中→True；未标定/模板缺失/窗口失效/
        抓图失败/未命中→False。抢关注进场判断与抢非珍品下单前确认共用（整窗匹配，
        标识可能是面板标题等不在某检测区内的元素）。"""
        tpl = self._shared_template(ctx, MARKET_UI_TPL_KEY)
        if tpl is None:
            return False
        window = getattr(ctx, "window", None)
        if window is None:
            return False
        rect = window.rect()
        if rect is None:
            return False
        scene = window.grab_screen(rect)
        if scene is None:
            return False
        if threshold is None:
            threshold = match_threshold(getattr(ctx, "cfg", None))
        return vision.match(scene, tpl, threshold) is not None

    def _find_done_on_row(self, ctx, list_region, entry_screen_xy, threshold, loop, entry_tpl=None):
        """识别共享模板「完成标识」（join_done）：只在条目所属列/本行容差内、且限于
        卡片右侧状态/按钮区（列宽 55%~100%）里找，防跨卡或卡内图标/说明文字误判。"""
        done_tpl = self._shared_template(ctx, "join_done")
        if done_tpl is None:
            return None
        return self._find_join_in_column(
            ctx, list_region, entry_screen_xy, threshold, loop,
            done_tpl, entry_tpl, max_follow_cap=self._join_row_half(ctx, loop),
            x_range=(0.55, 1.0), template_name="join_done", label="完成",
        )

    def _capture_join_unknown(self, ctx, list_region, entry_screen_xy, loop, force=False):
        """认出卡片但「参加/完成」都没命中：业务留证图（captures/，不受 debug_log 控制）。

        图上标出**查找范围**：黄框=该卡片所在列、青框=实际 OCR 裁剪区域（按钮区x × OCR窄横带y，
        即参与识别的像素范围）、紫框=本行带（只认本行按钮的纵向容差，越界就拒点）、红十字=认出的
        卡片中心；再对青框内做一次 OCR，把识别到的文字框+分数画成绿/橙框，并在日志打印 OCR 原文字/
        分数与带日期子目录的真实落盘路径。"""
        now = time.time()
        cool = float(loop.get("join_unknown_capture_cooldown_sec", 8.0))
        if not force and now - getattr(self, "_join_unknown_ts", 0.0) < max(0.0, cool):
            return
        self._join_unknown_ts = now
        rect = (ctx.window.region_to_screen_rect(list_region) if list_region else ctx.window.rect())
        scene = ctx.window.grab_screen(rect) if rect is not None else None
        if scene is None or rect is None:
            return
        geom = self._join_ocr_geom(ctx, scene, entry_screen_xy, rect, loop)
        if geom is None:
            return
        x0, x1 = geom["x0"], geom["x1"]
        bx0, bx1 = geom["bx0"], geom["bx1"]
        ry0, ry1 = geom["ry0"], geom["ry1"]
        oy0, oy1 = geom["oy0"], geom["oy1"]
        ex, ey = geom["ex_local"], geom["ey_local"]
        marks, desc_parts, ocr_note = [], [], "unavailable"
        if ocr_mod.is_available():
            try:
                crop = scene[oy0:oy1 + 1, bx0:bx1]
                raw_texts = ocr_mod.read_line_texts(crop, min_conf=0.0) if crop.size else []
                cx = bx0 + (bx1 - bx0) / 2.0
                cy = oy0 + (oy1 - oy0 + 1) / 2.0
                for item in (raw_texts or []):
                    try:
                        text = str(item[0])
                        score = float(item[1])
                    except (TypeError, ValueError, IndexError):
                        continue
                    marks.append((cx, cy, score))
                    desc_parts.append(f"{text}({score:.2f})@({int(cx)},{int(cy)})")
                ocr_note = "ok"
            except Exception as e:
                ocr_note = "error"
                desc_parts.append(f"OCR异常:{e}")
        fname = (datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
                 + f"_join_unknown_{self.name}.png")
        raw = str(CAPTURES_DIR / fname)
        note = (f"scope col#{geom['col_idx'] + 1}/{geom['cols']} x=[{x0},{x1}] "
                f"OCR x=[{bx0},{bx1}] y=[{oy0},{oy1}] row y=[{ry0},{ry1}] "
                f"card=({ex},{ey}) OCR={ocr_note}")
        ok = vision.save_debug_image(
            scene, raw,
            col_x0=x0, col_x1=x1, row_y0=ry0, row_y1=ry1,
            ocr_x0=bx0, ocr_x1=bx1 - 1, ocr_y0=oy0, ocr_y1=oy1,
            card_xy=(ex, ey), hits=marks,
            tpl_wh=self._join_ocr_box_size(geom) if marks else None,
            note=note,
        )
        shown = vision.dated_path(raw) if ok else "(保存失败)"
        desc = "、".join(desc_parts) if desc_parts else "无"
        ctx.log(f"认出卡片但既没识别到「参加」也没识别到「完成」，已留证截图 {shown}"
                f"（卡片点≈{int(entry_screen_xy[0])},{int(entry_screen_xy[1])}；"
                f"图上黄框=查找列、青框=OCR识别区x=[{bx0},{bx1}] y=[{oy0},{oy1}]、"
                f"紫框=本行带、绿/橙框=OCR文字框及其分数；OCR原文字：{desc}）。", level="warn")

    def _find_join_in_column(self, ctx, list_region, entry_screen_xy, threshold, loop,
                             tpl, entry_tpl=None, max_follow_cap=None, x_range=None,
                             template_name=JOIN_BUTTON_TPL_KEY, label="参加",
                             warn_out_of_row=True, diag_on_miss=True):
        """按「整列模板匹配、取离卡片行最近那枚」定位标识：用于共享模板 `join_button`
        （「参加」按钮，主方案）与 `join_done`（「完成」标识）。命中返回 (screen_x, screen_y, score)，
        否则 None。

        在条目所在【整列】里用 match_multi 枚举全部模板命中（阈值取全局识别阈值 threshold
        滤掉背景噪声），按「垂直距离离条目中心最近的命中」取目标，且距离须 ≤ max_follow
        （≈0.55×该列行距中位数、下限 60px）——超出容差 = 该行标识不在可视区（卡片贴列表
        边缘被裁/状态不同），返回 None 交由上层微滚或告警。整列裁剪只扫条目所在列（列数/
        列宽按公共标定卡片宽度推导，未标回退 activity_columns），不跨列。

        传 max_follow_cap（卡片标定后为 card_h×0.55，未标回退 join_same_row_px）把容差钉死
        在卡片一行之内：本行标识没匹配上就返回 None，宁可靠上层微滚重试，也不顺藤点隔壁行。

        x_range=(lo, hi)：可选，只接受中心 x 落在列宽 lo~hi 比例区间内的命中
        （「完成」标识只认卡片右侧状态/按钮区，防卡内图标/说明文字误判）。
        diag_on_miss=False：未命中时不落调试诊断（调用方随后还会走 OCR 兜底，避免先存一张
        误导性的模板失败图；最终 OCR 也未命中时由 _diag_join_ocr_miss 留证）。"""
        what = f"「{label}」标识" if template_name == "join_done" else f"「{label}」按钮"
        if tpl is None:
            ctx.log(f"找{what}失败：{template_name} 模板未标定。", level="warn")
            if self._debug_on(ctx):
                ctx.log(f"[调试] {template_name} 模板未标定，无法定位{what}（请到全局共享标定补标）。",
                        level="debug")
            return None
        rect = (ctx.window.region_to_screen_rect(list_region)
                if list_region else ctx.window.rect())
        if rect is None:
            return None
        scene = ctx.window.grab_screen(rect)
        if scene is None:
            return None
        rx, ry = rect[0], rect[1]
        sw = scene.shape[1]
        ex_local = int(entry_screen_xy[0] - rx)
        ey_local = int(entry_screen_xy[1] - ry)
        cols, col_w = self._activity_col_geom(ctx, sw, loop)
        col_idx = min(cols - 1, max(0, int(ex_local // col_w)))
        x0 = max(0, int(round(col_idx * col_w)))
        x1 = min(sw, int(round((col_idx + 1) * col_w)))
        if x1 - x0 < 1:
            return None
        col = scene[:, x0:x1]
        lo_thr = float(threshold)   # 直接沿用全局识别阈值（不再单独放宽到 0.7）
        hits = vision.match_multi(col, tpl, lo_thr, max_hits=64, sort_origin_top_left=True,
                                   template_name=template_name, task_name=self.name,
                                   window_rect=rect)
        if hits and x_range is not None:
            # 只在列内指定横向区间（如「完成」标识仅在卡片右侧状态/按钮区）接受命中
            cw = float(x1 - x0)
            lo_x, hi_x = float(x_range[0]) * cw, float(x_range[1]) * cw
            hits = [h for h in hits if lo_x <= h[0] <= hi_x]
        if not hits:
            if diag_on_miss:
                self._diag_join_miss(ctx, scene, rect, col, x0, col_idx, tpl,
                                     ex_local, ey_local, loop, hits, 0.0,
                                     template_name=template_name, label=label)
            return None
        ys = sorted(h[1] for h in hits)
        gaps = sorted(ys[i + 1] - ys[i] for i in range(len(ys) - 1))
        gap = gaps[len(gaps) // 2] if gaps else 0
        max_follow = max(60.0, float(gap) * 0.55)
        cap = float(max_follow_cap) if max_follow_cap is not None else float(self._join_row_half(ctx, loop))
        max_follow = min(max_follow, cap)
        best, best_d = None, None
        for (cx, cy, s) in hits:
            d = abs(cy - ey_local)
            if best_d is None or d < best_d:
                best, best_d = (cx, cy, s), d
        if best is not None and best_d > max_follow:
            if diag_on_miss:
                self._diag_join_miss(ctx, scene, rect, col, x0, col_idx, tpl,
                                     ex_local, ey_local, loop, hits, max_follow, best_d,
                                     template_name=template_name, label=label)
            if warn_out_of_row:
                now = time.time()
                last = getattr(self, "_join_follow_warn_ts", 0.0)
                if now - last > 20:  # 单次只告警一次，避免每帧刷屏（有卡片时每轮都可能重试）
                    self._join_follow_warn_ts = now
                    ctx.log(
                        f"卡片在 ({ex_local},{ey_local})，该列{what}命中在 y={ys}，最近的距 "
                        f"{best_d:.0f}px 越出本行带(±{max_follow:.0f}px)——本行标识当帧没匹配上，"
                        f"拒绝使用隔壁行的{what}，微滚/原地重试。", level="warn")
            return None
        if best is None:
            return None
        cx, cy, s = best
        self._join_dbg_n = 0        # 命中一次即重置诊断截图计数（下次失败重新计数）
        return (rx + x0 + cx, ry + cy, s)

    def _join_clip_dir(self, ctx, list_region, entry_screen_xy, entry_tpl):
        """判定条目是否可能贴着列表区域上/下缘被裁剪，给出微滚方向：
        "top"=向上滚(露出上一行) / "bottom"=向下滚(露出下一行) / None。
        阈值放宽到两行高（条目模板常很小、缺口比一行宽就漏判了）：条目中心距上/下缘 < 两行高
        即认为可能被裁；方向按条目在区域上下哪个半区决定（贴下缘多半向下滚、贴上缘多半向上滚）。"""
        rect = (ctx.window.region_to_screen_rect(list_region)
                if list_region else ctx.window.rect())
        if rect is None:
            return None
        scene = ctx.window.grab_screen(rect)
        if scene is None:
            return None
        sh = scene.shape[0]
        if sh < 1:
            return None
        card = self._activity_card_size(ctx)
        if card is not None:
            margin = max(40, int(round(card[1])))
        else:
            row_h = entry_tpl.shape[0] if entry_tpl is not None else 40
            margin = max(40, int(row_h * 2))
        ey_local = int(entry_screen_xy[1] - rect[1])
        near_top = ey_local < margin
        near_bot = sh - ey_local < margin
        if not near_top and not near_bot:
            return None
        dirn = "top" if ey_local <= sh // 2 else "bottom"
        if self._debug_on(ctx):
            ctx.log(f"[调试] 卡片贴列表边（局部y={ey_local}/{sh}，上缘={near_top} 下缘={near_bot}）"
                    f"→ 微滚方向 {dirn}。", level="debug")
        return dirn

    def _nudge_list(self, ctx, list_region, dirn, loop):
        """把列表朝「让越界那半滚进来」的方向微滚 1 格（约一行，固定值不开放配置；
        ⚠ 别用 scroll_step 那种整屏幅值，会把刚认出的卡片直接滚出可视区）。dirn:
        'top'=向上滚（露出上一行），'bottom'=向下滚（露出下一行）。"""
        rect = (ctx.window.region_to_screen_rect(list_region)
                if list_region else ctx.window.rect())
        if rect is None:
            return
        cx, cy = rect[0] + rect[2] // 2, rect[1] + rect[3] // 2
        step = 1
        delta = -step if dirn == "bottom" else step
        ctx.log(f"卡片贴着列表边缘({dirn})，微滚 {step} 格把被裁那半露出再找「参加」…", level="info")
        if self._debug_on(ctx):
            ctx.log(f"[调试] 微滚 dirn={dirn} step={step} 于列表中心 ({cx},{cy})。", level="debug")
        ctx.mouse.scroll(delta, cx, cy)

    def _make_rotation(self, ctx, records, step_fn, multi, switch_delay, tick, time_limit=0):
        """把「逐号 activate 切前台 + 非阻塞状态机推进」这套多开轮转包成 rotation.RotationConfig。

        运镖/宝图/秘境共用此辅助：
          · 窗口消失 → skip 不置 done（窗口可能恢复、下轮重试，节流告警）；
          · activate 失败 → 跳过该号本轮、节流告警；
          · time_limit>0 时作为总超时，并打各任务「到点自停」文案（非「降级」）。
        各任务只需传一个 step_fn(rec)（闭包绑定自己的 loop/regions/threshold）。record 须含
        ctx/state/done/dead_logged 字段（推进器用默认 get_ctx/get_state/is_done 读取）。
        让出判据见 core/rotation.py：step 后 state 没变=在等待就让出，监控态盯屏天然不空转。"""
        def on_window_gone(rec):
            if not rec["dead_logged"]:
                rec["ctx"].log("目标窗口不见了，跳过该号（其余号继续）。", level="warn")
                rec["dead_logged"] = True
            return "skip"

        def on_activate_fail(rec):
            if not rec.get("fg_warned"):
                rec["ctx"].log("未能切到前台（系统拒绝焦点抢占），本轮跳过、下轮重试。", level="warn")
                rec["fg_warned"] = True

        def step_once(rec):
            rec["fg_warned"] = False        # 能进来=activate 成功+窗口在 → 重置节流标志
            rec["dead_logged"] = False
            step_fn(rec)

        return rotation.RotationConfig(
            records=records, step_once=step_once,
            should_stop=ctx.should_stop, log=ctx.log,
            on_window_gone=on_window_gone, on_activate_fail=on_activate_fail,
            multi=multi, switch_delay=switch_delay, tick=tick,
            overall_timeout=(time_limit * 60 if time_limit > 0 else 0),
            timeout_msg=(f"已达时间上限 {time_limit} 分钟，停止。" if time_limit > 0 else None),
            jitter_ratio=ctx.cfg.get("humanize", {}).get("interval_jitter", 0.4))

    def _run_rotation_sequential(self, ctx, records, step_fn, multi, switch_delay, tick, time_limit=0):
        """多号【顺序执行】版轮转：一个号完整跑完（done）再切下一个号，不做跨号并行轮转。

        三界奇缘 / 趣味鉴赏这类「从头到尾一口气做一个号、再轮下个号」的任务走这套
        （用户拍板：多号轮询时一个号完成之后再继续下一个号）。单开（records 只有一个）
        行为与并行版完全一致。参数含义同 _make_rotation；time_limit 仍按整个多号过程的
        总上限计算，顺次跑时把剩余预算转给后面的号（到点自停 + 各任务文案）。"""
        start = time.time()
        for i, rec in enumerate(records):
            if ctx.should_stop():
                break
            if time_limit > 0:
                remain = time_limit * 60 - (time.time() - start)
                if remain <= 0:
                    ctx.log("已达总时间上限，停止。", level="warn")
                    break
                remain_min = max(0.001, remain / 60.0)
            else:
                remain_min = 0
            if i > 0:
                cur = getattr(rec["ctx"], "label", None) or f"号{i + 1}"
                ctx.log(f"── 上一个号已完成，轮到 {cur} ──", level="hit")
            rotation.run_rotation(self._make_rotation(
                ctx, [rec], step_fn, multi, switch_delay, tick, remain_min))
            if ctx.should_stop():
                break

    @staticmethod
    def _frame_diff(a, b):
        """两帧平均像素绝对差。形状不一致返回大值（视为仍在变化）。"""
        if a is None or b is None or a.shape != b.shape:
            return 999.0
        return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())

    def _click_region(self, ctx, region, speed=None):
        if not region:
            return False
        center = ctx.window.region_center_screen(region)
        if center is None:
            return False
        ctx.mouse.click(center[0], center[1], speed=speed)
        return True

    def _save_capture(self, ctx, scene, name):
        fname = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_") + str(name) + ".png"
        raw = str(CAPTURES_DIR / fname)
        vision.save_image(raw, scene)
        ctx.log(f"截图已保存: {vision.dated_path(raw)}", level="info")
        return fname

    def _debug_on(self, ctx):
        """「调试日志」开关（config.debug_log，设置页可勾）是否开启。
        昂贵诊断（额外扫描/存图）与 level="debug" 日志都以此为准，关时零开销。"""
        try:
            return bool((ctx.cfg or {}).get("debug_log", False))
        except Exception:
            return False

    def _diag_join_miss(self, ctx, scene, rect, col, x0, col_idx, tpl,
                        ex_local, ey_local, loop, hits, max_follow, best_d=None,
                        template_name=JOIN_BUTTON_TPL_KEY, label="参加"):
        """「认出卡片但找不到模板标识（join_button「参加」/ join_done「完成」）」时的诊断
        （仅调试开关开、且节流+限量时执行）。

        采集：本列 / 各列 / 全屏 raw 最高分（区分『真没有』vs『有但低于阈值』vs『标识在隔壁列』）、
        命中与 max_follow 拒绝详情；并存一张**标注截图**到 captures_debug/（调试开关控制）。
        只读，不改点击行为。
        节流键：loop.join_debug_cooldown_sec（默认 5s）、loop.join_debug_max_shots（默认 8 张/次运行）。"""
        if not self._debug_on(ctx) or scene is None or col is None or tpl is None:
            return
        now = time.time()
        if now - getattr(self, "_join_dbg_ts", 0.0) < float(loop.get("join_debug_cooldown_sec", 5.0)):
            return
        self._join_dbg_ts = now
        try:
            sh, sw = scene.shape[0], scene.shape[1]
            scols, col_w = self._activity_col_geom(ctx, sw, loop)
            x1 = int(round((col_idx + 1) * col_w))
            # 本行带（只认这一行标识的纵向容差）：越界即「本行标识没匹配上」，标注出来一眼可见
            row_half = float(max_follow) if max_follow else float(self._join_row_half(ctx, loop))
            ry0 = max(0, int(ey_local - row_half))
            ry1 = min(sh - 1, int(ey_local + row_half))
            lo, loc = vision.best_score(col, tpl)
            per_col = []
            for ci in range(scols):
                a, b = int(round(ci * col_w)), int(round((ci + 1) * col_w))
                sub = scene[:, max(0, a):min(sw, b)]
                s, _ = vision.best_score(sub, tpl) if sub.size else (0.0, None)
                per_col.append(round(s, 3))
            sg, locg = vision.best_score(scene, tpl)
            what = f"「{label}」标识" if template_name == "join_done" else f"「{label}」"
            ctx.log(
                f"[调试] 找{what}({template_name} 模板)失败 region={tuple(rect)} scene={sw}x{sh} "
                f"列#{col_idx + 1}/{scols} x=[{x0},{x1}] 行带y=[{ry0},{ry1}] "
                f"卡片局部=({ex_local},{ey_local}) "
                f"本列raw最高={lo:.3f}@{loc}，各列最高={per_col}，全屏raw最高={sg:.3f}@{locg}",
                level="debug")
            if hits:
                ctx.log(
                    f"[调试] 本列命中 {len(hits)} 个 ys={[h[1] for h in hits]} "
                    f"max_follow={max_follow:.0f} 最近距离={best_d} → 越出本行带被拒点。", level="debug")
            # 低阈值再扫一遍做标注：把「近失」候选也画出来
            cands = vision.match_multi(col, tpl, 0.5, max_hits=32)
            marks = [(x0 + c[0], c[1], c[2]) for c in cands]
            self._join_dbg_n = getattr(self, "_join_dbg_n", 0) + 1
            max_shots = int(loop.get("join_debug_max_shots", 8))
            if self._join_dbg_n > max_shots:
                ctx.log(f"[调试] 诊断截图已达上限 {max_shots} 张，本次不再存图。", level="debug")
                return
            fname = (datetime.datetime.now().strftime("%Y%m%d_%H%M%S_")
                     + f"dbg_join_{self.name}.png")
            note = (f"col#{col_idx + 1} x=[{x0},{x1}] row y=[{ry0},{ry1}] "
                    f"card=({ex_local},{ey_local}) best={lo:.2f}")
            # debug_snapshot 内部成功时已打「已存诊断截图」日志，这里不再重复打印
            ctx.debug_snapshot(
                "join_miss",
                scene=scene,
                rect=rect,
                note=note,
                col_x0=x0,
                col_x1=x1,
                row_y0=ry0,
                row_y1=ry1,
                card_xy=(ex_local, ey_local),
                hits=marks,
                tpl_wh=tpl.shape[::-1],
                filename=fname,
            )
        except Exception as e:
            ctx.log(f"[调试] 诊断异常（忽略）：{e}", level="debug")

    def _diag_join_ocr_miss(self, ctx, scene, rect, geom, loop, min_conf, accepted, max_follow):
        """OCR 找「参加」未命中时的调试诊断（仅调试开关开、节流+限量存 captures_debug/）。
        记录按钮区/行带/OCR 窄横带/卡片坐标、被拒命中（超出 max_follow）、OCR 原文字/分数。"""
        if not self._debug_on(ctx) or scene is None or geom is None:
            return
        now = time.time()
        if now - getattr(self, "_join_ocr_dbg_ts", 0.0) < float(loop.get("join_debug_cooldown_sec", 5.0)):
            return
        self._join_ocr_dbg_ts = now
        try:
            crop = scene[geom["oy0"]:geom["oy1"] + 1, geom["bx0"]:geom["bx1"]]
            raw = []
            try:
                if crop is not None and crop.size:
                    raw = ocr_mod.read_line_texts(crop, min_conf=0.0)
            except Exception:
                raw = []
            cx = geom["bx0"] + (geom["bx1"] - geom["bx0"]) / 2.0
            cy = geom["oy0"] + (geom["oy1"] - geom["oy0"] + 1) / 2.0
            texts = []
            for item in (raw or []):
                try:
                    texts.append((str(item[0]), float(item[1]), cx, cy))
                except (TypeError, ValueError, IndexError):
                    continue
            desc = "、".join(f"{t}({s:.2f})@({int(x)},{int(y)})" for t, s, x, y in texts) or "无"
            rejected = [f"({int(sx)},{int(sy)} d={abs(sy - geom['ey_local']):.0f})"
                        for _t, _s, sx, sy in (accepted or [])]
            ctx.log(
                f"[调试] 找「参加」(模板未命中→OCR兜底) 失败 region={tuple(rect)} "
                f"scene={geom['scene_w']}x{geom['scene_h']} "
                f"列#{geom['col_idx'] + 1}/{geom['cols']} 按钮区x=[{geom['bx0']},{geom['bx1']}] "
                f"行带y=[{geom['ry0']},{geom['ry1']}] OCR裁剪y=[{geom['oy0']},{geom['oy1']}] "
                f"卡片局部=({geom['ex_local']},{geom['ey_local']}) "
                f"min_conf={min_conf:.2f} max_follow={max_follow:.0f} "
                f"被拒/超带={rejected or '无'} OCR原文字={desc}", level="debug")
            self._join_dbg_n = getattr(self, "_join_dbg_n", 0) + 1
            max_shots = int(loop.get("join_debug_max_shots", 8))
            if self._join_dbg_n > max_shots:
                ctx.log(f"[调试] 诊断截图已达上限 {max_shots} 张，本次不再存图。", level="debug")
                return
            marks = [(sx, sy, s) for _t, s, sx, sy in texts]
            fname = (datetime.datetime.now().strftime("%Y%m%d_%H%M%S_")
                     + f"dbg_join_ocr_{self.name}.png")
            note = (f"OCR col#{geom['col_idx'] + 1} x=[{geom['x0']},{geom['x1']}] "
                    f"OCR x=[{geom['bx0']},{geom['bx1']}] y=[{geom['oy0']},{geom['oy1']}] "
                    f"row y=[{geom['ry0']},{geom['ry1']}] "
                    f"card=({geom['ex_local']},{geom['ey_local']})")
            ctx.debug_snapshot(
                "join_ocr_miss",
                scene=scene,
                rect=rect,
                note=note,
                col_x0=geom["x0"],
                col_x1=geom["x1"],
                row_y0=geom["ry0"],
                row_y1=geom["ry1"],
                ocr_x0=geom["bx0"],
                ocr_x1=geom["bx1"] - 1,
                ocr_y0=geom["oy0"],
                ocr_y1=geom["oy1"],
                card_xy=(geom["ex_local"], geom["ey_local"]),
                hits=marks,
                tpl_wh=self._join_ocr_box_size(geom),
                filename=fname,
            )
        except Exception as e:
            ctx.log(f"[调试] OCR 诊断异常（忽略）：{e}", level="debug")