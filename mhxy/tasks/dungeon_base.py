# -*- coding: utf-8 -*-
"""
通用副本基类（刷副本页收录副本的通用实现）。

需求背景：刷副本页要跑 5 个副本，分两个标签区：
  · 普通区（70级普通 / 60级普通1 / 60级普通2）
  · 侠士区（70级侠士 / 60级侠士）：进副本后要轮询各队员窗口点「确认」（队长不点，见④）。
  进入副本前有差异，进入后流程完全一样——所以【标定共用一套】，只按普通/侠士区分。

本轮确认的几个关键点（本基类实现）：
  ① 卡片按标签区分：活动列表里普通/侠士卡片各一张模板（entry_common/entry_xiashi），
     找卡片用当前副本 cat 那张。
  ② 「进入」按钮共用一份（enter_dungeon）：普通/侠士两个标签区的「进入」长得一样，共用一张模板；
     区分标签靠「侠士区」标签页（xiashi_tab）——侠士副本进副本前先点该标签页切到侠士区，再找「进入」。
  ③ 多命中点「进入」定位：同一标签区几个「进入」长得一样，无法靠图像区分，
     故用 vision.match_multi 全屏检出【共用「进入」模板】的所有命中点，按(行,列)排好，
     取「当前这个副本在【同标签区】展示顺序里的第几个」命中点来点（以 GUI 该区展示顺序当基准，
     不能用勾选队列算——只勾一个它在队列里是 0，物理位置却未必是列表第一个）。
     「当前副本是第几个」由刷副本页在启动时写入 tasks.dungeon.enter_target 运行时字段。
④ 侠士「准备/拓印」二选一（user 2026-10-11 拍板重构，见 _await_entered_unified 统一轮询）：队长点完「进入」后
       留在【队长窗口】等「准备弹窗」或「拓印弹窗」——二者互斥、弹一不弹二：
       「准备弹窗」→ 轮询各队员窗口、用共用「准备」按钮模板把队员弹的准备点掉；**队长绝不当等待对象**
       （曾把队长也放进等待队列 → 永远等不齐 → 每次都超时重试 → 最后一律中止，user 2026-09-28）；
       ⚠ 队长窗口的准备弹窗里**没有「准备」按钮**（user 2026-10-11 拍板），识别「准备已弹出」靠
       **弹窗本身的标志** `ready_popup`（可选标定），它只作信号、不点任何人。
       「拓印弹窗」→ 临摹+上传（`_auto_trace`，按「未完成状态按钮」判定要不要描下一遍、直到界面关闭）→ **队长重新点「进入」**（第一次进入被拓印拦截，
       描完回到列表再点一次）→ 再等弹窗；都没弹 → 队员窗可能弹准备 → 准备轮询兜底。
       某队员准备超时 → 返回队长窗口重新点「进入」（本基类在 enter+ready 外套一层重试）。
  ⑤ 「拓印」临摹弹窗（user 2026-09-08 反馈）：点「进入」后队长窗口【偶发】弹「拓印」临摹界面
     （只有队长弹、队员不弹），需按住鼠标沿随机图案描一遍再点「上传」才能继续进本、且无放弃/跳过按钮。
     处理：识别「拓印」标题 → 在标定的绘制区做拟人化区域填扫（core/scribble，图案随机但位置固定）→ 点上传；
     描完后轮询界面关闭；未标定或描完没被认可 → 日志提示手动临摹，轮询到界面消失自动继续。
     普通副本路径顺带补「已进本验证（跳过/小闹钟任一出现）+ 超时重试」，拓印掩盖的失败不再傻等。
     标定位置（全部在「工具」页「拓印」里标，存 tasks.tuoying，所有副本共用；只读这份新值，
     旧 tasks.shared / tasks.dungeon 里残留的旧值一律不沿用）：
     tuoying_title / tuoying_upload / tuoying_todo 模板存 tasks.tuoying.templates；tuoying_area 绘制区存 tasks.tuoying.regions
     （run() 里单独并入本任务 regions）。

子类只写：name / title / cat。其余完全通用。

副本内统一轮询（user 2026-09-21 拍板，取代「等上一场→点闹钟→点进入战斗」的三段式分步等待）：
  每帧按优先级检测 右侧任务栏「完成」(OCR) → 战斗标识 → 跳过剧情 → 进入战斗 → 小闹钟：
  在右侧任务栏区域(nav_region)用 OCR 识别到「完成」（连续 2 次确认）即判副本完成、立即进收尾；
  不再识别结算界面。战斗标识=战斗中不做任何动作、等下次轮询；
  跳过剧情/小闹钟/进入战斗 出现即点（点「进入战斗」计一场，达 max_rounds 强制收尾防死循环）。
  保留两层兜底：阶段空闲超时（开局 entry_skip_sec / 寻路 step_timeout_sec / 战斗 battle_timeout_sec，
  超时=副本可能卡住或已结束，进收尾）与静止画面兜底（still_end_sec：副本结束后的静止场景也判结束；
  命中战斗标识期间暂停累计，战斗中画面再静止也不会误判，user 2026-12-11）。
收尾动作：判结束后，再点一下屏幕 + 点小闹钟。

配置/标定全存共享 tasks.dungeon（见 DUNGEON_CALIBRATION），各副本无独立配置。
"""

import time

from ..core import ocr as ocr_mod
from ..core import scan
from ..core import vision
from ..core import window as win_mod
from ..core.teaming import (TeamFormation, TEAM_REQUIRED_REGIONS, TEAM_REQUIRED_TEMPLATES)
from ..core.tuoying_flow import TuoyingFlow
from .base import Task

from ..ui import ui_state


DUNGEON_NS = "dungeon"                       # 共享配置命名空间（tasks.dungeon）

# 侠士准备弹窗有时限：队员窗口点「准备」按钮时鼠标移动用更快倍率（普通点击默认 2.5，
# 这里 8.0；user 2026-12-30 反馈准备界面有时间限制，队员窗口点确定要快一点；
# 2026-12-31 准备按钮有动效，进一步压缩轮询/移鼠耗时）。
READY_CLICK_SPEED = 8.0
# 有队员待准备时轮询节拍（原固定 0.4s ±40% → 压到 0.15s ±40%，更快撞上按钮动效能识别的帧）。
READY_POLL_SEC = 0.15
# 准备按钮有动效：单帧模板未命中但分数接近阈值时，隔 READY_BURST_GAP 再抓一帧重认（最多抓 READY_BURST_FRAMES 帧），
# 覆盖动效不同相位，不等下一轮节拍。
READY_BURST_FRAMES = 2
READY_BURST_GAP = 0.06
READY_BURST_NEAR_MISS = 0.12
# 等队员准备期间队长窗口检查降频（秒）：不每轮切回队长抓图，只在命中/超时/到点时才查。
READY_CAPTAIN_SCAN_SEC = 0.8
# 准备按钮的可选「动效帧」模板键（不同动画阶段各标一张；未标也能跑，任一命中即点）。
READY_ALT_TPL_KEYS = ("ready_alt1", "ready_alt2")

# 共享模板键（存 tasks.dungeon.templates；clock 存 tasks.shared.templates（「任务配置」页全局共享标定，
# task_config 叠加注入本任务 templates）；battle_flag 同理存 shared。由 _load_flags 统一读入）。
# ⚠ 拓印资产（tuoying_title/upload/todo 模板 + tuoying_area）**不在本表**：由 core.tuoying_flow.TuoyingFlow
#   运行时直接读 tasks.tuoying（「工具」页「拓印」标定，见 TUOYING_TPL_KEYS），所有副本/宝图共用同一份。
# 顺序按操作流程走，并作为标定向导里模板画廊的展示顺序（clock/battle_flag 已不在画廊，被 shared 取代）：
#   卡片(普通/侠士) → 选择副本 → 侠士区标签页(侠士进副本前) → 进入 → 队员准备按钮(侠士) → 准备弹窗标志(可选) → 跳过/进入战斗/新版跳过。
# 副本结束判定已改为右侧任务栏区域 OCR 识别「完成」，不再用 settlement 结算界面模板。
# 活动列表「参加」按钮优先用公共模板 join_button 匹配（base.Task._find_join_on_row），未标定/未命中走 OCR（_find_join_ocr）兜底。
SHARED_TPL_KEYS = ["entry_common", "entry_xiashi", "select",
                   "xiashi_tab", "enter_dungeon", "ready", "ready_alt1", "ready_alt2",
                   "ready_popup", "skip", "skip_new", "clock", "enter",
                   "battle_flag"]

# 标定向导/就绪判据用的共享标定 spec（一次标定所有副本）
DUNGEON_CALIBRATION = {
    "regions": [
        ("scene", "主识别区", "留空=整个窗口当识别区(推荐)；对话框/各按钮都在这里找", True),
        ("nav_region", "右侧任务栏区域", "副本界面右侧任务栏里的当前副本任务条目所在区域；"
                                       "脚本在该区域用 OCR 识别到「完成」字样即判定副本完成并收尾（必标）"),
        # activity_list 已在「任务配置」页「全局共享标定」卡统一标定（全任务共用），见 tasks.shared，
        # task_config() 已把 shared 叠加进本任务 regions，运行时直接 regions.get 即可。
        # 拓印绘制区 tuoying_area 在「工具」页「拓印」标定（存 tasks.tuoying），由 TuoyingFlow 运行时直读。
    ],
    "templates": [
        ("entry_common", "普通副本卡片", "活动列表里普通副本的那张卡片——普通副本共用"),
        ("entry_xiashi", "侠士副本卡片", "活动列表里侠士副本的那张卡片——侠士副本共用；可选项：侠士本优先用" 
                                       "它找卡，找不到/没标定时用「普通副本卡」兜底（两者参加后寻路到同一 NPC）",
         True),
        # 活动卡片右侧「参加」按钮优先用公共模板 join_button 匹配，未标定/未命中走 OCR 兜底
        ("select", "选择副本按钮", "「选择副本」对话框里的按钮（所有副本共用）"),
        ("xiashi_tab", "侠士区标签页", "「选择副本」里的「侠士区」标签页，侠士副本先进副本前先点到它（仅侠士用）"),
        ("enter_dungeon", "「进入」按钮", "选择副本对话框里的「进入」按钮（普通/侠士两标签区共用）"),
("ready", "侠士准备按钮", "队员窗口准备弹窗里可点的「准备」按钮（连按钮一起框，仅侠士用，必标）："
                                  "轮询队员时点它。⚠ 队长窗口的准备弹窗里**没有**这个按钮，"
                                  "识别队长是否弹出准备弹窗请用『侠士本准备弹窗』，别用本项"),
        ("ready_alt1", "侠士准备按钮（动效帧2，可选）",
         "准备按钮有动效、单张模板偶尔认不出时，可在动效另一阶段（高亮/发光/缩放不同）再框一张按钮图；"
         "轮询时所有准备模板任一命中即点。不标不影响运行，可选", True),
        ("ready_alt2", "侠士准备按钮（动效帧3，可选）",
         "同上：动效第三阶段再框一张（一般标 ready + alt1 两张即可）。不标不影响运行，可选", True),
        ("ready_popup", "侠士本准备弹窗", "准备弹窗**本身的特征**（如弹窗标题/边框/文字，框弹窗任何一块独特区域；"
                                   "**不是「准备」按钮**——队长窗口的准备弹窗里没有准备按钮，只能靠这个标志认出"
                                   "「准备已弹出」从而立即开始点队员准备）。可选：不标则等不到该信号、靠队员准备轮询"
                                   "兜底，照样能进本", True),
        ("skip", "跳过剧情按钮", "副本内每轮先点的「跳过剧情」按钮（共用）"),
        ("skip_new", "新版跳过剧情按钮", "新版副本内的「跳过剧情」按钮（共用，备用）"),
        ("enter", "进入战斗按钮", "寻路到位后点它发起本场的「进入战斗」按钮（共用）"),
    ],
    "watchlist": False,
}


class DungeonBaseTask(TuoyingFlow, Task):
    name = "dungeon_base"
    title = "通用副本"
    cat = "common"                 # "xiashi"(侠士) 或 "common"(普通)——决定用哪个「进入」标签区
    is_dungeon = True
    PREF = None                    # 已废弃：标定/配置全走共享 tasks.dungeon，不再按副本前缀模板

    @classmethod
    def _card_key(cls):
        """本副本标签区的「卡片」模板键（活动列表里找卡片用）。"""
        return f"entry_{cls.cat}"

    @classmethod
    def _enter_key(cls):
        """进副本的「进入」按钮模板键：普通/侠士共用一张（enter_dungeon）。"""
        return "enter_dungeon"

    @classmethod
    def _need_xiashi_tab(cls):
        """进副本前是否需先切到「侠士区」标签页。

        普通副本（默认）不需要；侠士副本由中间基类 XiashiDungeonTask 覆盖返回 True。
        主流程只调本钩子、不直接判 cat——侠士差异以多态子步骤注入，见类 docstring。"""
        return False

    def _enter_zone_cat(self):
        """本副本所属的「选择副本」标签区名，用于匹配运行时 enter_target.cat（见 base.enter_target_for）。
        普通副本="common"；侠士副本由 XiashiDungeonTask 覆盖为 "xiashi"。"""
        return "common"

    def __init__(self):
        self.flags = None
        self._end_prev = None      # 收尾兜底：上一帧截图 / 连续静止计时 / 时刻（副本结束后的静止画面）
        self._end_still = 0.0
        self._end_prev_t = 0.0
        self._popup_guard_warned = False  # 进本等待期「弹窗守卫未生效」提示只打一次

    # ==================================================================
    # preflight：读取共享 tasks.dungeon 资产（组队模板+副本共用模板）检查
    # ==================================================================
    def preflight(self, ctx):
        problems = []
        tc = ctx.task_cfg(DUNGEON_NS)
        wins = ctx.select_windows()
        team_tc = ctx.task_cfg("teaming")
        skip_team = team_tc.get("skip_team", False)

        if skip_team:
            if not wins:
                problems.append("没找到/没选中目标窗口 —— 请先「选择窗口」选好队长所在的号")
        else:
            if len(wins) < 2:
                problems.append(f"{self.title} 需先组队：请在「选择窗口」勾选队长+至少 1 个队员（≥2 个号）")

        cap = team_tc.get("captain_index", 0)
        # 队长序号只在有多个窗口时才有意义：单开（1 个号）不校验，run 里自动把唯一的号当队长
        if len(wins) > 1 and not (0 <= cap < len(wins)):
            problems.append(f"队长序号 号{cap + 1} 越界（共 {len(wins)} 个号），请在「选择窗口」对话框重选队长")

        if not skip_team:
            for rk in TEAM_REQUIRED_REGIONS:
                if not team_tc.get("regions", {}).get(rk):
                    problems.append(f"组队区域『{rk}』未标定 —— 请在「任务配置」页「组队（共享）」卡点「标定」框选")
            for tk in TEAM_REQUIRED_TEMPLATES:
                p = team_tc.get("templates", {}).get(tk)
                if not p or vision.load_template(p) is None:
                    problems.append(f"组队模板『{tk}』缺失 —— 请在「任务配置」页「组队（共享）」卡点「标定」裁图")

        # 副本自身不做跑完解散；需要解散时由日常流程里的显式「解散队伍」步骤执行。

        regions = tc.get("regions", {})
        if not regions.get("activity_list"):
            problems.append("『活动列表区域』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（所有任务共用）")
        if not regions.get("activity_card"):
            problems.append("『活动列表卡片大小』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（所有任务共用）")
        if not regions.get("nav_region"):
            problems.append("『右侧任务栏区域』未标定 —— 请在副本标定向导里框选右侧任务栏的副本任务条目区域"
                            "（用于 OCR 识别「完成」判定副本结束）")
        templates = tc.get("templates", {})
        # 必标模板：通用必标项之外，再剔除「本副本类型用不到」的类型专属项（见 _extra_optional_template_keys）。
        # entry_xiashi 对两类都可选（侠士本可兜底用普通卡，见 probe），统一在此排除。
        opt_out = self._extra_optional_template_keys()
        req_keys = [(k, label) for (k, label, _d, *_x) in DUNGEON_CALIBRATION["templates"]
                    if not (_x and _x[0])                                    # 第4元组=可选资产（拓印等），不参与就绪与 preflight
                    and k not in opt_out
                    and k != "entry_xiashi"]
        for k, label in req_keys:
            p = templates.get(k)
            if not p or vision.load_template(p) is None:
                problems.append(f"副本共用模板『{label}』({k}) 缺失 —— 请在本页「标定」里框选裁图")
        problems.extend(self._card_template_problems(templates))
        # 小闹钟(寻路)已迁「任务配置」页「全局共享标定」卡（tasks.shared，task_config 叠加进本任务 templates）：
        # 副本内寻路 + 每轮收尾都点它，必标。
        clock_path = templates.get("clock")
        if not clock_path or vision.load_template(clock_path) is None:
            problems.append("『小闹钟(寻路)』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（副本/抓鬼共用）")
        # 卡片模板的类型专属校验（侠士本：普通卡/侠士卡至少其一）已由 _card_template_problems 注入。

        if not ctx.hotkeys.get("open_activity"):
            problems.append("缺快捷键 open_activity（如 alt+c）—— 请在设置里填")
        # 副本完成判定与活动列表「参加」按钮都依赖 OCR：依赖缺失应明确拦截而不是静默降级。
        if not ocr_mod.is_available():
            problems.append("OCR 依赖不可用（需 rapidocr + onnxruntime）—— 无法用右侧任务栏区域识别『完成』"
                            "或用活动列表 OCR 识别『参加』")
        if not skip_team:
            if not ctx.hotkeys.get("open_team"):
                problems.append("缺快捷键 open_team（如 alt+t）—— 组队要用")
            if not ctx.hotkeys.get("open_friend"):
                problems.append("缺快捷键 open_friend（如 alt+f）—— 组队要用")

        sizes = {tuple(w.rect()[2:4]) for w in wins if w.rect()}
        if len(sizes) > 1:
            ctx.log("提示：所选号尺寸不一致，多开共用标定可能点偏，建议统一分辨率。", level="warn")

        return (len(problems) == 0), problems

    # ==================================================================
    # 类型专属多态钩子：普通副本给默认实现，侠士副本由 XiashiDungeonTask 覆盖。
    # 主流程（preflight/找卡/进本前切标签）只调这些钩子，不直接判 cat。
    # 注意：点完「进入」后的处置已不再分类型——普通/侠士共用 _await_entered_unified 统一轮询
    # （进本标识/拓印/准备三信号），故这里没有进本后的类型钩子。
    # ==================================================================
    @classmethod
    def _extra_optional_template_keys(cls):
        """本类型在通用必标项之外、额外放宽为「不参与 preflight 必标」的模板键。

        普通副本用不到「侠士区标签页 / 侠士准备按钮」，故把这两项从必标里剔除；
        侠士副本二者都必备，覆盖为空集（见 XiashiDungeonTask）。"""
        return {"ready", "xiashi_tab"}

    @classmethod
    def _card_template_problems(cls, templates):
        """卡片模板的类型专属 preflight 校验，返回问题串列表。

        普通副本的普通卡 entry_common 已在通用必标项里校验，这里无需额外检查；
        侠士副本允许只用侠士卡兜底，覆盖为「普通卡/侠士卡至少标定其一」。"""
        return []

    @classmethod
    def _entry_card_keys(cls):
        """活动列表里找「副本卡片」时依次尝试的模板键（前面的优先，后面的兜底）。

        普通副本只认普通卡；侠士副本侠士卡优先、普通卡兜底（两者参加后寻路到同一 NPC，
        进本后再靠侠士区标签页 + 第 N 个「进入」选对副本）。"""
        return ["entry_common"]

    # ==================================================================
    def _run(self, ctx):
        tc = ctx.task_cfg(DUNGEON_NS)
        team_tc = ctx.task_cfg("teaming")
        loop = tc["loop"]
        regions = tc["regions"]
        threshold = loop["match_threshold"]
        dry_run = False
        skip_team = team_tc.get("skip_team", False)
        cap = team_tc.get("captain_index", 0)
        self.flags = self._load_flags(tc, ctx)
        # 拓印绘制区/模板改由 core.tuoying_flow.TuoyingFlow 运行时直接读 tasks.tuoying（工具页标定），
        # 不再并入本任务 regions（避免与「工具」页那份重复）。

        wins = ctx.select_windows()
        if not wins:
            ctx.log("没找到/没选中目标窗口，已停止。", level="error")
            return
        
        # 统一调整窗口到基准尺寸（模板/区域坐标按 base_size 标定，多开同尺寸才好点）。
        # 本次运行只做一次（单跑=这里做；日常链已在起跑处做过会自动跳过）。
        win_mod.ensure_windows_normalized_once(ctx, move_windows=False)
        # 重新获取窗口列表（resize 后 rect 可能变化）
        wins = ctx.select_windows()
        if not wins:
            ctx.log("调整窗口后丢失目标窗口，已停止。", level="error")
            return
        
        if not skip_team and len(wins) < 2:
            ctx.log("选中窗口不足 2 个（组队至少队长+1 队员）；若已自行组好队，请勾选「已组队」。", level="error")
            return
        if not (0 <= cap < len(wins)):
            cap = 0

        if not self._is_admin():
            ctx.log("⚠ 当前非管理员权限：游戏在前台时鼠标/键盘注入可能被 UIPI 拦截，建议以管理员重开。",
                    level="warn")

        cap_child = None
        member_pairs = []
        for i, w in enumerate(wins):
            child = ctx.make_child(w, f"号{self._window_no(w, i)}")
            if i == cap:
                cap_child = child
            else:
                member_pairs.append((child, TeamFormation.ROLE_MEMBER))
        assignments = [(cap_child, TeamFormation.ROLE_CAPTAIN)] + member_pairs

        if dry_run:
            ctx.log("演练模式：不组队、不发快捷键/不点，只对各号识别组队+副本模板做自检。", level="warn")
            self._dry_run_selfcheck(ctx, assignments, regions, threshold)
            return

        # —— 组队（已组队则跳过）——
        cap_no = self._window_no(wins[cap], cap)
        if skip_team:
            ctx.log(f"★ {self.title}：已组队，跳过组队，直接由队长（号{cap_no}）跑副本 ★", level="warn")
        else:
            ctx.log(f"★ {self.title}：先组队（队长=号{cap_no}，队员 {len(wins) - 1} 人），再由队长跑副本 ★",
                    level="warn")
            team_cfg = ctx.task_cfg("teaming")
            team = TeamFormation(ctx, assignments, team_cfg, dry_run=False)
            ok, reason = team.run_until_formed()
            if ctx.should_stop():
                return
            if not ok:
                ctx.log(f"组队未完成（{reason}），{self.title} 中止。", level="error")
                return
            ctx.log("组队完成，队长开始跑副本流程…", level="hit")
        self._team_formed = True   # 队伍可用（新建成功或本就已在队中）——供「日常」跨多人步复用

        # —— 队长跑副本流程（侠士进副本后还要轮询各**队员**点确认；队长不点）——
        self._interruptible_sleep(ctx, self._jitter(0.8, ctx))
        self._run_dungeon(cap_child, assignments, loop, regions, threshold)
        # 副本跑完不再自动解散；需要解散时由日常流程里的显式「解散队伍」步骤执行。

    # ==================================================================
    # 副本流程（普通=蹈海去线性；侠士进副本后多一段确认轮询，只等各队员）
    # ==================================================================
    def _run_dungeon(self, ctx, assignments, loop, regions, threshold):
        self._focus(ctx)
        # 开局就在后台预热 OCR 引擎：副本内轮询第一帧要先识别任务栏「完成」，
        # 冷启动加载模型+首帧推理可达数秒，提前热身避免进本后卡住同帧「小闹钟」点击。
        ocr_mod.preload_async()
        npc_to = loop.get("npc_dialog_sec", 60)
        step_to = loop.get("step_timeout_sec", 30)

        if not self._open_and_join(ctx, loop, regions, threshold):
            return
        if not self._click_when(ctx, "select", "选择副本", regions, threshold, npc_to):
            ctx.log("等「选择副本」对话框超时（角色可能还没寻路到 NPC），中止。", level="error")
            return

        # —— 进副本：点「进入」（多命中点定位）→ 偶发「拓印」临摹弹窗处理（队长窗）→
        #      侠士轮询各队员确认 / 普通验证已进本；进+确认/进本 外套重试 ——
        if not self._enter_with_tuoying(ctx, assignments, loop, regions, threshold, step_to):
            return

        # —— 副本内统一轮询（user 2026-09-21 拍板）：按优先级逐帧检测
        #      右侧任务栏「完成」(OCR) → 战斗标识 → 跳过剧情 → 进入战斗 → 小闹钟 ——
        if not self._run_rounds(ctx, loop, regions, threshold):
            return

        # —— 收尾：再点一下屏幕推进结算 + 点小闹钟 ——
        self._interruptible_sleep(ctx, self._jitter(0.6, ctx))
        self._click_scene_center(ctx, regions)
        self._interruptible_sleep(ctx, self._jitter(0.6, ctx))
        if self._click_when(ctx, "clock", "小闹钟(收尾)", regions, threshold, step_to):
            ctx.log(f"★ {self.title} 完成，已点小闹钟收尾。★", level="hit")
        else:
            ctx.log("没点到「小闹钟」（副本可能已自动结束）。流程结束。", level="warn")

    # ------------------------------------------------------------------
    # 副本内统一轮询：右侧任务栏「完成」(OCR) → 战斗标识 → 跳过剧情 → 小闹钟 → 进入战斗
    # ------------------------------------------------------------------
    def _run_rounds(self, ctx, loop, regions, threshold):
        """副本内主循环（取代原「等上一场→点小闹钟→等进入战斗」的三段式分步等待）：
        每 poll_sec（loop.poll_sec，默认 1s，可配）按优先级统一轮询识别：
          · 右侧任务栏「完成」(OCR) → 在 nav_region 裁剪后用 OCR 认「完成」，连续 2 次确认即判副本完成，
                        返回 True（调用方进收尾）；不再识别结算界面
          · 战斗标识  → 战斗中不做任何动作，等下次轮询（不重开阶段计时——战斗太久由 battle 超时兜底；
                        自动开战副本没机会点「进入战斗」，见其出现即切战斗阶段，让 battle_timeout_sec 生效）
          · 跳过剧情  → 点它（过剧情/上一场打完续战）
          · 进入战斗  → 点它发起本场（发起场次计数 +1，等待窗口结束）；检测先于小闹钟——寻路到位后
                        两者同帧并存时优先点它，不怕小闹钟抢戏；点小闹钟前还会用 enter_grace
                        放宽阈值再确认一次「进入战斗」（防 enter 差一点没命中而回落点到小闹钟）
          · 小闹钟    → 点它（寻路到当前目标）；点后进「等待窗口」+ 冷却，冷却期内小闹钟再现不再重复点，
                        避免寻路动画期间被反复重寻路（真没寻到位由超时兜底点它重寻路）
        保留三层兜底：
          · 阶段空闲超时：开局 entry_skip_sec / 寻路等待 step_timeout_sec / 战斗 battle_timeout_sec，
            超时=副本可能卡住或已结束，返回 True 进收尾（小闹钟的重复寻路由冷却+每帧轮询自然重试）
          · 发起战斗场次达 max_rounds 上限 → 强制收尾防死循环
          · 静止画面兜底：画面连续静止 still_end_sec 秒（副本结束后的静止场景）也判结束；
            该判定排在「战斗标识」之后，命中战斗标识时直接跳过并清空累计（战斗期绝不触发，user 2026-12-11）；
            触发时存一张现场截图 + 打印当时帧差，便于核对
          · 重复点击看门狗：同一模板在几乎同一位置短时间内连点超上限 → 该模板退避一段时间并告警，
            防模板误命中/按钮已消失却仍匹配到背景时对同一位置无限连点
        返回：True=正常/兜底收尾；False=should_stop 中止。"""
        entry_to = float(loop.get("entry_skip_sec", 60))
        step_to = float(loop.get("step_timeout_sec", 30))
        battle_to = float(loop.get("battle_timeout_sec", 600))
        max_rounds = max(1, int(loop.get("max_rounds", 24)))
        still_sec = max(0, int(loop.get("still_end_sec", 20)))
        still_diff = float(loop.get("still_diff", 6.0))
        # 右侧任务栏 OCR 判「完成」：最低置信度 + 连续两次确认间隔（中途任一次没认到就重新计数）
        complete_min_conf = float(loop.get("clear_ocr_min_conf", 0.8))
        complete_gap = max(0.2, float(loop.get("clear_ocr_gap_sec", 1.0)))
        # 「进入战斗」与小闹钟同屏时的二次确认放宽量：统一阈值下 enter 偶发差一点没命中，
        # 绝不因此回落到点小闹钟；点小闹钟前用放宽阈值再认一次 enter，命中就优先点 enter。
        enter_grace = max(0.0, min(0.25, float(loop.get("enter_grace", 0.10))))
        enter_th = max(0.0, threshold - enter_grace)
        poll_sec = max(0.2, float(loop.get("poll_sec", 1.0)))   # 轮询间隔：空闲/等战斗的空转节奏，可配，默认 1s

        fights = 0                    # 已点「进入战斗」发起的场次（达 max_rounds 强制收尾）
        stage_at = time.time()        # 当前阶段起点（开局=刚进副本）
        stage_to = entry_to           # 当前阶段空闲超时
        clock_cool_until = 0.0        # 小闹钟冷却截止：冷却期内小闹钟再次出现不再重复点
        clock_prev_frame = None       # 上次点小闹钟时的画面（判断寻路后画面有没有变化）
        skip_cool_until = 0.0         # 点过「跳过剧情/新版跳过剧情」后的短冷却（防同一帧连点）
        # 重复点击看门狗：模板误命中（或按钮已消失、模板仍匹配到背景）时，避免对同一位置无限连点。
        repeats = {}                  # key -> {"x","y","n","first_t","until"}
        repeat_radius = 6             # 判定「同一位置」的像素半径
        repeat_limit = 5              # 同位置连续点击上限（超过即退避）
        repeat_window = 45.0          # 计数窗口（秒）
        repeat_backoff = 20.0         # 触顶后该模板退避时长（秒）

        def _repeat_blocked(key, now):
            """该模板此刻是否要看门狗退避（True=本轮先别点它，让其它识别推进）。"""
            rec = repeats.get(key)
            return bool(rec) and now < rec.get("until", 0.0)

        def _repeat_record(key, x, y, now):
            """记一次点击；同位置短时间内连点超上限 → 该模板退避一段时间并告警一次。"""
            rec = repeats.get(key)
            if (rec is None or now - rec["first_t"] > repeat_window
                    or abs(rec["x"] - x) > repeat_radius or abs(rec["y"] - y) > repeat_radius):
                rec = {"x": x, "y": y, "n": 0, "first_t": now, "until": 0.0}
                repeats[key] = rec
            rec["n"] += 1
            if rec["n"] > repeat_limit:
                rec.update(n=0, first_t=now, x=x, y=y, until=now + repeat_backoff)
                ctx.log(f"「{key}」同位置已连点 {repeat_limit + 1} 次仍没消失，疑似模板误命中——"
                        f"该模板退避 {repeat_backoff:.0f}s，先靠其它识别推进。", level="warn")

        bl_warned = False             # battle_flag 未标定只告警一次
        last_diag = 0.0
        # 静止画面兜底状态（副本已结束后的静止场景）
        self._end_prev = None
        self._end_still = 0.0
        self._end_prev_t = 0.0

        ocr_state = {"t_check": 0.0, "t_hit1": 0.0, "pending": False,
                     "no_dep_logged": False, "error_logged": False}

        def _check_complete_by_ocr(cur, scene_rect, now):
            """在右侧任务栏区域(nav_region)用 OCR 找「完成」：连续 2 次命中才确认副本完成。

            - 只裁剪 nav_region，不扫整窗；复用本轮已抓的 cur，不额外抓屏。
            - 按 clear_ocr_gap_sec 节流并作为两次确认间隔，中途任一次没认到就重新计数。
            - 完全替代旧 settlement 模板识别，不再识别结算界面。
            """
            if not ocr_mod.is_available():
                if not ocr_state["no_dep_logged"]:
                    ctx.log("OCR 依赖不可用（rapidocr/onnxruntime）→ 无法用右侧任务栏区域识别「完成」结束判定。",
                            level="warn")
                    ocr_state["no_dep_logged"] = True
                return False

            if now - ocr_state["t_check"] < complete_gap:
                return False
            nav_region = regions.get("nav_region")
            if not nav_region or cur is None or scene_rect is None:
                ocr_state["t_hit1"] = 0.0
                ocr_state["pending"] = False
                return False
            nav_rect = ctx.window.region_to_screen_rect(nav_region)
            if nav_rect is None:
                ocr_state["t_hit1"] = 0.0
                ocr_state["pending"] = False
                return False
            ocr_state["t_check"] = now

            sh, sw = cur.shape[:2]
            x0 = max(0, int(nav_rect[0] - scene_rect[0]))
            y0 = max(0, int(nav_rect[1] - scene_rect[1]))
            x1 = min(sw, x0 + int(nav_rect[2]))
            y1 = min(sh, y0 + int(nav_rect[3]))
            if x1 - x0 < 8 or y1 - y0 < 8:
                return False
            crop = cur[y0:y1, x0:x1]

            try:
                hit, detail = ocr_mod.contains_text(crop, "完成", min_conf=complete_min_conf)
            except Exception as e:
                if not ocr_state["error_logged"]:
                    ctx.log(f"[OCR] 右侧任务栏「完成」识别异常（忽略本次）：{e}", level="warn")
                    ocr_state["error_logged"] = True
                ocr_state["t_hit1"] = 0.0
                ocr_state["pending"] = False
                return False

            if not hit:
                if ocr_state["t_hit1"] > 0:
                    ctx.log("[OCR] 右侧任务栏「完成」复核中断（本次未认到），重新计数。", level="debug")
                ocr_state["t_hit1"] = 0.0
                ocr_state["pending"] = False
                return False

            text, score, _cy = detail
            first = ocr_state["t_hit1"]
            if first <= 0:
                ocr_state["t_hit1"] = now
                ocr_state["pending"] = True
                ctx.log(f"[OCR] 右侧任务栏识别到「完成」（原文={text!r} 置信={score:.3f}），"
                        f"{complete_gap:.1f}s 后复核。", level="debug")
                return False
            if now - first + 1e-6 < complete_gap:
                return False
            ctx.log(f"[OCR] 右侧任务栏连续 2 次识别到「完成」（复核原文={text!r} 置信={score:.3f}）"
                    "→ 判定副本完成，进入收尾。", level="hit")
            ocr_state["t_hit1"] = 0.0
            ocr_state["pending"] = False
            return True

        while not ctx.should_stop():
            if fights >= max_rounds:
                ctx.log(f"已发起 {fights} 场战斗，达最大场数上限({max_rounds})，进入收尾。", level="warn")
                return True
            rect = self._scene_rect(ctx, regions)
            cur = ctx.window.grab_screen(rect) if rect else None
            now = time.time()

            # ① 右侧任务栏「完成」（OCR 连续 2 次确认；识别到即判副本完成、进收尾）
            if _check_complete_by_ocr(cur, rect, now):
                return True
            # 首次认到「完成」进入复核等待(pending)：期间绝不执行任何点击/动作
            # （尤其不能点同帧并存的小闹钟/跳过剧情/进入战斗），等 clear_ocr_gap_sec 后
            # 重抓一帧复核；复核未认到则 _check_complete_by_ocr 已清 pending，恢复正常轮询。
            if ocr_state["pending"]:
                wait = max(0.05, complete_gap - (now - ocr_state["t_check"]))
                self._interruptible_sleep(ctx, wait)
                continue

            # ② 战斗标识：战斗中不做任何动作，等下次轮询。
            #    ⚠ 必须先于「静止画面兜底」判断，且命中即清空静止累计（user 2026-12-11：60侠士战斗中
            #    画面可能长时间接近静止，旧顺序先算静止再判战斗，导致战斗中「静止 20s」被误判结束）。
            #    未点过「进入战斗」就开战（自动开战副本）时切到战斗阶段，让 battle_timeout_sec 兜底；
            #    点进入战斗进入的分支保持原战斗计时（不重开，战斗太久才触发超时收尾）。
            if cur is not None and self.flags.get("battle_flag") is not None:
                if ui_state.is_present(cur, self.flags, "battle_flag", threshold):
                    self._end_prev = None       # 战斗期间不累计静止；战后从新画面重新计
                    self._end_still = 0.0
                    if stage_to != battle_to:
                        stage_at = now
                        stage_to = battle_to
                        clock_cool_until = 0.0
                    self._interruptible_sleep(ctx, self._jitter(poll_sec, ctx))
                    continue

            # ③ 静止画面兜底：副本已结束时回到的静止场景也判结束
            #    （战斗期已在 ② 提前 continue，不会跑到这里；仅非战斗的静止场景才累计）
            if cur is not None and still_sec > 0:
                if self._end_prev is not None:
                    dd = vision.frame_diff(self._end_prev, cur)
                    dt = now - self._end_prev_t
                    self._end_still = (self._end_still + dt) if dd < still_diff else 0.0
                    if self._end_still >= still_sec:
                        # 留证：静止兜底触发时存一张现场截图 + 打印当时帧差，便于核对
                        # 是「任务栏 OCR 没认到完成」还是「副本真的已结束/停在静止场景」。
                        cap = self._save_capture(ctx, cur, "dungeon_still_end") if cur is not None else None
                        ctx.log(f"画面已静止 {self._end_still:.0f}s（当前帧差 {dd:.2f} < 阈值 {still_diff:.1f}；"
                                f"现场截图 {cap}），判定结束。", level="hit")
                        return True
                self._end_prev = cur
                self._end_prev_t = now

            # ④ 跳过剧情：点它（过剧情/上一场打完续战），随后等待窗口重开（可点小闹钟寻路）
            hit = self._match_scene(cur, rect, "skip", threshold)
            if hit is not None and now >= skip_cool_until and not _repeat_blocked("skip", now):
                self.click_after_hit(ctx, hit[0], hit[1])
                ctx.log(f"点「跳过剧情」（{hit[2]:.3f}）。", level="hit")
                _repeat_record("skip", hit[0], hit[1], now)
                stage_at = now
                stage_to = step_to
                clock_cool_until = 0.0
                skip_cool_until = now + 1.0   # 点完给界面一点时间消失，防同一帧连点
                self._interruptible_sleep(ctx, self._jitter(poll_sec, ctx))
                continue

            # ⑤ 进入战斗：点它发起本场，进入战斗等待（等打完由战斗标识/跳过/任务栏完成承接）。
            #    检测先于小闹钟：寻路到位后「进入战斗」与「小闹钟」同帧并存时优先点它，不受小闹钟抢戏
            hit = self._match_scene(cur, rect, "enter", threshold)
            if hit is not None:
                self.click_after_hit(ctx, hit[0], hit[1])
                fights += 1
                ctx.log(f"第 {fights} 场：点「进入战斗」（{hit[2]:.3f}），等它打完…", level="hit")
                stage_at = now
                stage_to = battle_to
                clock_cool_until = 0.0
                self._interruptible_sleep(ctx, self._jitter(poll_sec, ctx))
                continue

            # ⑤b 新版跳过剧情：点它（新版副本的跳过剧情按钮），随后等待窗口重开
            hit = self._match_scene(cur, rect, "skip_new", threshold)
            if hit is not None and now >= skip_cool_until and not _repeat_blocked("skip_new", now):
                self.click_after_hit(ctx, hit[0], hit[1])
                ctx.log(f"点「新版跳过剧情」（{hit[2]:.3f}）。", level="hit")
                _repeat_record("skip_new", hit[0], hit[1], now)
                stage_at = now
                stage_to = step_to
                clock_cool_until = 0.0
                skip_cool_until = now + 1.0   # 点完给界面一点时间消失，防同一帧连点
                self._interruptible_sleep(ctx, self._jitter(poll_sec, ctx))
                continue

            # ⑥ 小闹钟：点它寻路（不在冷却期才点，防寻路动画期间画面里图标未消失被反复重寻路；
            #    寻路后画面几乎没变=没推进，自动把冷却拉长到 8s，避免 3s 一次地空点）
            hit = self._match_scene(cur, rect, "clock", threshold)
            if hit is not None:
                # 小闹钟在屏时先二次确认「进入战斗」（放宽 enter_grace）：两者同屏必须点进入战斗，
                # 不能因为 enter 分数略低于统一阈值（模板小/画面微变）就回落到点小闹钟。
                eh = self._match_scene(cur, rect, "enter", enter_th)
                if eh is not None:
                    self.click_after_hit(ctx, eh[0], eh[1])
                    fights += 1
                    ctx.log(f"第 {fights} 场：点「进入战斗」（{eh[2]:.3f}，小闹钟同屏优先，"
                            f"放宽阈值 {enter_th:.2f}），等它打完…", level="hit")
                    stage_at = now
                    stage_to = battle_to
                    clock_cool_until = 0.0
                    self._interruptible_sleep(ctx, self._jitter(poll_sec, ctx))
                    continue
            if hit is not None and now >= clock_cool_until and not _repeat_blocked("clock", now):
                self.click_after_hit(ctx, hit[0], hit[1])
                ctx.log(f"点「小闹钟」寻路（{hit[2]:.3f}）。", level="hit")
                _repeat_record("clock", hit[0], hit[1], now)
                stage_at = now
                stage_to = step_to
                moved = (clock_prev_frame is None
                         or vision.frame_diff(clock_prev_frame, cur) >= 2.0)
                clock_cool_until = now + (3.0 if moved else 8.0)
                clock_prev_frame = cur
                self._interruptible_sleep(ctx, self._jitter(poll_sec, ctx))
                continue

            # —— 阶段空闲超时兜底：长时间既无动作也无状态变化 → 副本可能卡住或已结束，进收尾 ——
            if now < stage_at + stage_to:
                if now - last_diag >= 15.0:
                    ctx.log(f"等副本推进…（已空闲 {now - stage_at:.0f}/{stage_to:.0f}s）")
                    last_diag = now
                self._interruptible_sleep(ctx, self._jitter(poll_sec, ctx))
                continue

            if self.flags.get("battle_flag") is None and not bl_warned:
                bl_warned = True
                ctx.log("等副本推进超时且未标定共享 battle_flag（自动开战副本用它判战斗是否已开始）。",
                        level="warn")
            ctx.log(f"等副本推进超时({stage_to:.0f}s)（副本可能已结束或战斗卡住），进入收尾。", level="warn")
            return True
        return False

    # ---- 进副本：多命中点「进入」定位（当前副本=同标签区队列里的第几个）----
    def _click_enter_multi(self, ctx, loop, regions, threshold, timeout):
        tpl = self.flags.get(self._enter_key())
        if tpl is None:
            ctx.log("「进入」模板未标定。", level="error")
            return False
        # 当前副本在同标签区里的序号（由刷副本页启动前写入 tasks.dungeon.enter_target）。
        # 是否采用该序号按「本副本所属标签区」判定（见 _enter_zone_cat，侠士=xiashi/普通=common）。
        hub = ctx.task_cfg("dungeon")
        target = hub.get("enter_target") or {}
        pos = int(target.get("pos", 0)) if target.get("cat") == self._enter_zone_cat() else 0
        deadline = time.time() + timeout
        while not ctx.should_stop():
            rect = self._scene_rect(ctx, regions)
            scene = ctx.window.grab_screen(rect) if rect else None
            hits = vision.match_multi(scene, tpl, threshold, template_name=self._enter_key(), task_name=self.name, window_rect=rect, diagnose_on_miss=True) if scene is not None else []
            if hits:
                if pos < len(hits):
                    hx, hy, score = hits[pos]
                    sx, sy = (rect[0] if rect else 0), (rect[1] if rect else 0)
                    self.click_after_hit(ctx, sx + hx, sy + hy)
                    ctx.log(f"点「进入」→ 本标签区第 {pos + 1} 个（共检出 {len(hits)} 个，{score:.3f}）。",
                            level="hit")
                    self._interruptible_sleep(ctx, self._jitter(0.6, ctx))
                    return True
                ctx.log(f"本标签区检出 {len(hits)} 个「进入」，但当前该跑第 {pos + 1} 个，不足，重试…",
                        level="warn")
            if time.time() > deadline:
                return False
            self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
        return False

    # ---- 判断某窗口是否已进入副本内场景（battle_flag 或 clock 任一出现即算；普通/侠士共用）----
    def _in_dungeon_scene(self, wctx, regions, threshold):
        """判断窗口是否已切入副本内场景：battle_flag（战斗标识）或 clock（小闹钟/寻路）任一出现
        即认为已进入副本。用于兜底「点完进入后没弹准备弹窗、直接进本」的情况。
        wctx: 窗口上下文（含 window/mouse/label）；regions/threshold 为副本标定参数。"""
        rect = self._scene_rect(wctx, regions)
        if rect is None:
            return False
        if wctx.window.rect() is None:
            return False
        cur = wctx.window.grab_screen(rect)
        if cur is None:
            return False
        return self._in_dungeon_frame(cur, threshold)

    def _in_dungeon_frame(self, cur, threshold):
        """对已抓到的帧判断是否已进入副本内场景（复用帧，不再二次抓图）。"""
        if cur is None:
            return False
        return (ui_state.is_present(cur, self.flags, "battle_flag", threshold)
                or ui_state.is_present(cur, self.flags, "clock", threshold))

    # ---- 进副本主入口：点「进入」→ 统一轮询（不再区分普通/侠士）----
    def _enter_with_tuoying(self, ctx, assignments, loop, regions, threshold, step_to):
        """点「进入」后，普通/侠士走【同一个轮询】（user 2026-11-15 拍板整合，不再分类型）：
        每个轮询节拍在【队长窗口】依次检测三种互斥信号，命中哪个走哪个——
          ① 进本标识（跳过剧情/小闹钟 任一，见 _entered_signal_hit）→ 判进本成功，交 _run_rounds；
          ② 拓印弹窗（拓印标题）→ 自动临摹+上传，完成后队长重新点「进入」再继续轮询（封顶 tuoying_reenter_max 次）；
          ③ 准备弹窗/队员准备（标了「准备」按钮模板才启用，见 _process_ready_once）→ 轮询各**队员**窗口点「准备」，
             队长弹窗没有准备按钮、绝不等队长；队员也可能直接进本（副本内标志出现即视为就绪）。
        等待超时仅在「选择副本」界面仍在（点击没生效）或侠士队员未就绪时回队长重点「进入」；
        若点击后界面已关闭，则延长等待进本（enter_dialog_gone_wait_sec），不再盲搜「进入」后中止。
        返回 True=进本成功（或界面已关闭按已进本交副本内轮询）；False=中止（点不进/拓印失败/重试用尽）。"""
        retries = max(1, int(loop.get("enter_retry_max", 3)))
        retry_pause = loop.get("enter_retry_pause", 1.2)
        clicked_once = False
        for attempt in range(1, retries + 1):
            if ctx.should_stop():
                return False
            clicked = self._click_enter_multi(ctx, loop, regions, threshold, step_to)
            if not clicked:
                if clicked_once:
                    # 之前已经点过「进入」：现在找不到按钮，多半是选择副本界面已关闭（已进本/加载中），
                    # 不再按「未点到」直接中止，交给进本等待确认。
                    ctx.log(f"{self.title}未再识别到「进入」（选择副本界面可能已关闭），继续等待进本确认…",
                            level="warn")
                else:
                    ctx.log(f"{self.title}「进入」未点到（第 {attempt} 次），中止。", level="error")
                    return False
            else:
                clicked_once = True
                self._interruptible_sleep(ctx, self._jitter(0.6, ctx))

            outcome = self._await_entered_unified(ctx, assignments, loop, regions, threshold, step_to)
            if outcome == "ok":
                return True
            if outcome == "abort":
                return False
            # "retry"：本轮等待窗内未确认进本（选择副本界面仍在/侠士队员未就绪）→ 回队长重点「进入」
            ctx.log(f"点「进入」后未确认已进本（第 {attempt} 次），返回队长重新点「进入」…", level="warn")
            self._focus(ctx)
            self._interruptible_sleep(ctx, self._jitter(retry_pause, ctx))
        ctx.log(f"{self.title}多次点「进入」仍未进本（可能被拓印/弹窗拦截且模板未标定，"
                "或准备确认后未验到进本），中止。", level="error")
        return False

    def _selection_dialog_visible(self, cur, threshold):
        """当前画面里是否还看得到「选择副本」界面的「进入」按钮（True/False/None=无法判断）。

        点完「进入」后对话框会关闭：据此区分「点击没生效（界面仍在）」与
        「点击已生效、正在加载/已进本（界面已关闭）」。"""
        tpl = self.flags.get(self._enter_key()) if self.flags else None
        if cur is None or tpl is None:
            return None
        return vision.match(cur, tpl, threshold) is not None

    def _popup_guard_state(self, ctx):
        """返回 (弹窗守卫总开关是否开, popup_close 模板是否可用)。"""
        cfg = (getattr(ctx, "cfg", None) or {})
        pg = cfg.get("popup_guard") or {}
        enabled = bool(pg.get("enabled", True))
        shared = ((cfg.get("tasks") or {}).get("shared") or {})
        path = (shared.get("templates") or {}).get("popup_close")
        ok = False
        if path:
            try:
                ok = vision.load_template(path) is not None
            except Exception:
                ok = False
        return enabled, ok

    def _warn_popup_guard_if_unavailable(self, ctx):
        """进本等待开始时提示一次：守卫开着但没标 popup_close，弹窗遮挡时无法自动关闭。"""
        if getattr(self, "_popup_guard_warned", False):
            return
        enabled, ok = self._popup_guard_state(ctx)
        if enabled and not ok:
            self._popup_guard_warned = True
            ctx.log("弹窗守卫未生效：未标定或找不到「弹窗关闭按钮(popup_close)」模板，"
                    "进本期间若有弹窗遮挡将无法自动关闭。", level="warn")

    def _entry_wait_state_text(self, ctx, dialog_visible):
        """进本等待超时时的现场状态文本（写进日志便于核对是加载慢还是弹窗挡）。"""
        pg_enabled, pc_ok = self._popup_guard_state(ctx)
        try:
            fg = bool(ctx.window.is_foreground())
        except Exception:
            fg = False
        if dialog_visible is True:
            dialog_txt = "仍在"
        elif dialog_visible is False:
            dialog_txt = "已关闭"
        else:
            dialog_txt = "未知"
        return (f"选择副本界面={dialog_txt}，弹窗守卫={'开' if pg_enabled else '关'}，"
                f"popup_close={'可用' if pc_ok else '未标定/缺失'}，"
                f"队长窗口前台={'是' if fg else '否'}，"
                f"拓印挂起={'是' if getattr(self, '_trace_active', False) else '否'}")

    def _save_entry_timeout_capture(self, ctx, fallback_scene):
        """进本等待超时留证：保存整窗截图（路径由 _save_capture 按日期目录打印）。"""
        scene = None
        try:
            rect = ctx.window.rect()
            if rect is not None:
                scene = ctx.window.grab_screen(rect)
        except Exception:
            scene = None
        if scene is None:
            scene = fallback_scene
        if scene is None:
            return None
        return self._save_capture(ctx, scene, "dungeon_enter_timeout")

    # ---- 统一轮询：进本标识 / 拓印弹窗 / 准备弹窗 三信号，普通侠士共用 ----
    def _await_entered_unified(self, ctx, assignments, loop, regions, threshold, step_to):
        """点完「进入」后的单一等待循环（无 cat 分叉）。返回 "ok"/"retry"/"abort"，语义见
        _enter_with_tuoying。拓印重进在本循环内消化（封顶 tuoying_reenter_max 次）；准备按钮模板
        未标定时不做队员轮询（普通本默认如此，避免无谓切前台），只盯进本标识与拓印。

        超时区分：选择副本界面的「进入」仍在 → retry（让队长重点）；界面已关闭 → 延长等待
        enter_dialog_gone_wait_sec（加载慢/弹窗遮挡），等满仍无标识则存现场截图并按已进本返回 ok，
        交给副本内轮询继续，不再去搜 30s「进入」后中止。"""
        self._warn_popup_guard_if_unavailable(ctx)
        ready_tpl = self.flags.get("ready")
        ready_tpls = self._ready_templates() if ready_tpl is not None else []
        # 等待窗：标了「准备」按钮（侠士）用 confirm_sec（原队员准备总超时）；否则用 enter_check_sec（普通进本校验窗）
        if ready_tpl is not None:
            wait_sec = float(loop.get("confirm_sec", 40))
        else:
            wait_sec = float(loop.get("enter_check_sec", 10.0))
        dialog_gone_wait = max(0.0, float(loop.get("enter_dialog_gone_wait_sec", 30.0)))
        start_t = time.time()
        deadline = start_t + wait_sec
        tick = 0.4
        tuo_reenter_max = max(1, int(loop.get("tuoying_reenter_max", 3)))
        tuo_reenters = 0
        members = [(w, r) for (w, r) in assignments if r != TeamFormation.ROLE_CAPTAIN]
        tuo_title = self._tuo_assets(ctx)["title"]
        ready_logged = False
        dialog_gone = False
        dialog_visible = None
        extended = False
        ready_diags = {}                 # 队员准备匹配的失败诊断（只在内存，超时才落盘）
        last_captain_scan = 0.0
        cur = None

        while not ctx.should_stop():
            now = time.time()
            # 等队员准备期间：先处理队员窗口（识别走不遮挡的后台抓图，命中后才切前台点击），
            # 不再每轮先切回队长抓图；队长窗口降频扫描，队员全部就绪后恢复每轮必扫。
            if ready_tpls and members:
                members = self._process_ready_once(ctx, members, regions, threshold,
                                                   miss_diags=ready_diags)
                if not members:
                    # 队员全部就绪/已进本：剩下只等队长窗口的进本标识（下一拍 ① 承接）
                    self._focus(ctx)
                    last_captain_scan = 0.0

            scan_captain = (not (ready_tpls and members)) or \
                           (now - last_captain_scan >= READY_CAPTAIN_SCAN_SEC)
            if scan_captain:
                last_captain_scan = now
                # 始终在队长窗口检测（队员准备点击会短暂切前台，队员全部就绪后由上面 _focus 回队长）
                if not ctx.window.is_foreground():
                    ctx.window.activate()
                scene_rect = self._scene_rect(ctx, regions)
                cur = ctx.window.grab_screen(scene_rect) if scene_rect else None

                # ① 进本标识优先：跳过剧情/小闹钟 任一出现即判进本成功
                hit = self._entered_signal_hit(cur, scene_rect, threshold)
                if hit is not None:
                    key, score = hit
                    ctx.log(f"已进本（识别到「{self._ENTERED_LABELS[key]}」，{score:.3f}）。", level="hit")
                    return "ok"

                # ② 拓印弹窗：自动临摹+上传 → 队长重新点「进入」→ 重置等待窗继续轮询
                if tuo_title is not None and cur is not None and vision.match(cur, tuo_title, threshold) is not None:
                    ctx.log("检测到「拓印」临摹界面，自动临摹后重新点「进入」…", level="hit")
                    if not self._handle_tuoying(ctx, regions, threshold):
                        return "abort"
                    tuo_reenters += 1
                    if tuo_reenters > tuo_reenter_max:
                        ctx.log("拓印重进次数超限（仍反复弹窗），中止。", level="error")
                        return "abort"
                    self._focus(ctx)
                    if not self._click_enter_multi(ctx, loop, regions, threshold, step_to):
                        ctx.log("拓印临摹完成后重新点「进入」失败，中止。", level="error")
                        return "abort"
                    ctx.log("拓印临摹完成，队长重新点「进入」…", level="info")
                    self._interruptible_sleep(ctx, self._jitter(0.6, ctx))
                    start_t = time.time()
                    deadline = start_t + wait_sec
                    dialog_gone = False
                    dialog_visible = None
                    extended = False
                    ready_diags.clear()
                    continue

                # ③ 准备弹窗标志：可选 ready_popup 仅作提示信号（队员点准备在循环开头已处理）
                if ready_tpl is not None and members:
                    rp = self.flags.get("ready_popup")
                    if not ready_logged and rp is not None and cur is not None \
                            and vision.match(cur, rp, threshold) is not None:
                        ready_logged = True
                        ctx.log("队长窗口弹出准备弹窗，开始轮询各队员点「准备」（队长无准备按钮、不等待队长）。",
                                level="info")

                # 选择副本界面状态：点完「进入」后该界面会关闭，用来区分「点击没生效」与「已生效/加载中」
                dialog_visible = self._selection_dialog_visible(cur, threshold)
                if dialog_visible is False and not dialog_gone:
                    dialog_gone = True
                    ctx.log("「选择副本」界面已关闭，点击已生效，继续等待进本标识…", level="info")
                elif dialog_visible is True and dialog_gone:
                    ctx.log("「选择副本」界面重新出现，判定尚未进本，返回队长重新点「进入」。", level="warn")
                    return "retry"

            now = time.time()
            if now > deadline:
                if ready_tpl is not None and members:
                    # 轮询期间失败只留内存，超时才落盘一张诊断图
                    for w, role in members:
                        d = ready_diags.get((id(w), role))
                        if d is not None:
                            d.flush()
                    names = "、".join(w.label for w, _ in members)
                    ctx.log(f"等「准备/进本」超时 {wait_sec:.0f}s，仍未就绪：{names} → "
                            "交回队长重新点「进入」。", level="warn")
                    return "retry"
                if not dialog_gone:
                    vis_txt = "仍在" if dialog_visible is True else "状态未知"
                    ctx.log(f"点「进入」后 {wait_sec:.0f}s 内未见进本标识（选择副本界面{vis_txt}），"
                            "返回队长重新点「进入」。", level="warn")
                    return "retry"
                if not extended and dialog_gone_wait > 0:
                    extended = True
                    deadline = now + dialog_gone_wait
                    ctx.log(f"点「进入」后 {wait_sec:.0f}s 内未见进本标识，但「选择副本」界面已关闭"
                            f"（已进本/加载中），继续等待进本最多 {dialog_gone_wait:.0f}s…", level="warn")
                else:
                    total = max(0.0, now - start_t)
                    state_txt = self._entry_wait_state_text(ctx, dialog_visible)
                    self._save_entry_timeout_capture(ctx, cur)
                    ctx.log(f"点「进入」后累计 {total:.0f}s 未见进本标识，但「选择副本」界面已关闭"
                            f"（可能加载慢或被弹窗遮挡）；{state_txt}；按已进本继续副本内轮询。",
                            level="warn")
                    return "ok"
            tick_sec = READY_POLL_SEC if (ready_tpls and members) else tick
            self._interruptible_sleep(ctx, self._jitter(tick_sec, ctx))
        return "abort"

    _ENTERED_LABELS = {"skip": "跳过剧情", "clock": "小闹钟"}

    def _entered_signal_hit(self, cur, scene_rect, threshold):
        """进本标识检测：跳过剧情/小闹钟 任一命中即返回 (key, score)，否则 None。"""
        if cur is None:
            return None
        for key in ("skip", "clock"):
            m = self._match_scene(cur, scene_rect, key, threshold)
            if m is not None:
                return key, m[2]
        return None

    def _ready_templates(self):
        """队员准备按钮模板列表 [(key, tpl)]：ready 必标，ready_alt1/alt2 为可选动效帧模板。"""
        flags = self.flags or {}
        out = []
        for key in ("ready",) + tuple(READY_ALT_TPL_KEYS):
            tpl = flags.get(key)
            if tpl is not None:
                out.append((key, tpl))
        return out

    def _match_ready(self, cur, tpls, threshold, rect, diag=None):
        """在帧里找准备按钮：所有准备模板任一命中即返回 (cx, cy, score)；失败只记入 diag（不落盘）。"""
        if cur is None:
            return None
        for key, tpl in tpls:
            hit = vision.match(cur, tpl, threshold, template_name=key, task_name=self.name,
                               window_rect=rect, miss_diag=diag)
            if hit is not None:
                if diag is not None:
                    diag.mark_hit()
                return hit
        return None

    def _process_ready_once(self, ctx, members, regions, threshold, miss_diags=None):
        """一个轮询节拍内对各【队员】窗口做一次准备处理（非阻塞、不点队长）：
          · 先认「准备」按钮（ready + 可选动效帧模板；未命中但分数接近阈值时隔一小会儿再抓一帧重认）；
          · 命中 → 切该队员窗口到前台、用该队员自己的鼠标快速点掉，移出等待；
          · 未命中 → 复用同一帧判断是否已直接进本（副本内标志），是则移出等待；
          · 窗口已没了 → 视为就绪，移出等待。
        识别阶段不再预先切前台（不遮挡时 grab_screen 后台直接抓），只有真要点击才切窗，省掉每个
        队员的切窗等待；失败诊断只在内存累积（miss_diags），由调用方超时时才落盘。
        返回仍未就绪的成员列表。成员窗口对象/矩形自成一套（避免 _occluded 误判，user 2026-10-09）。"""
        tpls = self._ready_templates()
        if not tpls:
            return list(members)
        remaining = list(members)
        for wctx, role in list(remaining):
            dkey = (id(wctx), role)
            if wctx.window.rect() is None:
                remaining.remove((wctx, role))
                if miss_diags is not None:
                    miss_diags.pop(dkey, None)
                continue
            rect = self._scene_rect(wctx, regions)
            if rect is None:
                continue
            diag = None
            if miss_diags is not None:
                diag = miss_diags.get(dkey)
                if diag is None:
                    diag = vision.MissDiagnostic(self.name, "ready", threshold, rect)
                    miss_diags[dkey] = diag
            cur = wctx.window.grab_screen(rect)
            hit = self._match_ready(cur, tpls, threshold, rect, diag)
            if hit is None and cur is not None and self._in_dungeon_frame(cur, threshold):
                wctx.log(f"（{wctx.label}）已直接进入副本（跳过准备弹窗），无需点准备。", level="info")
                remaining.remove((wctx, role))
                if miss_diags is not None:
                    miss_diags.pop(dkey, None)
                continue
            # 动效兜底：本帧没认出但最佳分数接近阈值（按钮在、只是动画相位不同）→ 短间隔再抓一帧重认
            near = (diag is not None
                    and float(getattr(diag, "best_score", -1.0)) >= float(threshold) - READY_BURST_NEAR_MISS)
            got = 0
            while hit is None and cur is not None and near and got < READY_BURST_FRAMES - 1:
                got += 1
                time.sleep(READY_BURST_GAP)
                cur2 = wctx.window.grab_screen(rect)
                if cur2 is None:
                    break
                hit = self._match_ready(cur2, tpls, threshold, rect, diag)
                if hit is None and self._in_dungeon_frame(cur2, threshold):
                    wctx.log(f"（{wctx.label}）已直接进入副本（跳过准备弹窗），无需点准备。", level="info")
                    remaining.remove((wctx, role))
                    if miss_diags is not None:
                        miss_diags.pop(dkey, None)
                    break
            if hit is None:
                continue
            # 真要点击才切前台（多开窗口被遮挡/非前台时点击会被吞）
            if not wctx.window.is_foreground():
                if not wctx.window.activate():
                    continue
            sx, sy = rect[0], rect[1]
            self.click_after_hit(ctx, sx + hit[0], sy + hit[1], mouse=wctx.mouse,
                                 speed=READY_CLICK_SPEED)
            wctx.log(f"（{wctx.label}）已点准备。", level="hit")
            remaining.remove((wctx, role))
            if miss_diags is not None:
                miss_diags.pop(dkey, None)
        return remaining

    # ---- 开活动 → 找本副本卡片 → 点「参加」----
    def _open_and_join(self, ctx, loop, regions, threshold):
        self._focus(ctx)
        if not ctx.send_hotkey("open_activity"):
            ctx.log("打不开活动界面（open_activity 未配置），中止。", level="error")
            return False
        ctx.log("已打开活动，翻找副本卡片…")
        # 先确认「活动」界面真的弹好了再翻卡片（_wait_activity_ui 内部按标定/未标定等待并打日志）。
        self._wait_activity_ui(ctx, threshold, loop.get("activity_ui_wait_sec", 3.0))
        # 点击「日常活动」标签页（未标定/匹配失败静默跳过）
        self._click_daily_activity_tab(ctx, threshold)
        list_region = regions.get("activity_list")
        # 找「参加」的微滚计数/告警标志（开活动→参加一次性发起、不复用轮转 record，局部状态即可）
        rec = {"_join_warned": False, "_nudges": 0, "_low_warned": False, "_fb_warned": False,
               "_done_seen": None}
        # 找出卡片的模板优先级（类型专属，见 _entry_card_keys）：侠士本=侠士卡优先、普通卡兜底；
        # 普通本只用普通卡。probe 里按优先级取本屏第一个有达标候选的模板，但同一模板可能
        # 同屏命中多张卡，不能只认分数最高的那张（详见 probe 内逐张核对逻辑）。
        card_keys = self._entry_card_keys()
        # 找副本卡片直接用全局识别阈值（原「卡片专属阈值 card_match_threshold」已并入全局阈值）。
        card_cut = threshold
        card_size = self._activity_card_size(ctx)
        # 活动列表区域标定上缘可能切进第一行卡片（标题顶部被裁），导致首行卡片模板分数偏低；
        # 低分候选时向上多抓这么一点再认一次（只在低分候选时触发，不影响正常滚动帧差）。
        top_pad = max(12, int(round(card_size[1] * 0.30))) if card_size is not None else 24

        def grab_rect():
            rect = (ctx.window.region_to_screen_rect(list_region)
                    if list_region else ctx.window.rect())
            return rect

        def probe(scene, rect):
            # 卡片模板优先级：侠士本=侠士卡优先、普通卡兜底（两者「参加」后寻路到同一 NPC，进本后再按
            # 侠士区标签页+第 N 个「进入」选对副本）；普通本只用普通卡。逐级找第一个有候选达到
            # card_cut 的模板，取其本屏全部候选（下面逐张核对，不直接取 cands[0]）。
            seek = 0.55  # 低门槛捞本屏所有候选，区分「没卡在屏」与「有卡但分数不足」

            def pick_cards(sc):
                best = None   # (key, tpl, sorted_cands)
                meta = None   # (最高分, key)：仅当全没达到 card_cut 时用于告警
                for k in card_keys:
                    tpl = self.flags.get(k)
                    if tpl is None:
                        continue
                    cands = vision.match_multi(sc, tpl, seek) if sc is not None else []
                    if not cands:
                        continue
                    cands.sort(key=lambda h: h[2], reverse=True)
                    if cands[0][2] >= card_cut:
                        # 只保留达到识别阈值的候选：seek 低门槛只是用来区分「没卡」与「分数不足」，
                        # 共享模板在活动列表里可能对其它任务卡（如秘境降妖）产生 0.55~0.9 的弱命中；
                        # 若把这类弱候选也拿去找「参加」，会误点其它任务卡，必须按 card_cut 过滤。
                        best = (k, tpl, [h for h in cands if h[2] >= card_cut])
                        break
                    if meta is None or cands[0][2] > meta[0]:
                        meta = (cands[0][2], k)
                return best, meta

            best_pick, meta = pick_cards(scene)
            if best_pick is None and meta is not None:
                # 首行卡片可能被活动列表区域上缘裁掉顶部导致分数略低（如 0.777）；
                # 向上扩展 top_pad 再抓一帧重认，拿到达标候选就按扩展帧坐标继续。
                try:
                    win_rect = ctx.window.rect()
                except Exception:
                    win_rect = None
                ext_top = rect[1] - top_pad
                if win_rect is not None:
                    ext_top = max(int(win_rect[1]), ext_top)
                if ext_top < rect[1]:
                    ext_rect = [rect[0], ext_top, rect[2], rect[3] + (rect[1] - ext_top)]
                    ext_scene = None
                    try:
                        ext_scene = ctx.window.grab_screen(ext_rect)
                    except Exception:
                        ext_scene = None
                    if (ext_scene is not None and getattr(ext_scene, "shape", None) is not None
                            and int(ext_scene.shape[0]) == int(ext_rect[3])
                            and int(ext_scene.shape[1]) == int(ext_rect[2])):
                        best2, meta2 = pick_cards(ext_scene)
                        if best2 is not None:
                            scene, rect = ext_scene, ext_rect
                            best_pick, meta = best2, meta2
            if best_pick is None:
                if meta is not None:
                    # 本屏有候选但不够专属（镜像卡）——宁可滚动别处找，也不认成副本卡
                    if not rec["_low_warned"]:
                        rec["_low_warned"] = True
                        ctx.log(
                            f"卡片候选分数不足（{meta[0]:.3f} < 识别阈值 {card_cut:.2f}），"
                            "判定为镜像卡不敢认，继续滚动另找；如反复出现，请重新圈选副本卡上更独特的部分、"
                            "或到「设置」页把「识别阈值（全局）」调小。", level="warn")
                    return scan.SCROLL, None
                # 主卡没候选（侠士卡不在/没标定、普通卡也不在）——滚动
                rec["_join_warned"] = False
                rec["_nudges"] = 0
                rec["_low_warned"] = False
                return scan.SCROLL, None
            key, tpl, cands = best_pick
            if key != card_keys[0] and not rec["_fb_warned"]:
                rec["_fb_warned"] = True
                ctx.log("侠士卡未识别到，用「普通副本卡」兜底（两者参加后寻路到同一 NPC，进本会自动选侠士区对应副本）。",
                        level="warn")
            rec["_low_warned"] = False
            # 同一张共享模板可能同屏命中同标签区的多张副本卡（如普通副本1/2 的标题都含「普通」，
            # 且都标成 entry_common）。不能按分数取 cands[0] 后直接判「完成」——已完成的副本1
            # 分数可能更高，会把它的「完成」当成目标副本2的完成。改为逐张核对：
            #   ① 先在所有候选卡各自所在列/行带里找「参加」；任一有就点它（参加后选择副本面板
            #      仍按 enter_target.pos 选目标副本，点哪张同标签卡的参加不影响进哪个本）；
            #   ② 都没有「参加」且卡片贴边时先微滚露全，再逐张找「完成」；
            #   ③ 见到「完成」也不立刻下结论——继续向下翻找其它同模板卡，整段翻完都没有带
            #      「参加」的，才以「完成」判定（防先翻到已完成的兄弟卡就跳过未完成的目标）；
            #   ④ 同屏若还有既无「参加」也无「完成」的候选卡，先原地告警重试，不跳过它。
            for (cx, cy, s) in cands:
                entry_xy = (rect[0] + cx, rect[1] + cy)
                join = self._find_join_on_row(ctx, list_region, entry_xy, threshold, loop)
                if join is not None:
                    rec["_nudges"] = 0
                    rec["_join_warned"] = False
                    rec["_done_seen"] = None
                    self.click_after_hit(ctx, join[0], join[1])
                    ctx.log(
                        f"找到副本卡片（{s:.3f}）→ 点「参加」（{join[2]:.3f}）"
                        f"，靶点屏内坐标：卡片=({cx},{cy})，「参加」=({join[0] - rect[0]},{join[1] - rect[1]})。",
                        level="hit")
                    return scan.ACCEPT, join
            clip_dirn = None
            for (cx, cy, s) in cands:
                entry_xy = (rect[0] + cx, rect[1] + cy)
                dirn = self._join_clip_dir(ctx, list_region, entry_xy, tpl)
                if dirn is not None:
                    clip_dirn = dirn
                    break
            if clip_dirn is not None and rec.setdefault("_nudges", 0) < loop.get("nudge_max", 4):
                rec["_nudges"] += 1
                self._nudge_list(ctx, list_region, clip_dirn, loop)
                return scan.STAY, None
            if clip_dirn is None:
                rec["_nudges"] = 0
            done_seen = None
            unknown = None
            for (cx, cy, s) in cands:
                entry_xy = (rect[0] + cx, rect[1] + cy)
                done = self._find_done_on_row(ctx, list_region, entry_xy, threshold, loop, entry_tpl=tpl)
                if done is not None:
                    if done_seen is None or s > done_seen[0]:
                        done_seen = (s, cx, cy, done[2])
                elif unknown is None:
                    # 既无「参加」也无「完成」的候选卡：同屏若还见到别的已完成卡也不能跳过它
                    unknown = (cx, cy, s)
            if unknown is None and done_seen is not None:
                rec["_done_seen"] = done_seen
                rec["_nudges"] = 0
                rec["_join_warned"] = False
                return scan.SCROLL, None
            if unknown is not None:
                hx, hy, _hs = unknown
            else:
                hx, hy, _hs = cands[0]
            self._capture_join_unknown(ctx, list_region, (rect[0] + hx, rect[1] + hy), loop)
            if not rec["_join_warned"]:
                rec["_join_warned"] = True
                if done_seen is not None:
                    ctx.log("同屏既有「完成」卡、又有卡片未识别到「参加/完成」（已自动微滚补全；"
                            "OCR 识别「参加」失败请看日志/留证截图，完成标识检查公共标定 join_done 模板与阈值），"
                            "原地重试，不直接判完成。",
                            level="warn")
                else:
                    ctx.log("认出卡片但「参加」按钮一直没识别到（已自动微滚补全；OCR 识别「参加」失败请看日志/留证截图），原地重试。", level="warn")
            return scan.STAY, None

        res = scan.scroll_search(
            grab_rect=grab_rect, probe=probe, mouse=ctx.mouse,
            grab_fn=ctx.window.grab_screen,
            should_stop=ctx.should_stop,
            sleep=lambda s: self._interruptible_sleep(ctx, self._jitter(s, ctx)),
            scroll_step=self._activity_scroll_step(ctx, list_region, loop),
            max_tries=max(1, loop.get("scroll_max_tries", 8)),
            settle_sec=loop.get("scroll_settle_sec", 0.35),
            reset_to_top=loop.get("scroll_reset_top", True),
            end_diff=loop.get("scroll_end_diff", 2.0),
            reset_max=loop.get("scroll_reset_max", 20),
            log=ctx.log, label="活动列表")
        if res.found:
            self._interruptible_sleep(ctx, self._jitter(0.5, ctx))
            return True
        if res.stopped:
            return False
        done_seen = rec.get("_done_seen")
        if done_seen is not None:
            s, cx, cy, done_s = done_seen
            ctx.log(f"找到副本卡片（{s:.3f}）且识别到「完成」标识（{done_s:.3f}），"
                    f"整段活动列表未再找到带「参加」的同模板副本卡 → 判定本号该副本已完成。",
                    level="hit")
            return False
        ctx.log("翻找副本卡片多次未果，中止。", level="error")
        return False

    # ------------------------------------------------------------------
    # 识别/点击工具（与蹈海去同构）
    # ------------------------------------------------------------------
    def _click_when(self, ctx, flag_key, label, regions, threshold, timeout):
        deadline = time.time() + timeout
        last_diag = 0.0
        while not ctx.should_stop():
            scene_rect = self._scene_rect(ctx, regions)
            cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
            hit = self._match_scene(cur, scene_rect, flag_key, threshold)
            if hit is not None:
                self.click_after_hit(ctx, hit[0], hit[1])
                ctx.log(f"点「{label}」（{hit[2]:.3f}）。", level="hit")
                self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
                return True
            now = time.time()
            if now > deadline:
                return False
            if now - last_diag >= 15.0:
                ctx.log(f"等「{label}」…（已 {now - (deadline - timeout):.0f}/{timeout:.0f}s）")
                last_diag = now
            self._interruptible_sleep(ctx, self._jitter(0.5, ctx))
        return False

    def _click_scene_center(self, ctx, regions):
        rect = self._scene_rect(ctx, regions)
        if rect is None:
            return
        cx, cy = rect[0] + rect[2] // 2, rect[1] + rect[3] // 2
        self.click_after_hit(ctx, cx, cy)
        ctx.log("再点一下屏幕（推进收尾）。")

    def _dry_run_selfcheck(self, ctx, assignments, regions, threshold):
        cap_keys = [(k, label) for (k, label, _d, *_x) in DUNGEON_CALIBRATION["templates"]]
        multi = ctx.cfg.get("targets", {}).get("multi", False)
        switch_delay = ctx.cfg.get("targets", {}).get("switch_delay_sec", 0.15)
        while not ctx.should_stop():
            for wctx, role in assignments:
                if ctx.should_stop():
                    break
                if wctx.window.rect() is None:
                    continue
                if multi:
                    wctx.window.activate()
                scene = self._grab_scene(wctx, regions)
                found = []
                if role == TeamFormation.ROLE_CAPTAIN:
                    for key, label in cap_keys:
                        tpl = self.flags.get(key)
                        if tpl is None or scene is None:
                            continue
                        hit = vision.match(scene, tpl, threshold)
                        if hit is not None:
                            found.append(f"{label}({hit[2]:.2f})")
                if found:
                    wctx.log("识别到：" + "、".join(found), level="hit")
                else:
                    role_txt = "队长" if role == TeamFormation.ROLE_CAPTAIN else "队员"
                    wctx.log(f"[{role_txt}] 当前屏幕未识别到副本标志（请切到对应界面再看）。")
                if multi and len(assignments) > 1:
                    self._interruptible_sleep(ctx, self._jitter(switch_delay, ctx))
            self._interruptible_sleep(ctx, self._jitter(1.5, ctx))

    def _focus(self, ctx):
        try:
            ctx.window.activate()
        except Exception:
            pass

    def _load_flags(self, tc, ctx):
        """读副本共用模板（tasks.dungeon.templates；task_config 已叠加共享 battle_flag/clock）。
        拓印资产（title/upload/todo + area）不在本表——由 core.tuoying_flow.TuoyingFlow 运行时
        直接读 tasks.tuoying（「工具」页标定），所有副本/宝图共用同一份。"""
        templates = tc.get("templates", {}) or {}
        return {k: vision.load_template(templates.get(k)) if templates.get(k) else None for k in SHARED_TPL_KEYS}

    def _scene_rect(self, ctx, regions):
        region = regions.get("scene")
        return ctx.window.region_to_screen_rect(region) if region else ctx.window.rect()

    def _grab_scene(self, ctx, regions):
        rect = self._scene_rect(ctx, regions)
        return ctx.window.grab_screen(rect) if rect else None

    def _match_scene(self, cur, scene_rect, flag_key, threshold):
        tpl = self.flags.get(flag_key)
        if cur is None or tpl is None or scene_rect is None:
            return None
        m = vision.match(cur, tpl, threshold, template_name=flag_key, task_name=self.name, window_rect=scene_rect, diagnose_on_miss=True)
        if m is None:
            return None
        return (scene_rect[0] + m[0], scene_rect[1] + m[1], m[2])


class XiashiDungeonTask(DungeonBaseTask):
    """侠士副本中间基类（**不加 @register**，不会被 dungeon_tasks 当成第 6 个副本；
    两个具体侠士副本 dt_60_xiashi/dt_70_xiashi 继承本类并各自注册）。

    普通/侠士副本共用 DungeonBaseTask 的同一条主骨架（找卡参加 → 选择副本 → 点进入 →
    统一轮询进本 → 副本内轮询 → 收尾）。点完「进入」后的处置已【完全统一】进
    DungeonBaseTask._await_entered_unified（进本标识/拓印/准备三信号一个循环，不再分类型），
    本类只剩侠士在**进副本前/标定**上的差异，全部以覆盖钩子表达、主流程无 cat 判断：
      ① 进副本前先点「侠士区」标签页（覆盖 _click_enter_multi 前置 _switch_to_xiashi_tab）；
      ② 标定收紧：xiashi_tab/ready 对侠士必标，卡片允许侠士卡/普通卡二选一；进本标签区=xiashi。
    队员「准备」轮询逻辑在统一循环里经 _process_ready_once 完成（ready 模板标了才启用；
    队长弹窗无「准备」按钮、绝不当等待对象）。"""

    cat = "xiashi"

    # -- 类型专属钩子覆盖（普通默认实现见 DungeonBaseTask）--
    @classmethod
    def _need_xiashi_tab(cls):
        return True

    def _enter_zone_cat(self):
        return "xiashi"

    @classmethod
    def _extra_optional_template_keys(cls):
        # 侠士区标签页、侠士准备按钮都是侠士必备，不放宽。
        return set()

    @classmethod
    def _card_template_problems(cls, templates):
        # entry_common 是侠士卡缺失时的兜底卡，二者至少要标定一张。
        if not (templates.get("entry_common") or templates.get("entry_xiashi")):
            return ["副本卡片模板缺失 —— 请至少标定『普通副本卡片』或『侠士副本卡片』之一"]
        return []

    @classmethod
    def _entry_card_keys(cls):
        # 侠士卡优先、普通卡兜底（两者参加后寻路到同一 NPC，进本再按侠士区+第 N 个进入选对副本）。
        return ["entry_xiashi", "entry_common"]

    # -- 进副本：先切「侠士区」标签页，再走通用的多命中点「进入」--
    def _click_enter_multi(self, ctx, loop, regions, threshold, timeout):
        if not self._switch_to_xiashi_tab(ctx, regions, threshold, timeout):
            ctx.log("切「侠士区」标签页失败（xiashi_tab 未标定/未识别）。", level="error")
            return False
        return super()._click_enter_multi(ctx, loop, regions, threshold, timeout)

    def _switch_to_xiashi_tab(self, ctx, regions, threshold, timeout):
        tpl = self.flags.get("xiashi_tab")
        if tpl is None:
            ctx.log("「侠士区」标签页模板未标定。", level="error")
            return False
        deadline = time.time() + timeout
        while not ctx.should_stop():
            scene_rect = self._scene_rect(ctx, regions)
            cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
            hit = self._match_scene(cur, scene_rect, "xiashi_tab", threshold)
            if hit is not None:
                self.click_after_hit(ctx, hit[0], hit[1])
                ctx.log(f"点到「侠士区」标签页（{hit[2]:.3f}），切到侠士区。", level="hit")
                self._interruptible_sleep(ctx, self._jitter(0.6, ctx))
                return True
            if time.time() > deadline:
                return False
            self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
        return False

