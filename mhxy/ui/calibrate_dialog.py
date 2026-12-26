# -*- coding: utf-8 -*-
"""
标定对话框（全部在 GUI 内完成，无黑窗、无子进程）。

按任务的 `CALIBRATION` spec 驱动渲染（见 tasks/base.py Task.CALIBRATION），三类卡片：
1. 区域与按钮：框选区域 → 存为相对游戏窗口的 [x,y,w,h]，写入 tc["regions"][key]。
2. 标志模板：框选并裁图 → 存成 templates/tm_<key>.png（周常等共用同名 key 的任务按任务名加前缀，
   路径由 config.task_template_rel 给出），写入 tc["templates"][key]。
3. 要抢的装备（仅抢关注等 watchlist=True 的任务）：框选装备图标+名字进入候选列表，
   每件候选可点「加入监控 / 移除监控」切换是否进监控清单（执行时只监控监控清单里打开开关的）。

框选时把本助手窗口透明化，确保截图里只有游戏画面。新增任务无需改本文件，只要在 Task 上写 CALIBRATION。
"""

import time

import customtkinter as ctk

from . import theme as T
from .roi_overlay import select_roi_on_screen
from ..core import config as cfg_mod
from ..core import window as win_mod
from ..core import vision
from ..core.config import (EXCLUSIVE_SHARED_REGIONS, MULTI_TPL_KEYS,
                           SHARED_REGION_KEYS, SHARED_TPL_KEYS, tpl_paths)
from ..core.teaming import TEAM_CALIBRATION
from ..tasks import get_task
from ..tasks.dungeon_base import DUNGEON_CALIBRATION

# 非注册的「共享命名空间」标定 spec（key = 写入 cfg.tasks.<key>）。
# 组队/刷副本/公共区域都是跨任务共享资产、不是可运行任务（或同名任务不合用），故 get_task 拿不到，走这里。
# 取 spec 时先查 _VIRTUAL_SPECS 再 get_task，保证「dungeon」一定用共享副本标定、而非 DungeonTask 的组队标定。
_VIRTUAL_SPECS = {
    "teaming": ("组队（全局共享）", TEAM_CALIBRATION),
    "dungeon": ("刷副本（一次标定所有副本）", DUNGEON_CALIBRATION),
    "shared": ("公共区域（全局共享）", {
        "regions": [
            ("activity_list", "活动列表区域（所有任务共用）",
             "「活动」界面里那片卡片列表，滚轮在此翻找卡片。只标一次，宝图/运镖/秘境降妖/三界奇缘/抓鬼/刷副本全部通用。"),
            ("activity_card", "活动列表卡片大小（所有任务共用）",
             "框选活动列表里的【一整张活动卡片】（含图标/文字/右侧「参加」按钮，贴齐卡片四边），只取宽高 w/h："
             "找「参加」按钮的行带容差/列数/贴边判定按卡片宽高计算（滚轮固定每次 1 格，不依赖卡片尺寸）。"
             "只标一次，所有用活动列表的任务通用。"),
            ("bag_list", "背包列表区域（所有任务共用）",
             "打开背包后那片物品列表，滚轮在此翻找道具。只标一次，宝图挖宝/整理背包通用。"),
            # 拓印临摹资产（tuoying_area / tuoying_title / tuoying_upload）已迁到「工具」页「拓印」（tasks.tuoying），
            # 见默认配置块注释与 TUOYING_TPL_KEYS——刷副本遇「拓印」弹窗全部共用，别在这标。
        ],
        "templates": [
            ("battle_flag", "战斗界面标志",
             "进战斗后独有的画面元素（战斗面板/技能栏等）。运镖/宝图靠它在战斗期暂停「运镖结束/静止」判定——必标，"
             "不标会一进战斗就被误判结束；抓鬼靠它判「是否已进战」，超时就补点小闹钟寻路（可选，未标不启用）；"
             "秘境仅日志诊断。所有任务共用，框一次即可。"),
            ("clock", "小闹钟(寻路)",
             "任务栏那个「小闹钟」图标，点它寻路到当前目标。刷副本（副本内寻路/每轮收尾）与抓鬼（点任务条目寻路）必标——"
             "原来分别在「刷副本」「抓鬼」各自标定里各标一份，其实是同一个图标，现统一移到这里，标一次全通用。"),
            ("join_button", "参加按钮",
             "(可选)活动列表里每张活动卡片右侧那枚「参加」按钮。找「参加」时优先用它在本条目所属列内做模板匹配；"
             "未标定或本帧未命中时自动走 OCR 识别「参加」兜底，不标也能用。"
             "原来各任务标定里各标一份（其实是同一枚按钮），现统一移到这里，标一次全任务通用；已标过任一旧任务参加按钮的会自动沿用、无需重标。",
             True),
            ("flag_next_map", "「使用」按钮",
             "挖完藏宝图后游戏自动弹出的继续按钮。宝图挖宝续挖必标——原在宝图自身标定里标，现已统一移到这里，"
             "标一次全通用（未来「弹『使用』继续」类玩法直接复用）。注：红/蓝补充已改为开背包双击药水，不再用这张。"),
            ("gg_next", "确定按钮",
             "抓鬼每场战斗打完弹出的「是否继续」弹窗里，那个「确定」按钮——点它自动寻路回任务 NPC 领下一轮"
             "（最后一轮不点）；它同时是脚本判定「这一轮打完」的结束信号。抓鬼必标——原在抓鬼自身标定里"
             "（曾显示为「继续按钮」），现已统一移到这里，已标过的会自动沿用、无需重标；红/蓝不足补充第 1 步「确定」也复用它。"),
            ("buy_button", "购买按钮",
             "商城/摆摊窗口里的「购买」按钮。抢关注下单时点它（原在抢关注自身标定里标，已迁到这里，旧标定自动沿用、无需重标）；"
             "红/蓝不足补充时第 2 步「购买」也复用这一张（买完转去开背包找药水双击）。所有任务共用。"),
            ("market_ui", "摆摊界面标识",
             "(可选)摆摊/关注列表界面上独有的标题或图标（仅该界面才有、要独特）。抢关注进场前用它判断是否已在摆摊界面"
             "（在就跳过进商城直接刷新）；抢非珍品下单前用它确认当前仍在摆摊界面（不在则视为不是目标道具、不下单）。"
             "原在抢关注自身标定里，现统一移到这里，抢关注与抢非珍品共用同一张；不标=抢关注每次自动进商城、抢非珍品无法通过启动检查。", True),
            ("refresh_1", "「坊」标识",
             "刷新时依次点「坊」标识→「摊」标识（不点条目进货架）；没识别到「坊」时改点「摊」兜底。"
             "原在抢关注/抢非珍品各自标定里，现统一移到这里，两个任务共用同一套刷新标识、标一次即可。"),
            ("refresh_2", "「摊」标识",
             "刷新时先点「坊」标识之后点它；没识别到「摊」时改点「坊」兜底。"
             "原在抢关注/抢非珍品各自标定里，现统一移到这里，两个任务共用同一套刷新标识、标一次即可。"),
            ("hpmp_popup", "补充红/蓝弹窗标识",
             "(可选·形态①)红/蓝不足时游戏先弹「补充红/蓝」提示框，框该提示框上独有的一块画面元素（标题/图标等，一小块即可）。"
             "守卫认出它会先点「确定」(gg_next) 再进购买界面。只看到「确定按钮」不会误触发（那本是抓鬼每轮都出现的按钮）。"
             "本项与下面「红/蓝购买界面标识」至少标一个，购买按钮+药水图标标齐后才启用。所有任务共用。", True),
            ("hpmp_shop_flag", "红/蓝购买界面标识",
             "(可选·形态②)红/蓝不足时【有时不弹提示框、直接弹购买（商城）界面】，框该购买界面上独有的元素（标题/药水图标等，一小块即可）。"
             "守卫认出它会跳过「确定」、直接点「购买」。不能只凭通用「购买」按钮触发（那也是抢关注/普通商城的按钮，会误买），"
             "故必须标这个专属标识。与「补充红/蓝弹窗标识」至少标一个。所有任务共用。", True),
            ("hp_potion", "红药图标(背包里)",
             "(可选)背包里【红药（回血药水）】图标的样子，框图标本身。红/蓝补充点完「购买」后会关掉商城、打开背包，"
             "在背包列表区滚轮翻找这个图标并双击使用一瓶；找不到就跳过。红/蓝药至少标一个守卫才启用，两个都标则各双击一瓶。", True),
            ("mp_potion", "蓝药图标(背包里)",
             "(可选)背包里【蓝药（回蓝药水）】图标的样子，框图标本身。与红药同理：补充时开背包找到就双击一瓶，找不到跳过。", True),
            ("gg_cancel", "提醒弹窗取消按钮", "(可选)抓鬼点「领取抓鬼任务」后【可能】弹出的提醒弹窗里的「取消」按钮。"
             "弹窗挡着会点不到下一步任务条目，识别到就自动点掉；不标=弹窗时不处理（可能卡住）。原在抓鬼自身标定里，现已移到这里。", True),
            ("join_done", "完成标识", "(可选)活动卡片右侧代表「今日已完成/已参加完」的标识。"
             "脚本认出活动卡片却没找到「参加」按钮时，会在同列同排附近尝试匹配它；"
             "命中则判该任务本号已完成（宝图特例：转入挖宝阶段）。" , True),
            ("shop_icon", "商城图标", "(可选)主界面顶部的「商城」按钮图标。脚本用它在任意任务里判断「当前是否回到主界面」（能找到=主界面）。所有任务共用，标一次即可。", True),
            ("activity_icon", "活动图标", "(可选)主界面顶部的「活动」按钮图标。与商城图标同处标定，供后续界面判定复用。所有任务共用。", True),
            ("popup_close", "弹窗关闭按钮(×)", "(可选)活动/公告类弹窗右上角的「×」关闭按钮。脚本「弹窗守卫」在任务等待期会自动把它点掉、防止弹窗挡画面导致流程中断（点不掉会按 Esc 兜底）；不标=不启用弹窗守卫。所有任务共用。", True),
            ("activity_ui_flag", "活动界面标志", "(可选)「活动」界面打开后独有的画面元素（如活动面板标题/顶栏）。标了它，脚本发完「打开活动」快捷键后会先等这个标志出现、确认界面真的弹好了，再开始滚轮翻找活动卡片——避免界面没弹到位就空翻。不标=沿用原先的固定等待时长。所有任务共用。", True),
            ("daily_activity_tab", "日常活动标签", "(可选)活动界面顶部的「日常活动」标签页。打开活动界面后先点它切到日常列表，再找卡片。不标=直接在当前列表找卡片（兼容旧版）。", True),
            ("panel_close", "面板关闭按钮(×)", "(可选)背包/商城/人物信息等面板右上角的「×」关闭按钮。收尾关背包时（宝图挖完藏宝图后、整理背包跑完后）点它回主界面——直接点面板自己的关闭按钮，比逐层按 Esc 更可靠、不会误关别的层；红/蓝补充购买完也用它关购买窗口（找不到则按 Esc 兜底）。不标=沿用按 Esc 回主界面的旧方式。所有任务共用。", True),
            ("back_close", "返回主界面关闭按钮(×)", "(可选·可标多张)各种面板/弹窗右上角的「×」。脚本「返回主界面」时先在画面里找它：命中就点掉、没命中才退回按 Esc / 右键。"
             "游戏里不同界面的×样式常常不同，所以这里可以【反复点「＋ 框选添加」标多张】，运行时逐张匹配、认出任意一张即可。不标=沿用原 Esc/右键逐层返回。所有任务共用。", True),
        ],
        "watchlist": False,
    }),
}


# ----------------------------------------------------------------------
# 「无弹窗」直接标定：供「标定队长ID」这类只标一项的快捷入口复用——点一下就直接在
# 当前屏幕框选，不再开 CalibrateDialog 窗口。逻辑与 CalibrateDialog._grab_roi 同源
# （藏起界面→当前屏幕框选→按落点反查参照窗口算相对坐标），抽成模块级函数共享。
# ----------------------------------------------------------------------
def grab_roi_on_app(app, cfg, prompt, with_crop=False, toast=None, alpha_windows=None,
                    require_window=True):
    """在【当前屏幕】框选一块区域，返回 (rel_roi, crop)；失败/取消返回 (None, None)。
    不激活/不切前台：你把哪个号摆在前面就标到哪个，框完按落点反查参照窗口算相对坐标。
    toast: 可选回调 toast(msg, color)；alpha_windows: 框选期间临时隐身的窗口（默认仅 app）。
    require_window=False 时**只取图**、不查游戏窗口：找不到窗口也照样弹框选层（退到主屏），
    也不校验「框选是否落在窗口内」——给「只要像素图、坐标无所谓」的调用方用（账号卡片/头像图模板）。
    那种场景若还硬要求先找到游戏窗口，用户只会看到「界面闪一下、框选层不弹」（已踩）。"""
    title = cfg.get("window_title", "梦幻西游")
    offset = cfg.get("window_offset", [0, 0])
    windows = alpha_windows or (app,)

    def _set_alpha(a):
        for w in windows:
            try:
                w.attributes("-alpha", a)
            except Exception:
                pass

    # 总是找一下游戏窗口：找到就用它的中心决定框选层弹在哪块屏（多开/副屏场景必需）；
    # 只有 require_window=True 时「找不到」才算失败。require_window=False 找不到就退主屏照弹。
    hint_wins = win_mod.locate_all(title, offset)
    if require_window and not hint_wins:
        if toast:
            toast(f"没找到游戏窗口（标题含「{title}」），请先打开游戏。", T.WARN)
        return None, None
    hr = hint_wins[0].rect() if hint_wins else None
    center = (hr[0] + hr[2] // 2, hr[1] + hr[3] // 2) if hr else None
    if not require_window and not hint_wins and toast:
        toast("没找到游戏窗口，仍可框选 —— 请确认框的是游戏画面里的账号卡片。", T.WARN)

    _set_alpha(0.0)
    try:
        app.update_idletasks()
    except Exception:
        pass
    time.sleep(0.12)

    try:
        result = select_roi_on_screen(app, prompt, around_point=center, with_crop=with_crop)
    finally:
        _set_alpha(1.0)
        try:
            app.lift()
            app.focus_force()
        except Exception:
            pass

    if with_crop:
        roi_abs, crop = result
    else:
        roi_abs, crop = result, None
    if roi_abs is None:
        return None, None
    if not require_window:
        return roi_abs, crop      # 只要图：坐标没意义，跳过下面「必须在窗口内」的校验

    cx = roi_abs[0] + roi_abs[2] // 2
    cy = roi_abs[1] + roi_abs[3] // 2
    ref = win_mod.window_at_point(title, offset, cx, cy)
    wr = ref.rect() if ref else None
    if wr is None:
        if toast:
            toast("框选区域不在任何游戏窗口内：请把要标的窗口移到前面，框在它的画面里。", T.WARN)
        return None, None
    # 注意：这里【不得】顺带改写 targets.base_size——基准尺寸只由「设为基准」按钮显式设置，
    # 标定框选时静默覆盖会让用户发现基准「自己变了」（已踩坑）。
    rel = [roi_abs[0] - wr[0], roi_abs[1] - wr[1], roi_abs[2], roi_abs[3]]
    return rel, crop


def calibrate_template_direct(app, task_name, key, name, toast=None, out_rel=None, prompt=None,
                              require_window=True, alpha_windows=None):
    """无向导直接框选一张模板图，写进 cfg.tasks.<task_name>.templates[key] 并返回 True=已保存
    （如组队队长ID：直接标定就指向 task_name="teaming", key="leader_id"）。

    out_rel: 指定落盘相对路径时用它存图，且**不写** config 的 templates[key]——给「账号库」这类
        自管物理槽的调用方用（存完自己复制进槽，config 里不该留一个指不到的点位）。None=默认行为。
    require_window: 传 out_rel 时应一并传 False——只要像素图，不该因为「先没找到游戏窗口」而
        静默失败（表现为界面闪一下、框选层不弹）。
    alpha_windows: 框选期间一并隐身（透明度 0）的窗口，默认仅 app；弹窗类调用方应把自身也传进来
        （如账号库/标定对话框），否则它自己不透明、会被冻结截图收进去。"""
    cfg = cfg_mod.load_config()
    rel, crop = grab_roi_on_app(app, cfg, prompt or f"请选{name}，点击后拖动框选",
                                with_crop=True, toast=toast, require_window=require_window,
                                alpha_windows=alpha_windows)
    if rel is None:
        return False
    if crop is None or crop.size == 0:
        if toast:
            toast("截图失败，请重试。", T.DANGER)
        return False
    rel_path = out_rel or cfg_mod.task_template_rel(task_name, key)
    if not vision.save_image(rel_path, crop):
        if toast:
            toast("保存截图失败。", T.DANGER)
        return False
    # 模板图已变：清掉内存里的模板缓存，避免重标后仍用旧图（load_template 会按路径缓存）
    vision.clear_template_cache()
    if out_rel is None:
        tc = cfg_mod.task_config(cfg, task_name)
        tc.setdefault("templates", {})[key] = rel_path
        cfg_mod.set_task_config(cfg, task_name, tc)
        cfg_mod.save_config(cfg)
    return True


def _pick_cols(n):
    """按缩略图张数选画廊列数。用户拍板：标定太长时按「尽量均匀分行」原则适当加宽、增加每行卡片数。
    策略：在 [2, 上限] 列里优先选「行数最少」（加宽降低高度），并列时选「末行最满（最均匀）」。
    上限随 n 增大（小数量不滥用宽列）：n≤4→2 列，≤6→3 列，更多→4 列。"""
    import math
    if n <= 1:
        return 2
    max_cols = 2 if n <= 4 else (3 if n <= 6 else 4)
    best, best_key = 2, None
    for c in range(2, max_cols + 1):
        rows = math.ceil(n / c)
        empty = c - (n - (rows - 1) * c)   # 末行空位数（越小越均匀）
        key = (rows, empty)                # 先比行数，再比空位
        if best_key is None or key < best_key:
            best, best_key = c, key
    return best


class CalibrateDialog(ctk.CTkToplevel):
    def __init__(self, app, task_name="sniper", on_done=None, only=None, exclude=None):
        """only: 可选的 key 白名单——只渲染这些区域/模板项（其余隐藏）。None=渲染全部项。
        exclude: 可选的 key 黑名单——隐藏这些项（如组队全套标定排除 leader_id，因它已被
        「标定队长ID」按钮单独标）。only 与 exclude 写入的都是同一命名空间，多处入口天然同步。"""
        super().__init__(app)
        self.app = app
        self.fonts = app.fonts
        self.on_done = on_done
        self.task_name = task_name

        if task_name in _VIRTUAL_SPECS:
            title_name, self.spec = _VIRTUAL_SPECS[task_name]
        else:
            task_cls = get_task(task_name)
            if task_cls is not None:
                self.spec = getattr(task_cls, "CALIBRATION",
                                    {"regions": [], "templates": [], "watchlist": False})
                title_name = getattr(task_cls, "title", task_name)
            else:
                self.spec = {"regions": [], "templates": [], "watchlist": False}
                title_name = task_name

        if only:
            only = set(only)
            self.spec = {
                "regions": [it for it in self.spec.get("regions", []) if it[0] in only],
                "templates": [it for it in self.spec.get("templates", []) if it[0] in only],
                "watchlist": False,
            }
        if exclude:
            exclude = set(exclude)
            self.spec = {
                "regions": [it for it in self.spec.get("regions", []) if it[0] not in exclude],
                "templates": [it for it in self.spec.get("templates", []) if it[0] not in exclude],
                "watchlist": self.spec.get("watchlist", False),
            }

        self.cfg = cfg_mod.load_config()
        self.tc = cfg_mod.task_config(self.cfg, task_name)
        if self.spec.get("watchlist"):
            self._migrate_watchlist_to_candidates()

        # 标定坐标依赖窗口尺寸：若当前选择的窗口和基准尺寸不一致，打开时提醒先去「调整窗口」还原。
        self._base_warn = self._base_size_mismatch()

        # 缩略图画廊列数：模板/装备越多列越多，行尽量匀（_pick_cols）；窗口随列数适当加宽。
        n_items = len(self.spec.get("templates", []))
        if self.spec.get("watchlist"):
            n_items = max(n_items, len(self.tc.get("candidates", []) or []),
                          len(self.tc.get("watchlist", []) or []))
        has_gallery = bool(self.spec.get("templates")) or bool(self.spec.get("watchlist"))
        self.n_cols = max(2, _pick_cols(n_items)) if has_gallery else 2
        win_w = {2: 680, 3: 800, 4: 940}.get(self.n_cols, 680)

        self.title(f"标定 · {title_name}")
        self.geometry(f"{win_w}x640")
        self.minsize(560, 420)
        self.configure(fg_color=T.BG)
        self.transient(app)

        self.region_rows = {}
        self.template_rows = {}          # 兼容保留（模板改走缩略图画廊后已不用）
        self.template_grid = None        # 模板缩略图画廊容器（_render_templates 填充）
        self._thumbs = []                # 防缩略图被 GC（_refresh 开头清空再重建）
        self._full_window_keys = set()   # 支持「留空=整窗」的大检测区 key
        self.item_list = None

        self._build()
        self._refresh()
        self.after(120, self._center_on_app)

    # ------------------------------------------------------------------
    def _center_on_app(self):
        try:
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _base_size_mismatch(self):
        """当前选中的窗口里，有没有和基准尺寸 targets.base_size 不一致的？
        有则返回 (base_w, base_h, [(w,h), ...])，没有/找不到窗口返回 None。
        选择逻辑与任务一致（单开 single_index / 多开 multi_indices），见 core.window.resolve_targets。"""
        try:
            target = self.cfg.get("targets") or {}
            base = target.get("base_size")
            if not base or len(base) < 2:
                return None
            wins = win_mod.resolve_targets(self.cfg.get("window_title", "梦幻西游"),
                                           self.cfg.get("window_offset", [0, 0]), target)
            if not wins:
                return None
            bw, bh = int(base[0]), int(base[1])
            off = []
            for w in wins:
                r = w.rect()
                if r and (int(r[2]), int(r[3])) != (bw, bh):
                    off.append((int(r[2]), int(r[3])))
            return (bw, bh, off) if off else None
        except Exception:
            return None

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.grid(row=0, column=0, sticky="nsew", padx=4, pady=(4, 0))
        body.grid_columnconfigure(0, weight=1)
        T.tune_scroll_speed(body)

        row = 0
        top = ctk.CTkFrame(body, fg_color="transparent")
        top.grid(row=row, column=0, sticky="ew", padx=16, pady=(14, 8)); row += 1
        ctk.CTkLabel(top, text="标定向导", font=self.fonts["title"], text_color=T.TEXT).pack(anchor="w")
        sub = ctk.CTkLabel(top, text="先把游戏切到对应界面，再按提示逐项框选。框选时本助手会临时隐身。",
                     justify="left", font=self.fonts["small"], text_color=T.TEXT_DIM)
        sub.pack(fill="x", pady=(4, 0))
        T.bind_wraplength(sub)

        # 窗口尺寸和基准不一致时的提醒条（标定坐标依赖窗口尺寸，先还原到基准再标）
        bwarn = getattr(self, "_base_warn", None)
        if bwarn is not None:
            bw, bh, off = bwarn
            sizes = "、".join(f"{w}×{h}" for w, h in dict.fromkeys(off))
            warn = ctk.CTkFrame(body, fg_color=T.WARN, corner_radius=T.RADIUS_SM)
            warn.grid(row=row, column=0, sticky="ew", padx=16, pady=(0, 10)); row += 1
            wt = (f"⚠ 当前选中的窗口是 {sizes}，和基准尺寸 {bw}×{bh} 不一致！"
                  f"框选坐标是按窗口尺寸记的——请先去起始页「🐉 日常任务」卡点「调整窗口」还原到基准"
                  f"（或在窗口清单里重新「设为基准」），否则标出来的坐标会和跑任务时对不上。")
            wl = ctk.CTkLabel(warn, text=wt, font=self.fonts["small"],
                              text_color="#302405", justify="left")
            wl.pack(fill="x", padx=12, pady=10)
            T.bind_wraplength(wl, padding=24)

        # ① 区域与按钮
        regions = self.spec.get("regions", [])
        if regions:
            rcard = self._card(body, row); row += 1
            ctk.CTkLabel(rcard, text="① 区域与按钮", font=self.fonts["h2"], text_color=T.TEXT).grid(
                row=0, column=0, columnspan=3, sticky="w", padx=16, pady=(14, 6))
            has_shared = any(it[0] in SHARED_REGION_KEYS for it in regions)
            has_tuoying_region = any(it[0] == "tuoying_area" for it in regions)
            rhint_text = "这些只是记录屏幕上一块位置（坐标），本身没有图片；标好会显示「● 已框选」和具体坐标 [x,y,w,h]。"
            if has_shared:
                rhint_text += ("「活动列表区域 / 活动列表卡片大小 / 背包列表区域」是所有任务【共用】的区域："
                               "在这里标一次，宝图/运镖/秘境/奇缘/抓鬼/刷副本/周常等各任务自动通用。")
            if has_tuoying_region:
                rhint_text += "「拓印描摹绘制区（可选）」刷副本遇拓印临摹时自动描；不标=遇弹窗转手动。"
            rhint = ctk.CTkLabel(rcard, text=rhint_text,
                         font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left")
            rhint.grid(row=1, column=0, columnspan=3, sticky="ew", padx=16, pady=(0, 4))
            T.bind_wraplength(rhint, padding=32)
            for i, item in enumerate(regions):
                key, orig_name, desc = item[0], item[1], item[2]
                name = orig_name + "（全局共用）" if key in EXCLUSIVE_SHARED_REGIONS else orig_name
                full_window = len(item) > 3 and bool(item[3])   # 第4元素=True 表示可整窗
                if full_window:
                    self._full_window_keys.add(key)
                self._spec_row(rcard, 2 + i, key, name, desc, self.region_rows,
                               lambda k=key, n=orig_name: self._calibrate_region(k, n),
                               full_window=full_window)
            ctk.CTkFrame(rcard, fg_color="transparent", height=8).grid(row=99, column=0)

        # ② 标志模板（框选裁图）
        templates = self.spec.get("templates", [])
        if templates:
            tcard = self._card(body, row); row += 1
            ctk.CTkLabel(tcard, text="② 标志模板（框选裁图）", font=self.fonts["h2"], text_color=T.TEXT).grid(
                row=0, column=0, sticky="w", padx=16, pady=(14, 6))
            thint = ctk.CTkLabel(tcard, text="框小而独特的区域（按钮/文字/图标），别框会变的数字或背景。",
                         font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left")
            thint.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 6))
            T.bind_wraplength(thint, padding=32)
            grid = ctk.CTkFrame(tcard, fg_color="transparent")
            grid.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 10))
            for c in range(self.n_cols):
                grid.grid_columnconfigure(c, weight=1, uniform="tpl")
            self.template_grid = grid

        # ③ 要抢的装备候选列表（仅 watchlist=True 的任务）
        if self.spec.get("watchlist"):
            self._build_watchlist_card(body, row); row += 1

        # 底部固定「完成」
        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.grid(row=1, column=0, sticky="ew", padx=20, pady=(4, 16))
        bottom.grid_columnconfigure(0, weight=1)
        self.status_lbl = ctk.CTkLabel(bottom, text="", font=self.fonts["small"], text_color=T.TEXT_DIM)
        self.status_lbl.grid(row=0, column=0, sticky="w")
        ctk.CTkButton(bottom, text="完成", font=self.fonts["btn"], width=110, height=38,
                      corner_radius=T.RADIUS_SM, fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER, text_color=T.ON_ACCENT,
                      command=self._close).grid(row=0, column=1, sticky="e")

    def _card(self, parent, grid_row):
        c = ctk.CTkFrame(parent, fg_color=T.SURFACE, corner_radius=T.RADIUS,
                         border_width=1, border_color=T.BORDER)
        c.grid(row=grid_row, column=0, sticky="ew", padx=16, pady=(8, 8))
        c.grid_columnconfigure(0, weight=1)
        return c

    def _spec_row(self, card, grid_row, key, name, desc, store, command, full_window=False):
        row = ctk.CTkFrame(card, fg_color=T.SURFACE_2, corner_radius=T.RADIUS_SM)
        row.grid(row=grid_row, column=0, sticky="ew", padx=12, pady=4)
        row.grid_columnconfigure(0, weight=1)
        txt = ctk.CTkFrame(row, fg_color="transparent")
        txt.grid(row=0, column=0, sticky="w", padx=12, pady=8)
        ctk.CTkLabel(txt, text=name, font=self.fonts["body_b"], text_color=T.TEXT).pack(anchor="w")
        ctk.CTkLabel(txt, text=desc, font=self.fonts["small"], text_color=T.TEXT_DIM).pack(anchor="w")
        # 已框选时显示具体坐标 [x,y,w,h]（相对游戏窗口左上角），方便核对落点是否正确
        coord = ctk.CTkLabel(txt, text="", font=(T.MONO_FAMILY, 11), text_color=T.ACCENT)
        coord.pack(anchor="w", pady=(2, 0))
        status = ctk.CTkLabel(row, text="", font=self.fonts["small"], width=90)
        status.grid(row=0, column=1, padx=6)
        # 可整窗的大检测区：多给一个「用整窗」按钮（把该区清空＝整窗检测）
        if full_window:
            ctk.CTkButton(row, text="用整窗", font=self.fonts["small"], width=58, height=30,
                          corner_radius=T.RADIUS_SM, fg_color="transparent", hover_color=T.BORDER, text_color=T.TEXT,
                          border_width=1, border_color=T.BORDER,
                          command=lambda k=key, n=name: self._use_full_window(k, n)).grid(
                              row=0, column=2, padx=(0, 4))
        ctk.CTkButton(row, text="框选", font=self.fonts["body"], width=72, height=30,
                      corner_radius=T.RADIUS_SM, fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER, text_color=T.ON_ACCENT,
                      command=command).grid(row=0, column=3, padx=(6, 12))
        store[key] = {"status": status, "coord": coord}

    def _use_full_window(self, key, name):
        """把某个可整窗的大检测区清空 → 运行时用整个窗口当检测区。"""
        regions, save = self._target_regions(key)
        regions[key] = None
        save()
        self._refresh()
        self._toast(f"「{name}」已设为整窗检测（无需框选）", T.SUCCESS)

    def _build_watchlist_card(self, parent, grid_row):
        icard = self._card(parent, grid_row)
        head = ctk.CTkFrame(icard, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="③ 要抢的装备（候选列表）", font=self.fonts["h2"], text_color=T.TEXT).grid(
            row=0, column=0, sticky="w")
        ctk.CTkButton(head, text="＋ 框选添加", font=self.fonts["body"], width=110, height=32,
                      corner_radius=T.RADIUS_SM, fg_color=T.SUCCESS, hover_color=T.SUCCESS_HOVER,
                      text_color=T.BG, command=self._add_item).grid(row=0, column=1, sticky="e")
        ihint = ctk.CTkLabel(icard, text="提示：连「图标 + 名字」一起框，别框价格（价格会变，框了反而认不出）。"
                                         "框选的装备进入候选列表；点「加入监控 / 移除监控」切换是否加入监控清单。"
                                         "执行任务时只监控监控清单里打开开关的道具。",
                     font=self.fonts["small"], text_color=T.TEXT_DIM, justify="left")
        ihint.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 6))
        T.bind_wraplength(ihint, padding=32)
        self.item_list = ctk.CTkFrame(icard, fg_color="transparent")
        self.item_list.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 12))
        for c in range(self.n_cols):
            self.item_list.grid_columnconfigure(c, weight=1, uniform="wl")

    # ------------------------------------------------------------------
    # 框选：藏起自己 -> 截图框选 -> 复原。返回 (rel_roi, crop)
    # ------------------------------------------------------------------
    def _grab_roi(self, prompt, with_crop=False):
        # 框选逻辑抽进模块级 grab_roi_on_app（与「无弹窗直接标定」共享）：不激活/不切前台，
        # 只在【当前屏幕】框选，框完按落点反查参照窗口算相对坐标——你把哪个号摆前面就标到哪个。
        # 这里多传 self 让对话框自身也一并隐身，且复用 self.cfg（_save() 随后会回存 task_config）。
        return grab_roi_on_app(self.app, self.cfg, prompt, with_crop=with_crop,
                               toast=self._toast, alpha_windows=(self.app, self))

    # ---- 区域标定 ----
    def _shared_tc(self):
        """共享公共区域配置块（tasks.shared）：activity_list/activity_card/bag_list 标定都写这里。
        公共标定对话框（task_name="shared"）直接复用 self.tc，避免区域/模板各自保存时互相覆盖。"""
        if self.task_name == "shared":
            return self.tc
        return cfg_mod.task_config(self.cfg, "shared")

    def _target_regions(self, key):
        """区域 key 的归属：共享区（活动/背包列表，见 EXCLUSIVE_SHARED_REGIONS）写 tasks.shared，
        其余写本任务自身。返回 (regions 字典, 入库保存函数)。
        注意：task_config() 每次返回全新深拷贝，共享键的保存必须沿用【本次所发】的那份拷贝，
        不能重新 _shared_tc() 再回写（否则新写入的值会被未变过的拷贝盖掉，标了等于没标）。"""
        if key in EXCLUSIVE_SHARED_REGIONS:
            tc = self._shared_tc()
            regions = tc.setdefault("regions", {})

            def _save_shared_tc():
                cfg_mod.set_task_config(self.cfg, "shared", tc)
                cfg_mod.save_config(self.cfg)

            return regions, _save_shared_tc
        return self.tc.setdefault("regions", {}), self._save

    def _calibrate_region(self, key, name):
        rel, _crop = self._grab_roi(f"框选「{name}」")
        if rel is None:
            return
        regions, save = self._target_regions(key)
        regions[key] = rel
        save()
        self._refresh()
        suffix = "（全局共用，其余任务自动生效）" if key in SHARED_REGION_KEYS else ""
        self._toast(f"已记录 {name}{suffix}：{rel}", T.SUCCESS)

    # ---- 标志模板标定（裁图存盘）----
    def _calibrate_template(self, key, name):
        rel, crop = self._grab_roi(f"框选「{name}」（会裁下来存成模板图）", with_crop=True)
        if rel is None:
            return
        if crop is None or crop.size == 0:
            self._toast("截图失败，请重试。", T.DANGER)
            return
        rel_path = cfg_mod.task_template_rel(self.task_name, key)
        if not vision.save_image(rel_path, crop):
            self._toast("保存模板图失败。", T.DANGER)
            return
        # 模板图已变：清掉模板内存缓存，避免重标后仍按路径命中旧图
        vision.clear_template_cache()
        self.tc.setdefault("templates", {})[key] = rel_path
        self._save()
        self._refresh()
        self._toast(f"已记录模板 {name}", T.SUCCESS)
        # 副本卡片模板要能在活动面板里分清「普通副本/侠士副本」卡与相邻活动卡——框到公共UI就会误点运镖。
        # 标注后立即用当前画面自检：模板同屏匹配到 ≥2 个格子 = 不独家，当场提醒重框，别等跑任务才发现。
        if key in ("entry_common", "entry_xiashi"):
            self._verify_card_tpl(key, crop)

    def _calibrate_multi_template(self, key, name):
        """多张模板键（如 back_close）追加标定：每点一次框一张、追加进列表，不清掉已标的。
        落盘文件名在 templates/tm_<key>.png 基础上依次加 _2、_3…，避免互相覆盖。"""
        vals = tpl_paths(self.tc.get("templates", {}).get(key))
        rel, crop = self._grab_roi(
            f"框选「{name}」第 {len(vals) + 1} 张（会裁下来存成模板图）", with_crop=True)
        if rel is None:
            return
        if crop is None or crop.size == 0:
            self._toast("截图失败，请重试。", T.DANGER)
            return
        base_rel = cfg_mod.task_template_rel(self.task_name, key)
        candidate = base_rel
        if candidate in vals:
            root = base_rel[:-4] if base_rel.lower().endswith(".png") else base_rel
            n = 2
            while f"{root}_{n}.png" in vals:
                n += 1
            candidate = f"{root}_{n}.png"
        if not vision.save_image(candidate, crop):
            self._toast("保存模板图失败。", T.DANGER)
            return
        vision.clear_template_cache()
        vals.append(candidate)
        self.tc.setdefault("templates", {})[key] = vals
        self._save()
        self._refresh()
        self._toast(f"已添加模板 {name}（共 {len(vals)} 张）", T.SUCCESS)

    def _remove_multi_template(self, key, idx):
        """删掉多张模板键里的第 idx 张（只改配置，不删磁盘图片，避免误删共用文件）。"""
        vals = tpl_paths(self.tc.get("templates", {}).get(key))
        if not (0 <= idx < len(vals)):
            return
        removed = vals.pop(idx)
        tpls = self.tc.setdefault("templates", {})
        tpls[key] = vals if vals else None
        self._save()
        self._refresh()
        self._toast(f"已删除一张模板（剩 {len(vals)} 张）：{removed}", T.TEXT_DIM)

    def _verify_card_tpl(self, key, crop):
        """「副本卡模板独特性」自检：把刚裁的模板在当前活动面板上扫一遍，若 ≥2 个格子都 ≥0.8，
        说明框到公共UI（曾因此误点运镖），当场改框卡上【独有图案】。只告警、不强制回退。"""
        try:
            dc = cfg_mod.task_config(self.cfg, "dungeon")
            region = (dc.get("regions") or {}).get("activity_list")
            if not region:
                return
            title = self.cfg.get("window_title", "梦幻西游")
            offset = self.cfg.get("window_offset", [0, 0])
            wins = win_mod.locate_all(title, offset)
            w = wins[0] if wins else None
            if w is None:
                return
            rect = w.region_to_screen_rect(region)
            if rect is None:
                return
            scene = win_mod.grab(rect)
            if scene is None:
                return
            hits = vision.match_multi(scene, crop, cfg_mod.match_threshold(self.cfg), nms_iou=0.05, max_hits=32)
            if not hits:
                return
            # 合并同格：横距 < 0.6 列宽、纵距 < 0.35 画高算同一格（一个卡面可能出两个紧邻峰值）
            # 列宽优先按公共标定的活动卡片宽度推导，未标卡片回退旧 activity_columns。
            card = (dc.get("regions") or {}).get("activity_card")
            if card and len(card) >= 4 and card[2] > 0:
                col_w = rect[2] / max(1, int(round(rect[2] / float(card[2]))))
            else:
                col_w = rect[2] / max(1, int((dc.get("loop") or {}).get("activity_columns", 2)))
            cells = []
            for (cx, cy, s) in hits:
                merged = False
                for c in cells:
                    if abs(c[0] - cx) < col_w * 0.6 and abs(c[1] - cy) < rect[3] * 0.35:
                        c[2] = max(c[2], s)
                        merged = True
                        break
                if not merged:
                    cells.append([cx, cy, s])
            if len(cells) >= 2:
                scores = "、".join(f"{c[2]:.2f}" for c in cells)
                self._toast(
                    f"⚠ {key} 这个框【不独家】：同屏有 {len(cells)} 张卡都 ≥0.8（{scores}），"
                    "其中必含镜像卡，跑起来仍会误点！请重新框选中卡面里【独有的图案/图标】"
                    "（避开标题栏、边框和公共背景），别嫌小。", T.WARN)
        except Exception:
            pass  # 自检失败不影响标定结果

    # ---- 候选装备列表 / 监控清单（watchlist）----
    @staticmethod
    def _same_item(a, b):
        """候选装备与监控清单条目是否同一件：优先按模板路径判断，缺路径时退回名字。"""
        if not a or not b:
            return False
        ta, tb = a.get("template"), b.get("template")
        if ta and tb:
            return ta == tb
        return a.get("name") == b.get("name")

    def _migrate_watchlist_to_candidates(self):
        """旧配置只有监控清单（watchlist）没有候选列表：把监控清单每件补进候选列表，
        保证打开标定对话框能在候选列表里看到并操作「移除监控」。"""
        cands = self.tc.setdefault("candidates", [])
        changed = False
        for it in (self.tc.get("watchlist") or []):
            if it.get("name") and not any(self._same_item(it, c) for c in cands):
                cands.append({"name": it.get("name"), "template": it.get("template")})
                changed = True
        if changed:
            self._save()

    def _is_monitored(self, cand):
        return any(self._same_item(cand, it) for it in (self.tc.get("watchlist") or []))

    def _add_item(self):
        rel, crop = self._grab_roi("框选要抢的装备（图标+名字，加入候选列表）", with_crop=True)
        if rel is None:
            return
        if crop is None or crop.size == 0:
            self._toast("截图失败，请重试。", T.DANGER)
            return
        name = self._ask_name()
        if not name:
            return
        rel_path = f"templates/{name}.png"
        if not vision.save_image(rel_path, crop):
            self._toast("保存模板图失败。", T.DANGER)
            return
        # 同名模板可能已存在于内存缓存（重截覆盖），清掉以免继续用旧图
        vision.clear_template_cache()
        self.tc.setdefault("candidates", []).append({"name": name, "template": rel_path})
        self._save()
        self._refresh()
        self._toast(f"已添加候选装备：{name}（点「加入监控」后可被执行任务监控）", T.SUCCESS)

    def _ask_name(self):
        dlg = ctk.CTkInputDialog(text="给这件装备起个名字（中英文均可）：", title="命名")
        raw = dlg.get_input()
        if raw is None:
            return None
        name = raw.strip().replace("/", "_").replace("\\", "_").replace(" ", "_")
        if not name:
            name = f"item_{int(time.time())}"
        existing = {it.get("name") for it in (self.tc.get("candidates") or [])}
        existing |= {it.get("name") for it in (self.tc.get("watchlist") or [])}
        base, n = name, 2
        while name in existing:
            name = f"{base}_{n}"
            n += 1
        return name

    def _add_to_watchlist(self, idx):
        """候选装备 → 加入监控清单（页面开关默认打开）。"""
        cands = self.tc.get("candidates", [])
        if not (0 <= idx < len(cands)):
            return
        cand = cands[idx]
        wl = self.tc.setdefault("watchlist", [])
        if self._is_monitored(cand):
            self._toast("该装备已在监控清单中。", T.TEXT_DIM)
            return
        wl.append({"name": cand.get("name", "?"),
                   "template": cand.get("template"),
                   "max_price": cand.get("max_price"),
                   "enabled": True})
        self._save()
        self._refresh()
        self._toast(f"已加入监控：{cand.get('name', '?')}", T.SUCCESS)

    def _remove_from_watchlist(self, idx):
        """候选装备 → 移出监控清单（候选仍保留在候选列表，模板图不删）。"""
        cands = self.tc.get("candidates", [])
        if not (0 <= idx < len(cands)):
            return
        cand = cands[idx]
        wl = self.tc.get("watchlist") or []
        kept = [it for it in wl if not self._same_item(cand, it)]
        if len(kept) == len(wl):
            self._toast("该装备不在监控清单中。", T.TEXT_DIM)
            return
        self.tc["watchlist"] = kept
        self._save()
        self._refresh()
        self._toast(f"已移除监控：{cand.get('name', '?')}（候选仍保留）", T.TEXT_DIM)

    def _delete_item(self, idx):
        """删除候选装备（若已在监控清单里一并移出监控；不删磁盘上的模板图）。"""
        cands = self.tc.get("candidates", [])
        if not (0 <= idx < len(cands)):
            return
        removed = cands.pop(idx)
        wl = self.tc.get("watchlist") or []
        kept = [it for it in wl if not self._same_item(removed, it)]
        if len(kept) != len(wl):
            self.tc["watchlist"] = kept
        self._save()
        self._refresh()
        self._toast(f"已删除候选：{removed.get('name', '?')}", T.TEXT_DIM)

    # ------------------------------------------------------------------
    def _refresh(self):
        self._thumbs.clear()
        # 公共区域（activity_list/bag_list）读共享件；其余读任务自身。共享区后标定等场景
        # 从共享件现读最新值（self.tc 是对话框打开时快照，不会自动带新写的共享值）。
        regions = dict(self.tc.get("regions", {}) or {})
        shared = self._shared_tc().get("regions", {}) or {}
        regions.update({k: v for k, v in shared.items() if v})
        for key, widgets in self.region_rows.items():
            status, coord = widgets["status"], widgets["coord"]
            reg = regions.get(key)
            if reg:
                status.configure(text="● 已框选", text_color=T.SUCCESS)
                # 显示 [x, y, w, h]（窗口内相对坐标），整数化避免长浮点
                try:
                    xywh = [int(round(float(v))) for v in reg[:4]]
                except (TypeError, ValueError):
                    xywh = list(reg)[:4]
                coord.configure(text=f"[x,y,w,h] = {xywh}")
            else:
                coord.configure(text="")
                if key in self._full_window_keys:
                    status.configure(text="○ 整窗(默认)", text_color=T.TEXT_DIM)
                else:
                    status.configure(text="○ 未标定", text_color=T.TEXT_DIM)
        self._render_templates()
        self._render_watchlist()

    # ---- 模板缩略图画廊（每次 _refresh 整段重画，照搬 leader_gallery 的范式）----
    def _render_templates(self):
        if self.template_grid is None:
            return
        from .common import load_thumb   # 延迟导入避免循环依赖
        for w in self.template_grid.winfo_children():
            w.destroy()
        saved = self.tc.get("templates", {})
        cell = 0                       # 多张模板会占多格，故用累计格位而非 enumerate 序号
        for item in self.spec.get("templates", []):
            key, name = item[0], item[1]
            optional = bool(len(item) > 3 and item[3])
            if key in MULTI_TPL_KEYS:
                # 多张模板键（如 back_close）：每张一个卡片（可单删）+ 末尾一张「＋ 框选添加」
                paths = tpl_paths(saved.get(key))
                for j, rel in enumerate(paths):
                    r, col = divmod(cell, self.n_cols); cell += 1
                    thumb = load_thumb(rel, self._thumbs, max_h=46)
                    self._thumb_card(self.template_grid, r, col,
                                     name=f"{name} #{j + 1}", thumb=thumb,
                                     has_path=True, rel=rel, btn_text="删除", danger_btn=True,
                                     btn_cmd=lambda k=key, idx=j: self._remove_multi_template(k, idx))
                r, col = divmod(cell, self.n_cols); cell += 1
                self._thumb_card(self.template_grid, r, col,
                                 name=f"{name}（可多标）", thumb=None,
                                 has_path=False, rel=None, btn_text="＋ 框选添加",
                                 btn_cmd=lambda k=key, n=name: self._calibrate_multi_template(k, n),
                                 optional=optional)
                continue
            r, col = divmod(cell, self.n_cols); cell += 1
            rel = saved.get(key)
            thumb = load_thumb(rel, self._thumbs, max_h=46) if rel else None
            self._thumb_card(self.template_grid, r, col, name=name,
                             thumb=thumb, has_path=bool(rel), rel=rel,
                             btn_text=("重新标定" if thumb is not None else "去标定"),
                             btn_cmd=lambda k=key, n=name: self._calibrate_template(k, n),
                             optional=optional)

    # ---- 候选装备缩略图画廊（watchlist=True 的任务）----
    def _render_watchlist(self):
        if self.item_list is None:
            return
        from .common import load_thumb
        for w in self.item_list.winfo_children():
            w.destroy()
        cands = self.tc.get("candidates", []) or []
        if not cands:
            empty = ctk.CTkLabel(self.item_list,
                                 text="还没有候选装备，点右上「＋ 框选添加」；\n"
                                      "再点候选上的「加入监控」加入监控清单。",
                         font=self.fonts["body"], text_color=T.TEXT_DIM, justify="left")
            empty.grid(row=0, column=0, columnspan=self.n_cols, sticky="ew", padx=12, pady=16)
            T.bind_wraplength(empty, padding=20)
            return
        for i, it in enumerate(cands):
            r, col = divmod(i, self.n_cols)
            rel = it.get("template")
            thumb = load_thumb(rel, self._thumbs, max_h=46) if rel else None
            monitored = self._is_monitored(it)
            btn_text = "移除监控" if monitored else "加入监控"
            btn_cmd = ((lambda idx=i: self._remove_from_watchlist(idx)) if monitored
                       else (lambda idx=i: self._add_to_watchlist(idx)))
            self._thumb_card(self.item_list, r, col, name=it.get("name", "?"),
                             thumb=thumb, has_path=bool(rel), rel=rel,
                             btn_text=btn_text, btn_cmd=btn_cmd,
                             success_btn=not monitored,
                             extra_btn_text="删除",
                             extra_btn_cmd=lambda idx=i: self._delete_item(idx))

    # ---- 单张缩略图卡片（模板/装备共用）：名字+状态徽标 / 缩略图(占位) / 操作按钮，三态等高 ----
    def _thumb_card(self, parent, r, col, name, thumb, has_path, rel,
                    btn_text, btn_cmd, danger_btn=False, optional=False,
                    extra_btn_text=None, extra_btn_cmd=None, extra_danger_btn=True,
                    success_btn=False):
        ok = thumb is not None
        # 可选模板未标不算未就绪：用中性边框 + 「（可选）」徽标弱化，与必选未标的红色提示区分
        if optional and not ok:
            card_color, badge_text, badge_color = T.BORDER, "（可选）", T.TEXT_DIM
            btn_text = f"{btn_text}（可选）"
        else:
            card_color, badge_text, badge_color = (T.SUCCESS if ok else T.BORDER), \
                                                  ("● 已裁图" if ok else "○ 未标定"), \
                                                  (T.SUCCESS if ok else T.TEXT_DIM)
        card = ctk.CTkFrame(parent, fg_color=T.SURFACE_2, corner_radius=T.RADIUS_SM,
                            border_width=2, border_color=card_color)
        card.grid(row=r, column=col, sticky="nsew", padx=6, pady=6)
        card.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 0))
        head.grid_columnconfigure(0, weight=1)
        nm = ctk.CTkLabel(head, text=name, font=self.fonts["body_b"], text_color=T.TEXT,
                          justify="left", anchor="w")
        nm.grid(row=0, column=0, sticky="ew")
        T.bind_wraplength(nm)
        ctk.CTkLabel(head, text=badge_text, font=self.fonts["small"],
                     text_color=badge_color).grid(row=0, column=1, sticky="e", padx=(6, 0))

        # 缩略图 / 占位框：固定高度让有图/无图卡片等高，网格不参差
        holder = ctk.CTkFrame(card, fg_color=T.SURFACE, corner_radius=T.RADIUS_SM,
                              border_width=1, border_color=T.BORDER, height=58)
        holder.grid(row=1, column=0, sticky="ew", padx=10, pady=8)
        holder.grid_propagate(False)
        holder.grid_columnconfigure(0, weight=1)
        holder.grid_rowconfigure(0, weight=1)
        if ok:
            ctk.CTkLabel(holder, text="", image=thumb).grid(row=0, column=0)
        elif has_path:
            ctk.CTkLabel(holder, text="（图片丢失）", font=self.fonts["small"],
                         text_color=T.WARN).grid(row=0, column=0)
        else:
            ctk.CTkLabel(holder, text="○ 未标定", font=self.fonts["small"],
                         text_color=T.TEXT_DIM).grid(row=0, column=0)

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 10))
        n_btn = 2 if extra_btn_text else 1
        for c in range(n_btn):
            btn_row.grid_columnconfigure(c, weight=1, uniform="cardbtn")
        if success_btn:
            main_fg, main_hover, main_tc = T.SUCCESS, T.SUCCESS_HOVER, T.BG
        elif danger_btn:
            main_fg, main_hover, main_tc = "transparent", T.DANGER, T.TEXT
        else:
            main_fg, main_hover, main_tc = T.BTN, T.BTN_HOVER, T.TEXT
        ctk.CTkButton(btn_row, text=btn_text, font=self.fonts["small"], height=30,
                      corner_radius=T.RADIUS_SM, text_color=main_tc,
                      fg_color=main_fg, hover_color=main_hover,
                      border_width=1, border_color=T.BORDER,
                      command=btn_cmd).grid(row=0, column=0, sticky="ew",
                                            padx=(0, 4 if extra_btn_text else 0))
        if extra_btn_text:
            ctk.CTkButton(btn_row, text=extra_btn_text, font=self.fonts["small"], height=30,
                          corner_radius=T.RADIUS_SM, text_color=T.TEXT,
                          fg_color=("transparent" if extra_danger_btn else T.BTN),
                          hover_color=(T.DANGER if extra_danger_btn else T.BTN_HOVER),
                          border_width=1, border_color=T.BORDER,
                          command=extra_btn_cmd).grid(row=0, column=1, sticky="ew", padx=(4, 0))

    def _save(self):
        # 共享区（活动/背包列表）由 _target_regions 的闭包单独存共享件（tasks.shared），
        # 不回写本任务——这里把 task_config 叠加进来自动带上来的共享值剥掉，避免污染本任务命名空间。
        if self.task_name != "shared":
            reg = self.tc.get("regions")
            if reg:
                for k in EXCLUSIVE_SHARED_REGIONS:
                    reg.pop(k, None)
            tpl = self.tc.get("templates")
            if tpl:
                for k in SHARED_TPL_KEYS:
                    tpl.pop(k, None)
        cfg_mod.set_task_config(self.cfg, self.task_name, self.tc)
        cfg_mod.save_config(self.cfg)

    def _toast(self, msg, color=T.TEXT_DIM):
        self.status_lbl.configure(text=msg, text_color=color)

    def _close(self):
        if callable(self.on_done):
            try:
                self.on_done()
            except Exception:
                pass
        self.destroy()
