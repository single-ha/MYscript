# -*- coding: utf-8 -*-
"""
配置读写。config.json 用 tasks.<任务名>.* 命名空间存放各任务自己的配置，
顶层只放跨任务共享项（窗口、输入后端、拟人化参数）。这样以后加新任务不会互相干扰。
"""

import sys
import json
import copy
import shutil
from pathlib import Path

# 数据根目录：config.json / templates / captures 都存这里。
#   - 源码运行：= 项目根（本文件向上三级 mhxy/core/config.py -> 项目根）。
#   - 打包成 exe（PyInstaller，sys.frozen=True）：= exe 所在目录。
#     绝不能用 __file__——onefile 模式下它在临时解压目录 %TEMP%\_MEIxxxx，
#     退出即清空，标定的配置和模板会全部丢失。改用 sys.executable 的所在目录，
#     于是配置/模板/截图都生成在 exe 同级，持久且集中在一个文件夹。
if getattr(sys, "frozen", False):
    DATA_ROOT = Path(sys.executable).resolve().parent
else:
    DATA_ROOT = Path(__file__).resolve().parents[2]

PROJECT_ROOT = DATA_ROOT          # 兼容别名：vision.py / gui/app.py 仍按此拼相对路径
CONFIG_PATH = DATA_ROOT / "config.json"
CAPTURES_DIR = DATA_ROOT / "captures"
CAPTURES_DEBUG_DIR = DATA_ROOT / "captures_debug"
RECORDINGS_DIR = DATA_ROOT / "recordings"
LOGS_DIR = DATA_ROOT / "logs"

# 跨任务【共用】的区域键（见 tasks.shared.regions）：在任意任务页标定一次全任务通用。
SHARED_REGION_KEYS = ("activity_list", "activity_card", "bag_list")
SHARED_REGION_LABELS = {"activity_list": "活动列表区域",
                        "activity_card": "活动列表卡片大小",
                        "bag_list": "背包列表区域"}

# 拓印临摹资产（存 tasks.tuoying，在「工具」页「拓印」里标定，所有副本共用）：
# 点「进入」偶发的「拓印」临摹弹窗（队长窗）的标题/上传按钮模板。可选：标了刷副本遇弹窗自动描摹，
# 不标遇弹窗转手动。读方 = dungeon_base._load_flags / 拓印页，只读 tasks.tuoying。
TUOYING_TPL_KEYS = ("tuoying_title", "tuoying_upload", "tuoying_todo")

# 主界面判断资产（tasks.shared.templates，在「任务配置」页「全局共享标定」卡里标定）：商城图标 / 活动图标。
# 判断「当前界面是否是主界面」= 在窗口画面里能否找到商城图标（ui/ui_state.is_main_screen）。可选：不标则
# 无法做主界面判定（调用方自行兜底）。活动图标供后续界面判定复用，同处标定。
MAIN_ICON_TPL_KEYS = ("shop_icon", "activity_icon")

# 战斗界面标志（存 tasks.shared.templates.battle_flag，在「任务配置」页「全局共享标定」卡里标定）：
# 各任务进战斗后的画面元素相同。运镖/宝图用它在战斗期暂停「运镖结束/静止」判定（必标），秘境仅日志诊断（可选）；
# 抓鬼用它判「是否已进战」，进战超时就补点小闹钟寻路（可选，未标=不判进战、退回只等「是否继续」）。
# task_config 会把它叠加进各任务的 templates（见 SHARED_TPL_KEYS），任务用 tc["templates"]["battle_flag"] 直接读。
BATTLE_FLAG_TPL_KEY = "battle_flag"
# 小闹钟寻路（存 tasks.shared.templates.clock，在「任务配置」页「全局共享标定」里标定）：
# 任务栏那个「小闹钟」图标，点它寻路到当前目标。刷副本（副本内寻路/每轮收尾）与抓鬼（点任务条目寻路）必标；
# 原在「刷副本」「抓鬼」各自标定里分别标（副本的 clock / 抓鬼的 gg_nav 其实是同一个图标），已统一移到公共标定，标一次全通用。
CLOCK_TPL_KEY = "clock"
# 弹窗关闭按钮（存 tasks.shared.templates.popup_close，在「任务配置」页「全局共享标定」里标定，可选）：
# 活动/公告类弹窗右上角的「×」关闭按钮。脚本「弹窗守卫」（base._defuse_popup，见 popup_guard 默认块）
# 在任务等待期对当前前台窗口截图找它，命中就拟人点掉，防止弹窗挡画面导致流程中断；徽标=守卫不启用。
# 不进 SHARED_TPL_KEYS（不叠加进各任务 templates）：守卫与 ui_state 读 shop_icon 一样直接读 tasks.shared.templates。
POPUP_CLOSE_TPL_KEY = "popup_close"
# 活动界面标志（存 tasks.shared.templates.activity_ui_flag，在「任务配置」页「全局共享标定」里标定，可选）：
# 「活动」界面打开后独有的画面元素（面板标题/顶栏等）。发完 open_activity 快捷键后先等它出现、
# 确认界面真的弹好了再开始滚轮翻找活动卡片（见 tasks/base.Task._wait_activity_ui）。
# 已标定：最多等 activity_ui_wait_sec*3 秒，识别到即继续；未标定：固定等 activity_ui_wait_sec 秒后继续。
ACTIVITY_UI_TPL_KEY = "activity_ui_flag"
# 日常活动标签（存 tasks.shared.templates.daily_activity_tab，在「任务配置」页「全局共享标定」里标定，可选）：
# 活动界面顶部的「日常活动」标签页。打开活动界面后先点它切到日常列表，再找卡片。不标=直接在当前列表找卡片。
DAILY_ACTIVITY_TAB_TPL_KEY = "daily_activity_tab"
# 面板关闭按钮（存 tasks.shared.templates.panel_close，在「任务配置」页「全局共享标定」里标定，可选）：
# 背包/商城/人物信息等面板右上角的「×」关闭按钮。宝图挖完藏宝图、整理背包收尾时点它关背包回主界面
# （比逐层按 Esc 更可靠——直接点面板自己的关闭按钮，不会误关别的层）
# 不进 SHARED_TPL_KEYS（不叠加进各任务 templates）：与 popup_close 一样直接读 tasks.shared.templates。
PANEL_CLOSE_TPL_KEY = "panel_close"
# 「返回主界面」专用关闭按钮（存 tasks.shared.templates.back_close，公共标定，可选、可多张）：
# 游戏里各种面板/弹窗的「×」样式不止一种，故这里用【列表】存多张模板（标定时可反复框选追加），
# ui_state.back_to_main_screen 每轮先在画面里找它们，命中就点掉，没命中才退回 Esc/右键。
# 与 popup_close（弹窗守卫用）/panel_close（收尾关面板用）分开：这里专给"逐层返回主界面"用。
# 值形如 ["templates/tm_back_close.png", "templates/tm_back_close_2.png"]；未标为 None。
# 不进 SHARED_TPL_KEYS（不叠加进各任务 templates）：ui_state 直接读 tasks.shared.templates。
BACK_CLOSE_TPL_KEY = "back_close"
# 挖宝「使用」按钮（存 tasks.shared.templates.flag_next_map，在「任务配置」页「全局共享标定」里标定）：
# 挖完藏宝图后游戏自动弹出的「使用」按钮，宝图靠它续挖（必标）。原在宝图任务自身标定里标，
# 2026-11-01 统一移到公共标定：标一次进 tasks.shared，task_config 叠加注入各任务 templates，
# 宝图照旧 tc["templates"]["flag_next_map"] 读；未来任何「挖完弹『使用』继续」类玩法直接复用，不再各任务重标。
FLAG_NEXT_MAP_TPL_KEY = "flag_next_map"
# 商城/摆摊窗口通用「购买」按钮（存 tasks.shared.templates.buy_button，在「任务配置」页
# 「全局共享标定」卡里标定）：原只在「抢关注」(sniper) 自身标定里标（sniper 的 buy_button，
# 落盘 templates/tm_buy_button.png），2026-11-03 迁到公共标定——抢关注与红/蓝不足补充守卫
# （base._handle_hpmp_purchase 第 2 步「购买」）共用同一张，标一次全通用。不进 SHARED_TPL_KEYS：
# 抢关注与守卫都像读 shop_icon 那样直接读 tasks.shared.templates（旧 sniper 值保留兼容兜底）。
BUY_BUTTON_TPL_KEY = "buy_button"
# 摆摊界面公共标识（存 tasks.shared.templates，公共标定；抢关注与抢非珍品共用同一套）：
#   market_ui=摆摊界面标识（摆摊/关注列表界面独有元素：抢关注进场判断是否已在摆摊界面、
#     抢非珍品下单前确认当前在摆摊界面）；refresh_1=「坊」标识、refresh_2=「摊」标识（刷新点击）。
# 原在抢关注/抢非珍品各自标定里，2026-12-26 统一迁公共标定，task_config 叠加注入两个任务 templates
# （旧标定由 _migrate_shared_sniper_refresh 搬走）。
MARKET_UI_TPL_KEY = "market_ui"
REFRESH_1_TPL_KEY = "refresh_1"
REFRESH_2_TPL_KEY = "refresh_2"
SHARED_MARKET_TPL_KEYS = (MARKET_UI_TPL_KEY, REFRESH_1_TPL_KEY, REFRESH_2_TPL_KEY)
# 红/蓝不足「补充」弹窗的专属标识（存 tasks.shared.templates.hpmp_popup，公共标定，可选）：
# 弹窗上独有的一块画面元素（标题/图标等）。守卫认出它 = 走「点确定(gg_next)→进购买界面」老形态——
# 只看到「确定按钮」gg_next 不会误触发（那本是抓鬼每轮结束都出现的按钮）。
# 与 hpmp_shop_flag 二选一即可（至少标一个守卫才认得出红/蓝场景）。不进 SHARED_TPL_KEYS（守卫直接读 shared）。
HPMP_POPUP_TPL_KEY = "hpmp_popup"
# 红/蓝不足【直接弹出购买界面】的专属标识（存 tasks.shared.templates.hpmp_shop_flag，公共标定，可选）：
# user 2026-11-24：有时不弹「补充」提示框、直接弹购买（商城）界面。框该购买界面上独有的元素（标题/
# 药水图标等一小块）。守卫认出它 = 跳过「点确定」、直接在购买界面点「购买」(buy_button)。
# 不能只凭通用 buy_button 触发——它也是抢关注/普通商城的按钮，单凭它会在无关商城界面误买，故要求专属标识。
# 不进 SHARED_TPL_KEYS（守卫直接读 shared）。
HPMP_SHOP_FLAG_TPL_KEY = "hpmp_shop_flag"
# 红/蓝药图标（存 tasks.shared.templates.hp_potion / mp_potion，公共标定）：点「购买」后改走
# 「关商城→开背包→在背包列表区翻找药水→双击使用」（user 2026-11-24 拍板，不再点购买窗里的「使用」）。
# 守卫开背包后两种药水各找一次、找到就双击一瓶，找不到的那种跳过（不强行区分本次缺血还是缺蓝）。
# 至少标一个；守卫启用还需 buy_button + (hpmp_popup 或 hpmp_shop_flag 至少一个)。不进 SHARED_TPL_KEYS（守卫直接读 shared）。
HP_POTION_TPL_KEY = "hp_potion"
MP_POTION_TPL_KEY = "mp_potion"
# 红/蓝补充守卫开背包后要找的药水键（顺序即处理顺序）
HPMP_POTION_TPL_KEYS = (HP_POTION_TPL_KEY, MP_POTION_TPL_KEY)
# 全任务通用的活动卡片「参加」按钮（存 tasks.shared.templates.join_button，在「任务配置」页
# 「全局共享标定」卡里标定，可选）：找「参加」时优先用它在条目所属列内做模板匹配，未标定或
# 未命中时用 OCR 识别「参加」兜底（tasks/base.py 的 _find_join_ocr）。原各任务各标一份
# （运镖 escort_join / 宝图 flag_join / 抓鬼 gg_join / 秘境 sr_join / 三界 qq_join / 鉴赏 appr_join /
# 副本 join / 周常 join），统一迁到公共标定、标一次全任务通用，旧任务键由
# _migrate_shared_join_button 搬走。进 SHARED_TPL_KEYS 供 task_config 叠加；未标定不算缺项
# （不列入 TASK_SHARED_TPL_REQ，OCR 兜底始终可用）。
JOIN_BUTTON_TPL_KEY = "join_button"
# 抓鬼「是否继续」弹窗的「确定」按钮（存 tasks.shared.templates.gg_next，在「任务配置」页「全局共享标定」
# 卡里标定）：每场战斗打完弹「是否继续」，点它自动寻路回任务 NPC 领下一轮（最后一轮不点）；它也是抓鬼
# 判定「本轮打完」的结束信号。原在抓鬼自身标定里标（显示名「继续按钮」），2026-11-02 统一移到公共标定。
# 键名/落盘文件 tm_gg_next.png 保持不变（图原地不动），仅改存储位置；抓鬼必标。
GG_NEXT_TPL_KEY = "gg_next"
# 抓鬼领任务后概率弹出的「提醒弹窗」里的「取消」按钮（存 tasks.shared.templates.gg_cancel，公共标定，可选）：
# 弹窗挡着会点不到任务条目，命中就点掉；没标=弹窗时不处理。原在抓鬼自身标定，2026-11-02 一并迁公共标定。
GG_CANCEL_TPL_KEY = "gg_cancel"
# 共享模板的友好中文名（就绪/标定提示用的展示名，见 ui/common.shared_template_hint）。
SHARED_TPL_LABELS = {"battle_flag": "战斗界面标志", "clock": "小闹钟(寻路)",
                      "join_done": "完成标识",
                      JOIN_BUTTON_TPL_KEY: "参加按钮",
                      FLAG_NEXT_MAP_TPL_KEY: "「使用」按钮",
                      BUY_BUTTON_TPL_KEY: "购买按钮",
                      HPMP_POPUP_TPL_KEY: "补充红/蓝弹窗标识",
                      HPMP_SHOP_FLAG_TPL_KEY: "红/蓝购买界面标识",
                      HP_POTION_TPL_KEY: "红药图标(背包双击)",
                      MP_POTION_TPL_KEY: "蓝药图标(背包双击)",
                      GG_NEXT_TPL_KEY: "确定按钮",
                      GG_CANCEL_TPL_KEY: "提醒弹窗取消按钮",
                      "activity_ui_flag": "活动界面标志",
                      DAILY_ACTIVITY_TAB_TPL_KEY: "日常活动标签",
                      POPUP_CLOSE_TPL_KEY: "弹窗关闭按钮(×)",
                      PANEL_CLOSE_TPL_KEY: "面板关闭按钮(×)",
                      BACK_CLOSE_TPL_KEY: "返回主界面关闭按钮(×)",
                      MARKET_UI_TPL_KEY: "摆摊界面标识",
                      REFRESH_1_TPL_KEY: "「坊」标识",
                      REFRESH_2_TPL_KEY: "「摊」标识"}
# 共享模板键常量（用于标定对话框与配置卡片计数对齐）
JOIN_DONE_TPL_KEY = "join_done"
# 需要把共享模板叠加进任务 templates 的键（战斗标识 + 小闹钟 + 挖宝「使用」按钮 + 抓鬼确定/提醒取消
# + 通用「参加」按钮 + 摆摊界面/坊/摊标识；shop/activity 由 ui_state 直接读 shared，不叠加，避免无谓污染
# 各任务模板配置）。calibrate_dialog._save 写任务命名空间时会剥掉这些键防止回写冗余。
SHARED_TPL_KEYS = (BATTLE_FLAG_TPL_KEY, CLOCK_TPL_KEY, FLAG_NEXT_MAP_TPL_KEY,
                   GG_NEXT_TPL_KEY, GG_CANCEL_TPL_KEY, JOIN_BUTTON_TPL_KEY,
                   MARKET_UI_TPL_KEY, REFRESH_1_TPL_KEY, REFRESH_2_TPL_KEY)

# 值可存多张模板（列表）的共享模板键：标定时反复框选追加，运行时逐张匹配、命中任一即用。
# 目前只有「返回主界面关闭按钮」——游戏里各种×样式差异大，一张认不全。
MULTI_TPL_KEYS = (BACK_CLOSE_TPL_KEY,)


def tpl_paths(value):
    """把模板配置值规范成路径列表：None→[]、str→[str]、list/tuple→原样（过滤空值）。
    兼容单张（字符串）与多张（列表）两种存法，供标定/匹配共用。"""
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v]
    return [str(value)]

# 周常（门派闯关/海底世界/迷魂塔）per-task 模板键都是通用的
# card/confirm/enter/claim_task，若只按键名落盘 templates/tm_<key>.png 会让三任务共用
# 同一个文件、互相覆盖（尤其 card/confirm 各活动图样不同）。故这些任务的模板文件
# 按任务名加前缀 templates/tm_<task>_<key>.png（见 task_template_rel）。
# dungeon 等其它任务键名已自带前缀或本就该跨副本共用，不在此列。
TASK_SCOPED_TPL_TASKS = ("sect_gate", "maze_tower", "underwater", "snipe_nonpremium")


def task_template_rel(task_name, key):
    """模板文件的落盘相对路径。默认 templates/tm_<key>.png；对
    TASK_SCOPED_TPL_TASKS 里的任务用 templates/tm_<task>_<key>.png，避免多任务共用同名 key
    时标定互相覆盖。标定对话框与迁移都走这里。"""
    if task_name in TASK_SCOPED_TPL_TASKS:
        return f"templates/tm_{task_name}_{key}.png"
    return f"templates/tm_{key}.png"

# 各任务「就绪判定」还要查的共享区域键（这些键已从任务自身 CALIBRATION 移走、只在
# 任务配置页「全局共享标定」卡里标定一次）。key 与任务名一致；dungeon 指共享 tasks.dungeon。
TASK_SHARED_REQ = {
    "escort": ("activity_list", "activity_card"),
    "secret_realm": ("activity_list", "activity_card"),
    "sanjie": ("activity_list", "activity_card"),
    "zhuagui": ("activity_list", "activity_card"),
    "treasure_map": ("activity_list", "activity_card", "bag_list"),
    "appreciation": ("activity_list", "activity_card"),
    "dungeon": ("activity_list", "activity_card"),
    "sect_gate": ("activity_list", "activity_card"),
    "underwater": ("activity_list", "activity_card"),
    "maze_tower": ("activity_list", "activity_card"),
}

# 各任务「就绪判定」还要查的共享模板键（tasks.shared.templates，同 TASK_SHARED_REQ 的语义，只是模板）。
# 战斗标识（运镖/宝图必标）、小闹钟（刷副本/抓鬼必标）、挖宝「使用」按钮（宝图必标）、抓鬼「确定」按钮
# （gg_next）都已从各任务自身 CALIBRATION 移走、移到「任务配置」页「全局共享标定」卡统一标定。
# 全任务通用「参加」按钮（join_button）恢复为**可选**：模板未标定或未命中时 OCR 兜底始终可用，
# 故不列入必需，避免缺模板就拦截启动。抓鬼的「提醒弹窗取消」(gg_cancel) 同样可选、不列入必需。
# dungeon 指共享 tasks.dungeon 命名空间。
TASK_SHARED_TPL_REQ = {
    "escort": (BATTLE_FLAG_TPL_KEY,),
    "treasure_map": (BATTLE_FLAG_TPL_KEY, FLAG_NEXT_MAP_TPL_KEY),
    "dungeon": (CLOCK_TPL_KEY,),
    "zhuagui": (CLOCK_TPL_KEY, GG_NEXT_TPL_KEY),
    "sect_gate": (BATTLE_FLAG_TPL_KEY, CLOCK_TPL_KEY),
    "underwater": (BATTLE_FLAG_TPL_KEY, CLOCK_TPL_KEY),
    "maze_tower": (BATTLE_FLAG_TPL_KEY, CLOCK_TPL_KEY),
}

# 所有只存 tasks.shared.regions 的区域键（calibrate_dialog 写入路由 / _save 剥离用）：
# 只有「活动列表区/背包列表区」这俩全任务共用；拓印绘制区已迁到 tasks.tuoying（「工具」页「拓印」），
# 不再经 shared 叠加进任务 regions——dungeon_base.run 单独读它并入 regions。
EXCLUSIVE_SHARED_REGIONS = frozenset(SHARED_REGION_KEYS)


def _mk_dungeon_shared():
    """刷副本的【共享】默认配置块。所有副本进副本前/后流程一致、标定一套共用，只按普通/侠士区分。
    整体存入 tasks.dungeon（同块还含勾选 selected 与运行时 enter_target）。
    模板键含义：
      entry_common / entry_xiashi  活动列表里的普通/侠士副本卡片
      select                       选择副本对话框按钮（「参加」优先公共模板 join_button、未命中走 OCR 兜底，无需单标）
      skip / clock / enter         跳过剧情 / 小闹钟(寻路) / 进入战斗按钮
enter_dungeon                选择副本对话框里的「进入」按钮（普通/侠士两标签区共用）
      xiashi_tab                   侠士进副本前先点的「侠士区」标签页
      ready                        侠士「准备」按钮：队员窗口准备弹窗里可点的按钮（必点）；⚠ 队长窗口的
                               准备弹窗里没有此按钮，识别「准备已弹出」用 ready_popup（弹窗本身）
      ready_alt1 / ready_alt2      可选：准备按钮动效其他阶段的模板（按钮有动画时任一命中即点）
      ready_popup                  侠士本准备弹窗：准备弹窗本身的特征（标题/边框，可选；不是准备按钮）——
                               不在队长窗识别出它就没有「准备已弹出」信号
    副本结束判定已改为右侧任务栏区域(nav_region) OCR 识别「完成」：不再用 settlement 模板、不再识别结算界面。
    loop 各键同旧 _mk_dungeon；extra：enter_retry_*/confirm_sec 为侠士「进入+准备」重试参数、
    tuoying_* / enter_check_sec 为拓印临摹处理参数、clear_ocr_* 为任务栏「完成」OCR 判定参数。
    副本内主循环为统一轮询（dungeon_base._run_rounds，user 2026-09-21 拍板）：每帧按优先级检测
    右侧任务栏「完成」(OCR) → 战斗标识 → 跳过剧情 → 进入战斗 → 小闹钟，见下各键注释。"""
    return {
        "loop": {
            "match_threshold": 0.9,     # 兼容旧调用点；实际值由顶层 cfg["match_threshold"] 统一注入（见 task_config）
            "npc_dialog_sec": 60,        # 点「参加」后等角色寻路到 NPC、弹出「选择副本」对话框的超时
            "poll_sec": 1.0,           # 副本内统一轮询的间隔：空闲/等战斗打完全的空转节奏（默认 1s；调小更灵敏更费CPU，调大更省但不及时发现按钮）
            "step_timeout_sec": 30,      # 副本内统一轮询的「寻路等待」超时：点跳过剧情/小闹钟后在等「进入战斗」出现的空闲上限
            "entry_skip_sec": 60,        # 副本内统一轮询的开局阶段空闲超时（传送动画结束、首个动作/结算出现的上限）
            "battle_timeout_sec": 600,   # 单场战斗上限：点「进入战斗」（或识别到战斗已开始）后在等本场打完全的空闲上限
            "max_rounds": 24,            # 副本内点「进入战斗」发起的最大场数（防无限循环，强制收尾）
            "clear_ocr_min_conf": 0.8,   # 右侧任务栏区域 OCR 判「完成」的最低置信度（包含匹配）
            "clear_ocr_gap_sec": 1.0,    # 「完成」连续两次确认的间隔；中途任一次没认到就重新计数
            "enter_grace": 0.10,         # 「进入战斗」与小闹钟同屏时的阈值放宽量：统一阈值下 enter 偶发
                                         #   差一点没命中，点小闹钟前放宽这么多再确认一次并优先点 enter
            "still_end_sec": 20,         # 兜底判结束：画面连续静止这么久(秒)就判副本已结束（副本结束后回到静止场景，不必干等超时）；命中战斗标识期间暂停累计；0=关
            "still_diff": 6.0,           # 平均帧差低于此值视为静止（命中战斗标识期间不累计静止，战斗中画面再静也不误判）
            "enter_retry_max": 3,        # 侠士「进入+确认」重试上限
            "enter_retry_pause": 1.2,    # 重试前回队长重点进入前的停顿
            "enter_dialog_gone_wait_sec": 30.0,  # 点「进入」后「选择副本」界面已关闭、但还没认出进本标识时，
                                                 #   额外等待进本的时长（覆盖加载慢/被弹窗遮挡）；等满仍无标识则存诊断截图并
                                                 #   按已进本交给副本内轮询，不再盲搜「进入」后中止
            "confirm_sec": 40,           # 侠士各队员点「准备」的总超时（队长不作为等待对象）
            "captain_confirm_probe_sec": 5.0,  # 点「进入」后留在【队长窗口】等「准备/拓印」弹窗二选一的窗口（user 2026-10-11 重构）：
                                          #   等不到才走后续确认轮询兜底；同理用于拓印描完两遍重进后再次等待
            "tuoying_reenter_max": 3,    # 拓印处理完成后队长重新点「进入」的封顶轮数（防反复弹窗死循环）
            "tuoying_detect_sec": 8.0,   # 点「进入」后轮询是否弹出「拓印」临摹界面的时长
            "tuoying_passes": 2,         # 拓印临摹：单遍内沿图案骨架描几轮（每轮各笔画重新随机，提升覆盖）
            "tuoying_sample_step": 5.0,  # 拓印临摹：骨架采样间距(像素)，越小越贴笔画(也更慢)
            "tuoying_speed": 1.0,        # 拓印临摹：走笔速度倍率，越大越快(用户要求整遍描摹 < 2 分钟)
            "tuoying_upload_sec": 6.0,   # 点「上传」后等按钮出现/消失的超时（点上传按钮的轮询用）
            "tuoying_gone_confirm_sec": 0.4,  # 判定拓印界面「真消失」的确认窗口：上传后「未完成态」和「拓印标题」都不见时，
                                              #   要持续观察这么久都还不见才判「拓印完成」（防单帧闪烁误判）
            "tuoying_ready_sec": 10.0,   # 点「上传」后轮询「未完成状态按钮（未完成态）」和「拓印标题」的时长：
                                          #   见「未完成态」→继续描下一遍；两者都不见且持续确认窗口→判完成；
                                          #   超时→转手动兜底。期间标题仍在会一直等。
            "tuoying_ready_settle_sec": 2.0,  # 检测到「未完成状态按钮」重现（新图案就绪）后、开描前的安定等待
            "enter_check_sec": 10.0,     # 普通副本点「进入」后验证已进本的时长（出现结算/跳过剧情等即算进）；超时重试点「进入」
            "scroll_step": -3,           # 活动列表每次滚轮格数(负=向下翻)
            "nudge_max": 4,             # 卡片被列表区域边界裁成半张时，最多朝补齐方向微滚几格仍找不着才告警
            "scroll_max_tries": 8,       # 活动列表最多翻几屏找副本卡片
            "scroll_settle_sec": 0.35,   # 每滚一屏后等画面落定再重找的间隔(带抖动)
            "scroll_reset_top": True,    # 翻找前先把列表滚到顶
            "scroll_end_diff": 2.0,      # 滚一屏后该区域帧差<此值=列表滚不动了(到顶/到底)
            "scroll_reset_max": 20,      # 「滚到顶」最多上滚几屏的防死循环上限
            "activity_columns": 2,       # 活动列表每排几张卡片：找「参加」只在条目所属那一列内
            "join_same_row_px": 55,      # 认出副本卡片后，「参加」最多允许离开卡片本行多少像素；越带=本行
                                         #   按钮当帧没匹配上，拒绝点隔壁行(曾 d=65 点到运镖卡的参加进错活动)
        },
        "regions": {
            "scene": None,           # 主识别区(整窗或大半屏)
            "activity_list": None,   # 活动列表区域(滚轮在此找本副本卡片)
            "nav_region": None,      # 右侧任务栏区域（OCR 识别「完成」判定副本结束；必标）
        },
        "templates": {
            "entry_common": None,    # 活动列表里的普通副本卡片
            "entry_xiashi": None,    # 活动列表里的侠士副本卡片
            # 活动列表「参加」优先公共模板 join_button（可选）、未命中走 OCR 兜底（旧 join 键由迁移清掉）。
            "select": None,          # 对话框「选择副本」按钮
            "skip": None,            # 「跳过剧情」按钮（每轮先点它，也用来判上一场打完）
            "skip_new": None,        # 新版「跳过剧情」按钮（新版副本的跳过剧情，共用，备用）
            "clock": None,           # 任务栏「小闹钟」按钮（点它寻路到当前目标；旧标定位，现已迁「任务配置」页
                                     #   公共标定 = tasks.shared.templates.clock，task_config 叠加注入，此键仅兼容旧配置读取）
            "enter": None,           # 副本内「进入战斗」按钮（寻路到位后点它发起本场）
            "enter_dungeon": None,   # 选择副本对话框里的「进入」按钮（普通/侠士共用）
            "xiashi_tab": None,      # 侠士进副本前先点的「侠士区」标签页（仅侠士用）
            "ready": None,           # 侠士进副本后各队员弹的「准备」按钮（队长不弹）
            "ready_alt1": None,      # 准备按钮动效帧2（可选：按钮有动画时再框另一相位，任一命中即点）
            "ready_alt2": None,      # 准备按钮动效帧3（可选）
        },
        "selected": ["dt_70_common", "dt_60_common1", "dt_60_common2",
                     "dt_70_xiashi", "dt_60_xiashi"],
        "enter_target": {"cat": "common", "pos": 0},
    }


def _mk_login():
    """登录游戏（tasks.login）的默认配置块。

    流程（每条登录目标各起一个客户端进程，user 2026-09-29 拍板「每个号单独启动一次客户端」；
流程顺序 2026-10-09 按用户实测改版）：
      启动客户端 → 等它的窗口出现（按 hwnd 差集认「刚弹出来那个」，不碰已开好的号）
      → 点「切换账号」（直连入口，不再经「用户」菜单）→ 在账号列表区滚动查找账号卡片并点它
      → 点「进入游戏」→ 点「更换角色」→ 1 秒内没见到「已有角色」标签就再点一次「更换角色」
      （最多 loop.switch_role_retry_max 次）→ 在角色列表区滚动查找该角色的角色卡片并点它 → 等进游戏完成。
    账号本身不在这逐项标定：账号卡片只标一次，账号下可添加多个角色卡片，都归账号库
    （core/account_history.py，最多 LOGIN_ACCOUNT_SLOTS 个账号）由「日常」页登录区的「账号库」弹窗维护；
    从库里挑最多 LOGIN_MAX_ACCOUNTS 条「账号+角色」登录目标存进 login_targets
    （有序=挑的先后=登录先后，同一账号可挑多个角色）。"""
    return {
        "client_path": "",          # 客户端 exe 路径（任务配置页「浏览」选；不存在则 preflight 拒跑）
        "client_args": "",          # 启动参数（可选，空=不带参数；按空格切分）
        # 账号库 [{slot, name, characters: [{id, name}, ...]}, ...]
        # （由账号库弹窗写，slot 0~LOGIN_ACCOUNT_SLOTS-1；每个账号只标一张账号卡）
        "account_library": [],
        # 登录队列 = 有序登录目标 [{account, char}, ...]（最多 LOGIN_MAX_ACCOUNTS 条；由账号库弹窗写）
        "login_targets": [],
        "loop": {
            "match_threshold": 0.9,        # 模板匹配阈值（账号卡/流程模板共用）
            "client_launch_timeout_sec": 180,  # 启动客户端后等它的窗口出现的超时
            "step_timeout_sec": 30,         # 等「用户/切换账号/选择账号/登录/进入游戏」出现的单步超时
            "first_client_ready_sec": 180,  # 首个号冷启动预算：第一次开客户端常要「获取更新信息→解压并打包
                                            #   动态资源→重载资源」，登录界面可能 30s 后才出来。只用于第 1 个号
                                            #   的「切换账号」等待；其余号走热启动，仍用 step_timeout_sec
            "switch_role_retry_max": 5,     # 点「更换角色」后最多点几次（含首次）：每次等 switch_role_tab_wait_sec
                                            #   没见到「已有角色」标签就再点一次「更换角色」
            "switch_role_tab_wait_sec": 1.0, # 每次点完「更换角色」等「已有角色」标签出现的时长（没等到=再点一次）
            "poll_sec": 0.3,                # 等按钮出现的轮询间隔
            "settle_sec": 0.6,              # 每点一下之后的画面落定等待
            "accept_any_new_window": True,  # 新窗口标题不含 window_title 时也认它（客户端登录窗标题可能与游戏窗口不同）
            "scroll_step": -3,              # 账号/角色列表每次滚轮格数（负=向下翻）
            "scroll_max_tries": 10,         # 翻账号/角色列表最多翻几屏
            "scroll_settle_sec": 0.35,      # 每滚一屏后等画面落定再重找的间隔
            "scroll_reset_top": True,       # 翻找前先滚到顶，保证向下扫一遍能覆盖整段(不漏上半截)
            "scroll_end_diff": 2.0,         # 滚一屏后该区域帧差<此值=滚不动了，据此判「整段翻完」
            "scroll_reset_max": 20,         # 「滚到顶」最多上滚几屏的防死循环上限
        },
        "regions": {
            LOGIN_REQUIRED_REGION: None,   # 点「切换账号」后那片账号列表区（滚轮在此翻找账号卡片）
            LOGIN_CHAR_REGION: None,       # 「已有角色」列表区（滚轮在此翻找角色卡片）
        },
        "templates": {              # 模板一律由标定向导写入（存 templates/tm_<key>.png）
            "switch_account": None,       # 客户端界面上的「切换账号」（直连入口，不再经「用户」菜单）
            "enter_game": None,           # 选好该号账号卡片后要点的「进入游戏」
            "switch_role": None,          # 「更换角色」按钮（进游戏后点它打开角色列表）
            "existing_role_tab": None,    # 「已有角色」标签页（角色列表里点它才显示已有角色）
        },                          # 账号卡片/角色卡片【不在这里标】→ 见 core/account_history.py（账号库）
    }


def _mk_weekly():
    """周常三任务（门派闯关/海底世界/迷魂塔）的默认配置块（三个结构完全一致，各存 tasks.<name>）。

    流程（user 2026-09-22 拍板）分两阶段：
      领任务  打开活动列表 → 找到活动卡片 → 点「参加」→ 自动寻路到活动 NPC → 点「参加活动」按钮
              （三个任务的「参加活动」按钮图样文案不同 → 各自在命名空间标定自己的 confirm 模板）
      做任务  轮询「战斗中标识 / 进入战斗 / 任务栏小闹钟」：战斗中=等；进战按钮=点它开战；小闹钟=点它寻路；
              三样全无累计满 clean_need_sec = 本轮完成 → 回主界面再开新一轮。
    多人任务：先自动组队（复用共享 tasks.teaming，勾「已组队」跳过），组好后只驱动队长窗口。
    中止（立即停）：活动列表整段翻完无卡片 / 认出卡片连确认多次都没「参加」/ NPC「参加活动」按钮超时 /
    点完确认后 enter_wait_sec 内出不了任务迹象。总时限 time_limit_min（默认60，0=不限）兜底。
    模板：card/confirm/enter 在本任务命名空间标定；battle_flag/clock/活动列表区 走「任务配置」页全局共享标定；
    活动列表「参加」按钮优先公共模板 join_button，未标定或未命中走 OCR 兜底。"""
    return {
        "loop": {
            "match_threshold": 0.9,       # 兼容旧调用点；实际值由顶层 cfg["match_threshold"] 统一注入（见 task_config）
            "npc_dialog_sec": 60,          # 点「参加」后等角色寻路到活动 NPC、弹出「参加活动」按钮的超时
            "select_play_sec": 20,          # 海底世界专属：点完「参加活动」后等「选择玩法」界面出现的超时
            "select_play_confirm_sec": 15,  # 海底世界专属：点完玩法后等公共「确认」按钮出现的超时
            "enter_wait_sec": 30,          # 点完「参加活动」后等「任务迹象」(战斗中/进入战斗/小闹钟任一)出现的超时
            "claim_task_sec": 5,           # 点完「参加活动」后再等「领取任务」按钮出现的超时（门派闯关用；
                                           # 其它周常不走这步）。模板本身是必标，缺了 preflight 拒跑；
                                           # 标了但某轮等不到按钮，只提示、不阻断）
            "step_to": 6,                  # 小闹钟点击冷却(秒)：点完寻路后在冷却期内不再重寻（防反复重寻路）
            "clock_retry_gap_sec": 3.0,     # 小闹钟首击后等这么久仍未识别到「进入战斗」按钮，才补点一次（不连点；有战斗标识不点）
            "clean_need_sec": 12,          # 做任务阶段三种轮询标识全无持续这么久 = 本轮完成，回主界面再开新一轮
            "poll_sec": 1.0,               # 做任务阶段轮询间隔（等战斗打/等判完成）
            "time_limit_min": 60,          # 时间上限(分钟)安全网，0=不限；判完成自动再开新一轮直到到点/中止/停止
            "scroll_step": -3,             # 活动列表每次滚轮格数（负=向下翻）
            "scroll_max_tries": 8,         # 找活动卡片最多翻几屏
            "scroll_settle_sec": 0.35,     # 每滚一屏后等画面落定再重找的间隔（带抖动）
            "scroll_reset_top": True,      # 翻找前先把列表滚到顶，保证向下扫一遍能覆盖整段(不漏上半截)
            "scroll_end_diff": 2.0,        # 滚一屏后该区域帧差<此值=列表滚不动了(到顶/到底)，据此判「整段翻完」
            "scroll_reset_max": 20,        # 「滚到顶」最多上滚几屏的防死循环上限
            "activity_columns": 2,         # 活动列表每排几张卡片：找「参加」只在条目所属那一列内，
                                           #   避免两张卡片一排时扫到右邻卡片、点错右边的「参加」
            "join_same_row_px": 55,        # 认出卡片后找「参加」：行容差(像素)，卡上行没匹配就微滚重找（继承镖车/卡片逻辑）
            "join_confirm_tries": 3,       # 认出卡片后连确认几次「参加」都找不到才判「活动不可参加」中止
            "nudge_max": 4,               # 卡片被列表区域边界裁成半张时，最多朝补齐方向微滚几格仍找不着才告警
            "tick_interval_sec": 0.6,     # 多开轮转节拍（保留默认，未被本流程使用）
            "max_stuck_recover": 3        # 连续卡死多少次就主动停（保留默认，未被本流程使用）
        },
        "regions": {                     # 相对游戏窗口 [x,y,w,h]，标定向导写入
            "scene": None,               # 主识别区（整窗或大半屏，所有 flag 都在这里找）
            "activity_list": None        # 活动列表区域（滚轮在此找活动卡片；共享标定注入，键存在即代表已标）
        },
        "templates": {                   # 状态标志模板路径（标定向导裁图写入，tm_ 前缀）
            "card": None,                # 活动列表里本任务那张「活动卡片」（框图标+文字、要独特）
            "confirm": None,             # 寻路到活动 NPC 后对话框里的「参加活动」按钮（每个活动图样文案不同）
            "select_play": None,         # 海底世界专属：点完「参加活动」后「选择玩法」界面里要点的玩法（其余周常不用、可留空）
            "enter": None,               # 做任务场景里的「进入战斗」按钮（点它发起本场）
            "battle_flag": None,         # 战斗中标识（共享标定注入，此键仅兼容旧配置读取）
            "clock": None,               # 任务栏小闹钟(寻路)（共享标定注入，此键仅兼容旧配置读取）
            "gg_next": None              # 公共「确定按钮」(海底世界「选择玩法」后点它确认；共享标定注入，此键仅兼容旧配置读取)
        }
    }


SINGLE_TASK_ORDER = ["treasure_map", "secret_realm", "appreciation", "sanjie",
                     "escort", "guild_checkin", "activity_reward", "guaguale"]
# 单人任务卡顺序 = 日常「单人任务组」默认任务顺序（两处必须一致，改这里两者同步）：
#   ui/pages/config_page.py 的单人卡片按此顺序创建；config 的 daily.steps 个人组默认顺序 = 它。
# ⚠ 登录游戏（login）不在 SINGLE_TASK_ORDER 里：它自己启动客户端、不依赖已开好的号，
#   只能在「日常」页顶部自己的「登录游戏」区单独触发，不能进整条龙的 steps。

# ---- 登录游戏（tasks.login）的账号约定 ----
# 账号【不在这逐项标定】：账号库（最多 LOGIN_ACCOUNT_SLOTS 个账号，每个账号只标一张账号卡、
# 其下可标多个角色卡）由「日常」页登录区的「账号库」弹窗标定+挑选（core/account_history.py
# 存物理槽与列表，UI 薄壳 ui/account_gallery.py）；从库里最多挑 LOGIN_MAX_ACCOUNTS 条
# 「账号+角色」目标进登录队列（同一账号可挑多个角色）。
# 任务里「选账号」拿账号卡在「选择账号」列表区滚轮翻找并点它，再进角色列表点该角色卡。
LOGIN_ACCOUNT_SLOTS = 10      # 账号库容量（最多标定几个账号）
LOGIN_CHARS_PER_ACCOUNT = 10  # 每个账号最多添加几个角色
LOGIN_MAX_ACCOUNTS = 5        # 登录队列上限（最多挑几条账号+角色登录目标）
# 登录流程必标模板（仍走普通标定向导；它们与账号库无关）
LOGIN_FLOW_TPL_KEYS = ("switch_account", "enter_game", "switch_role", "existing_role_tab")
LOGIN_FLOW_TPL_LABELS = {"switch_account": "「切换账号」", "enter_game": "「进入游戏」",
                         "switch_role": "「更换角色」按钮", "existing_role_tab": "「已有角色」标签"}
LOGIN_REQUIRED_REGION = "account_list"
LOGIN_CHAR_REGION = "char_list"     # 「已有角色」列表区（选角色时滚轮在此翻找角色卡，同账号列表区）

# 全局图片匹配阈值默认值（配置项 cfg["match_threshold"]；所有模板识别共用这一个参数）
DEFAULT_MATCH_THRESHOLD = 0.9

DEFAULT_CONFIG = {
    # ---- 跨任务共享 ----
    "window_title": "梦幻西游",          # 游戏窗口标题关键字（模糊匹配）
    "window_process": "MyGame_x64r.exe", # 只认这个进程的窗口：标题会和终端/编辑器等撞，进程名才稳
                                         #   （游戏窗口类名是随机串无法白名单）。空串=退回纯标题匹配。
                                         #   客户端 exe 改名了就改这里。见 core/window.set_game_process。
    "input_backend": "sendinput",        # sendinput(底层+拟人化, 推荐) / pyautogui / pydirectinput
    "window_offset": [0, 0],             # 整体点击偏移修正 [dx, dy]
    "hotkey_stop": "ctrl+alt+F12",       # 全局【急停】组合键：游戏前台也能按，按一下立刻停止一切正在跑的任务
                                         #   （鼠标被脚本拉着失控时随时叫停）。设置里可改修饰键(Ctrl/Alt/Shift)+主键。
    "failsafe_corner": "top_right",      # 失控急停：任务运行时把鼠标甩到屏幕哪个角即停（独立于鼠标后端，始终生效）。
                                         #   top_right/top_left/bottom_right/bottom_left/off(关闭)。设置里可改。
    "appearance": "dark",                # 界面外观：dark(夜间) / light(白天)，侧栏可切换
    "debug_log": False,                  # 调试日志开关：开启后 level="debug" 的日志才进全局面板（设置页可勾）
    "record_screen": False,              # 录屏开关（类似调试日志，设置页可勾）：开启后每个任务自动录整个虚拟屏，
                                         #   每次「运行」（任务单跑 / 日常任务链）归一个 run_时间戳 文件夹、每任务一个视频。
                                         #   旧录屏随统一保留策略按 data_keep_days 天清理（见 core/retention）。关时零线程零抓帧。
    "record_fps": 5,                     # 录屏帧率：屏幕录像对帧率不敏感，5fps 已够排查流程且文件小（user 2026-11-19 拍板）
    "log_to_file": True,                 # 日志同步落盘：每条日志写入 logs/日志-YYYYMMDD_HHMMSS.log（每次启动一个）并 flush，崩溃/强杀不丢
    "data_keep_days": 3,                 # 数据保留天数：日志/留证截图(captures、captures_debug)/录屏 只保留最近 N 天（按修改时间，启动时后台清理），
                                         #   0/负数=不自动清理。旧的 log_keep_files / record_keep_runs 数量规则已废弃、不再生效。
    "grab_auto_activate": True,          # 任务识别抓图前若窗口不在前台先激活再抓（用户拍板 2026-09-26）：
                                         #   mss 抓屏是屏幕真实像素，窗口被盖时认错；多开轮询会频繁切前台，
                                         #   嫌闪可设 false 回到「只抓不激活」。见 core/window.set_grab_auto_activate

    # ---- 全局图片识别阈值（唯一参数，user 2026-12-10 拍板）----
    # 所有模板匹配（任务标志/按钮/卡片、组队/整理背包、弹窗·红蓝守卫、主界面判定、抢关注等）
    # 统一读这一个值，不再各任务各存一份。默认 0.9；改它 = 全局更严/更松。
    "match_threshold": 0.9,

    # ---- 目标窗口选择（基础特性，供其它任务共享）----
    #   「抢关注」「抢非珍品」「工具→整理背包」不用这里的全局选择：各自在任务页「选择窗口：」勾选，
    #   仅本次运行内存生效，启动时注入运行配置副本，不落盘、不影响此处的全局 targets、也互不影响。
    #   日常任务链里的整理背包/旧版自动整理背包也不看工具页选择，仍按各窗口自己的上下文直接整理。
    #   其余任务基于它确定「操作哪个号」：单开=选 1 个窗口，多开=选多个号轮流操作。
    #   窗口身份用「屏幕位置序号」(左→右，见 window.locate_all 排序)——三个号标题相同、HWND 重启会变，
    #   按摆放位置认号最稳。检测区(listing/scene)留空即「整窗检测」，无需框大区域。
    "targets": {
        "multi": False,             # False=单开(操作1个号) / True=多开(轮流操作多个号)
        "single_index": 0,          # 单开：选中窗口的序号(左→右,从0起)；越界自动回退0
        "multi_indices": [],        # 多开：选中的序号列表（勾选名单是权威）；空=自动跟踪全部(受 max_windows 上限)
        "max_windows": 5,           # 仅「自动全部(multi_indices 为空)」时最多同时操作几个号(0=不限)；手动勾选不受限
        "switch_delay_sec": 0.15,   # 号与号之间切换的停顿(秒,带抖动)，别太机械
        "base_size": [907, 707],    # 基准窗口尺寸[w,h]；「还原尺寸/调整窗口」把号拉回/排成它。默认 907×707，可点「设为基准」改
        # 选号纯按屏幕位置序号（multi_indices/single_index），不再存 HWND：移动/重排窗口后按当前摆放的
        # 号1/号2… 认号（见 window.resolve_targets）。旧配置里的 targets.selected_hwnds 由 _migrate_drop_target_hwnds 清掉。
    },

    # 「调整窗口」排布：最左一列距屏幕/工作区左边缘的空白(像素)。想贴边留白改成 0，想更靠右调大。
    "arrange_left_margin": 100,

    "humanize": {
        "speed": 2.0,             # 整体速度倍率：>1 更快(按比例缩短鼠标移动/按键的拟人化延迟)，<1 更慢更稳【标准抢货档】
        "snipe_speed": 5.0,       # 命中后「下单那一下」的额外速度倍率：只在抢的瞬间生效，越大越快越抢得到(也越不像人)【标准抢货档】
        "click_radius": 4,        # 落点随机半径(像素)
        "px_per_step": 12,        # 鼠标移动每步像素，越大步数越少→越快(但越不平滑)
        "interval_jitter": 0.4,   # 各种间隔的随机抖动比例
        "idle_chance": 0.0,       # 每轮“走神”停顿概率(抢货想快就调到 0)【标准抢货档：关闭走神】
        "idle_min_sec": 1.5,
        "idle_max_sec": 5.0
    },

    # ---- 弹窗守卫：任务等待期自动点掉挡画面的活动/公告类弹窗（挂 base._interruptible_sleep 的节流守卫）----
    #   需先在「任务配置」页「全局共享标定」卡标定可选模板 popup_close（弹窗右上角「×」）才生效；
    #   未标/关闭 = 守卫完全静默。只在目标窗口已在前台时点击（多开绝不在后台号瞎点）→
    #   同弹窗累计连点 max_clicks 次仍未消失才升级 Esc（esc_fallback 开关，esc 次数也封顶），防死循环。
    "popup_guard": {
        "enabled": True,           # 总开关。默认开；未标 popup_close 模板时自动无效
        "interval_sec": 2.0,       # 两次扫描的最小间隔秒数（节流，防频繁抓图/抢鼠标节奏）
        "max_clicks": 3,           # 同一个弹窗连续点几次「×」还没消失 → 升级处理
        "click_settle_sec": 0.6,   # 点完「×」后等弹窗消失的冷却秒数
        "esc_fallback": True,      # × 点不掉时按 Esc 兜底（只在这种已确认有弹窗时才按）
        "max_esc": 2               # 同一弹窗 Esc 次数封顶，超限告警一次后放弃（避免死循环）
    },

    # ---- 红/蓝不足补充守卫：自动买药+开背包双击用药，支持两种弹窗形态 ----
    #   被动弹窗守卫挂 base._interruptible_sleep；所有任务另经 base._poll_hpmp_all_windows 显式检查：
    #   任务开始/结束强制、等待期按 interval_sec 全局节流、日常链每窗口子任务/整理背包边界、抓鬼脱战后。
    #   显式检查先只读识别各目标窗口的专属标识，命中才切前台复用 _handle_hpmp_purchase 并恢复原前台；
    #   POPUP_GUARD_OFF（登录/抢关注）与 _trace_active（拓印临摹）期间挂起。
    #   两种红/蓝不足形态（user 2026-11-24）：
    #     ① 先弹「补充」提示框：认出 hpmp_popup → 点确定(gg_next) → 进购买界面 → 点购买(buy_button)；
    #     ② 直接弹购买界面（无提示框）：认出 hpmp_shop_flag → 跳过确定、直接点购买(buy_button)。
    #   两个标识至少标一个才认得出红/蓝场景，绝不只凭通用 buy_button/gg_next 触发（它们也是抢关注/抓鬼的按钮）。
    #   点完购买后不再点购买窗里的「使用」，而是：关掉购买窗口 → open_bag 开背包 → 在背包列表区
    #   （shared.regions.bag_list）滚轮翻找红药 hp_potion / 蓝药 mp_potion 图标，各双击一瓶，找不到的跳过，
    #   最后关背包。启用条件：buy_button + (hpmp_popup 或 hpmp_shop_flag 至少一个有效) + 药水至少标一个；
    #   走形态①还需 gg_next。缺一按可用形态静默降级。关窗复用 panel_close（可选，没标则窗口仍开时按 Esc 兜底）。
    #   只在目标窗口已在前台时点击（多开不乱点）。
    "hpmp_guard": {
        "enabled": True,           # 总开关。默认开；购买按钮/红或蓝标识/药水图标没标齐时自动无效
        "interval_sec": 2.0,       # 两次扫描的最小间隔秒数（节流）
        "step_settle_sec": 0.8,    # 每点一步后等界面切换的秒数（确定→商城、购买→可关窗、开背包→列表落定）
        "step_timeout_sec": 12.0,  # 等「购买」按钮出现的超时；超时放弃本次处理（避免死循环），下次扫描重来
        "bag_open_settle_sec": 0.8,  # 发 open_bag 后等背包面板打开的秒数
        "double_click_gap_sec": 0.3, # 同一种药水双击后（若有多个命中）到下一步之间的间隔
        "scroll_step": -3,         # 背包列表每次滚轮格数（负=向下翻）
        "scroll_max_tries": 12,    # 背包里找一种药水最多翻几屏（背包通常不长，比整理背包的 30 保守）
        "scroll_settle_sec": 0.35, # 每滚一屏后等画面落定
        "scroll_end_diff": 2.0,    # 滚一屏后该区域帧差<此值=滚到底了
        "scroll_reset_max": 20     # 「滚到顶」防死循环上限
    },

    # ---- 游戏快捷键：脚本按「动作名」调用的语义映射（ctx.send_hotkey("open_bag")，键名列表）----
    #   ✅ 2026-06-22 已按用户提供的《时空》游戏内【快捷键预览截图】逐格核对/订正（图为权威来源）。
    #     ⚠ 之前那份文字情报有误：F8/O 实际是【未绑定】，活动其实是 Alt+C、聊天其实是 Alt+X。
    #     某项留空 [] 表示该入口没快捷键（个别任务会据此降级处理）。
    #     注：同一物理键在「功能页/战斗页」可能是不同功能，下面取的是【功能页(非战斗)】含义——
    #     脚本导航基本都在非战斗态发起。完整实测全表见顶层 game_hotkeys。
    "hotkeys": {
        "close_panel": ["esc"],          # 关闭面板/复位（Esc 游戏内未绑定，但通用关面板/退栈）
        "open_bag": ["alt", "e"],        # 包裹
        "open_task": ["alt", "y"],       # 任务（订正：旧种子 alt+q 错——时空 alt+q 是召唤灵/默认随机法术）
        "open_activity": ["alt", "c"],   # 活动（订正：实测 Alt+C；F8 其实未绑定，旧情报误把 F8 当活动）
        "open_character": ["alt", "w"],  # 人物
        "open_skill": ["alt", "s"],      # 技能（仅功能页；战斗页 alt+s 是默认法术）
        "open_summon": ["alt", "q"],     # 召唤灵（功能页）
        "open_team": ["alt", "t"],       # 队伍（功能页；战斗页 alt+t 是保护）
        "open_friend": ["alt", "f"],     # 好友
        "open_rank": ["alt", "r"],       # 排行（功能页；战斗页 alt+r 是召唤）
        "open_map": ["alt", "m"],        # 大地图
        "open_minimap": ["tab"],         # 小地图（功能页 Tab）
        "open_system": ["alt", "j"],     # 系统
        "open_mount": ["alt", "k"],      # 坐骑
        "open_guide": ["alt", "h"],      # 指引
        "open_shop": ["alt", "a"],       # 商城（功能页；战斗页 alt+a 是攻击）
        "open_welfare": ["alt", "d"],    # 福利（功能页；战斗页 alt+d 是防御）
        "open_strengthen": ["alt", "v"], # 强化
        "open_guild": ["alt", "b"],      # 帮派
        "open_home": ["alt", "n"],       # 家园
        "open_helper": ["alt", "z"],     # 助战（功能页；战斗页 alt+z 是特技）
        "open_chat": ["alt", "x"],       # 聊天（订正：实测 Alt+X；O 其实未绑定）
        "hide_ui": ["alt", "p"],         # 隐藏界面（功能页）
        "afk": ["alt", "g"],             # 挂机（功能页；战斗页 alt+g 是捕捉）
        "boss_key": ["alt", "l"],        # 老板键
        "pin_window": ["alt", "u"]       # 置顶客户端
    },

    # ---- 《时空》游戏内快捷键【实测全表】（用户 2026-06-22 截图核对，作为今后操控游戏的权威依据）----
    #   只读参考表：脚本实际调用走上面的语义 hotkeys，新增任务/战斗逻辑时来这查键位。
    #   只收录「已绑定」项（无绑定不列，故 F8/O/P/M(战斗) 等未绑定键不出现）。
    #   同一物理键在两页可能是不同功能，故分开记录；用 物理键 -> 功能 表示。
    "game_hotkeys": {
        "field": {                       # 功能页（非战斗）
            "f7": "横竖屏切换", "tab": "小地图",
            "alt+q": "召唤灵", "alt+w": "人物", "alt+e": "包裹", "alt+r": "排行",
            "alt+t": "队伍", "alt+y": "任务", "alt+u": "置顶客户端", "alt+p": "隐藏界面",
            "alt+a": "商城", "alt+s": "技能", "alt+d": "福利", "alt+f": "好友",
            "alt+g": "挂机", "alt+h": "指引", "alt+j": "系统", "alt+k": "坐骑", "alt+l": "老板键",
            "alt+z": "助战", "alt+x": "聊天", "alt+c": "活动", "alt+v": "强化",
            "alt+b": "帮派", "alt+n": "家园", "alt+m": "大地图"
        },
        "battle": {                      # 战斗页
            "f7": "横竖屏切换",
            "alt+q": "默认随机法术", "alt+w": "法术", "alt+e": "道具", "alt+r": "召唤",
            "alt+t": "保护", "alt+y": "任务", "alt+u": "置顶客户端",
            "alt+a": "攻击", "alt+s": "默认法术", "alt+d": "防御", "alt+f": "好友",
            "alt+g": "捕捉", "alt+h": "指引", "alt+j": "系统", "alt+k": "坐骑", "alt+l": "老板键",
            "alt+z": "特技", "alt+x": "聊天", "alt+c": "法宝", "alt+v": "强化",
            "alt+b": "帮派", "alt+n": "家园"
        }
    },

    # ---- 各任务独立配置 ----
    "tasks": {
        "sniper": {
            # 窗口选择不存配置：由「抢关注」页「选择窗口：」勾选框在内存中保存，
            # 每次启动时快照注入本次运行的 tasks.sniper.targets（不写回配置文件）。
            "loop": {
                "refresh_interval_sec": 0.2,    # 两轮「进货架查看」之间的间隔（带抖动），别太机械【标准抢货档】
                "shelf_load_wait_sec": 1.2,     # 等货架加载的「最长」等待（自适应：画面静止即提前结束，这是上限/超时）
                "shelf_load_min_sec": 0.15,     # 等货架加载的「最短」等待（再快也至少等这么久，给画面起步时间）【标准抢货档】
                "match_threshold": 0.9,
                "after_buy_cooldown_sec": 2.0,
                "confirm_timeout_sec": 1.5   # 点「购买」后等确认弹窗出现的轮询上限（识别到即点，这是超时兜底）
            },
            "regions": {                 # 由标定向导写入，相对游戏窗口左上角 [x,y,w,h]
                "listing": None,         # 货架/列表识别区域
                "buy_button": None,
                "confirm_button": None
            },
            "templates": {               # 抢关注私有模板（摆摊界面标识/「坊」/「摊」已迁 tasks.shared.templates 公共标定）
            },
            "candidates": [],            # 标定向导框选的候选装备 [{name, template}]
            "watchlist": []              # 监控清单 [{name, template, max_price, enabled}]；enabled=页面开关，关闭则执行时不监控
        },

        # ---- 抢非珍品（单物品：在已打开的商品页循环刷新，读价格低于限价就买，买够个数自停）----
        # 与抢关注的区别：不做模板认装备、而是 OCR 读价格数字（core.ocr / RapidOCR）做比价，
        # 有明确完成条件（target_count）。运行前需手动在游戏里打开要抢物品的商品页（不自动进商城）。
        # 窗口选择同样不存配置：在「抢非珍品」页「选择窗口：」勾选，可多选轮转，仅本次运行内存生效。
        "snipe_nonpremium": {
            "loop": {
                "refresh_interval_sec": 0.2,    # 两轮刷新之间的间隔（带抖动），与抢关注同档
                "shelf_load_wait_sec": 1.2,     # 等列表加载的上限（自适应：画面静止即提前结束）
                "shelf_load_min_sec": 0.15,     # 等列表加载的最短时间
                "match_threshold": 0.9,        # 标志模板（坊/摊/购买/确认）匹配阈值
                "ocr_threshold": 0.5,           # OCR 单行置信度阈值（低于此判认不出、跳过该行不瞎买；旧 digit_threshold 已迁移）
                "after_buy_cooldown_sec": 2.0,  # 一次下单后的冷却
                "confirm_timeout_sec": 1.5,     # 点「购买」后等「确认购买」弹窗的轮询上限
                "max_price": 0,                 # 目标限价：刷出的价格严格低于此值才买（0=未设置，preflight 拦截）
                "target_count": 0,              # 计划购买个数：成功计数达到即自动停止（0=未设置，preflight 拦截）
                "dry_run": False                # 演练模式：只读价、打日志，不真正下单
            },
            "regions": {
                "price_region": None,           # 价格列区域 [x,y,w,h]（相对窗口），逐行读价的范围（必标）
                "listing": None                 # 点击商品行的区域（可选，留空=按价格行左端点击）
            },
            "templates": {                      # 只留任务私有模板；坊/摊/摆摊界面标识走公共标定 tasks.shared.templates
                "confirm_button": None          # 「确认购买」按钮（可选；购买按钮走公共标定 buy_button）
            }
        },

        # ---- 刷副本·宝图（一次性两阶段状态机；游戏自带自动战斗全托管，脚本只导航+监控+关键点击）----
        "treasure_map": {
            "loop": {
                "match_threshold": 0.9,     # 标志模板匹配阈值
                "tick_interval_sec": 0.6,    # 每次「截图→判状态」的节拍（带抖动）
                "still_diff": 8.0,           # 收集/挖宝判「人物静止」的整屏帧差阈值：低于此算静止。
                                             #   太小→待机动画/周围走动/特效让永远判不到静止→误超时；
                                             #   运行日志会实时打印真实帧差，照着设到静止<阈值<走动即可。
                "collect_idle_sec": 4.0,     # 收集阶段：人物连续静止这么久且非战斗非对话→判定收集完成
                "collect_timeout_sec": 1800, # 收集阶段超时（界面可调，更宽松兜底）：超时仍未判到静止
                                             #   → 按「已收集完」转挖宝；2026-10-31 由 600 延长到 1800，
                                             #   平时仍以帧差静止判完成，此值只在帧差判不到时兜底
                "dialog_timeout_sec": 30,    # 等 NPC 对话框出现的超时
                "dig_timeout_sec": 120,      # 挖宝阶段超时（界面可调）：单张挖宝（含战斗）超时，
                                             #   超时回开背包确认
                "scroll_step": -3,           # 每次滚轮格数（负=向下翻）
                "scroll_max_tries": 8,       # 滑动找目标最多翻几屏，超了仍没找到→兜底
                "scroll_settle_sec": 0.35,   # 每滚一屏后等画面落定再重找的间隔（带抖动）。
                                             #   滚轮查找会在【同一个号】上一气呵成跑完（找到/翻完才轮转下个号），
                                             #   故这里要自等画面静止，别太小（否则截到滚动动画中途、漏识别）
                "scroll_reset_top": True,    # 翻找前先把列表滚到顶，保证向下扫一遍能覆盖整段(不漏上半截)
                "scroll_end_diff": 2.0,      # 滚一屏后该区域帧差<此值=列表滚不动了(到顶/到底)，据此判「整段翻完」；偏小更保守(动画/高亮时退回 max_tries)
                "scroll_reset_max": 20,      # 「滚到顶」最多上滚几屏的防死循环上限
                "activity_columns": 2,       # 活动列表每排几张卡片：找「参加」只在条目所属那一列内，
                                             #   避免两张卡片一排时扫到右邻卡片、点错右边的「参加」
                "join_confirm_tries": 3,     # 认出「宝图任务」后连确认几次「参加」按钮；多次都找不到
                                             #   才判定「已有宝图」(跳过领取直接挖)，防滚动/加载瞬间误判
                "tuoying_after_tingting_wait_sec": 3.0,  # 点「听听无妨」后，最多等这么久看是否弹「拓印」临摹
                                             #   界面：弹出→自动临摹，完成后该号从头重跑；没弹→继续原流程。
                                             #   （未标定「拓印」标题模板时本检测直接跳过）
                "max_stuck_recover": 3       # 连续卡死多少次就主动停
            },
            "regions": {                 # 相对游戏窗口 [x,y,w,h]，标定向导写入
                "scene": None,           # 主识别区（整窗或大半屏，所有 flag 都在这里找）
                "activity_list": None,   # 活动列表区域（滚轮在此找宝图任务条目）
                "bag_list": None         # 背包列表区域（滚轮在此找藏宝图）
            },
            "templates": {               # 状态标志模板路径（标定向导裁图写入，tm_ 前缀）
                "flag_treasure_entry": None, # 活动列表里「宝图任务」条目
                "flag_tingting": None,       # 对话框「听听无妨」选项
                "flag_next_map": None,       # 挖完弹出的「使用」按钮：已迁「任务配置」页公共标定（tasks.shared
                                             #   叠加注入，见 SHARED_TPL_KEYS），此键仅兼容旧配置读取
                "treasure_item": None,       # 背包里藏宝图道具图标（双击用图靠它定位）
                "flag_bag_arrange": None     # 背包「整理」按钮（可选：回开背包确认前点一下让道具归位）
                # 活动列表「参加」优先公共模板 join_button（可选）、未命中走 OCR 兜底（旧 flag_join 键由迁移清掉）。
            }
        },

        # ---- 运镖（一次性循环押镖状态机；游戏自带自动寻路+自动战斗，脚本只导航+监控+关键点击）----
        "escort": {
            "loop": {
                "time_limit_min": 30,        # 时间上限（分钟）安全网，0=不限；主终止是「对话框不再弹出」
                "match_threshold": 0.9,     # 标志模板匹配阈值
                "tick_interval_sec": 0.5,    # 多开轮转节拍：所有号各推进一步后的间隔（带抖动）
                "max_escorts": 3,            # 押镖次数：做满即停（与「对话框不再弹出」互为保险）
                "done_idle_sec": 6.0,        # 已是最后一趟、「运镖中」标志消失且无新对话框，持续这么久→判定全部结束
                "no_dialog_giveup_sec": 90,   # 运镖中但标志消失、下一趟对话框迟迟不弹的最大耐心（s），超了按本号结束处理；0=不启用（干等单趟超时）
                "dialog_timeout_sec": 60,    # 点「参加」后等首个「押送普通镖银」对话框的超时
                "confirm_timeout_sec": 10,   # 点「押送普通镖银」后等「确认」按钮的超时（超时容错继续）
                "trip_start_wait_sec": 8.0,  # 点完「确认」后在本号前台等「运镖中/战斗」标志出现的最长时间；见到才进监控态，超时兜底照进
                "escort_timeout_sec": 600,   # 单趟运镖（含自动战斗）超时，超了按本批结束处理
                "scroll_step": -3,           # 每次滚轮格数（负=向下翻）
                "nudge_max": 4,             # 卡片被列表区域边界裁成半张时，最多朝补齐方向微滚几格仍找不着才告警
                "scroll_max_tries": 8,       # 滑动找「运镖」最多翻几屏
                "scroll_settle_sec": 0.35,   # 每滚一屏后等画面落定再重找的间隔（带抖动）；
                                             #   滚轮查找在同一个号上一气呵成跑完，故需自等画面静止
                "scroll_reset_top": True,    # 翻找前先把列表滚到顶，保证向下扫一遍能覆盖整段(不漏上半截)
                "scroll_end_diff": 2.0,      # 滚一屏后该区域帧差<此值=列表滚不动了(到顶/到底)，据此判「整段翻完」；偏小更保守(动画/高亮时退回 max_tries)
                "scroll_reset_max": 20,      # 「滚到顶」最多上滚几屏的防死循环上限
                "activity_columns": 2,       # 活动列表每排几张卡片：找「参加」只在条目所属那一列内，
                                             #   避免两张卡片一排时扫到右邻卡片、点错右边的「参加」
                "max_stuck_recover": 3       # 连续卡死多少次就主动停
            },
            "regions": {                 # 相对游戏窗口 [x,y,w,h]，标定向导写入
                "scene": None,           # 主识别区（整窗或大半屏，所有 flag 都在这里找）
                "activity_list": None    # 活动列表区域（滚轮在此找运镖条目）
            },
            "templates": {               # 状态标志模板路径（标定向导裁图写入，tm_ 前缀）
                "escort_entry": None,    # 活动列表里「运镖」条目
                # 活动列表「参加」优先公共模板 join_button（可选）、未命中走 OCR 兜底（旧 escort_join 键由迁移清掉）。
                "escort_silver": None,   # 对话框「押送普通镖银」按钮
                "escort_confirm": None,  # 点押送后再弹出的「确认」按钮
                "escort_ongoing": None   # 运镖途中常驻的「运镖中」标志（在=还在运镖、不停）
            }
        },

        # ---- 秘境降妖（一次性状态机；游戏自带自动战斗，脚本只导航+监控+关键点击）----
        "secret_realm": {
            "loop": {
                "time_limit_min": 45,        # 本任务总时间上限（分钟），0=不限；独立跑与日常链都生效，到点先走「离开」收尾。
                                             # ⚠ 若希望单轮超时先生效，需 > battle_timeout_sec/60（单轮上限）；更小的值会先触发总上限收尾
                "match_threshold": 0.9,     # 标志模板匹配阈值
                "battle_rounds": 3,          # 难度关卡战斗次数：累计点「进入战斗」达 N 次、且当前非战斗态即点「离开」收尾
                                             #   （每号只进一次秘境，不再重开活动多轮）
                "tick_interval_sec": 0.5,    # 多开轮转节拍：所有号各推进一步后的间隔（带抖动）
                "dialog_timeout_sec": 30,    # 点「参加」后等「秘境降妖」对话框出现的超时
                "dungeon_select_wait_sec": 6,  # 等「选择副本-进入」出现的短超时；没出现=本次无需选副本，跳过
                "step_timeout_sec": 20,      # 确定/继续挑战/任务栏寻路/离开 等每步按钮出现的超时（容错继续）
                "nav_double_gap_sec": 0.3,   # 点任务栏区域中心后隔多久补点一次（首击常被游戏当聚焦吞掉）
                "clear_ocr_min_conf": 0.8,   # 任务栏区域 OCR 判「通关」的最低置信度（包含匹配）
                "clear_ocr_gap_sec": 1.0,    # 「通关」连续两次确认的间隔；中途任一次没认到就重新计数
                "nav_debug_cooldown_sec": 5.0,  # [调试] S_NAV 诊断节流：同一条目最短多久记一次（仅调试开关开时走）
                "nav_debug_max_shots": 8,       # [调试] S_NAV 诊断截图本次运行上限（仅调试开关开时走）
                "nav_debug_postclick_sec": 1.0,  # [调试] 点完条目后等多久再截一帧比帧差（判是否真寻路）
                "nav_debug_postclick_diff": 2.0,  # [调试] 帧差≥此值=画面在动（疑似已寻路）
                "battle_timeout_sec": 3600,  # 单轮秘境「超时判定」时长：挂够这么久仍没结束就视为超时、点离开（按真实关卡时限调）
                "dungeon_enter_box": [0.0, 0.5, 0.55, 1.0],  # 「进入」按钮限定的左下角比例框 [x0,y0,x1,y1]（0~1）
                                             #   同款「进入」靠位置区分：只在 scene 这个左下角比例框里找
                "scroll_step": -3,           # 每次滚轮格数（负=向下翻）
                "nudge_max": 4,             # 卡片被列表区域边界裁成半张时，最多朝补齐方向微滚几格仍找不着才告警
                "scroll_max_tries": 8,       # 滑动找卡片最多翻几屏
                "scroll_settle_sec": 0.35,   # 每滚一屏后等画面落定再重找的间隔（带抖动）；
                                             #   滚轮查找在同一个号上一气呵成跑完，故需自等画面静止
                "scroll_reset_top": True,    # 翻找前先把列表滚到顶，保证向下扫一遍能覆盖整段(不漏上半截)
                "scroll_end_diff": 2.0,      # 滚一屏后该区域帧差<此值=列表滚不动了(到顶/到底)，据此判「整段翻完」；偏小更保守(动画/高亮时退回 max_tries)
                "scroll_reset_max": 20,      # 「滚到顶」最多上滚几屏的防死循环上限
                "activity_columns": 2,       # 活动列表每排几张卡片：找「参加」只在条目所属那一列内，
                                             #   避免两张卡片一排时扫到右邻卡片、点错右边的「参加」
                "max_stuck_recover": 3       # 连续卡死多少次就主动停
            },
            "regions": {                 # 相对游戏窗口 [x,y,w,h]，标定向导写入
                "scene": None,           # 主识别区（整窗或大半屏，所有 flag 都在这里找）
                "activity_list": None,   # 活动列表区域（滚轮在此找秘境降妖卡片）
                "nav_region": None       # 任务栏区域（点中心寻路到NPC；必标，原 sr_nav 模板标定已删除）
            },
            "templates": {               # 状态标志模板路径（标定向导裁图写入，tm_ 前缀）
                "sr_entry": None,            # 活动列表里要点「参加」的那张卡片
                # 活动列表「参加」优先公共模板 join_button（可选）、未命中走 OCR 兜底（旧 sr_join 键由迁移清掉）。
                "sr_select": None,           # 对话框里「秘境降妖」选项
                "sr_dungeon_enter": None,    # 「选择副本」界面左下角的「进入」按钮（可选）
                "sr_confirm": None,          # 「确定」按钮
                "sr_continue": None,         # 「继续挑战」按钮
                # 右侧任务栏已改为区域标定 nav_region，运行直接点其中心；不再用 sr_nav 模板
                "sr_enter_battle": None,     # 难度关卡的「进入战斗」按钮（监控期一出现就点）
                "sr_leave": None,            # 「离开」按钮（失败/超时/结束后点它退出秘境）
                "sr_fail": None              # 「失败」标志（可选，判定该退出）
                # 通关已改由 nav_region 的 OCR 识别「通关」，sr_clear 模板标定已删除
            }
        },

        # ---- 三界奇缘（答题型：开活动→参加→答题循环，识别到「完成」字样即停）----
        "sanjie": {
            "loop": {
                "time_limit_min": 30,        # 时间上限（分钟）安全网，0=不限
                "match_threshold": 0.9,     # 标志模板匹配阈值
                "answer_idle_sec": 30,       # 答题循环里长时间找不到选项按钮就按结束处理
                "answer_pos": None,          # 不标定选项模板时的固定点位 [fx, fy]（答题选项在 scene 内的相对坐标 0~1）；有模板时可留空
                "tick_interval_sec": 0.5,    # 多开轮转节拍：所有号各推进一步后的间隔（带抖动）
                "scroll_step": -3,           # 每次滚轮格数（负=向下翻）
                "nudge_max": 4,             # 卡片被列表区域边界裁成半张时，最多朝补齐方向微滚几格仍找不着才告警
                "scroll_max_tries": 8,       # 滑动找卡片最多翻几屏
                "scroll_settle_sec": 0.35,   # 每滚一屏后等画面落定再重找的间隔（带抖动）
                "scroll_reset_top": True,    # 翻找前先把列表滚到顶，保证向下扫一遍能覆盖整段(不漏上半截)
                "scroll_end_diff": 2.0,      # 滚一屏后该区域帧差<此值=列表滚不动了(到顶/到底)，据此判「整段翻完」；偏小更保守(动画/高亮时退回 max_tries)
                "scroll_reset_max": 20,      # 「滚到顶」最多上滚几屏的防死循环上限
                "activity_columns": 2,       # 活动列表每排几张卡片：找「参加」只在条目所属那一列内，
                                             #   避免两张卡片一排时扫到右邻卡片、点错右边的「参加」
                "max_stuck_recover": 3       # 连续卡死多少次就主动停
            },
            "regions": {                 # 相对游戏窗口 [x,y,w,h]，标定向导写入
                "scene": None,           # 主识别区（整窗或大半屏，所有 flag 都在这里找）
                "answer_area": None,     # 答题选项区域（模板认不出选项时的盲点兜底区；圈住选项所在整片，不必框准单个按钮）
                "activity_list": None    # 活动列表区域（滚轮在此找三界奇缘卡片）
            },
            "templates": {               # 状态标志模板路径（标定向导裁图写入，tm_ 前缀）
                "qq_entry": None,            # 活动列表里要点「参加」的那张卡片
                # 活动列表「参加」优先公共模板 join_button（可选）、未命中走 OCR 兜底（旧 qq_join 键由迁移清掉）。
                "qq_option": None,           # 答题界面里任意一个选项按钮（脚本点它作答本道题）
                "qq_done": None,             # 答题「完成」标志（今日已答完/次数用完等字样），识别到即停
                "qq_close": None             # 答题结束后的「关闭」按钮（可选）
            }
        },

        # ---- 趣味鉴赏（点爱心玩法：开活动→参加→匹配并点心形图案，点满 N 次或超时即停）----
        "appreciation": {
            "loop": {
                "time_limit_min": 30,        # 时间上限（分钟）安全网，0=不限
                "match_threshold": 0.9,      # 标志模板匹配阈值（0.9：心形模板小，太低会反复命中静态纹理误点）
                "target_clicks": 5,          # 点击心形图案的目标次数，点满即停
                "heart_timeout_sec": 120,    # 鉴赏环节超时（秒）：这么久没点满也收尾该号
                "post_click_sec": 1.0,       # 每点中心形图案后的间隔（秒，带抖动），用户拍板：每次点击延迟 1s
                "confirm_delay_sec": 1.0,    # 匹配到心形图案后、做二次确认前的延迟（秒，带抖动）：先等 1s 再抓帧复核
                                             #   位置是否稳定（防画面滚动/动画未落定就把点落到了旧坐标上）
                "nudge_max": 4,             # 卡片被列表区域边界裁成半张时，最多朝补齐方向微滚几格仍找不着才告警
                "scroll_wait_sec": 0.8,      # 当前屏没匹配到心形图案后，等这么久才开始滚动（防刚点完画面未落定就滚）
                "tick_interval_sec": 0.5,    # 多开轮转节拍：所有号各推进一步后的间隔（带抖动）
                "scroll_step": -3,           # 图文列表区每次滚轮格数（负=向下翻）
                "scroll_max_tries": 10,      # 滚动找心形图案：连续滚这么多屏还没找到就反向滚回重找
                "scroll_settle_sec": 0.35,   # 找活动卡片时每滚一屏后等画面落定再重找的间隔（带抖动）
                "scroll_reset_top": True,    # 翻找卡片前先把列表滚到顶，保证向下扫一遍能覆盖整段(不漏上半截)
                "scroll_end_diff": 2.0,      # 滚一屏后该区域帧差<此值=列表滚不动了(到顶/到底)，据此判「整段翻完」；偏小更保守(动画/高亮时退回 max_tries)
                "scroll_reset_max": 20,      # 「滚到顶」最多上滚几屏的防死循环上限
                "activity_columns": 2,       # 活动列表每排几张卡片：找「参加」只在条目所属那一列内，
                                             #   避免两张卡片一排时扫到右邻卡片、点错右边的「参加」
                "max_stuck_recover": 3       # 连续卡死多少次就主动停
            },
            "regions": {                 # 相对游戏窗口 [x,y,w,h]，标定向导写入
                "scene": None,           # 主识别区（整窗或大半屏）
                "appr_region": None,     # 鉴赏界面里心形图案所在的「图文列表区域」（心形在此匹配、滚动也在此）
                "activity_list": None    # 活动列表区域（滚轮在此找趣味鉴赏卡片）
            },
            "templates": {               # 状态标志模板路径（标定向导裁图写入，tm_ 前缀）
                "appr_entry": None,          # 活动列表里要点「参加」的那张「趣味鉴赏」卡片
                # 活动列表「参加」优先公共模板 join_button（可选）、未命中走 OCR 兜底（旧 appr_join 键由迁移清掉）。
                "appr_heart": None           # 鉴赏界面里要点击的「心形图案」（没它就在图文列表区域滚动找）
            }
        },

        # ---- 抓鬼（多人·组队可跳过，队长跑 N 轮抓鬼循环）----
        #   组队设置（已组队/队长）统一在共享 tasks.teaming；这里只放抓鬼自己的模板/区域/流程超时。
        "zhuagui": {
            "loop": {
                "match_threshold": 0.9,     # 标志模板匹配阈值
                "max_rounds": 2,             # 抓鬼轮数 = 领任务次数，跑满即停（整条龙跑抓鬼用，默认 2）
                "single_rounds": 2,          # 日常页点「抓鬼」【单独跑】时的轮数：只在该单跑内存覆盖里顶替
                                             #   max_rounds，与整链 max_rounds 相互独立、互不影响（user 2026-11-01）
                "finish_cancel_rounds": None,  # 完成多少轮后改点「是否继续」弹窗的「取消」结束任务：None/空=跑满
                                             #   max_rounds 后点；正整数=提前到这轮结束后点（该轮战斗打完不发「继续」）；
                                             #   0=不点取消（保持旧行为：跑满直接结束）
                "finish_cancel_confirm_sec": 1.0,  # 点完收尾「取消」后确认弹窗已关闭的观察窗：持续这么久「取消」不再
                                             #   出现才算确认关掉了（没确认到也不纠结，已发过点击）
                "npc_dialog_sec": 60,        # 参加后等「领取抓鬼任务」对话框出现的超时
                "step_timeout_sec": 30,      # 领下一轮 等按钮出现的超时
                "nav_double_gap_sec": 0.3,   # 点任务条目需连点两次：两次点击的间隔（首击会被当聚焦吞掉）
                "battle_timeout_sec": 10,    # 每场战斗之间的等待：点完小闹钟(首轮)或上一场打完(后续)到进入
                                             #   下一场的上限；超时未见战斗画面 → 补点小闹钟寻路（限
                                             #   battle_recover_max 次）。判「是否在战斗中」用公共标定
                                             #   battle_flag（tasks.shared），未标则不补点、退回只等 gg_next
                "battle_recover_max": 3,     # 进战超时后补点小闹钟的次数上限，连续超限即中止本轮
                "supplement_check_delay_sec": 0.8,  # 一场战斗结束（battle_flag 消失）后等这么久再轮询各号
                                             #   检查「补充双倍点/补充红蓝」弹窗，避开战斗标志抖动误判
                "round_timeout_sec": 3600,   # 本轮打完上限：等「是否继续」弹窗的「确定」(gg_next) 出现，挂 60min
                                             #   视为一场战斗永远没打完的异常，中止（兜底看门狗）
                "scroll_step": -3,           # 每次滚轮格数（负=向下翻）
                "nudge_max": 4,             # 卡片被列表区域边界裁成半张时，最多朝补齐方向微滚几格仍找不着才告警
                "scroll_max_tries": 8,       # 滑动找卡片最多翻几屏
                "scroll_settle_sec": 0.35,   # 每滚一屏后等画面落定再重找的间隔（带抖动）
                "scroll_reset_top": True,    # 翻找前先把列表滚到顶，保证向下扫一遍能覆盖整段(不漏上半截)
                "scroll_end_diff": 2.0,      # 滚一屏后该区域帧差<此值=列表滚不动了(到顶/到底)，据此判「整段翻完」；偏小更保守(动画/高亮时退回 max_tries)
                "scroll_reset_max": 20,      # 「滚到顶」最多上滚几屏的防死循环上限
                "activity_columns": 2,       # 活动列表每排几张卡片：找「参加」只在条目所属那一列内，
                                             #   避免两张卡片一排时扫到右邻卡片、点错右边的「参加」
                "max_stuck_recover": 3       # 连续卡死多少次就主动停
            },
            "regions": {                 # 相对游戏窗口 [x,y,w,h]，标定向导写入
                "scene": None,           # 主识别区（整窗或大半屏，所有 flag 都在这里找）
                "activity_list": None    # 活动列表区域（滚轮在此找抓鬼卡片）
            },
            "templates": {               # 状态标志模板路径（标定向导裁图写入，tm_ 前缀）
                "gg_entry": None,            # 活动列表里「抓鬼」那张卡片
                # 活动列表「参加」优先公共模板 join_button（可选）、未命中走 OCR 兜底（旧 gg_join 键由迁移清掉）。
                "gg_claim": None,            # 寻路到任务 NPC 后「领取抓鬼任务」按钮（每轮点它领当前轮）
                "gg_continue_popup": None,   # 「是否继续」弹窗标识（每轮战斗全打完弹出）：认出即判本轮结束，
                                             #   再决定点「确定」开下一轮 / 点「取消」收尾（抓鬼私有标定）
                "double_point_popup": None,  # 「补充双倍点」弹窗标识（可选·抓鬼私有）：认出后点公共「确定」(gg_next)；
                                             #   战斗间隙/脱战后轮询各号检查（不能只凭 gg_next 触发，它也是「是否继续」的确定）
                "clock": None,              # 小闹钟(寻路)：任务栏那个图标，点任务条目等价点它寻路；现由「任务配置」页
                                            #   公共标定注入（tasks.shared，见 SHARED_TPL_KEYS），此键仅兼容旧配置读取
                # gg_next（确定按钮）/ gg_cancel（提醒弹窗取消）已迁「任务配置」页「全局共享标定」卡
                # （tasks.shared，见 SHARED_TPL_KEYS + GG_NEXT_TPL_KEY/GG_CANCEL_TPL_KEY），由 task_config
                # 叠加注入，这里不再单列；旧值由 _migrate_shared_zhuagui_next 一次性搬走（tm_gg_*.png 原地不动）。
                "gg_finish_cancel": None     # 「是否继续」弹窗里的「取消」按钮（战斗打完且已到收尾轮时，点它结束抓鬼任务；仍是抓鬼私有标定）
            }
        },

        # ---- 周常三任务（门派闯关 / 海底世界 / 迷魂塔）：多人·自动组队·队长跑两阶段循环 ----
        #   三个流程骨架相同（见 _mk_weekly docstring），各自命名空间标定 card/confirm/enter；
        #   battle_flag / clock / 活动列表区 走「任务配置」页全局共享标定（tasks.shared 叠加注入）。
        "sect_gate": _mk_weekly(),
        "underwater": _mk_weekly(),
        "maze_tower": _mk_weekly(),

        # ---- 公共区域（全局共享）：活动列表区 / 背包列表区 ----
        #   运镖/宝图/秘境降妖/三界奇缘/抓鬼/刷副本都要在「活动」界面那片卡片列表里翻找入口，
        #   宝图挖宝/整理背包都要在「背包」那片物品列表里翻找道具——两片区域画面相同、跨任务共用，
        #   故统一存 tasks.shared.regions：随便在哪个任务页标一次，所有任务自动通用（见 task_config 叠加）。
        "shared": {
            "regions": {
                "activity_list": None,   # 「活动」界面里那一片卡片列表（滚轮翻找副本/运镖/宝图等入口）
                "activity_card": None,   # 活动列表里【一整张活动卡片】的框（只取宽高 w/h）：找「参加」行带按卡高×0.55、
                                         #   列数/列宽按列表宽÷卡宽、贴边判定按卡高计算；滚动固定每次 1 格；未标回退旧配置
                "bag_list": None,        # 「背包」打开后那一片物品列表（滚轮翻找藏宝图/待整理物品）
            },
"templates": {               # 跨任务共享模板，统一在「任务配置」页「全局共享标定」卡标定一次：
                "battle_flag": None,     #   战斗界面标志（运镖/宝图必标，秘境仅日志诊断）
                "clock": None,           #   小闹钟(寻路)（刷副本/抓鬼必标，点它寻路到当前目标）
                "join_button": None,     #   活动卡片右侧「参加」按钮（可选）：找「参加」优先在条目所属列内模板匹配，未标定/未命中走 OCR 兜底
                "join_done": None,       #   活动卡片右侧「完成」标识（可选；认出卡片但无「参加」时用于判定今日已完成）
                "shop_icon": None,       #   商城图标（可选，主界面判定用）
                "activity_icon": None,   #   活动图标（可选，供后续界面判定复用）
                "activity_ui_flag": None, # 活动界面标志（可选，发 open_activity 后等它出现再翻找卡片）
                "daily_activity_tab": None, # 日常活动标签（可选，活动界面顶部的「日常活动」标签页）
                "panel_close": None,     # 面板关闭按钮（可选，背包/商城/人物信息面板右上角「×」）
                "back_close": None,      # 返回主界面关闭按钮（可选，可标多种样式）：列表存多张，返回主界面时优先点它，没命中再 Esc/右键
                "gg_next": None,         # 抓鬼「确定」按钮（抓鬼必标）：「是否继续」弹窗里点它寻路回 NPC 领下一轮，也是本轮结束信号；红/蓝补充守卫第 1 步复用
                "hpmp_popup": None,      # 红/蓝不足「补充」弹窗标识（可选）：认出它=走「点确定→进购买界面」老形态；与 hpmp_shop_flag 至少标一个
                "hpmp_shop_flag": None,  # 红/蓝不足【直接弹购买界面】的标识（可选）：认出它=跳过确定直接点购买；不能只凭通用购买按钮触发
                "hp_potion": None,       # 红药图标（背包里的样子）：红/蓝补充点完购买后开背包找它双击使用，至少与蓝药标一个
                "mp_potion": None,       # 蓝药图标（背包里的样子）：同上，开背包找到即双击一瓶
                "gg_cancel": None,       # 抓鬼提醒弹窗「取消」按钮（可选）：领任务后概率弹窗，命中点掉防挡画面
                "buy_button": None,      # 通用「购买」按钮（原抢关注 sniper 的购买按钮，已迁公共）：抢关注下单 + 红/蓝补充守卫第 2 步共用
                "market_ui": None,       # 摆摊界面标识（可选；抢关注进场判断 + 抢非珍品下单前确认在摆摊界面共用）
                "refresh_1": None,       # 「坊」标识（抢关注/抢非珍品刷新第 1 步共用）
                "refresh_2": None,       # 「摊」标识（抢关注/抢非珍品刷新第 2 步共用）
                # 红/蓝补充关商城/关背包复用 panel_close（面板「×」，没标则 Esc 兜底），不再用 flag_next_map 点「使用」。
            },
        },

        # ---- 组队（全局共享资产；不是可运行任务，只存「组队」用到的标定+参数）----
        #   组队是跨窗口握手：队长建队→队员申请→队长接受→双方关窗。多个任务（刷副本/师门/帮派…）都会复用。
        #   故标定的模板/区域放这个共享命名空间 tasks.teaming，与具体任务解耦。
        #   「一键组队」（任务配置页组队卡）的角色参数也放这里：captain_index=谁当队长。
        #   所有多人任务共享的组队设置也放这里（skip_team=是否已组队跳过组队），
        #   各副本/抓鬼任务只读这份共享配置，不再各存一份（在 GUI 的「组队设置」组件里统一改）。
        "teaming": {
            "captain_index": 0,          # 队长是所选多开窗口里的第几号（0 起），其余自动当队员
            "skip_team": False,          # 已组队=跳过自动组队，直接由队长跑（无需组队标定）
            "auto_disband": False,       # 旧开关（已停用，保留键名兼容旧配置）：解散只在流程显式「解散队伍」步骤执行
            "loop": {
                "match_threshold": 0.9,     # 标志模板匹配阈值
                "tick_interval_sec": 0.5,    # 多号轮转节拍：所有号各推进一步后的间隔（带抖动）
                "form_timeout_sec": 180,     # 组队整体超时（安全网）：到点仍没成形就降级结束
                "create_timeout_sec": 15,    # 队长等「创建队伍/申请」按钮出现的超时
                "accept_timeout_sec": 90,    # 队长等申请、点够人数的超时（每接受到一人会刷新计时）
                "find_leader_timeout_sec": 60,  # 队员在好友列表找队长ID的总超时
                "leader_match_blur": 3,      # 找队长ID 的【双边模糊归一化】高斯核边长（奇数；1 或 0=关闭走原始匹配）。
                                             # 2026-11-27 实测：多开各客户端抗锯齿/字体渲染柔化度不同，同一队长ID 模板
                                             # 在清晰号 0.90、次号 0.87、最柔的号只有 0.79 卡阈值；模板与画面【都】做一次
                                             # 轻微高斯模糊再比 NCC，可把柔化号拉到 0.89（清晰号仍近满分、队长/干扰名区分度
                                             # 仍达 0.46），且不动全局阈值。偶数会被代码强制取最近奇数。详见 vision.soft_match
                "contact_timeout_sec": 5,    # 队员点「联系人」页签时等该页签出现的超时（超时兜底直接找队长）
                "apply_timeout_sec": 15,     # 队员等「申请入队」按钮出现的超时
                "scroll_step": -3,           # 好友列表每次滚轮格数（负=向下翻）
                "scroll_max_tries": 10,      # 好友列表最多翻几屏找队长
                "scroll_settle_sec": 0.35,   # 每滚一屏后等画面落定再重找的间隔（带抖动）
                "scroll_reset_top": True,    # 翻找前先把列表滚到顶，保证向下扫一遍能覆盖整段(不漏上半截)
                "scroll_end_diff": 2.0,      # 滚一屏后该区域帧差<此值=列表滚不动了(到顶/到底)，据此判「整段翻完」；偏小更保守(动画/高亮时退回 max_tries)
                "scroll_reset_max": 20,      # 「滚到顶」最多上滚几屏的防死循环上限
                "arrow_band_w": 0,           # 找箭头的横向范围：从名字右边缘往右多宽；0=扫到该区域右缘(整行右半)
                "arrow_offset_x": 28,        # 箭头没匹配到时的兜底：点「名字右边缘 + 这么多像素」处
                "arrow_card_ratio": 3.0,     # 好友【卡片】高 ≈ 队长ID模板高的几倍（撑开找箭头的竖直带、覆盖整张卡片）。
                                             # 2026-11-27 由 2.0 上调到 3.0：实测卡片高约 3.7 倍、圆箭头按钮直径约 3 倍，
                                             # 旧值 2.0 会把箭头上下削平（带内 0.84 差一点过不了阈值）；旧配置由迁移函数升级
                "arrow_leader_pos": 0.4,     # 队长ID 在卡片内的纵向位置(从顶算占比，0.4=中上)；兜底点落到卡片纵向中心而非队长ID 的 Y
                "disband_timeout_sec": 60,   # 解散队伍整体超时（安全网）：到点仍没让所有号退完就结束
                "disband_quit_wait_sec": 1.0,# 开队伍面板后等「退出队伍」出现的短等待：超这么久没找到就认为本就不在队、直接关面板
                "max_stuck_recover": 3       # 连续卡死多少次就放弃该号
            },
            "regions": {                 # 相对游戏窗口 [x,y,w,h]，标定向导写入
                "team_panel": None,      # 队伍面板区（创建队伍/申请标签页/同意/退出队伍 都在这片找）
                "friend_list": None      # 好友列表区（滚轮在此翻找队长ID）
            },
            "templates": {               # 组队全局模板（标定向导裁图写入，tm_ 前缀）
                "team_create": None,         # 「创建队伍」按钮
                "team_apply": None,          # 「申请」标签页（点它切到队员入队申请列表）
                "team_accept": None,         # 「同意」按钮（切到申请页后，队员申请那行右侧，见即点）
                "team_apply_join": None,     # 队员点队长右侧箭头后弹出的「申请入队」按钮
                "team_contact": None,        # 好友面板「联系人」页签（可选）：标了队员开好友后先点它再找队长，不标=直接找
                "team_arrow": None,          # 好友列表里队长ID右侧的箭头按钮（在命中右侧小范围内找，可选）
                "team_quit": None,           # 解散用：「退出队伍」按钮
                "leader_id": None            # 队长ID（队员据此在好友列表定位队长）。由 leader_history 维护：
                                             #   历史非空→恒指 templates/tm_leader_id.png，历史空→None
            },
            # 队长ID「当前+最近3历史」库（见 core/leader_history.py）。激活图永远是 tm_leader_id.png，
            #   切换=复制覆盖该文件；历史存 4 个固定槽 tm_leader_id_slot0..3.png，环形淘汰最旧。
            "leader_id_history": [],     # [{slot, label}, ...]，最新在前，最多4项（当前1+历史3）
            "leader_id_active": 0        # 指向 history 的下标（仅 UI 高亮；约定 history[active] 字节==激活图）
        },

        # ---- 整理背包（全局共享能力；像组队一样可单独一键运行，也可被任意流程穿插调用）----
        #   翻包裹找到用户标定的物品图，按各自动作逐个 使用/丢弃/出售。核心在 core.inventory.InventoryOrganizer。
        #   标定的区域/按钮模板/物品清单都放共享命名空间 tasks.organize_bag，与具体任务解耦。
        "organize_bag": {
            # 工具页窗口选择不存配置：由「整理背包」页「选择窗口：」勾选框在内存中保存，
            # 每次启动时快照注入本次运行的 tasks.organize_bag.targets（不写回配置文件）；
            # 日常链整理背包步骤/自动整理背包不读它。
            "auto_organize": False,              # true=旧版「自动整理背包」（界面：日常流程控制顶部开关）：
                                                 #   只在任务交接处触发（旧结构链/无整理背包步骤时），检测到背包满图标才整理；
                                                 #   日常流程里的「整理背包」步骤不检测满、直接整理。
            "loop": {
                "match_threshold": 0.9,
                "auto_check_interval_sec": 20,   # 自动整理：同一个号两次「检测背包满」之间的最小间隔(秒)，
                                                 #   避免每轮都截图匹配、也避免战斗/过场频繁打断
                "open_item_click": "right",      # 打开物品操作菜单的方式：right(右键,默认)/left/double
                                                 #   注：商会/摆摊出售固定左键点物品弹详情，不看此项
                "step_wait_sec": 0.4,            # 出售/处理多步序列里两步之间的默认等待（如点「商会出售」后等出售窗弹出）
                "action_settle_sec": 0.4,        # 点物品后等操作菜单/面板出现
                "confirm_timeout_sec": 6,        # 等丢弃/出售确认弹窗的超时
                "stall_sell_max_attempts": 0,    # 摆摊出售尝试次数：点「本服上架」后仍在整窗识别到该道具图=
                                                 #   上架失败，自动点道具图→再点「本服上架」；<=0 一直重试到
                                                 #   识别不到道具图为止；>0 最多尝试这么多次「本服上架」
                "passes": 1,                     # 整理几遍（丢/卖后列表会变，可多遍兜底）
                "scroll_step": -3,
                "scroll_max_tries": 30,          # 背包可能很长：处理动作会改画面、削弱「帧差判到底」，故给足翻屏上限兜底
                "scroll_settle_sec": 0.35,
                "scroll_reset_top": True,
                "scroll_end_diff": 2.0,
                "scroll_reset_max": 20
            },
            "regions": {"bag_list": None},       # 背包列表区（留空=整窗检测）
            "templates": {
                # 「使用」=直接左键双击物品，无需任何按钮模板（见 core/inventory._ACTION_SPECS["use"]）。
                "discard_button": None,          # 「丢弃」按钮
                "more_button": None,             # 详情面板「更多」按钮（商会/摆摊出售前若有就点，展开更多选项；可不标）
                "shop_sell_button": None,        # 「商会出售」按钮
                "sell_full_button": None,        # 商会出售弹窗里把数量设满的「满」按钮
                "sell_confirm_button": None,     # 商会出售弹窗里最终确认的「出售」按钮
                "stall_sell_button": None,       # 「摆摊出售」按钮
                "stall_shelf_button": None,      # 摆摊出售的「本服上架」按钮
                "discard_confirm_button": None,  # 丢弃的「确定」确认按钮
                "bag_full_icon": None            # 背包满时常驻屏幕上的「满」图标（旧版交接点「自动整理背包」靠它判背包满；流程里的「整理背包」步骤不检测）
            },
            "items": []                          # [{name, template, action}]，action ∈ use/discard/shop_sell/stall_sell（兼容旧 sell）
                                                 # 物品图存 templates/ob_<name>.png
        },

        # ---- 拓印（全局共享的临摹校验能力；不是可单独玩的玩法，是刷副本「拓印」弹窗的自动描摹）----
        #   点「进入」偶发的「拓印」临摹弹窗（队长窗）需按住鼠标沿随机图案描一遍再点「上传」。
        #   识别标题/上传按钮 + 标绘制区，存这份共享命名空间 tasks.tuoying，在「工具」页「拓印」里标定一次，
        #   所有副本共用（dungeon_base / 拓印页只读这份，旧 tasks.shared、tasks.dungeon 残留值一律不沿用）。
        #   「拓印」页可单独跑一遍完整临摹（沿图案描一遍 + 自动点「上传」）。
        "tuoying": {
            # 是否允许脚本自动临摹拓印（全局开关，由「日常」页/起始页日常卡的「自动拓印」控制）。
            # 关掉后：识别到「拓印」弹窗也不自动描，转而等你手动描完、点「上传」，脚本等界面消失后
            # 自动续跑（同现成的手动兜底路径）。工具页「拓印」单独跑不受影响。
            "enabled": True,
            "loop": {

                # 自动临摹的「拟人化」强度（0~1，拓印页有滑动条）：每次描只改「怎么走」——
                # 笔顺（最长笔固定第一、其余长度相近的档内乱序）、每笔起收方向（~50% 反向）、
                # 每笔采样步长（±20%）、起笔/换笔停顿与中途微停、每笔走速（±10%）；
                # 不碰笔画集合、不横向摆动 → 覆盖与「完成」判定不受影响。0=完全恢复旧的确定性走法。
                "tuoying_humanize": 0.6,
                # 图案提取参数（core/scribble）：拓印图案对比低、又嵌在对话框里，用「局部对比双极性」识别、
                # 剔框线/直线；坏画面时按下图调这些即可（标定不准也先看调试图）。详见 scribble.DEFAULTS。
                "tuoying_bg_kernel": 41,     # 局部背景中值核(像素)：越大越只压大面积渐变、保留中等笔画
                "tuoying_polarity": "dark",  # 图案极性：深墨画浅底=dark(默认)/浅线画深底=light/两侧都试=auto
                "tuoying_ink_contrast": 12.0,  # 绝对对比下限(灰度差)：低于此不算笔画
                "tuoying_ink_frac": 0.25,    # 相对局部std比例：阈值=max(ink_contrast, frac*std)
                "tuoying_min_area_ratio": 0.0004,  # 连通域面积下限/画幅面积（滤噪点，随框大小自适应）
                "tuoying_skel_max_dim": 480,  # 骨架化前长边上限（超了先缩放再算，坐标还原；纯Python全窗会卡）
                "tuoying_drop_straight": True,  # 丢「近似完美直线且几乎横贯整幅」的笔画（残留框线/网格）
                "tuoying_straight_ratio": 0.99,  # 直线度阈值：|端点距|/路径长 ≥ 此值视为直线（放很严）
                "tuoying_straight_len_frac": 0.8,  # 且长度 ≥ 此比例·max(w,h) 才算框线丢弃
                "tuoying_drop_flat_bands": True,  # 丢「横贯/纵贯画幅的扁平细带」笔画（与图案粘连的分隔线，组件级抓不到）
                "tuoying_flat_span_frac": 0.75,  # 扁平带判据：长边 ≥ 此比例·画幅
                "tuoying_flat_thin_frac": 0.15,  # 扁平带判据：短边 ≤ 此比例·画幅
                "tuoying_flat_straight": 0.9,  # 扁平带判据：直线度下限（分隔线常略弯，放 0.9 而非 0.99）
                "tuoying_drop_faint": True,  # 丢「对比度太弱」的笔画（阴影/纹理淡痕，非真墨）
                "tuoying_faint_frac": 0.12,  # 淡痕判据：笔画均对比 < 此比例·纸面全量程（dark=median(bg)）
                "tuoying_spur_len": 6,       # 骨架毛刺剪枝长度(像素)：剪掉短分叉/噪点枝，避免笔画数被撑爆
                "tuoying_stroke_min_len": 4,  # 单条笔画最短采样点数：短于此的碎片当噪点丢弃
                "tuoying_max_strokes": 14,   # 笔画数上限（游戏要求「少于15笔」）：超了合并最近端点直到 < 上限
                "tuoying_absorb_span": 12,   # 碎片跨度阈值(像素)：又短又贴着别的笔画 → 并进最近笔画(不是删，保覆盖)
                "tuoying_absorb_gap": 3,     # 碎片到最近笔画的最短像素距离上限：超过=孤立的真·点画，保留独立一笔
                "tuoying_save_debug": True,  # 识别失败时把 frame/mask/skel/strokes/trace 图落 captures_debug
                "tuoying_client_frame": [8, 31],  # 离线预览的边框补偿默认值(dx,dy)：截图是「客户区」(不含标题栏/
                                             #   左边框)时，把 config 里的绘制区减去它才对齐。游戏窗口在跑时用
                                             #   ClientToScreen 实测覆盖此值；没跑就用这份兜底（16:9 100%缩放≈8,31）。
            },
            "regions": {
                "tuoying_area": None,    # 「拓印」临摹界面的图案绘制区（留空=检测到拓印时无法自动描、转手动）
            },
            "templates": {
                "tuoying_title": None,   # 「拓印」临摹界面的标题/标志（点「进入」后被它拦截时识别用）
                "tuoying_upload": None,  # 拓印临摹完要点的「上传」按钮
                "tuoying_todo": None,    # 「未完成状态按钮」：临摹未描完时该按钮呈此样子；描完变「完成」态。
                                         #   点「上传」后新图案生成时它重现 → 据此判定「新图案已就绪、描下一遍」。
            },
        },

        # ---- 帮派签到（单人任务页一键操作，也可进日常个人组）----
        #   对每个所选窗口：打开帮派界面 → 点「福利」页签 → 点「签到」按钮。scene 留空=整窗检测。
        "guild_checkin": {
            "loop": {
                "match_threshold": 0.9,
                "step_timeout_sec": 30,           # 等「福利」页签/「签到」按钮出现的单步超时
            },
            "regions": {"scene": None},
            "templates": {
                "guild_welfare_tab": None,        # 「福利」页签
                "guild_checkin_btn": None,        # 「签到」按钮
            },
        },

        # ---- 领取每日活跃度奖励（单人任务页一键操作，也可进日常个人组）----
        #   对每个所选窗口：打开活动界面 → 依次点 20/40/60/80/100 五档「领取」按钮。scene 留空=整窗检测。
        "activity_reward": {
            "loop": {
                "match_threshold": 0.9,
                "step_timeout_sec": 30,           # 等每档「领取」按钮出现的单步超时
            },
            "regions": {"scene": None},
            "templates": {
                "act_reward20": None,             # 20 活跃度「领取」按钮
                "act_reward40": None,             # 40 活跃度「领取」按钮
                "act_reward60": None,             # 60 活跃度「领取」按钮
                "act_reward80": None,             # 80 活跃度「领取」按钮
                "act_reward100": None,            # 100 活跃度「领取」按钮
            },
        },

        # ---- 刮刮乐（单人任务，也可进日常个人组）----
        #   主界面点「福利」→ 点「打开刮刮乐」→ 在 scratch_area 刮奖区域里按住鼠标 Z 字来回扫填满
        #   → 有「节日奖励」就点它、等「领取节日奖励」出现再点、再点领奖弹窗里的「奖励」图标、
        #   等弹出的「使用」按钮出现并点它（走公共共享模板 flag_next_map，宝图同款）→ 收尾关面板。
        #   开刮前先确认在主界面（不在就逐层 Esc/右键带回，最多 ready_max 轮）。
        #   scratch_ui「刮刮乐界面标识」可选：标了点完「打开刮刮乐」先轮询等识别到界面才刮，没标则照旧固定等 1 秒。
        #   节日奖励三张模板（festival_btn/claim_festival/reward_icon）全可选：任一没标=整段跳过领奖。
        #   「福利」补点：首击偶发被游戏当「聚焦/选中」吞掉、福利面板没开，则超时前隔 welfare_nudge_gap_sec
        #   补点一次（仅当「福利」按钮仍在画面里才点），最多 welfare_nudge_max 次，防白等到超时跳过该号。
        "guaguale": {
            "loop": {
                "match_threshold": 0.9,
                "step_timeout_sec": 20,         # 等「福利」/「打开刮刮乐」按钮出现的单步超时
                "welfare_nudge_max": 2,         # 「福利」补点上限：首击被游戏吞掉、面板没开时，超时前最多补点几次（0=不补点）
                "welfare_nudge_gap_sec": 1.5,   # 距上次点「福利」多久仍没等到「打开刮刮乐」就补点一次（秒）
                "ready_max": 3,                 # 开刮前最多试几轮把该号带回主界面（日常链里上一条任务没收拾干净时用）
                "festival_wait_sec": 4,         # 刮完后等「节日奖励」按钮出现多久（没有=今天没得领，直接收尾）
                "reward_icon_wait_sec": 6,      # 等领奖弹窗里的「奖励」图标出现多久
                "use_wait_sec": 6,              # 点完「奖励」图标后等游戏弹「使用」按钮多久（超时=没弹，直接收尾）
                "scratch_line_gap": 10,         # 每行间距(px)：越小刮得越密、越慢
                "scratch_sample_step": 8,       # 行内采样点间距(px)：越小越密、越慢
                "scratch_speed": 2.2,           # 刮奖移动速度倍率（2026-11-19 提速：1.6→2.2，见 _migrate_guaguale_speed）
                "close_tries": 3,               # 收尾最多关几层面板（领奖弹窗/刮奖界面/福利面板）
            },
            "regions": {"scene": None, "scratch_area": None},
            "templates": {
                "welfare": None,                # 主界面「福利」按钮
                "open_scratch": None,           # 福利面板「打开刮刮乐」按钮
                "scratch_ui": None,             # 「刮刮乐界面标识」（可选）：标了就等识别到刮奖界面真打开才开刮，没标则点完固定等 1 秒
                "festival_btn": None,           # 「节日奖励」按钮（可选）
                "claim_festival": None,         # 「领取节日奖励」按钮（可选）
                "reward_icon": None,            # 领奖弹窗里的「奖励」图标（可选）
                # 点完「奖励」图标后弹出的「使用」按钮：不在这里标——走「任务配置」页「全局共享标定」卡
                #   的「使用」按钮（tasks.shared.templates.flag_next_map，宝图同款），task_config 叠加注入。
            },
        },

        # ---- 登录游戏（自己起客户端，串行逐号登录；不进日常 steps，只在「日常」页顶部登录区触发）----
        "login": _mk_login(),

        # ---- 刷副本（副本中枢）----
        #   所有副本进副本前/后流程一致、标定【共用一套】（只按普通/侠士区分），整体存这份共享块，
        #   由 dungeon_base 读取；各副本本身不再有各自模板/区域/超时。
        #   "selected" = 勾选的副本任务名列表（is_dungeon=True 的任务），按顺序一个个刷。
        #   "enter_target" = 运行时字段：启动某副本前，刷副本页写入 {cat, pos}（该副本在其标签区的展示序号），
        #     任务据此在全屏类别「进入」多命中点里取第 pos 个点。
        "dungeon": _mk_dungeon_shared(),

        # ---- 日常（只做串联：把下面 steps 里勾选的任务按顺序依次跑完）----
        #   完全沿用各子任务自身的流程/标定/演练实战/多开单开设置，本块只存「跑哪些、按什么顺序」。
        #   steps 是【有序】列表，每项 {task, enabled}；界面分「个人/多人」两区、可勾选 + 区内调序；
        #   两区分组固定：多人组（集体屏障：刷副本/抓鬼）在前、个人组（每窗口独立链）在后，不提供两区互换。
        #   个人组默认顺序 = 单人任务页签顺序（SINGLE_TASK_ORDER，改页签就改它，两处保持一致）。
        #   多人步跑完后不自动解散队伍（后面接单人任务组也保留）；只有流程里显式「解散队伍」步骤
        #   （team_disband）才会解散，旧的 tasks.teaming.auto_disband 不再生效。
        #   抢关注不在候选内（无限抢货、不会自己跑完，会卡死整条龙）。
        "daily": {
            "steps": ([{"task": n, "enabled": True} for n in SINGLE_TASK_ORDER]
                      + [{"task": "dungeon", "enabled": True},
                         {"task": "zhuagui", "enabled": True}]),
            # steps 里的「整理背包」步骤（task="organize"）可带自己的 "stall_sell_max_attempts"
            #   （摆摊出售尝试次数，<=0=一直重试到上架成功，未配置默认 5）：只属于该日常步骤，
            #   与工具→整理背包页的 tasks.organize_bag.loop.stall_sell_max_attempts 完全隔离、各读各的。
            "loop": {
                "time_limit_min": 0,          # 整条龙的时间上限(分钟)安全网，0=不限；正常按各子任务自身条件跑完
                "shutdown_after": False,      # 跑完关机：整条龙全部跑完（且有实跑任务）后延迟关机
                "shutdown_delay_sec": 60,     # 关机延迟秒数（留缓冲，可 shutdown -a 取消）
                "schedule": "",               # 定时延后执行旧字段（与 steps 中 timing 行的 time 同步，兼容旧配置迁移；真正位置由 steps 决定）
            }
        }
    }
}


def _deep_merge(base, new):
    """把 new 合并进 base 的深拷贝并返回；用于补全旧配置缺失字段。"""
    out = copy.deepcopy(base)
    for k, v in (new or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config():
    if not CONFIG_PATH.exists():
        return copy.deepcopy(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            user_cfg = json.load(f)
    except (json.JSONDecodeError, OSError):
        return copy.deepcopy(DEFAULT_CONFIG)
    cfg = _deep_merge(DEFAULT_CONFIG, user_cfg)
    if _migrate_shared_clock(cfg):
        save_config(cfg)
    if _migrate_shared_next_map(cfg):
        save_config(cfg)
    if _migrate_shared_zhuagui_next(cfg):
        save_config(cfg)
    if _migrate_shared_buy_button(cfg):
        save_config(cfg)
    if _migrate_shared_sniper_refresh(cfg):
        save_config(cfg)
    if _migrate_shared_join_button(cfg):
        save_config(cfg)
    if _migrate_login_account_slots(cfg):
        save_config(cfg)
    if _migrate_login_accounts_to_characters(cfg):
        save_config(cfg)
    if _migrate_dungeon_ready(cfg):
        save_config(cfg)
    if _migrate_dungeon_ocr_complete(cfg):
        save_config(cfg)
    if _migrate_weekly_scoped_tpl(cfg):
        save_config(cfg)
    if _migrate_ob_confirm_key(cfg):
        save_config(cfg)
    if _migrate_sr_rounds_and_victory(cfg):
        save_config(cfg)
    if _migrate_sr_nav_template_to_region(cfg):
        save_config(cfg)
    if _migrate_zhuagui_battle_gap(cfg):
        save_config(cfg)
    if _migrate_guaguale_speed(cfg):
        save_config(cfg)
    if _migrate_drop_guaguale_passes(cfg):
        save_config(cfg)
    if _migrate_drop_daily_group_enabled(cfg):
        save_config(cfg)
    if _migrate_daily_timing_inline(cfg):
        save_config(cfg)
    if _migrate_drop_target_hwnds(cfg):
        save_config(cfg)
    if _migrate_snipe_nonpremium_ocr(cfg):
        save_config(cfg)
    if _migrate_drop_ephemeral_window_targets(cfg):
        save_config(cfg)
    if _migrate_teaming_arrow_card_ratio(cfg):
        save_config(cfg)
    if _migrate_drop_nudge_step(cfg):
        save_config(cfg)
    if _migrate_drop_treasure_time_limit(cfg):
        save_config(cfg)
    return cfg


def _migrate_daily_timing_inline(cfg):
    """一次性迁移（2026-12-19）：定时延后执行取消「只能放链首」，改为链中步骤按 steps 位置到点等待。

    旧版引擎始终在整条链启动前预等待（与 timing 行在 steps 里被存到哪无关，弹窗也曾把 timing
    显示在链首）。为避免旧配置（timing 行可能因历史拖拽存在任意位置）升级后突然变成在链中/链尾才
    等待，首次加载时把已有 timing 行挪到 steps 最前（保留旧版「启动前等待」行为），并打上
    flow_timing_inline 标记；之后完全按用户拖到的位置执行。
    返回是否改动（改动由 load_config 存盘）。"""
    daily = ((cfg.get("tasks") or {}).get("daily") or {})
    if not isinstance(daily, dict) or daily.get("flow_timing_inline"):
        return False
    steps = daily.get("steps")
    if isinstance(steps, list):
        timing_rows = [s for s in steps
                       if isinstance(s, dict) and s.get("task") == "timing"]
        if timing_rows:
            rest = [s for s in steps
                    if not (isinstance(s, dict) and s.get("task") == "timing")]
            new_steps = timing_rows + rest
            if new_steps != steps:
                daily["steps"] = new_steps
    daily["flow_timing_inline"] = True
    return True


def _migrate_drop_ephemeral_window_targets(cfg):
    """一次性迁移（2026-12-19）：抢关注 / 抢非珍品 / 工具→整理背包的窗口选择改为页面内存勾选、
    每次运行前临时注入，不再写入配置文件。清掉旧配置里可能残留的 tasks.sniper.targets、
    tasks.snipe_nonpremium.targets、tasks.organize_bag.targets（含旧 selected_hwnds）。
    返回是否改动（改动由 load_config 存盘）。"""
    changed = False
    tasks = cfg.get("tasks") or {}
    for name in ("sniper", "snipe_nonpremium", "organize_bag"):
        tc = tasks.get(name)
        if isinstance(tc, dict) and "targets" in tc:
            tc.pop("targets", None)
            changed = True
    return changed


def _migrate_snipe_nonpremium_ocr(cfg):
    """一次性迁移（2026-11-26）：抢非珍品读价从逐位数字模板匹配改为 OCR。
    清掉旧 digit_0..9 模板键、删掉旧 digit_threshold（形状特征置信度与 OCR 分数不可比，
    统一用新默认 ocr_threshold=0.5）。返回是否改动（改动由 load_config 存盘）。"""
    tc = ((cfg.get("tasks") or {}).get("snipe_nonpremium") or {})
    if not tc:
        return False
    changed = False
    tpls = tc.get("templates") or {}
    for d in range(10):
        if f"digit_{d}" in tpls:
            tpls.pop(f"digit_{d}")
            changed = True
    loop = tc.get("loop") or {}
    if "digit_threshold" in loop:
        loop.pop("digit_threshold")
        changed = True
    return changed


def _migrate_drop_treasure_time_limit(cfg):
    """一次性迁移（2026-12-16）：宝图删除总时间上限配置 time_limit_min（界面改为暴露收集/挖宝
    两阶段超时）。清掉 tasks.treasure_map.loop 里的旧键。返回是否改动（改动由 load_config 存盘）。"""
    loop = (((cfg.get("tasks") or {}).get("treasure_map") or {}).get("loop"))
    if isinstance(loop, dict) and "time_limit_min" in loop:
        loop.pop("time_limit_min", None)
        return True
    return False


def _migrate_drop_nudge_step(cfg):
    """一次性迁移（2026-12-16）：卡片贴边微滚步数不再开放配置，固定 1 格（旧默认 3 格≈整整一屏，
    会把刚认出的卡片滚出可视区，实测 60普通2 掉到 0.862<0.9 被判镜像卡后中止）。
    清掉各任务 loop 里的旧 nudge_step 键。返回是否改动（改动由 load_config 存盘）。"""
    changed = False
    for tc in ((cfg.get("tasks") or {}).values()):
        if not isinstance(tc, dict):
            continue
        loop = tc.get("loop")
        if isinstance(loop, dict) and "nudge_step" in loop:
            loop.pop("nudge_step", None)
            changed = True
    return changed


def _migrate_teaming_arrow_card_ratio(cfg):
    """一次性迁移（2026-11-27）：组队找箭头的 arrow_card_ratio 旧默认 2.0 提到 3.0。
    旧值推出的竖直裁剪带过矮、会把圆形箭头按钮上下削平，导致带内匹配分总差一点过不了阈值
    （实测带内最高分 0.84 < 0.85）。只动「仍是旧默认值 2.0」的配置——用户手动调过的（≠2.0）
    一律保留；且代码侧另有「裁剪带不小于箭头模板高+余量」的硬兜底，双保险。
    判据走值：load_config 已 _deep_merge 默认值，键在不在分辨不出新旧配置。再次加载值已是
    3.0，天然一次性。返回是否改动（改动由 load_config 存盘）。"""
    loop = ((cfg.get("tasks") or {}).get("teaming", {}) or {}).get("loop")
    if not isinstance(loop, dict) or not loop:
        return False
    try:
        val = float(loop.get("arrow_card_ratio", 3.0))
    except (TypeError, ValueError):
        return False
    if abs(val - 2.0) > 1e-6:
        return False
    loop["arrow_card_ratio"] = 3.0
    return True


def _migrate_dungeon_ready(cfg):
    """一次性迁移（2026-10-11 改名）：侠士本进本弹窗的两张模板 `confirm`/`confirm_popup`
    改名为 `ready`/`ready_popup`（按钮/弹窗文案统一改「准备」）。把旧键下已标定的图片路径
    原样搬到新键、清掉旧键，不用重标。返回是否改动（改动由 load_config 存盘）。"""
    tpl = ((cfg.get("tasks") or {}).get("dungeon", {}) or {}).get("templates") or {}
    if not tpl:
        return False
    changed = False
    for old, new in (("confirm", "ready"), ("confirm_popup", "ready_popup")):
        if old in tpl:
            if not tpl.get(new):                  # 新键还没标（deep_merge 会带出默认 None）→ 搬旧值
                tpl[new] = tpl[old]
            tpl.pop(old, None)
            changed = True
    # 路径修正：改名后 ready 的路径一度沿用旧键的 templates/tm_confirm.png，
    # 与周常 NPC「参加活动」按钮（键 confirm → 同名文件）撞车、互相覆盖。改成与键名
    # 一致的 tm_ready.png，不复制旧图（强制重标，免得误把周常按钮图当准备按钮）。
    rp = tpl.get("ready")
    if rp and str(rp).replace("\\", "/").endswith("templates/tm_confirm.png"):
        tpl["ready"] = "templates/tm_ready.png"
        changed = True
    return changed


def _migrate_dungeon_ocr_complete(cfg):
    """一次性迁移（副本结束判定改版）：不再识别结算界面，改为在右侧任务栏区域 nav_region
    用 OCR 识别「完成」。清理旧 settlement 模板指针及其模板图（best-effort）、
    loop.settle_grace 与旧试作键 settlement_scan_sec；nav_region 由用户在标定向导补标。
    返回是否改动（改动由 load_config 存盘）。"""
    tc = (cfg.get("tasks") or {}).get("dungeon")
    if not isinstance(tc, dict):
        return False
    changed = False
    loop = tc.get("loop")
    if isinstance(loop, dict):
        for k in ("settle_grace", "settlement_scan_sec"):
            if k in loop:
                loop.pop(k, None)
                changed = True
    tpl = tc.get("templates")
    if isinstance(tpl, dict) and "settlement" in tpl:
        rel = tpl.pop("settlement", None)
        changed = True
        paths = []
        if rel:
            norm = str(rel).replace("\\", "/")
            if "tm_settlement" in norm:
                p = Path(norm)
                paths.append(p if p.is_absolute() else PROJECT_ROOT / p)
        paths.append(PROJECT_ROOT / "templates/tm_settlement.png")
        for p in paths:
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
    return changed


def _migrate_weekly_scoped_tpl(cfg):
    """一次性迁移：把周常（门派闯关/海底世界/迷魂塔）per-task 模板从
    templates/tm_<key>.png 搬到带任务名前缀的 templates/tm_<task>_<key>.png，避免三任务
    共用同名 key（card/confirm/enter/claim_task）时标定互相覆盖。旧图 best-effort 复制一份（谁最后
    标的谁对，其余需重标）。跳过 None 与共享叠加键（battle_flag/clock）。返回是否改动。"""
    tasks = cfg.get("tasks") or {}
    changed = False
    for tname in TASK_SCOPED_TPL_TASKS:
        tpl = (tasks.get(tname) or {}).get("templates")
        if not isinstance(tpl, dict):
            continue
        for key, rel in list(tpl.items()):
            if not rel or key in SHARED_TPL_KEYS:
                continue
            norm = str(rel).replace("\\", "/")
            if norm != f"templates/tm_{key}.png":
                continue
            new_rel = f"templates/tm_{tname}_{key}.png"
            dst = PROJECT_ROOT / new_rel
            if not dst.exists():
                src = PROJECT_ROOT / norm
                if src.exists():
                    try:
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(str(src), str(dst))
                    except OSError:
                        pass
            tpl[key] = new_rel
            changed = True
    return changed


def _migrate_ob_confirm_key(cfg):
    """一次性迁移：整理背包的确认按钮原键 `confirm_button` 与商城（抢关注）的
    `confirm_button` 撞车（同一文件 templates/tm_confirm_button.png，互相覆盖）。改名为
    `discard_confirm_button`（与 sell_confirm_button 对称），全局唯一。旧图 best-effort 复制。返回是否改动。"""
    tpl = (cfg.get("tasks") or {}).get("organize_bag", {}).get("templates")
    if not isinstance(tpl, dict) or "confirm_button" not in tpl:
        return False
    old_rel = tpl.pop("confirm_button")
    if not tpl.get("discard_confirm_button") and old_rel:
        norm = str(old_rel).replace("\\", "/")
        tpl["discard_confirm_button"] = norm
        new_rel = "templates/tm_discard_confirm_button.png"
        dst = PROJECT_ROOT / new_rel
        if not dst.exists():
            src = PROJECT_ROOT / norm
            if src.exists():
                try:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(src), str(dst))
                except OSError:
                    pass
        tpl["discard_confirm_button"] = new_rel
    return True


def _migrate_sr_rounds_and_victory(cfg):
    """一次性迁移（秘境降妖）：
    · loop.max_runs → battle_rounds（含义由「重开活动轮数」改为「难度关卡战斗次数」；
      旧值若为历史默认 1 则改用新默认 3，其余保留原值）；删旧键 max_runs。
    · 删除已废弃的通关/胜利标定 sr_victory（及遗留键 sr_challenge/sr_battle、sr_clear），并删掉其模板图；
      通关现由 nav_region 的 OCR 判定，sr_clear 模板标定已删除。
    返回是否改动。"""
    tc = (cfg.get("tasks") or {}).get("secret_realm")
    if not isinstance(tc, dict):
        return False
    changed = False
    loop = tc.get("loop")
    if isinstance(loop, dict) and "max_runs" in loop:
        old = loop.pop("max_runs")
        if "battle_rounds" not in loop:
            try:
                oldv = int(float(old))
            except (TypeError, ValueError):
                oldv = 1
            loop["battle_rounds"] = 3 if oldv == 1 else oldv   # 旧默认 1 已无意义，改用新默认 3
        changed = True
    tpl = tc.get("templates")
    if isinstance(tpl, dict):
        for k in ("sr_victory", "sr_challenge", "sr_battle", "sr_clear"):
            if k not in tpl:
                continue
            rel = tpl.pop(k)
            changed = True
            if rel:
                norm = str(rel).replace("\\", "/")
                # 只删本任务自己的通关类模板图，避免误删共享/其它标志
                if norm.startswith("templates/tm_sr_") and ("victory" in norm or "clear" in norm):
                    try:
                        (PROJECT_ROOT / norm).unlink()
                    except OSError:
                        pass
    # 兜底：固定路径的旧通关图（若存在）
    for name in ("tm_sr_victory.png", "tm_sr_clear.png"):
        try:
            p = PROJECT_ROOT / "templates" / name
            if p.exists():
                p.unlink()
        except OSError:
            pass
    return changed


def _migrate_sr_nav_template_to_region(cfg):
    """一次性迁移（秘境降妖）：右侧任务栏由 sr_nav 模板点击改为 nav_region 区域中心点击。
    删掉旧 sr_nav 指针及其模板图（best-effort）；区域无法从模板反推，留空由用户在标定向导重标。
    返回是否改动。"""
    tc = (cfg.get("tasks") or {}).get("secret_realm")
    if not isinstance(tc, dict):
        return False
    changed = False
    tpl = tc.get("templates")
    if isinstance(tpl, dict) and "sr_nav" in tpl:
        rel = tpl.pop("sr_nav")
        changed = True
        # 只删本任务自己的旧模板图，避免误删共享/其它任务图。
        paths = []
        if rel:
            norm = str(rel).replace("\\", "/")
            if norm.startswith("templates/tm_sr_nav"):
                paths.append(PROJECT_ROOT / norm)
        paths.append(PROJECT_ROOT / "templates/tm_sr_nav.png")
        for p in paths:
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
    regions = tc.get("regions")
    if not isinstance(regions, dict):
        regions = {}
        tc["regions"] = regions
        changed = True
    if "nav_region" not in regions:
        regions["nav_region"] = None
        changed = True
    return changed


def _migrate_zhuagui_battle_gap(cfg):
    """一次性迁移（抓鬼 battle_timeout_sec 语义改版）：该键旧语义是「整轮战斗等待时长」
    （历史默认 2400s），新语义是「每场战斗之间的等待/超时补点时长」（默认 10s）。用户旧值
    2400 若原样沿用，新语义下「战斗间超时补点小闹钟」就形同虚设，故把明显是旧语义的大值
    （≥100s；新语义合理值都在秒级）压回 10。判据走「值」而非键：load_config 已 _deep_merge
    默认值，新键 round_timeout_sec/battle_recover_max 缺失与否分辨不出旧配置。
    只改 tasks.zhuagui.loop 已存在的块（没跑过抓鬼就不建命名空间）；压回后值已 ≤10，
    再次加载不再触发，天然一次性。返回是否改动（改动由 load_config 存盘）。"""
    loop = ((cfg.get("tasks") or {}).get("zhuagui", {}) or {}).get("loop")
    if not isinstance(loop, dict) or not loop:
        return False
    try:
        val = float(loop.get("battle_timeout_sec", 10))
    except (TypeError, ValueError):
        val = 10
    if val < 100:
        return False
    loop["battle_timeout_sec"] = 10
    return True


def _migrate_guaguale_speed(cfg):
    """一次性迁移（2026-11-19 刮奖提速 + 轨迹随机化）：scratch_speed 旧默认 1.6 提到 2.2。
    只动「仍是旧默认值」的配置——用户手动改过的（≠1.6）一律保留。判据走值：load_config 已
    _deep_merge 默认值，键在不在分辨不出新旧配置。再次加载值已是 2.2，天然一次性。
    返回是否改动（改动由 load_config 存盘）。"""
    loop = ((cfg.get("tasks") or {}).get("guaguale", {}) or {}).get("loop")
    if not isinstance(loop, dict) or not loop:
        return False
    try:
        val = float(loop.get("scratch_speed", 2.2))
    except (TypeError, ValueError):
        return False
    if abs(val - 1.6) > 1e-6:
        return False
    loop["scratch_speed"] = 2.2
    return True


def _migrate_drop_guaguale_passes(cfg):
    """一次性迁移（2026-11-20 刮奖改为一笔连贯蛇形、只刮一遍）：删除 tasks.guaguale.loop.scratch_passes。

    旧版刮奖按该值整块区域反复扫多遍（默认 2），且每行都抬笔空走、再按住。新版改为全程只按住一次、
    蛇形连贯刮完整块区域、只刮一遍，遍数概念已不存在，UI 上的「刮奖遍数」入口也一并移除。旧 config
    （含真实 config.json）里仍存着 scratch_passes，已无任何代码读取，保留只会让配置含义混乱，故直接
    删除。一次性：删掉后再次加载不再触发。"""
    loop = ((cfg.get("tasks") or {}).get("guaguale", {}) or {}).get("loop")
    if not isinstance(loop, dict) or "scratch_passes" not in loop:
        return False
    loop.pop("scratch_passes", None)
    return True


def _migrate_drop_daily_group_enabled(cfg):
    """一次性迁移（2026-11-02 日常流程控制弹窗重构）：删除孤儿字段 tasks.daily.group_enabled。

    旧版日常页有「多人任务 / 单人任务」**整组开关**，关过一次就把 {multi:false,...} 落进
    config.json。重构后该整组开关已从界面移除（区头纯只读，单人/多人的取舍改由每行 enabled 与
    「移除任务」表达），但起始页摘要(daily_card)与引擎(_enabled_steps)仍读这个字段做组级过滤——
    于是旧 config 里残留的 multi:false 会让多人任务（副本/抓鬼）**永久不显示、也无法在界面恢复**
    （user 2026-11-02：别的电脑拉取更新后起始页不显示多人任务流程）。新版没有任何入口写它，
    保留只有害，故直接删除；删除后各处 ge.get(...,True) 缺省全开，恢复显示。一次性：删掉后
    再次加载不再触发。"""
    daily = ((cfg.get("tasks") or {}).get("daily") or {})
    if not isinstance(daily, dict) or "group_enabled" not in daily:
        return False
    daily.pop("group_enabled", None)
    return True


def _migrate_drop_target_hwnds(cfg):
    """一次性迁移（2026-11-12 选号改为纯屏幕位置序号）：删除 targets.selected_hwnds。

    旧版把所选窗口的 HWND 列表落进 config，运行时优先按 HWND 锁定「选了哪几个号」。现选号完全
    按屏幕位置序号（multi_indices/single_index，对应选择窗口对话框的 号1/号2…），HWND 不再参与——
    移动/重排窗口后按当前摆放位置认号，运行顺序与界面显示一致。旧 HWND 键已无任何代码读取，
    保留只会让配置含义混乱，故直接删除。一次性：删掉后再次加载不再触发。"""
    targets = cfg.get("targets")
    if not isinstance(targets, dict) or "selected_hwnds" not in targets:
        return False
    targets.pop("selected_hwnds", None)
    return True


def _migrate_login_account_slots(cfg):
    """一次性迁移（2026-09-29 账号库取代逐项标定）：旧版把账号图当 tasks.login.templates.account_1..10
    逐项标定，现已改为「账号库」弹窗标定 + account_library/login_targets 两个列表，故把旧键清掉。
    图本身（templates/tm_account_N.png）也一并搬进新物理槽 templates/tm_login_account{N-1}.png，
    这样万一旧版标过也不必重标；没有对应图的键就是没标过的，直接丢。"""
    login = ((cfg.get("tasks") or {}).get("login") or {})
    tpl = login.get("templates") or {}
    changed = False
    for n in range(1, LOGIN_ACCOUNT_SLOTS + 1):
        key = "account_%d" % n
        if key not in tpl:
            continue
        rel = tpl.pop(key)
        changed = True
        if not rel:
            continue
        src = Path(rel) if Path(rel).is_absolute() else PROJECT_ROOT / rel
        dst = PROJECT_ROOT / ("templates/tm_login_account%d.png" % (n - 1))
        try:
            if src.exists() and src.resolve() != dst.resolve():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(src), str(dst))
        except OSError:
            pass
    if changed and tpl:
        login["templates"] = tpl
    elif changed:
        login.pop("templates", None)
    return changed


def _migrate_login_accounts_to_characters(cfg):
    """一次性迁移（2026-12-27 账号下多角色）：旧版每个账号槽位只绑一张角色卡
    templates/tm_login_char{slot}.png，同一账号多角色只能重复建多个账号槽位。

    改为：account_library 每项增加 characters=[{id, name}, ...]（账号卡仍只标一次）；
    旧角色图迁为该账号的角色 0（templates/tm_login_char{slot}_0.png）；
    旧登录队列 accounts=[slot, ...] 转为 login_targets=[{account: slot, char: 0}, ...]。
    返回是否改动（改动由 load_config 存盘）。"""
    login = ((cfg.get("tasks") or {}).get("login") or {})
    if not isinstance(login, dict):
        return False
    changed = False

    lib = login.get("account_library")
    if not isinstance(lib, list):
        lib = []
        login["account_library"] = lib
        changed = True
    for it in lib:
        if not isinstance(it, dict):
            continue
        try:
            slot = int(it.get("slot"))
        except (TypeError, ValueError):
            continue
        chars = it.get("characters")
        if not isinstance(chars, list):
            chars = []
            it["characters"] = chars
            changed = True
        legacy = PROJECT_ROOT / ("templates/tm_login_char%d.png" % slot)
        if not legacy.exists():
            continue
        dst = PROJECT_ROOT / ("templates/tm_login_char%d_0.png" % slot)
        try:
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(legacy), str(dst))
            if dst.exists():
                has0 = any(isinstance(c, dict) and _safe_int(c.get("id")) == 0 for c in chars)
                if not has0:
                    chars.append({"id": 0, "name": "角色1"})
                    changed = True
                try:
                    legacy.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    if "accounts" in login:
        old_accounts = login.pop("accounts")
        changed = True
        targets = login.get("login_targets")
        if not isinstance(targets, list):
            targets = []
            login["login_targets"] = targets
        seen = set()
        for t in targets:
            if isinstance(t, dict):
                try:
                    seen.add((int(t.get("account")), int(t.get("char"))))
                except (TypeError, ValueError):
                    pass
        chars_by_slot = {}
        for it in lib:
            if not isinstance(it, dict):
                continue
            try:
                slot = int(it.get("slot"))
            except (TypeError, ValueError):
                continue
            ids = set()
            for c in (it.get("characters") or []):
                if isinstance(c, dict):
                    cid = _safe_int(c.get("id"))
                    if cid is not None:
                        ids.add(cid)
            chars_by_slot[slot] = ids
        for v in (old_accounts or []):
            slot = _safe_int(v)
            if slot is None or slot not in chars_by_slot:
                continue
            # 旧队列只可能是该账号当时的唯一角色卡：migrate 成 char 0；
            # 若旧角色图本来就没标（没有 id 0），不保留悬空目标。
            if 0 not in chars_by_slot[slot]:
                continue
            key = (slot, 0)
            if key in seen:
                continue
            seen.add(key)
            targets.append({"account": slot, "char": 0})
            if len(targets) >= LOGIN_MAX_ACCOUNTS:
                break
    if not isinstance(login.get("login_targets"), list):
        login["login_targets"] = []
        changed = True
    return changed


def _safe_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _migrate_shared_clock(cfg):
    """小闹钟(寻路)标定迁「任务配置」页全局共享标定（tasks.shared）的一次性迁移（2026-09-22）：
    把用户旧位置 tasks.dungeon.templates.clock 或 tasks.zhuagui.templates.gg_nav（两者是同一图标）
    搬到 tasks.shared.templates.clock，搬完顺手清掉旧位置的指针键（图片文件 tm_clock.png 等仍在盘上，
    由 shared 继续指着）。返回是否改动（改动由 load_config 存盘）。"""
    tasks = cfg.get("tasks") or {}
    shared = tasks.get("shared") or {}
    st = shared.get("templates") or {}
    dg = (tasks.get("dungeon", {}) or {}).get("templates") or {}
    zg = (tasks.get("zhuagui", {}) or {}).get("templates") or {}
    changed = False
    if not st.get("clock"):
        cand = dg.get("clock") or zg.get("gg_nav")
        if cand:
            st["clock"] = cand
            shared["templates"] = st
            changed = True
    if "clock" in dg:
        dg.pop("clock", None)
        changed = True
    if "gg_nav" in zg:
        zg.pop("gg_nav", None)
        changed = True
    return changed


def _migrate_shared_next_map(cfg):
    """挖宝「使用」按钮标定迁「任务配置」页全局共享标定（tasks.shared）的一次性迁移（2026-11-01）：
    把用户旧位置 tasks.treasure_map.templates.flag_next_map 搬到 tasks.shared.templates.flag_next_map，
    搬完清掉旧任务的指针键（图片文件 templates/tm_flag_next_map.png 原地不动——宝图不在
    TASK_SCOPED_TPL_TASKS 里，两个命名空间的落盘路径相同，shared 继续指着即可）。返回是否改动。"""
    tasks = cfg.get("tasks") or {}
    shared = tasks.get("shared") or {}
    st = shared.setdefault("templates", {})
    tmtpl = (tasks.get("treasure_map", {}) or {}).get("templates")
    changed = False
    old = tmtpl.get("flag_next_map") if isinstance(tmtpl, dict) else None
    # 只对「真指针」做迁移：None 是 DEFAULT 的占位（新配置也带），动它只会造成一次无谓落盘。
    if old and not st.get("flag_next_map"):
        st["flag_next_map"] = old
        shared["templates"] = st
        changed = True
    if old and isinstance(tmtpl, dict) and "flag_next_map" in tmtpl:
        tmtpl.pop("flag_next_map", None)
        changed = True
    return changed


def _migrate_shared_buy_button(cfg):
    """商城/摆摊「购买」按钮标定迁「任务配置」页全局共享标定（tasks.shared）的一次性迁移（2026-11-03）：
    把用户旧位置 tasks.sniper.templates.buy_button（抢关注的购买按钮）搬到
    tasks.shared.templates.buy_button，搬完清掉抢关注命名空间里的旧指针键。图片文件
    templates/tm_buy_button.png 原地不动（sniper 不在 TASK_SCOPED_TPL_TASKS，旧位置与 shared 的
    落盘路径相同，shared 继续指着），用户已标定的图无需重标。迁后由抢关注与红/蓝补充守卫共用。
    返回是否改动（改动由 load_config 存盘）。"""
    tasks = cfg.get("tasks") or {}
    shared = tasks.get("shared") or {}
    st = shared.setdefault("templates", {})
    stpl = (tasks.get("sniper", {}) or {}).get("templates")
    changed = False
    if not isinstance(stpl, dict):
        return False
    old = stpl.get("buy_button")
    # 只搬「真指针」：None 占位不搬，避免无谓落盘。
    if old and not st.get("buy_button"):
        st["buy_button"] = old
        shared["templates"] = st
        changed = True
    if old and "buy_button" in stpl:
        stpl.pop("buy_button", None)
        changed = True
    return changed


def _migrate_shared_sniper_refresh(cfg):
    """摆摊界面标识 / 「坊」/ 「摊」标识迁公共标定（tasks.shared.templates）的一次性迁移。

    抢关注旧位置 tasks.sniper.templates.{market_ui,refresh_1,refresh_2} 搬到 shared 同名键，
    并清掉 tasks.sniper 与 tasks.snipe_nonpremium 命名空间里的旧指针键（两任务共用公共标定）。
    抢非珍品旧键因任务在 TASK_SCOPED_TPL_TASKS 下，落盘为 templates/tm_snipe_nonpremium_<key>.png；
    若公共键还缺且抢关注旧键也没有，best-effort 把抢非珍品旧图复制到 shared 默认路径并挂指针。
    返回是否改动（改动由 load_config 存盘）。"""
    tasks = cfg.get("tasks") or {}
    shared = tasks.get("shared")
    if not isinstance(shared, dict):
        shared = {}
        tasks["shared"] = shared
    st = shared.get("templates")
    if not isinstance(st, dict):
        st = {}
        shared["templates"] = st
    sniper_tpl = (tasks.get("sniper") or {}).get("templates")
    np_tpl = (tasks.get("snipe_nonpremium") or {}).get("templates")
    changed = False
    for key in SHARED_MARKET_TPL_KEYS:
        if not st.get(key):
            old_sniper = sniper_tpl.get(key) if isinstance(sniper_tpl, dict) else None
            old_np = np_tpl.get(key) if isinstance(np_tpl, dict) else None
            target = old_sniper
            if not target and old_np:
                norm = str(old_np).replace("\\", "/")
                default_rel = task_template_rel("shared", key)
                if norm == default_rel:
                    target = old_np
                else:
                    src = Path(norm) if Path(norm).is_absolute() else PROJECT_ROOT / norm
                    dst = PROJECT_ROOT / default_rel
                    copied = False
                    if src.exists():
                        try:
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(str(src), str(dst))
                            copied = True
                        except OSError:
                            copied = False
                    target = default_rel if (copied or dst.exists()) else old_np
            if target:
                st[key] = target
                changed = True
        # 清理抢关注 / 抢非珍品里的旧键（含 None 占位），公共标定成为唯一来源。
        for owner in (sniper_tpl, np_tpl):
            if isinstance(owner, dict) and key in owner:
                owner.pop(key, None)
                changed = True
    return changed


def _migrate_shared_zhuagui_next(cfg):
    """抓鬼「确定」(gg_next) 与「提醒弹窗取消」(gg_cancel) 标定迁「任务配置」页全局共享标定
    （tasks.shared）的一次性迁移（2026-11-02）：把用户旧位置 tasks.zhuagui.templates.gg_next /
    gg_cancel 搬到 tasks.shared.templates 同名键，搬完清掉抓鬼命名空间里的旧指针键。
    图片文件 templates/tm_gg_next.png、tm_gg_cancel.png 原地不动——抓鬼不在 TASK_SCOPED_TPL_TASKS
    里，旧位置与 shared 命名空间的落盘路径相同（task_template_rel 都给 tm_<key>.png），shared 继续指着即可，
    用户已标定的图无需重标。返回是否改动（改动由 load_config 存盘）。"""
    tasks = cfg.get("tasks") or {}
    shared = tasks.get("shared") or {}
    st = shared.setdefault("templates", {})
    zt = (tasks.get("zhuagui", {}) or {}).get("templates")
    changed = False
    if not isinstance(zt, dict):
        return False
    for key in (GG_NEXT_TPL_KEY, GG_CANCEL_TPL_KEY):
        old = zt.get(key)
        # 只搬「真指针」：None 是 DEFAULT 占位（新配置也带），动它只会造成一次无谓落盘。
        if old and not st.get(key):
            st[key] = old
            shared["templates"] = st
            changed = True
        if old and key in zt:
            zt.pop(key, None)
            changed = True
    return changed


def _migrate_shared_join_button(cfg):
    """全任务通用「参加」按钮标定迁「任务配置」页全局共享标定（tasks.shared.templates.join_button）
    并恢复旧指针的一次性迁移。

    历史：原每个任务各标一份参加按钮——运镖 escort_join / 宝图 flag_join / 抓鬼 gg_join /
    秘境 sr_join / 三界 qq_join / 鉴赏 appr_join / 刷副本 tasks.dungeon.join / 周常 join；
    2026-11-04 统一搬到 tasks.shared.templates.join_button。后来一度改成「全 OCR、不用模板」，
    旧迁移 _migrate_drop_join_button 会把 join_button 从配置里清掉（磁盘旧图仍保留）；现在恢复为
    「模板优先 + OCR 兜底」，故这里负责：
      1) 若 tasks.shared.templates.join_button 缺失，优先取任一任务里的旧参加按钮真指针迁入
         （并 best-effort 复制成 templates/tm_join_button.png）；
      2) 若旧指针都已被清理，但磁盘 templates/tm_join_button.png 还在，则自动挂回该相对路径；
      3) 清掉各任务命名空间里的旧参加按钮键及残留 join_button（共享键由 task_config 统一叠加）。
    返回是否改动（改动由 load_config 存盘）。"""
    tasks = cfg.get("tasks") or {}
    shared = tasks.get("shared")
    if not isinstance(shared, dict):
        shared = {}
        tasks["shared"] = shared
    st = shared.get("templates")
    if not isinstance(st, dict):
        st = {}
        shared["templates"] = st
    # (任务命名空间, 旧参加按钮键)
    sources = [
        ("escort", "escort_join"),
        ("treasure_map", "flag_join"),
        ("zhuagui", "gg_join"),
        ("secret_realm", "sr_join"),
        ("sanjie", "qq_join"),
        ("appreciation", "appr_join"),
        ("dungeon", "join"),
        ("sect_gate", "join"),
        ("underwater", "join"),
        ("maze_tower", "join"),
    ]
    changed = False
    chosen = st.get(JOIN_BUTTON_TPL_KEY)
    # 1) 共享指针缺失：先从任一任务旧参加按钮键 / 任务内残留 join_button 捡回
    if not chosen:
        for ns, old_key in sources:
            tpl = (tasks.get(ns, {}) or {}).get("templates")
            if isinstance(tpl, dict):
                cand = tpl.get(old_key) or tpl.get(JOIN_BUTTON_TPL_KEY)
                if cand:
                    chosen = cand
                    break
        if not chosen:
            for ns, tblock in tasks.items():
                if ns == "shared" or not isinstance(tblock, dict):
                    continue
                tpl = tblock.get("templates")
                if isinstance(tpl, dict) and tpl.get(JOIN_BUTTON_TPL_KEY):
                    chosen = tpl.get(JOIN_BUTTON_TPL_KEY)
                    break
        if chosen:
            # best-effort 复制成统一落盘文件 tm_join_button.png（不删旧文件，失败也照旧用指针）
            dst_rel = task_template_rel("shared", JOIN_BUTTON_TPL_KEY)
            src = Path(chosen) if Path(chosen).is_absolute() else PROJECT_ROOT / str(chosen)
            dst = PROJECT_ROOT / dst_rel
            try:
                if src.exists() and src.resolve() != dst.resolve():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(src), str(dst))
                chosen = dst_rel
            except OSError:
                chosen = chosen  # 复制失败就直接沿用旧指针，功能不丢
            st[JOIN_BUTTON_TPL_KEY] = chosen
            changed = True
    # 2) 旧指针已被清理：磁盘 templates/tm_join_button.png 仍在则自动挂回
    if not st.get(JOIN_BUTTON_TPL_KEY):
        rel = task_template_rel("shared", JOIN_BUTTON_TPL_KEY)
        if (PROJECT_ROOT / rel).exists():
            st[JOIN_BUTTON_TPL_KEY] = rel
            changed = True
    # 3) 清掉各任务命名空间里的旧参加按钮键与残留 join_button（共享键统一由 task_config 叠加）
    for ns, old_key in sources:
        tblock = tasks.get(ns)
        if not isinstance(tblock, dict):
            continue
        tpl = tblock.get("templates")
        if not isinstance(tpl, dict):
            continue
        for k in (old_key, JOIN_BUTTON_TPL_KEY):
            if k in tpl:
                tpl.pop(k, None)
                changed = True
    for ns, tblock in tasks.items():
        if ns == "shared" or not isinstance(tblock, dict):
            continue
        tpl = tblock.get("templates")
        if isinstance(tpl, dict) and JOIN_BUTTON_TPL_KEY in tpl:
            tpl.pop(JOIN_BUTTON_TPL_KEY, None)
            changed = True
    return changed


def save_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def match_threshold(cfg=None, default=DEFAULT_MATCH_THRESHOLD):
    """全局图片匹配阈值：所有模板识别统一读 cfg["match_threshold"]（默认 0.9）。

    传 None 时只取默认值（供没有 cfg 的底层兜底用）。非法/越界（<=0 或 >1）一律回落默认，
    避免把匹配阈值写成 0 导致「任何画面都算命中」或 >1 导致永远认不出。
    """
    src = cfg if isinstance(cfg, dict) else DEFAULT_CONFIG
    try:
        val = float(src.get("match_threshold", default))
    except (TypeError, ValueError):
        return float(default)
    if not 0.0 < val <= 1.0:
        return float(default)
    return val


def task_config(cfg, task_name):
    """取某任务的配置块，缺失则用默认补。"""
    default = DEFAULT_CONFIG["tasks"].get(task_name, {})
    tc = _deep_merge(default, cfg.get("tasks", {}).get(task_name, {}))
    # 全局唯一图片识别阈值：无论各任务旧配置里存了什么，统一用顶层 cfg["match_threshold"]。
    # 写进 loop 只为兼容仍直接读 loop["match_threshold"] 的调用点（运行时/UI 也据此显示同一个值）。
    if isinstance(tc.get("loop"), dict):
        tc["loop"]["match_threshold"] = match_threshold(cfg)
    # 把共享公共区域（tasks.shared.regions）叠加进本任务 regions：已标定的覆盖、空的不动。
    # 「活动列表区/活动列表卡片大小/背包列表区」跨任务画面相同，统一在此叠加 → 在任意任务页标一次，
    # 所有任务（运行时读取 + 各页就绪判定 + 标定状态）一律自动通用，无需逐任务标定。
    if task_name != "shared":
        shared_r = (cfg.get("tasks", {}) or {}).get("shared", {}) or {}
        shared_r = shared_r.get("regions") or {}
        # 只对「本身定义了 regions」的任务叠加——daily 等无 regions 的块不注入，
        # 否则页面的 _save 会把叠加产物回写进配置、造成冗余（运行期也无意义）。
        if shared_r and isinstance(tc.get("regions"), dict):
            reg = dict(tc["regions"])
            changed = False
            for k, v in shared_r.items():
                if v:
                    reg[k] = v
                    changed = True
            if changed:
                tc["regions"] = reg
        # 共享模板同样叠加（战斗标识 battle_flag / 小闹钟 clock，见 SHARED_TPL_KEYS）：
        # 任务在「任务配置」页全局共享标定里标一次，task_config 注入后直接 tc["templates"]["battle_flag"]/["clock"] 读。
        # 只注入 SHARED_TPL_KEYS 里的键、且任务本身有 templates 才注入，避免污染无模板任务。
        shared_block = (cfg.get("tasks", {}) or {}).get("shared", {}) or {}
        shared_t = shared_block.get("templates") or {}
        if shared_t and isinstance(tc.get("templates"), dict):
            ttp = dict(tc["templates"])
            changed = False
            for k in SHARED_TPL_KEYS:
                if shared_t.get(k):
                    ttp[k] = shared_t[k]
                    changed = True
            if changed:
                tc["templates"] = ttp
    return tc


def set_task_config(cfg, task_name, task_cfg):
    cfg.setdefault("tasks", {})[task_name] = task_cfg
    return cfg
