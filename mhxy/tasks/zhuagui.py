# -*- coding: utf-8 -*-
"""
抓鬼任务（多人·组队后可选择是否自动组队，队长跑 N 轮抓鬼循环）。

用户口述的真实流程（队长视角，每轮跑一遍）：
  开活动 → 点「抓鬼」卡片右侧「参加」→ 角色自动寻路到 NPC
  → 等「领取抓鬼任务」出现并点击（点完【可能弹提醒弹窗】→点「取消」关掉再继续）
  → 点任务条目标签（自动寻路到鬼的位置）→ 领完自动进战斗 → 自动战斗打完
  → 战斗结束弹「是否继续」→ 点「确定」（自动寻路到任务 NPC）
   → 再等「领取抓鬼任务」→ 点它 → 点任务条目 → 战斗 …… 循环
   → 直到 领满 loop.max_rounds 轮（轮回数=领任务次数，默认 2）→ 收尾：最后一轮战斗打完的
     「是否继续」弹窗改点「取消」（gg_finish_cancel）结束抓鬼任务，不再点「确定」→ 结束。
   （收尾轮数可调：loop.finish_cancel_rounds=None/空=跑满后点取消；正整数=提前到这轮结束后点；0=不点取消保持旧行为。）

「是否继续」弹窗用抓鬼页标定的【弹窗标识】gg_continue_popup 判定本轮结束（必标）；认出后按轮数决定
点「确定」开始下一轮 / 点「取消」收尾。极端情况下未标该标识（旧配置/绕过 preflight）则退回以公共
「确定」按钮 gg_next 出现判本轮结束，但会排除「补充双倍点」弹窗的确定按钮。

脱战后补充（user 2026-12-03）：每场战斗结束（battle_flag 消失）后轮询【所有号】的窗口一次：
  · 「补充双倍点」弹窗（抓鬼页私有标定 double_point_popup）→ 点公共「确定」(gg_next)；
  · 「补充红/蓝」弹窗 → 走 base._handle_hpmp_purchase 的补充流程（确定→购买→关商城→开背包双击药水→关背包）。

一轮领一次任务可能【连打 n 场战斗，全部打完才弹一次「是否继续」】。故一轮内的推进靠两层超时：
  · loop.battle_timeout_sec（默认 10s）= **每场战斗之间**的等待：点完小闹钟(首轮)或上一场打完(后续)
    到【进入下一场】的上限。超时还没见到战斗画面 → 补点任务栏小闹钟重新寻路，连点两次防首击被吞
    （限 loop.battle_recover_max 次，默认 3，超限中止）。**「进战斗」把补点次数计数器清零**（每场独立算 recover_max，不累积到整轮）；判断「是否在战斗中」用公共标定的
    战斗界面标志 tasks.shared.templates.battle_flag（ui_state.is_present）——**未标则退回旧行为**：
    不判进战、不补点小闹钟，只等「是否继续」出现，preflight 不因此拦跑、只在跑起来时告警一次。
  · loop.round_timeout_sec（默认 3600s）= **整轮打完**的兜底上限：「是否继续」挂 60min 还不出现
    = 异常，中止（等价于「一场战斗永远打不完」的看门狗）。


组队约束（与蹈海去同构，用户要求「可选择是否自动组队」）：
  skip_team=False（默认）→ 先复用 core.teaming.TeamFormation 组队，再由队长跑循环；
  skip_team=True（已组队）→ 跳过组队、直接由队长跑（此时只需队长那个号能定位）。

队伍里队长负责推进流程；队员平时不点，但【脱战后会逐个切前台】检查并处理「补充双倍点/补充红蓝」
弹窗（见 _poll_supplements_all），处理完把队长切回前台继续。故组队成功后仍是【队长单角色线性循环】，
不需要多开轮转（轮转是给「各号各跑同一状态机」的任务用的）。

任务始终实跑（无演练模式）：组队+抓鬼流程真打；组队可用「已组队」跳过。
"""

import time

from ..core import scan
from ..core import vision
from ..core import window as win_mod
from ..core.config import (CAPTURES_DIR,
                           GG_NEXT_TPL_KEY, HPMP_POPUP_TPL_KEY, HPMP_SHOP_FLAG_TPL_KEY)
from ..core.teaming import (TeamFormation, TEAM_REQUIRED_REGIONS, TEAM_REQUIRED_TEMPLATES)
from ..ui import ui_state
from .base import Task, register

# 抓鬼自身模板键（gg_ 前缀=抓鬼，存盘 templates/tm_gg_*.png，避免与别的任务同名互相覆盖）。
# 取任务条目寻路的图标（曾叫 gg_nav）= 任务栏的「小闹钟」（clock），已迁「任务配置」页全局共享标定、
# 由 task_config 叠加进本任务 templates（见 SHARED_TPL_KEYS）；旧 gg_nav 值仅作兼容读取兜底。
# gg_next（确定按钮）/ gg_cancel（提醒弹窗取消）/ join_button（参加按钮）同样已迁公共标定（tasks.shared，
# 见 SHARED_TPL_KEYS），仍由 task_config 注入，故下面照读不误；旧值由对应一次性迁移搬到 shared。
_FLAG_KEYS = ["gg_entry", "gg_claim", "clock", "gg_next", "gg_cancel", "gg_finish_cancel",
              "gg_continue_popup", "double_point_popup", "battle_flag", "join_button"]
# battle_flag=公共标定(可选)：判「是否已进战」用，见文件头两层超时。
# gg_continue_popup=抓鬼页私有(必标)：认「是否继续」弹窗标识判定本轮结束；绕过 preflight 未标时退回以 gg_next 出现为信号。
# double_point_popup=抓鬼页私有(可选)：认「补充双倍点」弹窗，认出后点公共 gg_next 确定。

# 完整循环是没有「进入战斗」按钮的：领完自动寻路到鬼就【自己进战斗】，打完弹「领下一轮」。


@register
class ZhuaguiTask(Task):
    name = "zhuagui"
    title = "抓鬼"
    description = "组队(可跳过)后由队长跑抓鬼循环：参加→领取→点任务条目寻路→自动战斗→点领下一轮，跑满设定轮数即停"
    CHAINS_PER_WINDOW = False

    CALIBRATION = {
        "regions": [
            ("scene", "主识别区", "留空=整个窗口当识别区(推荐)；对话框/各按钮都在这里找", True),
            # activity_list 已在「任务配置」页「全局共享标定」卡统一标定（全任务共用），见 tasks.shared
        ],
        "templates": [
            ("gg_entry", "活动卡片入口", "活动列表里「抓鬼」那张卡片，框图标+文字、要独特"),
            # 「参加」按钮已统一到「任务配置」页「全局共享标定」卡（join_button），这里不再单列，旧 gg_join 自动迁移
            ("gg_claim", "领取抓鬼任务按钮", "自动寻路到任务 NPC 后对话框里那个「领取抓鬼任务」按钮；每轮都要点它领当前轮任务（第 1 轮与点「确定」寻路回 NPC 后都点）"),
            ("gg_continue_popup", "是否继续弹窗标识", "每轮战斗全部打完后弹出的「是否继续」提示框上独有的一块画面元素（标题/图标等，一小块即可，不要框「确定」按钮本身）。识别到它即判定本轮结束，再按轮数决定点「确定」开始下一轮或点「取消」结束抓鬼。"),
            ("double_point_popup", "补充双倍点弹窗标识", "(可选)战斗间隙/脱战后游戏弹出的「补充双倍点」提示框上独有的一块画面元素（标题/图标等，一小块即可）。认出它会点公共「确定」(gg_next) 关掉继续；脱战后还会轮询所有号的窗口各检查一遍。不能只凭通用「确定」触发（它也是「是否继续」的按钮），故需这个专属标识。", True),
            # 取任务条目寻路的图标（曾叫 gg_nav）= 任务栏「小闹钟」，已迁「任务配置」页「全局共享标定」卡统一标定，
            # 这里不再单独标（见 tasks/shared + SHARED_TPL_KEYS + CLOCK_TPL_KEY）。
            # gg_next（确定按钮）/ gg_cancel（提醒弹窗取消）也已迁「任务配置」页「全局共享标定」卡
            # （见 SHARED_TPL_KEYS + GG_NEXT_TPL_KEY/GG_CANCEL_TPL_KEY），这里不再单列；旧标定自动迁移、无需重标。
            ("gg_finish_cancel", "结束轮取消按钮（是否继续弹窗）", "「是否继续」弹窗里的「取消」按钮：跑满设定轮数（loop.finish_cancel_rounds）后点它结束抓鬼任务——不点任务会一直挂着，回不到外面界面"),
        ],
        "watchlist": False,
    }

    # ------------------------------------------------------------------
    def preflight(self, ctx):
        problems = []
        tc = ctx.task_cfg(self.name)
        team_tc = ctx.task_cfg("teaming")   # 组队设置统一读共享 tasks.teaming
        wins = ctx.select_windows()
        skip_team = team_tc.get("skip_team", False)   # 「已组队」=跳过组队，直接由队长抓鬼

        if skip_team:
            if not wins:
                problems.append("没找到/没选中目标窗口 —— 请先在侧栏「选择窗口」选好队长所在的号")
        else:
            if len(wins) < 2:
                problems.append("抓鬼需先组队：请在「选择窗口」勾选队长+至少 1 个队员（≥2 个号）")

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

        # 跑完解散已迁至「日常」页集中控制（tasks.teaming.auto_disband），抓鬼自身不再解散。

        regions = tc.get("regions", {})
        if not regions.get("activity_list"):
            problems.append("『活动列表区域』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（所有任务共用）")
        if not regions.get("activity_card"):
            problems.append("『活动列表卡片大小』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（所有任务共用）")
        templates = tc.get("templates", {})
        # gg_next（确定按钮）已迁公共标定，其就绪检查走 TASK_SHARED_TPL_REQ
        # （ui 卡片 shared_template_hint），不再列入本任务私有必需模板；这里只校验仍归抓鬼私有的模板。
        for tk in ["gg_entry", "gg_claim", "gg_continue_popup", "gg_finish_cancel"]:
            p = templates.get(tk)
            if not p or vision.load_template(p) is None:
                problems.append(f"抓鬼模板『{tk}』缺失或加载失败 —— 请在本页「标定」里框选裁图")
        # 「参加」按钮已统一迁「任务配置」页「全局共享标定」卡（tasks.shared.join_button，task_config 叠加注入），
        # 抓鬼找卡片后点它参加，必标（旧 gg_join 自动迁移）。
        join_path = templates.get("join_button")
        if not join_path or vision.load_template(join_path) is None:
            problems.append("『参加按钮』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（全任务共用）")
        # 点任务条目寻路 = 点任务栏「小闹钟」：已迁「任务配置」页「全局共享标定」卡（tasks.shared，
        # task_config 叠加进本任务 templates）。gg_nav 是旧标定位（曾在抓鬼页标），保留兼容读取。
        nav_path = templates.get("clock") or templates.get("gg_nav")
        if not nav_path or vision.load_template(nav_path) is None:
            problems.append("『小闹钟(寻路)』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（副本/抓鬼共用）")

        if not ctx.hotkeys.get("open_activity"):
            problems.append("缺快捷键 open_activity（如 alt+c）—— 请在设置里填")
        if not skip_team:
            if not ctx.hotkeys.get("open_team"):
                problems.append("缺快捷键 open_team（如 alt+t）—— 组队要用")
            if not ctx.hotkeys.get("open_friend"):
                problems.append("缺快捷键 open_friend（如 alt+f）—— 组队要用")

        sizes = {tuple(w.rect()[2:4]) for w in wins if w.rect()}
        if len(sizes) > 1:
            ctx.log("提示：所选号尺寸不一致，多开共用标定可能点偏，建议统一分辨率。", level="warn")

        return (len(problems) == 0), problems

    # ------------------------------------------------------------------
    def _run(self, ctx):
        tc = ctx.task_cfg(self.name)
        team_tc = ctx.task_cfg("teaming")   # 组队设置统一读共享 tasks.teaming
        loop = tc["loop"]
        regions = tc["regions"]
        threshold = loop["match_threshold"]
        dry_run = False
        skip_team = team_tc.get("skip_team", False)
        cap = team_tc.get("captain_index", 0)
        self.flags = self._load_flags(tc)
        self.max_rounds = max(1, int(loop.get("max_rounds", 2)))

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
            ctx.log("演练模式：不组队/不发快捷键/不点，只对各号识别组队+抓鬼模板做自检。", level="warn")
            self._dry_run_selfcheck(ctx, assignments, regions, threshold)
            return

        # —— 第一步：组队（勾了「已组队」则跳过）——
        cap_no = self._window_no(wins[cap], cap)
        if skip_team:
            ctx.log(f"★ 抓鬼：已组队，跳过组队，直接由队长（号{cap_no}）跑 {self.max_rounds} 轮 ★", level="warn")
        else:
            ctx.log(f"★ 抓鬼：先组队（队长=号{cap_no}，队员 {len(wins) - 1} 人），"
                    f"再由队长跑 {self.max_rounds} 轮 ★", level="warn")
            team_cfg = ctx.task_cfg("teaming")
            team = TeamFormation(ctx, assignments, team_cfg, dry_run=False)
            ok, reason = team.run_until_formed()
            if ctx.should_stop():
                return
            if not ok:
                ctx.log(f"组队未完成（{reason}），抓鬼中止。", level="error")
                return
            ctx.log("组队完成，队长开始抓鬼循环…", level="hit")
        self._team_formed = True   # 队伍可用（新建成功或本就已在队中）——供「日常」跨多人步复用

        # —— 第二步：队长跑抓鬼循环（N 轮）——
        self._interruptible_sleep(ctx, self._jitter(0.8, ctx))
        self._run_rounds(cap_child, assignments, loop, regions, threshold)
        # 跑完解散已迁至「日常」页集中控制（见 daily._disband_after_multi），抓鬼跑完不再自动解散。

    # ------------------------------------------------------------------
    # 队长抓鬼循环（线性、阻塞式；每轮= 领任务 → 连打 n 场战斗 → 领下一轮/收尾）
    # ------------------------------------------------------------------
    def _run_rounds(self, ctx, assignments, loop, regions, threshold):
        self._focus(ctx)
        wctxs = [w for w, _role in assignments]   # 队长+队员：脱战后逐号检查补充弹窗用
        npc_to = loop.get("npc_dialog_sec", 60)     # 等「领取抓鬼任务」对话框（寻路到任务 NPC 耗时）
        step_to = loop.get("step_timeout_sec", 30)  # 通用按钮超时
        # 两层超时（见文件头）：battle_gap_to=每场战斗之间的等待（超时补点小闹钟）；
        # round_to=整轮打完兜底（「是否继续」一直不出现=异常中止）。
        battle_gap_to = float(loop.get("battle_timeout_sec", 10))
        round_to = float(loop.get("round_timeout_sec", 3600))
        if self.flags.get("battle_flag") is None:
            ctx.log("未标定「战斗界面标志」（「任务配置」页「全局共享标定」卡，可选）：抓鬼将只等"
                    "「是否继续」结束本轮，进战超时不会补点小闹钟。", level="warn")
        if self.flags.get("gg_continue_popup") is None:
            ctx.log("未标定「是否继续弹窗标识」（抓鬼页）：本次退回以公共「确定按钮」出现判定本轮结束，"
                    "建议补标以免与「补充双倍点」的确定按钮混淆。", level="warn")

        # 前缀：开活动 → 参加 → 角色寻路到任务 NPC（第 1 轮入口）
        if not self._open_and_join(ctx, loop, regions, threshold):
            return

        cancel_rounds = self._cancel_rounds(loop)   # 收尾轮数：>0 时本轮战斗打完不点「确定」，改点「取消」结束；0=不点取消
        for round_no in range(1, self.max_rounds + 1):
            if ctx.should_stop():
                return

            # 寻路到任务 NPC 后：等「领取抓鬼任务」出现并点它；
            # 点完【可能弹提醒弹窗】（概率出现）→ 先点「取消」关掉再继续，否则挡着点不到任务条目。
            if not self._click_when_dismissing(ctx, "gg_claim", "领取抓鬼任务",
                                               "gg_cancel", "提醒弹窗取消",
                                               regions, threshold, npc_to):
                ctx.log(f"等「领取抓鬼任务」超时（第 {round_no} 轮），中止。", level="error")
                return
            # 再点任务条目标签寻路到鬼的位置（弹窗若仍在/再弹，先点「取消」）；
            # 条目刚冒出时首击会被游戏当聚焦吞掉，需连点两次（nav_double_gap_sec=两次的间隔）
            if not self._click_when_dismissing(ctx, "clock", "任务条目(寻路)",
                                               "gg_cancel", "提醒弹窗取消",
                                               regions, threshold, step_to,
                                               double_gap_sec=loop.get("nav_double_gap_sec", 0.3)):
                ctx.log(f"等「任务条目」超时（第 {round_no} 轮），中止。", level="error")
                return

            # 抓鬼没有「进入战斗」按钮：寻路到鬼自动进战 → 一轮里可能连打 n 场，
            # 全部打完才弹「是否继续」（本轮的结束标志）。
            ok, why = self._wait_round_end(ctx, wctxs, loop, regions, threshold,
                                           battle_gap_to, round_to, round_no)
            if not ok:
                if why:   # why=None = 收到停止信号，不打错误日志
                    ctx.log(f"第 {round_no} 轮战斗异常（{why}），中止。", level="error")
                return
            ctx.log(f"★ 第 {round_no}/{self.max_rounds} 轮抓鬼完成。★", level="hit")

            # 认出「是否继续」弹窗 = 本轮结束。按轮数决定：
            #   · 已到收尾轮 → 点「取消」结束抓鬼任务；
            #   · 还有下一轮 → 点「确定」自动寻路回任务 NPC，开始新一轮；
            #   · finish_cancel_rounds=0（旧行为）→ 跑满直接结束，不点「取消」。
            if cancel_rounds > 0 and round_no >= cancel_rounds:
                if self._click_finish_cancel(ctx, loop, regions, threshold):
                    ctx.log(f"已跑满 {round_no} 轮抓鬼，点「取消」结束任务。", level="hit")
                else:
                    ctx.log("收尾「取消」未识别到（弹窗可能已自动关闭），直接结束。", level="warn")
                return
            if round_no >= self.max_rounds:
                break
            if not self._click_when(ctx, "gg_next", "确定（是否继续·开始下一轮）",
                                    regions, threshold, step_to):
                ctx.log(f"等「确定」超时（第 {round_no} 轮结束弹窗），中止。", level="error")
                return

        ctx.log(f"已跑满 {self.max_rounds} 轮抓鬼，流程结束。", level="hit")

    def _cancel_rounds(self, loop):
        """收尾「取消」轮数（loop.finish_cancel_rounds）：
        None/空 → 取 max_rounds（跑满后点「取消」结束）；正整数 → 提前到这轮结束后点；0 → 不点（旧行为）。
        非法值一律回退 max_rounds。"""
        cfg = loop.get("finish_cancel_rounds")
        if cfg in (None, ""):
            return self.max_rounds
        try:
            return int(cfg)
        except (TypeError, ValueError):
            return self.max_rounds

    # ---- 收尾：点「是否继续」弹窗的「取消」结束抓鬼任务，并确认弹窗已关闭 ----
    def _click_finish_cancel(self, ctx, loop, regions, threshold):
        """跑满收尾：等「是否继续」弹窗的「取消」按钮出现并点它，结束抓鬼任务。
        点完轮询确认弹窗关闭（finish_cancel_confirm_sec 内「取消」持续不再出现=确认关掉），
        观察窗到期仍没确认到也不纠结（已发过点击）。返回 True=已点；False=超时未点到（弹窗可能已自动关闭）。"""
        step_to = loop.get("step_timeout_sec", 30)
        confirm_sec = max(0.0, float(loop.get("finish_cancel_confirm_sec", 1.0)))
        if not self._click_when(ctx, "gg_finish_cancel", "取消（是否继续·收尾）", regions, threshold, step_to):
            return False
        tpl = self.flags.get("gg_finish_cancel")
        if tpl is None or confirm_sec <= 0:
            return True
        scene_rect = self._scene_rect(ctx, regions)
        deadline = time.time() + confirm_sec + 2.0
        no_cancel_since = None
        while not ctx.should_stop():
            cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
            m = vision.match(cur, tpl, threshold) if cur is not None else None
            if m is None:
                if no_cancel_since is None:
                    no_cancel_since = time.time()
                elif time.time() - no_cancel_since >= confirm_sec:
                    return True
            else:
                no_cancel_since = None
            if time.time() > deadline:
                return True
            self._interruptible_sleep(ctx, self._jitter(0.25, ctx))
        return True

    # ---- 等本轮结束：一轮可能连打 n 场，全部打完才弹一次「是否继续」 ----
    def _wait_round_end(self, ctx, wctxs, loop, regions, threshold, battle_gap_to, round_to, round_no):
        """等第 round_no 轮打完（返回 (ok, why)：why=None=成功/已停止，非 None=中止原因，由调用方打 error）。

        本轮结束信号：优先认抓鬼页标定的「是否继续」弹窗标识 gg_continue_popup；未标则退回旧行为
        （公共「确定」按钮 gg_next 出现即本轮结束）。

        两层超时（见文件头）：
          · 每场战斗之间（点完小闹钟 / 上一场打完 → 进入下一场）超过 battle_gap_to 秒还没进战
            → 补点任务栏小闹钟重新寻路，连续超 battle_recover_max 次仍进不了战 = 中止。
            「是否在战斗中」用公共标定的 battle_flag 判（ui_state.is_present）；未标定则整段判据
            退化为旧版（只等结束信号，不补点）。
          · 整轮 round_to 秒还没见到结束信号 = 打不完的看门狗，中止。

        脱战后补充（user 2026-12-03）：每场战斗结束（battle_flag 消失）后稍等一拍，轮询【所有号】的
        窗口检查「补充双倍点」与「补充红/蓝」弹窗并处理；若本场还没轮询过就等到了「是否继续」，
        也先补一次再返回。全程勤查 should_stop；被抓图失败（cur=None）不判进战、只计时继续等。
        """
        recover_max = max(1, int(loop.get("battle_recover_max", 3)))
        double_gap = float(loop.get("nav_double_gap_sec", 0.3))
        supplement_settle = max(0.0, float(loop.get("supplement_check_delay_sec", 0.8)))
        # 可选标定：没标 battle_flag 就无从判「是否在战斗中」→ 整段「战斗间超时→补点」不启用，
        # 退回旧版行为（只等结束信号，不补点小闹钟）。
        track_battle = self.flags.get("battle_flag") is not None
        round_deadline = time.time() + round_to
        round_start = time.time()
        non_battle_since = time.time()   # 本轮开始 / 上一场刚打完 的时刻；进战后置 None
        in_battle_last = False
        recover = 0                      # 已补点小闹钟次数
        battles = 0                      # 本轮已见到几场战斗（进战次数）
        last_diag = 0.0
        supplements_checked = False      # 本轮还没做过补充检查；进战会重置，脱战/轮结束时各查一次
        left_battle_at = None            # 本场战斗刚结束的时刻（延迟一小拍再轮询，避开标志抖动）

        while not ctx.should_stop():
            scene_rect = self._scene_rect(ctx, regions)
            cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
            now = time.time()

            # 本轮结束标志：n 场全打完 → 「是否继续」弹出（优先认专属弹窗标识）
            if self._round_end_present(ctx, cur, scene_rect, threshold):
                if not supplements_checked:
                    self._poll_supplements_all(ctx, wctxs, loop, threshold)
                    if ctx.should_stop():
                        return False, None
                    self._captain_to_front(ctx)
                return True, None

            # 整轮看门狗：放在各「continue」分支之前，避免补充弹窗反复出现时绕过超时
            if now > round_deadline:
                return False, f"本轮超 {round_to:.0f}s 未结束（等「是否继续」超时）"

            in_battle = False
            if track_battle and cur is not None:
                in_battle = ui_state.is_present(cur, self.flags, "battle_flag", threshold)

            if in_battle:
                if not in_battle_last:
                    battles += 1
                    ctx.log(f"第 {round_no} 轮第 {battles} 场：已进战，等打完…", level="hit")
                    last_diag = now
                    recover = 0          # 刚进战斗：本轮内补点小闹钟次数重置（每场独立算 recover_max）
                    supplements_checked = False
                    left_battle_at = None
                in_battle_last = True
                non_battle_since = None          # 战斗中不计「战斗间」时长
            else:
                was_in_battle = in_battle_last
                in_battle_last = False
                if non_battle_since is None:
                    non_battle_since = now       # 刚从战斗出来：新一轮「战斗间」计时
                if was_in_battle:
                    left_battle_at = now

                # 脱战一小拍后 → 轮询所有号检查补充双倍点 / 补充红蓝
                if (not supplements_checked and left_battle_at is not None
                        and now - left_battle_at >= supplement_settle):
                    ctx.log(f"第 {round_no} 轮第 {battles} 场战斗结束 → 轮询各号检查补充弹窗…",
                            level="hit")
                    self._poll_supplements_all(ctx, wctxs, loop, threshold)
                    supplements_checked = True
                    left_battle_at = None
                    if ctx.should_stop():
                        return False, None
                    self._captain_to_front(ctx)
                    non_battle_since = time.time()
                    continue

                # 战斗间隙：队长画面若出现「补充双倍点」弹窗，先点「确定」关掉
                if self._dismiss_double_point(ctx, cur, scene_rect, threshold):
                    non_battle_since = time.time()
                    continue

                if track_battle and now - non_battle_since >= battle_gap_to:
                    # 没进战就超时 → 补点小闹钟（重新寻路到下一场）
                    if recover >= recover_max:
                        return False, f"连续 {recover_max} 次补点小闹钟仍未进战"
                    recover += 1
                    clock_hit = self._match_scene(cur, scene_rect, "clock", threshold)
                    if clock_hit is not None:
                        self.click_after_hit(ctx, clock_hit[0], clock_hit[1])
                        if double_gap > 0:
                            self._interruptible_sleep(ctx, self._jitter(double_gap, ctx))
                            ctx.mouse.click(clock_hit[0], clock_hit[1])
                        ctx.log(f"第 {round_no} 轮超 {battle_gap_to:.0f}s 未进战 → 补点小闹钟"
                                f"（{recover}/{recover_max}，{clock_hit[2]:.3f}）。", level="hit")
                    else:
                        ctx.log(f"第 {round_no} 轮超 {battle_gap_to:.0f}s 未进战，但画面里找不到"
                                f"「小闹钟」图标，无法补点（{recover}/{recover_max}）。", level="warn")
                    non_battle_since = now       # 重新计时

            if now - last_diag >= 15.0:
                last_diag = now
                if in_battle:
                    ctx.log(f"第 {round_no} 轮战斗中…（已 {now - round_start:.0f}/{round_to:.0f}s，"
                            f"第 {battles} 场）")
                elif not track_battle:
                    # 没标 battle_flag：不判进战也不补点，只报整轮进度
                    ctx.log(f"等第 {round_no} 轮打完…（已 {now - round_start:.0f}/{round_to:.0f}s）")
                else:
                    ctx.log(f"等第 {round_no} 轮第 {battles + 1} 场开打…（已 "
                            f"{now - non_battle_since:.0f}/{battle_gap_to:.0f}s，"
                            f"补点 {recover}/{recover_max} 次）")
            self._interruptible_sleep(ctx, self._jitter(0.5, ctx))
        return False, None   # 已收到停止信号（调用方不打错误日志）

    # ---- 本轮结束判定：「是否继续」弹窗标识优先，未标则退回「确定」按钮 ----
    def _round_end_present(self, ctx, cur, scene_rect, threshold):
        if cur is None or scene_rect is None:
            return False
        if self.flags.get("gg_continue_popup") is not None:
            return self._match_scene(cur, scene_rect, "gg_continue_popup", threshold) is not None
        # 兼容未标「是否继续弹窗标识」的旧配置：退回「确定」按钮判轮结束，但要排除
        # 「补充双倍点」弹窗——它的「确定」也是 gg_next，不能当成本轮打完。
        dp_tpl = self.flags.get("double_point_popup")
        if dp_tpl is not None and self._match_tpl(cur, scene_rect, dp_tpl, threshold) is not None:
            return False
        return self._match_scene(cur, scene_rect, "gg_next", threshold) is not None

    # ---- 「补充双倍点」弹窗：认出专属标识 → 点公共「确定」(gg_next) ----
    def _dismiss_double_point(self, ctx, cur, scene_rect, threshold):
        """画面里若出现本任务标定的「补充双倍点」弹窗标识 → 点一下共享「确定」(gg_next)。
        返回 True=已点（调用方应重新抓图/计时）；未标标识或未命中返回 False。"""
        dp_tpl = self.flags.get("double_point_popup")
        if dp_tpl is None:
            return False
        hit = self._match_tpl(cur, scene_rect, dp_tpl, threshold)
        if hit is None:
            return False
        confirm_tpl = self.flags.get(GG_NEXT_TPL_KEY)
        confirm = (self._match_tpl(cur, scene_rect, confirm_tpl, threshold)
                   if confirm_tpl is not None else None)
        if confirm is None:
            if not getattr(self, "_dp_no_confirm_warned", False):
                self._dp_no_confirm_warned = True
                ctx.log("认出「补充双倍点」弹窗，但没找到「确定」按钮（检查公共标定 gg_next 确定按钮），本拍不点。",
                        level="warn")
            return False
        self.click_after_hit(ctx, confirm[0], confirm[1])
        ctx.log(f"认出「补充双倍点」弹窗（{hit[2]:.3f}）→ 点「确定」（{confirm[2]:.3f}）。", level="hit")
        self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
        return True

    # ---- 脱战后轮询【所有号】的窗口：补充双倍点 / 补充红蓝 ----
    def _poll_supplements_all(self, ctx, wctxs, loop, threshold):
        """逐号检查补充弹窗：命中「补充双倍点」就点「确定」；命中「补充红/蓝」就走
        base._handle_hpmp_purchase（确定→购买→关商城→开背包双击药水→关背包）。
        刻意先只读识别、命中才切前台，避免每个号都白抢焦点；结束把队长切回前台。"""
        dp_tpl = self.flags.get("double_point_popup")
        popup_tpl = self._shared_template(ctx, HPMP_POPUP_TPL_KEY)
        shop_tpl = self._shared_template(ctx, HPMP_SHOP_FLAG_TPL_KEY)
        confirm_tpl = self.flags.get(GG_NEXT_TPL_KEY)
        found_any = False
        for wctx in wctxs:
            if ctx.should_stop():
                break
            win = getattr(wctx, "window", None)
            rect = win.rect() if win is not None else None
            if rect is None:
                continue
            scene = win.grab_screen(rect)
            if scene is None:
                continue

            # ① 补充双倍点：点一下共享「确定」
            dp_hit = self._match_tpl(scene, rect, dp_tpl, threshold) if dp_tpl is not None else None
            if dp_hit is not None and confirm_tpl is not None and self._activate_for_click(wctx):
                confirm = self._match_tpl(win.grab_screen(rect), rect, confirm_tpl, threshold)
                if confirm is not None:
                    wctx.mouse.human_move(confirm[0], confirm[1])
                    wctx.mouse.click(confirm[0], confirm[1])
                    wctx.log(f"认出「补充双倍点」弹窗（{dp_hit[2]:.3f}）→ 点「确定」。", level="hit")
                    found_any = True
                    self._hpmp_sleep(ctx, self._jitter(0.4, ctx))
                    scene = win.grab_screen(rect)
                    if scene is None:
                        continue
            if ctx.should_stop():
                break

            # ② 补充红/蓝：先读画面认标识，命中才切前台走完整补充流程
            hpmp_hit = (self._match_tpl(scene, rect, popup_tpl, threshold)
                        if popup_tpl is not None else None)
            if hpmp_hit is None and shop_tpl is not None:
                hpmp_hit = self._match_tpl(scene, rect, shop_tpl, threshold)
            if hpmp_hit is not None and self._activate_for_click(wctx):
                # 显式轮询不受 hpmp_guard 节流限制：每个号都要单独判一次
                self._hpmp_last_scan = 0.0
                self._hpmp_last_action = 0.0
                if self._handle_hpmp_purchase(wctx):
                    found_any = True
        if found_any:
            ctx.log("脱战后补充弹窗检查完成。", level="hit")
        self._captain_to_front(ctx)

    def _activate_for_click(self, wctx, tries=2):
        """把指定号窗口切到前台并校验（点击前用）；失败返回 False。"""
        win = getattr(wctx, "window", None)
        if win is None:
            return False
        for _ in range(max(1, tries)):
            try:
                if win.is_foreground():
                    return True
                if win.activate() and win.is_foreground():
                    return True
            except Exception:
                pass
            self._hpmp_sleep(wctx, self._jitter(0.2, wctx))
        try:
            return bool(win.is_foreground())
        except Exception:
            return False

    def _match_tpl(self, cur, scene_rect, tpl, threshold):
        if cur is None or tpl is None or scene_rect is None:
            return None
        m = vision.match(cur, tpl, threshold)
        if m is None:
            return None
        return (scene_rect[0] + m[0], scene_rect[1] + m[1], m[2])

    # ---- 开活动 → 找抓鬼卡片 → 点「参加」----
    def _open_and_join(self, ctx, loop, regions, threshold):
        # 队长必须真正在最前：开活动快捷键发给前台窗口，且找卡片要抓队长号自己的画面。
        # 5 开时号5固定在屏幕正中、被四角窗口各盖住约 40%，组队轮转结束时前台常停在最后处理的
        # 队员窗口上；这里带校验地激活队长，激活不成就中止（避免在错误的号上开活动/抓错画面）。
        if not self._captain_to_front(ctx):
            ctx.log("无法把队长窗口切到前台，抓鬼中止（请检查是否有窗口挡住队长号）。", level="error")
            return False
        if not ctx.send_hotkey("open_activity"):
            ctx.log("打不开活动界面（open_activity 未配置），中止。", level="error")
            return False
        ctx.log("已打开活动，翻找抓鬼卡片…")
        # 先确认「活动」界面真的弹好了再翻卡片（标了 activity_ui_flag 生效；未标/超时退回原固定等待）。
        if not self._wait_activity_ui(ctx, threshold, loop.get("activity_ui_wait_sec", 3.0)):
            self._interruptible_sleep(ctx, self._jitter(0.6, ctx))
        # 切到「日常活动」标签页再找卡片：各号各自记住上次停在哪个活动页签，队长号（尤其 5 开时的号5）
        # 可能停在非日常页签——那样面板虽开着、列表里却没有抓鬼卡，翻遍也找不到（与 dungeon_base 同范式；
        # daily_activity_tab 未标定/匹配失败时静默跳过，不影响旧行为）。
        self._click_daily_activity_tab(ctx, threshold)
        list_region = regions.get("activity_list")
        # 找「参加」的微滚计数/告警标志（抓鬼本流程一次性发起、不复用轮转 record，局部状态即可）
        rec = {"_join_warned": False, "_nudges": 0}

        def grab_rect():
            rect = (ctx.window.region_to_screen_rect(list_region)
                    if list_region else ctx.window.rect())
            return rect

        def grab_captain(rect):
            # 找卡片专用抓图：每帧都确保抓到的是【队长号自己】的画面，而不是压在它上面的别的号。
            # 号5(居中)与四角窗口大面积重叠，通用 grab_screen 的 5 点遮挡抽查会漏判/或前台窗口被压时
            # 仍抓到覆盖窗口像素 → 肉眼有卡却模板永不命中（user 2026-11-01：号5当队长认不出抓鬼卡）。
            # 这里显式 activate=True 走「遮挡则先激活、激活失败返回 None」的保守路径，宁缺勿错。
            if rect is None:
                return None
            return ctx.window.grab_screen(rect, activate=True)

        def probe(scene, rect):
            hit = vision.match(scene, self.flags.get("gg_entry"), threshold,
                               template_name="gg_entry", task_name=self.name, window_rect=rect) if scene is not None else None
            if hit is None:
                rec["_join_warned"] = False
                rec["_nudges"] = 0
                return scan.SCROLL, None
            entry_xy = (rect[0] + hit[0], rect[1] + hit[1])
            r = self._find_join_ready(ctx, rec, list_region, entry_xy, threshold, loop,
                                      entry_tpl=self.flags.get("gg_entry"))
            if r == "completed":
                ctx.log(f"找到抓鬼卡片（{hit[2]:.3f}）且显示「完成」标识，判定本号抓鬼已完成。", level="hit")
                return scan.ACCEPT, {"completed": True}
            if r is not None and r != "nudged":
                self.click_after_hit(ctx, r[0], r[1])
                ctx.log(f"找到抓鬼卡片（{hit[2]:.3f}）→ 点「参加」（{r[2]:.3f}），等寻路到 NPC。", level="hit")
                return scan.ACCEPT, r
            if r != "nudged":
                if not rec["_join_warned"]:
                    rec["_join_warned"] = True
                    ctx.log("认出卡片但「参加」按钮一直没出现（已自动微滚补全；检查公共标定 join_button 模板/阈值），原地重试。", level="warn")
            return scan.STAY, None

        res = scan.scroll_search(
            grab_rect=grab_rect, probe=probe, mouse=ctx.mouse,
            grab_fn=grab_captain,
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
            if isinstance(res.payload, dict) and res.payload.get("completed"):
                return False
            self._interruptible_sleep(ctx, self._jitter(0.5, ctx))
            return True
        if res.stopped:
            return False
        # 翻遍列表都没认出抓鬼卡片：留一张队长号活动列表区的真实抓图，方便区分「抓到了盖在上面的
        # 别的号/画面错位」还是「卡片状态不同、模板没匹配上」（user 2026-11-01 号5队长认不出卡）。
        self._capture_entry_not_found(ctx, list_region)
        ctx.log("翻找抓鬼卡片多次未果，中止。", level="error")
        return False

    def _captain_to_front(self, ctx, tries=2):
        """带校验地把队长窗口切到前台并置顶（找活动卡片前用）。

        5 开时居中的号5会被四角窗口大面积盖住；通用 _focus 只 activate 一次且吞掉失败。这里重试并
        用 is_foreground 校验，确保后续快捷键与抓图都落在队长号上。成功返回 True。"""
        win = getattr(ctx, "window", None)
        if win is None:
            return False
        for _ in range(max(1, tries)):
            try:
                if win.is_foreground():
                    return True
                if win.activate() and win.is_foreground():
                    return True
            except Exception:
                pass
            self._interruptible_sleep(ctx, self._jitter(0.3, ctx))
        try:
            return bool(win.is_foreground())
        except Exception:
            return False

    def _capture_entry_not_found(self, ctx, list_region):
        """翻遍活动列表仍没认出抓鬼卡片时的业务留证（captures/，不受 debug_log 控制）。

        抓的就是队长号活动列表区域当时的真实像素：若图上压根不是本号活动列表（被别的号盖住/画面错位），
        说明是前台/遮挡问题；若图上明明有抓鬼卡，说明是 gg_entry 模板/阈值问题。"""
        try:
            rect = (ctx.window.region_to_screen_rect(list_region)
                    if list_region else ctx.window.rect())
            scene = ctx.window.grab_screen(rect, activate=True) if rect else None
            if scene is None:
                return
            fname = (time.strftime("%Y%m%d_%H%M%S") + "_zhuagui_entry_not_found.png")
            ok = vision.save_image(str(CAPTURES_DIR / fname), scene)
            if ok:
                ctx.log(f"已留证队长号活动列表画面：{CAPTURES_DIR / fname}。", level="warn")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 通用：轮询等某模板出现就点它（命中返回 True；超时返回 False）。全程勤查 should_stop。
    # ------------------------------------------------------------------
    def _click_when(self, ctx, flag_key, label, regions, threshold, timeout):
        deadline = time.time() + timeout
        last_diag = 0.0
        while not ctx.should_stop():
            scene_rect = self._scene_rect(ctx, regions)
            cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
            now = time.time()
            if now > deadline:
                return False
            # 等待期间若冒出「补充双倍点」弹窗，先点「确定」关掉（否则会挡着目标按钮）
            if self._dismiss_double_point(ctx, cur, scene_rect, threshold):
                continue
            hit = self._match_scene(cur, scene_rect, flag_key, threshold, diagnose_on_miss=True)
            if hit is not None:
                self.click_after_hit(ctx, hit[0], hit[1])
                ctx.log(f"点「{label}」（{hit[2]:.3f}）。", level="hit")
                self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
                return True
            if now - last_diag >= 15.0:
                ctx.log(f"等「{label}」…（已 {now - (deadline - timeout):.0f}/{timeout:.0f}s）")
                last_diag = now
            self._interruptible_sleep(ctx, self._jitter(0.5, ctx))
        return False

    # ---- 等某按钮出现并点它；期间若「提醒弹窗」出现则先点「取消」关掉再继续 ----
    def _click_when_dismissing(self, ctx, target_key, target_label, cancel_key, cancel_label,
                               regions, threshold, timeout, double_gap_sec=0.0):
        """在同一个轮询里等 target_key 出现就点它；期间若 cancel_key（提醒弹窗的「取消」按钮）出现，
        先点「取消」关掉弹窗再继续等目标。弹窗是【概率出现】（用户报告：点「领取抓鬼任务」后可能弹提醒），
        不弹=零额外等待。命中返回 True；超时返回 False。全程勤查 should_stop。
        double_gap_sec>0 时：命中后隔这么久再【补击一次】（条目标签刚冒出来，首击常被游戏当成
        「聚焦/选中」吞掉，经验证延迟等它再单点也无效，必须同点连点两次，见 loop.nav_double_gap_sec）。"""
        deadline = time.time() + timeout
        last_diag = 0.0
        warned_no_cancel = False
        while not ctx.should_stop():
            scene_rect = self._scene_rect(ctx, regions)
            cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
            now = time.time()
            if now > deadline:
                return False

            cancel_tpl = self.flags.get(cancel_key)
            if cancel_tpl is None and not warned_no_cancel:
                ctx.log(f"未标定「{cancel_label.replace('弹窗', '')}」(模板 {cancel_key})："
                        f"若弹出提醒弹窗会挡着点不到「{target_label}」——请在标定里补「{cancel_label}」模板",
                        level="warn")
                warned_no_cancel = True
            if cancel_tpl is not None and scene_rect is not None and cur is not None:
                m = vision.match(cur, cancel_tpl, threshold)
                if m is not None:
                    self.click_after_hit(ctx, scene_rect[0] + m[0], scene_rect[1] + m[1])
                    ctx.log(f"{cancel_label}弹窗弹出 → 点「取消」关闭（{m[2]:.3f}）。", level="hit")
                    self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
                    continue

            # 「补充双倍点」弹窗也可能挡在目标前面：先点「确定」关掉再继续
            if self._dismiss_double_point(ctx, cur, scene_rect, threshold):
                continue

            hit = self._match_scene(cur, scene_rect, target_key, threshold, diagnose_on_miss=True)
            if hit is not None:
                self.click_after_hit(ctx, hit[0], hit[1])
                ctx.log(f"点「{target_label}」（{hit[2]:.3f}）。", level="hit")
                if double_gap_sec > 0:
                    self._interruptible_sleep(ctx, self._jitter(double_gap_sec, ctx))
                    ctx.mouse.click(hit[0], hit[1])
                    ctx.log(f"补点「{target_label}」（防首击被吞，间隔 {double_gap_sec:.1f}s）。", level="hit")
                self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
                return True

            if now - last_diag >= 15.0:
                ctx.log(f"等「{target_label}」…（已 {now - (deadline - timeout):.0f}/{timeout:.0f}s）")
                last_diag = now
            self._interruptible_sleep(ctx, self._jitter(0.5, ctx))
        return False

    # ------------------------------------------------------------------
    # 演练：周期性对每个号识别其相关模板
    # ------------------------------------------------------------------
    def _dry_run_selfcheck(self, ctx, assignments, regions, threshold):
        cap_keys = [(k, k) for k in _FLAG_KEYS]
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
                    wctx.log(f"[{role_txt}] 当前屏幕未识别到抓鬼标志（请切到对应界面再看）。")
                if multi and len(assignments) > 1:
                    self._interruptible_sleep(ctx, self._jitter(switch_delay, ctx))
            self._interruptible_sleep(ctx, self._jitter(1.5, ctx))

    # ------------------------------------------------------------------
    # 识别/点击工具（本任务自带一份）
    # ------------------------------------------------------------------
    def _focus(self, ctx):
        try:
            ctx.window.activate()
        except Exception:
            pass

    def _load_flags(self, tc):
        templates = dict(tc.get("templates", {}) or {})
        if not templates.get("clock") and templates.get("gg_nav"):
            templates["clock"] = templates["gg_nav"]   # 兼容旧标定：gg_nav 曾在抓鬼页标，现已迁公共标定
        return {k: vision.load_template(templates.get(k)) if templates.get(k) else None
                for k in _FLAG_KEYS}

    def _scene_rect(self, ctx, regions):
        region = regions.get("scene")
        return ctx.window.region_to_screen_rect(region) if region else ctx.window.rect()

    def _grab_scene(self, ctx, regions):
        rect = self._scene_rect(ctx, regions)
        return ctx.window.grab_screen(rect) if rect else None

    def _match_scene(self, cur, scene_rect, flag_key, threshold, diagnose_on_miss=False):
        tpl = self.flags.get(flag_key)
        if cur is None or tpl is None or scene_rect is None:
            return None
        m = vision.match(cur, tpl, threshold, template_name=flag_key, task_name=self.name, window_rect=scene_rect, diagnose_on_miss=diagnose_on_miss)
        if m is None:
            return None
        return (scene_rect[0] + m[0], scene_rect[1] + m[1], m[2])

    def _find_join_on_row(self, ctx, list_region, entry_screen_xy, threshold, loop):
        """统一实现见 base.Task._find_join_in_column（整列枚举取距离卡片行最近那枚「参加」）。
        抓鬼卡片为 gg_entry；参加按钮用公共标定 join_button。"""
        return self._find_join_in_column(ctx, list_region, entry_screen_xy, threshold, loop,
                                         self.flags.get("join_button"),
                                         self.flags.get("gg_entry"),
                                         max_follow_cap=self._join_row_half(ctx, loop))
