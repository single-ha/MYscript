# -*- coding: utf-8 -*-
"""
界面状态判定（与玩法无关，所有任务通用）。

提供三个判定/动作：
  · is_main_screen()——主界面判定：在窗口画面里找「商城图标」模板，找到=当前是主界面
    （商城/活动图标在「任务配置」页「全局共享标定」卡里标，tasks.shared.templates，见 MAIN_ICON_TPL_KEYS）。
  · is_present()——「标志是否在画面里」判定：任务级通用（如 battle_flag 战斗标志），
    运镖/宝图/秘境等都共用这一份，不再各任务复制 _present。
  · back_to_main_screen()——「确保回到主界面」：已在主界面直接返回，否则每轮先在画面里找
    「返回主界面关闭按钮」(tasks.shared.templates.back_close，可标多种×样式) 认出就点掉；
    没认出才交替「按 ESC」与「鼠标右键」关面板直到回主界面（有的界面只认右键取消、ESC 关不掉）；
    回不去/无法判断时返回 False/None 交调用方兜底。

用法（任务内）：
    from ..ui import ui_state
    if ui_state.is_main_screen(cfg, ctx.window):
        已回主界面…
    if ui_state.is_present(scene, self.flags, "battle_flag", threshold):
        正在战斗（战斗期暂停「静止/结束」判定）…
    if ui_state.back_to_main_screen(cfg, ctx.window):
        已确保回到主界面（原不在主界面则逐层 ESC 关掉弹窗/活动/背包）…
"""

import time

from ..core import config as cfg_mod
from ..core import input as input_mod
from ..core import vision


def is_present(scene, flags, flag_key, threshold=None):
    """判断「标志模板是否出现在场景里」（如 battle_flag 战斗标志），任务级通用的 _present。

    scene: 窗口截图（BGR ndarray），可为 None。
    flags: 任务用 _load_flags 加载好的标志模板字典（key → 已加载模板，可为 None）。
    flag_key: 标志名（战斗标识等用共享键 battle_flag，模板在 tasks.shared.templates）。
    threshold: 模板匹配相似度门槛；不传=全局默认（cfg["match_threshold"]，0.9）。

    返回：
      True  = 场景里找到该标志模板（如正在战斗）
      False = 没找到，或 scene/flags/该标志模板缺失——一律当「不在」处理，不抛错。

    与 is_main_screen 的区别：is_main_screen 自己读 cfg 拿共享模板并抓图；
    这里由任务把已抓的场景和已加载的 flags 传进来（任务循环里通常已抓好场景，
    不必再抓一次），只做「匹配判定」这一层。
    """
    if scene is None or not flags:
        return False
    tpl = flags.get(flag_key)
    if tpl is None:
        return False
    if threshold is None:
        threshold = cfg_mod.DEFAULT_MATCH_THRESHOLD
    return vision.match(scene, tpl, threshold) is not None


def is_main_screen(cfg, window, threshold=None, region=None):
    """判断「当前界面是否主界面」：能在窗口画面里找到商城图标（tasks.shared.templates.shop_icon）即主界面。

    cfg: 整份配置（App.cfg / TaskContext.cfg）。
    window: core/window.GameWindow 实例（要已 locate/bind 到一个窗口）。
    threshold: 模板匹配相似度门槛；不传=全局阈值 cfg["match_threshold"]（0.9）。
    region: 可选窗口内 [x,y,w,h]——只在那一块里找（不传=整窗找）。
    area: 同一窗口里活动列表区等地方不可能出商城图标时，可传小区域加速。

    返回：
      True  = 找到商城图标 → 主界面
      False = 没找到（但商城图标已标定、读取/抓图正常）→ 非主界面
      None  = 无法判断（未标定商城图标 / 窗口没定位 / 抓图失败）——调用方自行兜底，别当「不是主界面」处理。
    """
    if threshold is None:
        threshold = cfg_mod.match_threshold(cfg)
    try:
        shared = ((cfg or {}).get("tasks", {}) or {}).get("shared", {}) or {}
        tpl_path = (shared.get("templates") or {}).get("shop_icon")
    except AttributeError:
        return None
    if not tpl_path:
        return None
    tpl = vision.load_template(tpl_path)
    if tpl is None:
        return None
    rect = window.region_to_screen_rect(region) if region else window.rect()
    if rect is None:
        return None
    scene = window.grab_screen(rect)
    if scene is None:
        return None
    return vision.match(scene, tpl, threshold) is not None


def _dungeon_scene_template_paths(cfg):
    """副本内标识模板路径（仅用于区分「副本内」与主界面，不参与副本流程判定）。

    取 tasks.dungeon.templates 的 skip/skip_new/enter/clock 与 tasks.shared.templates 的
    clock（task_config 会把共享 clock 叠加进 dungeon；这里直接读原始 cfg，故两处都看）。
    """
    try:
        tasks = ((cfg or {}).get("tasks", {}) or {})
    except AttributeError:
        return []
    dun = (tasks.get("dungeon") or {}).get("templates") or {}
    shared = (tasks.get("shared") or {}).get("templates") or {}
    out = []
    for val in (dun.get("skip"), dun.get("skip_new"), dun.get("enter"),
                shared.get("clock"), dun.get("clock")):
        for p in cfg_mod.tpl_paths(val):
            if p not in out:
                out.append(p)
    return out


def is_in_dungeon(cfg, window, threshold=None, scene=None):
    """判断当前窗口画面是否在副本内：认出任意副本专属标识（skip/skip_new/enter/clock）即算。

    副本内也有商城图标（shop_icon），is_main_screen 单凭它会把副本内误判为主界面；
    Task._ensure_main_screen 用它做排除，避免下一任务在副本里被当成主界面开跑。

    返回：
      True  = 画面里认出副本内标识 → 在副本内
      False = 已标定至少一个副本内标识、抓图正常，但都没认出来 → 不在副本内
      None  = 无法判断（未标定任何副本内标识 / 模板文件缺失 / 窗口没定位 / 抓图失败）
    """
    if threshold is None:
        threshold = cfg_mod.match_threshold(cfg)
    paths = _dungeon_scene_template_paths(cfg)
    if not paths:
        return None
    rect = window.rect()
    if rect is None:
        return None
    sc = scene if scene is not None else window.grab_screen(rect)
    if sc is None:
        return None
    usable = False
    for p in paths:
        tpl = vision.load_template(p)
        if tpl is None:
            continue
        usable = True
        if vision.match(sc, tpl, threshold) is not None:
            return True
    return False if usable else None


def find_popup_close(cfg, window, threshold=None):
    """弹窗守卫的探测原语：在当前窗口画面里找活动/公告弹窗右上角的「×」关闭按钮
    （tasks.shared.templates.popup_close，可选共享模板，在「任务配置」页「全局共享标定」卡里标）。

    threshold: 模板匹配相似度门槛；不传=全局阈值 cfg["match_threshold"]（0.9）。

    返回：命中 = 按钮中心的【屏幕绝对坐标】(cx, cy)；未命中/不可用 = None。
    未标模板 / 窗口未定位 / 抓图失败 一律返回 None——调用方（base._defuse_popup）据此静默跳过，
    绝不当作「有弹窗」去按 Esc 乱来（和 is_main_screen 的 None 语义一致）。
    """
    if threshold is None:
        threshold = cfg_mod.match_threshold(cfg)
    try:
        shared = ((cfg or {}).get("tasks", {}) or {}).get("shared", {}) or {}
        tpl_path = (shared.get("templates") or {}).get("popup_close")
    except AttributeError:
        return None
    if not tpl_path:
        return None
    tpl = vision.load_template(tpl_path)
    if tpl is None:
        return None
    rect = window.rect()
    if rect is None:
        return None
    scene = window.grab_screen(rect)
    if scene is None:
        return None
    hit = vision.match(scene, tpl, threshold)
    if hit is None:
        return None
    cx, cy, _score = hit
    return (rect[0] + int(cx), rect[1] + int(cy))


def find_shared_template(cfg, window, key, threshold=None):
    """在当前窗口画面里找 tasks.shared.templates[key] 模板（如红/蓝补充守卫的
    hpmp_popup「补充弹窗标识」/ hpmp_shop_flag「直购界面标识」/ gg_next「确定」/ buy_button「购买」）。

    threshold: 模板匹配相似度门槛；不传=全局阈值 cfg["match_threshold"]（0.9）。
    值可以是单张（字符串）或【多张】（列表，如 back_close 多种×样式）：多张时逐张匹配，
    命中任意一张即返回。只【找】不点：命中返回按钮中心的【屏幕绝对坐标】(cx, cy)；
    未标模板 / key 为空 / 窗口没定位 / 抓图失败 / 未命中 一律返回 None，语义与 find_popup_close 一致。
    """
    if threshold is None:
        threshold = cfg_mod.match_threshold(cfg)
    try:
        shared = ((cfg or {}).get("tasks", {}) or {}).get("shared", {}) or {}
        tpl_val = (shared.get("templates") or {}).get(key)
    except AttributeError:
        return None
    paths = cfg_mod.tpl_paths(tpl_val)
    if not paths:
        return None
    rect = window.rect()
    if rect is None:
        return None
    scene = window.grab_screen(rect)
    if scene is None:
        return None
    for tpl_path in paths:
        tpl = vision.load_template(tpl_path)
        if tpl is None:
            continue
        hit = vision.match(scene, tpl, threshold)
        if hit is None:
            continue
        cx, cy, _score = hit
        return (rect[0] + int(cx), rect[1] + int(cy))
    return None


def find_panel_close(cfg, window, threshold=None):
    """找「面板关闭按钮」的探测原语：在当前窗口画面里找背包/商城/人物信息等面板右上角的「×」
    （tasks.shared.templates.panel_close，可选共享模板，在「任务配置」页「全局共享标定」卡里标）。

    threshold: 模板匹配相似度门槛；不传=全局阈值 cfg["match_threshold"]（0.9）。

    只【找】不点：命中返回按钮中心的【屏幕绝对坐标】(cx, cy)；未命中/不可用一律 None
    （未标模板 / 窗口没定位 / 抓图失败），语义与 find_popup_close 一致，交调用方决定点不点。
    点击与点击后的等待留在调用方——各任务有自己的急停可打断睡眠（_interruptible_sleep /
    _sleep），共享层不该用不可打断的 time.sleep 卡住急停。
    """
    if threshold is None:
        threshold = cfg_mod.match_threshold(cfg)
    try:
        shared = ((cfg or {}).get("tasks", {}) or {}).get("shared", {}) or {}
        tpl_path = (shared.get("templates") or {}).get("panel_close")
    except AttributeError:
        return None
    if not tpl_path:
        return None
    tpl = vision.load_template(tpl_path)
    if tpl is None:
        return None
    rect = window.rect()
    if rect is None:
        return None
    scene = window.grab_screen(rect)
    if scene is None:
        return None
    hit = vision.match(scene, tpl, threshold)
    if hit is None:
        return None
    cx, cy, _score = hit
    return (rect[0] + int(cx), rect[1] + int(cy))


def back_to_main_screen(cfg, window, max_tries=6, settle=0.6, threshold=None,
                        close_threshold=None):
    """确保回到主界面：已在主界面直接返回 True，否则每轮先找「返回主界面关闭按钮」点掉，
    没找到才交替「按 ESC」与「鼠标右键」关面板，直到回主界面。

    「返回主界面关闭按钮」= tasks.shared.templates.back_close（公共标定，可标多种×样式）。
    认出任意一张 × 就点它（比 Esc/右键更精准，不会误关别的层）；没标/没认出才退回 Esc/右键
    （有的界面按 ESC 关不掉，部分面板只认右键，故两种关闭方式仍交替尝试）。

    cfg: 整份配置（透传给 is_main_screen）。
    window: core/window.GameWindow 实例。
    max_tries: 最多尝试几轮还回不去就当失败（默认 6）。
    settle: 每次操作后等画面落定的秒数。
    threshold: 主界面判定门槛；不传=全局阈值 cfg["match_threshold"]（0.9）。
    close_threshold: back_close 模板匹配门槛；不传=全局阈值 cfg["match_threshold"]（0.9）。

    返回：
      True  = 已回主界面（含一开始就在）
      False = 连试 max_tries 轮还没在主界面（多半有模态弹窗关不掉、或商城图标没认到）
      None  = 无法判断（shop_icon 未标定 / 窗口没定位 / 抓图失败）——与 is_main_screen 一致，
              不去盲操作，交调用方兜底。
    """
    if threshold is None:
        threshold = cfg_mod.match_threshold(cfg)
    if close_threshold is None:
        close_threshold = cfg_mod.match_threshold(cfg)
    mouse = input_mod.Mouse()
    for i in range(max(1, max_tries)):
        st = is_main_screen(cfg, window, threshold=threshold)
        if st is True:
            return True
        if st is None:
            return None
        # 优先：找「返回主界面关闭按钮」（可多种样式），认出就点掉，不再盲按 Esc/右键
        point = find_shared_template(cfg, window, cfg_mod.BACK_CLOSE_TPL_KEY,
                                     threshold=close_threshold)
        if point is not None:
            mouse.human_move(point[0], point[1])
            mouse.click(point[0], point[1])
        # 没认出关闭按钮 → 退回原来的「交替按 ESC / 右键」关掉一层
        elif i % 2 == 0:
            mouse.press_key("esc")
        else:
            rect = window.rect()
            if rect is not None:
                mouse.right_click(rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)
        time.sleep(max(0.1, settle))
    return False
