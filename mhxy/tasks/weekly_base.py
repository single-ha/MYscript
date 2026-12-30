# -*- coding: utf-8 -*-
"""
周常任务基类（门派闯关 / 海底世界 / 迷魂塔）。

三个周常的流程骨架相同（user 2026-09-22 拍板），分两个阶段：
  领任务  打开活动列表 → 找到活动卡片 → 点「参加」→ 角色自动寻路到活动 NPC → 点「参加活动」
          三个任务的差异只在最后这个 NPC 对话框按钮（图样文案不同）→ 各自在命名空间里标
          定自己的 confirm 模板即可，代码零差异。
          ★ 海底世界没有 NPC「参加活动」按钮这一步（NEEDS_CONFIRM=False，user 2026-12-30）：
            点完「参加」自动寻路后直接弹「选择玩法」界面 → 点玩法 → 点公共「确认」。
          ★ 门派闯关还要再多点一下「领取任务」（NEEDS_CLAIM_TASK 开关，user 2026-09-28 反馈）：
            点完「参加活动」后点「领取任务」才真正领到任务。该模板(claim_task)是**必标**，
            没标 preflight 直接拒跑；万一某轮等不到这个按钮，仍只提示不阻断（可能已直接进任务场景）。
  做任务  参考进副本后的逻辑：轮询「战斗中标识(battle_flag) / 进入战斗 / 任务栏小闹钟(clock)」：
          · 战斗中标识在 → 战斗中，等
          · 进入战斗在     → 点它发起本场
          · 小闹钟在       → 点它寻路到当前目标（带冷却，防反复重寻）
          · 三样都没 → 累计，连续 clean_need_sec(默认12s) 都检测不到 = 本轮完成

多人与循环（user 拍板）：
  · 三个周常都是多人任务：开跑前先自动组队（复用 tasks.teaming，勾了「已组队」跳过），
    组好后【只驱动队长窗口】，队员由游戏带着进。
  · 做任务判完成 → 自动再开新一轮（回主界面 → 领任务 → 做任务），直到
    中止条件 或 时间上限 time_limit_min（默认60，页面可填）或 用户停止。
  · 中止条件（立即停整）：画面既没有任务迹象，又活动列表里找不到活动卡片、
    或找到卡片但没找到「参加」按钮（含：整段列表翻完无卡片 / 认出卡片连确认多次没「参加」/
    NPC「参加活动」超时 / 点完确认后进不去任务场景）——此时活动不可再开 = 周常自然收尾。

★ 本任务复用 base.Task 的 _find_join_ready（优先公共模板 join_button 在卡片所在列内匹配，
未标定/未命中时 OCR 只在该列右侧按钮区识别「参加」，不点右邻卡片）与 _save_capture/_jitter/_interruptible_sleep 等工具。

子类只写：name / title / description。其余完全通用（标定 spec 见本类 CALIBRATION）。
"""

import time

from ..core import scan
from ..core import vision
from ..core import ocr as ocr_mod
from ..core import window as win_mod
from ..core.teaming import (TeamFormation, TEAM_REQUIRED_REGIONS, TEAM_REQUIRED_TEMPLATES)
from ..ui import ui_state
from ..ui.common import required_templates
from .base import Task

# 每个号/每轮的模板键（card/confirm/enter/claim_task 在任务自身命名空间标定；
# battle_flag / clock 在「任务配置」页全局共享标定，task_config 叠加进本任务 templates）；
# 活动列表「参加」按钮优先用公共模板 join_button 在条目所属列内匹配，未标定或未命中时走 OCR 兜底。
# ⚠ 模板要在这里登记，_load_flags 只按本列表建字典 —— 漏登记 = 运行期永远取不到该模板
#   （踩过：claim_task 漏加 → 这一步永远走「没标定」分支、静默失效）。
# （现移到 WeeklyBaseTask 类属性，子类可覆盖删减步骤）


def without_templates(spec, *drop_keys):
    """派生一份「去掉某些模板行」的标定 spec，让用不到那一步的周常向导里不出现该条目。

    三个周常共用同一份 CALIBRATION（差异只在各自命名空间存的模板图），但「领取任务」只有
    门派闯关要点、且是必标；海底世界连 NPC「参加活动」按钮（confirm）都没有。保留在共用 spec
    里会让用不上的周常也被迫去标一个用不上的图（必标 = 缺了 preflight 直接拒跑），故让子类各自剥掉。
    """
    out = dict(spec)
    out["templates"] = [t for t in spec.get("templates", []) if t[0] not in drop_keys]
    return out


def with_templates(spec, *add_rows):
    """派生一份「追加模板行」的标定 spec，让某个周常多出专属步骤（当前只有海底世界的
    「选择玩法」向导条目）。与 without_templates 对称，避免为单个任务复制整份 CALIBRATION。
    追加行不带可选标记 = 必标，缺了 preflight 拦住（该任务确实用得到）。"""
    out = dict(spec)
    out["templates"] = list(spec.get("templates", [])) + list(add_rows)
    return out


class WeeklyBaseTask(Task):
    name = "weekly_base"
    title = "周常"
    description = "周常基类"
    # 多人任务：先自动组队，再由队长窗口跑两阶段循环（不做逐号轮转）

    # 本任务用到的模板键（子类可覆盖以删减步骤，如门派闯关去掉 confirm/enter/battle_flag）
    # 活动列表「参加」按钮优先用公共模板 join_button 在条目所属列内匹配，未标定或未命中时走 OCR 兜底。
    _FLAG_KEYS = ["card", "confirm", "enter", "battle_flag", "clock", "claim_task",
                  "select_play", "gg_next"]

    CALIBRATION = {
        "regions": [
            ("scene", "主识别区", "留空=整个窗口当识别区（推荐）；战斗/按钮/小闹钟都在这里找", True),
            # activity_list 已在「任务配置」页「全局共享标定」卡统一标定（全任务共用），见 tasks.shared
        ],
        "templates": [
            ("card", "活动卡片", "活动列表里本任务那张卡片，框「图标+文字」、要独特（别的活动长得像）"),
            # 活动卡片右侧「参加」按钮优先用公共模板 join_button 匹配，未标定/未命中走 OCR 兜底
            ("confirm", "NPC「参加活动」按钮", "自动寻路到活动 NPC 后对话框里要点的「参加活动」按钮"
                                              "（每个活动的图样文案不同）"),
            ("enter", "进入战斗按钮", "做任务场景里点它发起战斗的「进入战斗」按钮"),
            ("claim_task", "「领取任务」按钮", "门派闯关专用：点完 NPC「参加活动」之后还要点一下的"
                                             "「领取任务」按钮。海底世界/迷魂塔没有这一步，"
                                             "向导里不会出现该项"),
            # battle_flag / clock 已移到「任务配置」页「全局共享标定」卡，见 tasks.shared
        ],
        "watchlist": False,
    }

    # 点完「参加」自动寻路到 NPC 后，是否要等 NPC 对话框里的「参加活动」按钮（confirm）。
    # 门派闯关/迷魂塔有这一步；海底世界没有（点「参加」自动寻路后直接弹「选择玩法」界面，
    # user 2026-12-30）→ 子类置 False，_do_accept 跳过 confirm 点击，向导里也去掉该项标定。
    NEEDS_CONFIRM = True

    # 点完 NPC「参加活动」之后，是否还要再点一下「领取任务」（user 2026-09-28：门派闯关要）。
    # 做成类属性开关而不是子类各自实现：三个周常共用同一份流程代码，只由这个开关决定走不走这一步，
    # 新增周常想加这步就置 True（再在标定向导里把「领取任务」模板标上，它随之成为必标）。
    NEEDS_CLAIM_TASK = False

    # 点完 NPC「参加活动」后，是否还要再走「选择玩法 → 点公共确认」两步（user 2026-11-19：
    # 海底世界专属；2026-12-30 确认海底世界没有 NPC「参加活动」步骤，点「参加」自动寻路后
    # 直接弹「选择玩法」界面，故海底世界同时置 NEEDS_CONFIRM=False）。select_play=弹出的
    # 「选择玩法」界面里要点的那个玩法；确认按钮复用全局共享 gg_next（「任务配置」页「全局
    # 共享标定」卡里标一次，与抓鬼「确定按钮」同款）。其余周常不走这两步。
    NEEDS_SELECT_PLAY = False

    def __init__(self):
        self.flags = None

    # ==================================================================
    # preflight：自身模板 + 共享（活动区/battle_flag/clock）+ 组队资产
    # ==================================================================
    def preflight(self, ctx):
        problems = []
        tc = ctx.task_cfg(self.name)
        targets = ctx.cfg.get("targets", {})
        wins = ctx.select_windows()
        team_tc = ctx.task_cfg("teaming")
        skip_team = team_tc.get("skip_team", False)

        if skip_team:
            if not wins:
                problems.append("没找到/没选中目标窗口 —— 请先「选择窗口」选好队长所在的号")
        else:
            if not targets.get("multi"):
                problems.append(f"{self.title} 是多人任务：请在「选择窗口」切到多开并选好队长+队员（≥2 个号）")
            if len(wins) < 2:
                problems.append(f"{self.title} 需组队（队长+队员 ≥2 人），当前选中 {len(wins)} 个号")

        cap = team_tc.get("captain_index", 0)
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
            for hk in ("open_team", "open_friend"):
                if not ctx.hotkeys.get(hk):
                    problems.append(f"缺快捷键 {hk} —— 组队要用（请在设置里填）")

        regions = tc.get("regions", {})
        if not regions.get("activity_list"):
            problems.append("『活动列表区域』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（所有任务共用）")
        if not regions.get("activity_card"):
            problems.append("『活动列表卡片大小』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（所有任务共用）")
        templates = tc.get("templates", {})
        # 必标模板直接取 CALIBRATION spec（不写死列表）—— 否则 spec 加了行、preflight 忘了加，
        # 就会变成「向导里让标、preflight 不查」，缺失也能开跑，最后卡在运行期才发现。
        for tk in required_templates(self.CALIBRATION):
            p = templates.get(tk)
            if not p or vision.load_template(p) is None:
                problems.append(f"模板『{tk}』缺失或加载失败 —— 请在标定向导里框选裁图")
        shared_keys = ["battle_flag", "clock"]
        if self.NEEDS_SELECT_PLAY:
            # 海底世界「选择玩法」后要点公共「确认」按钮：复用共享 gg_next（与抓鬼「确定按钮」同款）
            shared_keys.append("gg_next")
        for sk in shared_keys:
            p = templates.get(sk)
            if not p or vision.load_template(p) is None:
                label = {"battle_flag": "战斗界面标志", "clock": "小闹钟(寻路)",
                         "gg_next": "确定按钮(海底世界选玩法后点它确认)"}[sk]
                problems.append(f"『{label}』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（全任务共用）")

        if not ctx.hotkeys.get("open_activity"):
            problems.append("缺快捷键 open_activity（如 alt+c）—— 请在设置里填")

        if not ocr_mod.is_available():
            problems.append("OCR 依赖不可用（rapidocr / onnxruntime）—— 活动列表「参加」OCR 兜底需要它，请安装依赖")

        sizes = {tuple(w.rect()[2:4]) for w in wins if w.rect()}
        if len(sizes) > 1:
            ctx.log("提示：所选号尺寸不一致，多开共用标定可能点偏，建议统一分辨率。", level="warn")

        return (len(problems) == 0), problems

    # ==================================================================
    def _run(self, ctx):
        tc = ctx.task_cfg(self.name)
        team_tc = ctx.task_cfg("teaming")
        loop = tc["loop"]
        regions = tc["regions"]
        threshold = loop["match_threshold"]
        skip_team = team_tc.get("skip_team", False)
        cap = team_tc.get("captain_index", 0)
        self.flags = self._load_flags(tc)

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
            ctx.log("选中窗口不足 2 个（多人任务需队长+队员）；若已自行组好队，请勾选「已组队」。",
                    level="error")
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

        # —— 组队（已组队则跳过），组好后只驱动队长窗口 ——
        cap_no = self._window_no(wins[cap], cap)
        if skip_team:
            ctx.log(f"★ {self.title}：已组队，跳过组队，直接由队长（号{cap_no}）跑周常循环 ★", level="warn")
        else:
            ctx.log(f"★ {self.title}：先组队（队长=号{cap_no}，队员 {len(wins) - 1} 人），"
                    "再由队长跑周常循环（队员由游戏带着进）★", level="warn")
            team = TeamFormation(ctx, assignments, team_tc, dry_run=False)
            ok, reason = team.run_until_formed()
            if ctx.should_stop():
                return
            if not ok:
                ctx.log(f"组队未完成（{reason}），{self.title} 中止。", level="error")
                return
            ctx.log("组队完成，队长开始周常流程…", level="hit")

        self._interruptible_sleep(ctx, self._jitter(0.8, ctx))
        rounds = self._drive(cap_child, loop, regions, threshold)
        ctx.log(f"★ {self.title} 结束：队长完成 {rounds} 轮。★", level="hit")

    # ==================================================================
    # 队长驱动循环：领任务(可跳) → 做任务 → 判完成 → 再开一轮，直到 中止/时间上限/停止
    # ==================================================================
    def _drive(self, ctx, loop, regions, threshold):
        timeout_min = loop.get("time_limit_min", 60) or 0
        start_ts = time.time()
        clean_need = float(loop.get("clean_need_sec", 12))
        poll = max(0.2, float(loop.get("poll_sec", 1.0)))
        clock_cooldown = float(loop.get("step_to", 6))

        rounds = 0            # 已完成的轮数
        fights = 0            # 本轮已点「进入战斗」的场数（仅日志诊断）
        accepted = False      # 已进入任务场景（本回合）；False=要先领任务
        clean_since = None    # 做任务阶段三样轮询标识全无的累计起点
        clock_cool_until = 0.0
        clock_retry_at = 0.0   # 小闹钟首击后的补点时刻（首击一次；超时仍未识别到「进入战斗」再补点一次）
        enter_cool_until = 0.0
        leave_cool_until = 0.0
        last_diag = 0.0
        clock_retry_gap = max(0.0, float(loop.get("clock_retry_gap_sec", 3.0)))

        while not ctx.should_stop():
            now = time.time()
            if timeout_min > 0 and now - start_ts >= timeout_min * 60:
                ctx.log(f"已达时间上限 {timeout_min} 分钟，停止（已完成 {rounds} 轮）。", level="warn")
                break

            rect = self._scene_rect(ctx, regions)
            cur = ctx.window.grab_screen(rect) if rect else None
            in_task = self._any_signal(ctx, cur, rect, threshold)

            if not accepted:
                if in_task:
                    ctx.log("画面已有任务迹象（战斗/进入战斗/小闹钟），跳过领任务直接做任务。",
                            level="hit")
                    accepted = True
                    clean_since = None
                    continue
                # —— 领任务（阻塞单元）；失败 = 中止，整个任务收工 ——
                if not self._do_accept(ctx, loop, regions, threshold):
                    return rounds
                rounds += 1
                accepted = True
                clean_since = None
                continue

            # —— 做任务：单帧推进 ——
            if cur is not None:
                if ui_state.is_present(cur, self.flags, "battle_flag", threshold):
                    # 战斗中：只等，不打断；识别到战斗标识时绝不点小闹钟（并取消待补点）
                    clean_since = None
                    clock_cool_until = 0.0
                    clock_retry_at = 0.0
                    enter_cool_until = 0.0
                    leave_cool_until = 0.0
                else:
                    # ★ 迷魂塔：检测「离开迷魂塔」（战斗不在时，优先级高于 enter/clock）
                    leave_tpl = self.flags.get("leave_maze_tower")
                    if leave_tpl is not None and now >= leave_cool_until:
                        h_leave = self._match_scene(cur, rect, "leave_maze_tower", threshold)
                        if h_leave is not None:
                            self.click_after_hit(ctx, h_leave[0], h_leave[1],
                                                 scene=cur, rect=rect)
                            ctx.log(f"检测到「离开迷魂塔」（{h_leave[2]:.3f}），点击后判定本轮结束。", level="hit")
                            self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
                            self._back_to_main(ctx)
                            accepted = False
                            clean_since = None
                            fights = 0
                            clock_cool_until = 0.0
                            clock_retry_at = 0.0
                            enter_cool_until = 0.0
                            leave_cool_until = now + 2.0
                            continue
                    hit = self._match_scene(cur, rect, "enter", threshold)
                    if hit is not None:
                        # 识别到「进入战斗」按钮：优先点它，且不再需要补点小闹钟
                        clock_retry_at = 0.0
                        if now >= enter_cool_until:
                            self.click_after_hit(ctx, hit[0], hit[1],
                                                 scene=cur, rect=rect)
                            fights += 1
                            ctx.log(f"第 {rounds} 轮第 {fights} 场：点「进入战斗」（{hit[2]:.3f}）。",
                                    level="hit")
                            clean_since = None
                            enter_cool_until = now + 2.0
                            clock_cool_until = 0.0
                            self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
                            continue
                    # 画面里识别到「进入战斗」按钮（哪怕还在点击冷却中）就不点小闹钟。
                    clock_hit = (None if hit is not None
                                 else self._match_scene(cur, rect, "clock", threshold))
                    if clock_retry_at > 0.0 and now >= clock_retry_at:
                        # 首击后超 clock_retry_gap_sec（默认3s）仍没识别到「进入战斗」→ 补点一次；
                        # 画面里找不到小闹钟/已进战斗（外层 battle_flag 分支）不盲点。
                        if clock_hit is not None:
                            self.click_after_hit(ctx, clock_hit[0], clock_hit[1],
                                                 scene=cur, rect=rect)
                            ctx.log(f"点「小闹钟」寻路（{clock_hit[2]:.3f}，"
                                    f"超 {clock_retry_gap:g}s 未见「进入战斗」，补点一次）。", level="hit")
                            clock_cool_until = now + clock_cooldown
                            enter_cool_until = 0.0
                        clock_retry_at = 0.0
                        clean_since = None
                        continue
                    if clock_hit is not None and now >= clock_cool_until:
                        # 小闹钟先只点一次，不连点；3s 内识别到「进入战斗」或战斗标识就不会再补点。
                        self.click_after_hit(ctx, clock_hit[0], clock_hit[1],
                                             scene=cur, rect=rect)
                        ctx.log(f"点「小闹钟」寻路（{clock_hit[2]:.3f}）。", level="hit")
                        clock_retry_at = now + clock_retry_gap
                        clean_since = None
                        clock_cool_until = now + clock_cooldown
                        enter_cool_until = 0.0
                        continue
                    # 等补点小闹钟期间（尚未到 3s）/「进入战斗」按钮仍在时，不累计「三样全无」，
                    # 避免被误判本轮完成。注意不能直接 continue：要继续走到循环底部 sleep，否则会空转。
                    if hit is not None or clock_retry_at > 0.0:
                        clean_since = None
                    else:
                        # 三样轮询标识全无：累计，满 clean_need_sec = 本轮完成 → 开新一轮
                        if clean_since is None:
                            clean_since = now
                        if now - clean_since >= clean_need:
                            ctx.log(f"战斗标识/进入战斗/小闹钟已消失 {clean_need:.0f}s，"
                                    f"判定第 {rounds} 轮完成，开新一轮。", level="hit")
                            self._back_to_main(ctx)
                            accepted = False
                            clean_since = None
                            continue

            # 空闲节流：报进度（区分「等战斗打」与「等三样全无判完成」）
            if now - last_diag >= 15.0:
                if accepted and clean_since is not None:
                    ctx.log(f"等本期结束…（任务迹象已消失 {now - clean_since:.0f}/{clean_need:.0f}s，"
                            f"满 {clean_need:.0f}s 判完成再开新一轮）")
                else:
                    ctx.log(f"做任务推进中…（已打 {fights} 场，完成 {rounds} 轮）")
                last_diag = now
            self._interruptible_sleep(ctx, self._jitter(poll, ctx))
        return rounds

    # ==================================================================
    # 领任务（阻塞单元）：开活动 → 找卡片 → 点参加 → 等NPC → 点参加活动 → 等任务迹象
    # 任何一步失败返回 False（中止已内部日志+截图，由调用方收工）。
    # ==================================================================
    def _do_accept(self, ctx, loop, regions, threshold):
        self._focus(ctx)
        if not ctx.send_hotkey("open_activity"):
            ctx.log("打不开活动界面（open_activity 快捷键未配置），中止。", level="error")
            self._abort_capture(ctx, regions)
            return False
        ctx.log("已打开活动，翻找活动卡片…")
        # 先确认「活动」界面真的弹好了再翻卡片（_wait_activity_ui 内部按标定/未标定等待并打日志）。
        self._wait_activity_ui(ctx, threshold, loop.get("activity_ui_wait_sec", 3.0))

        list_region = regions.get("activity_list")
        rec = {"_join_warned": False, "_nudges": 0, "_low_warned": False}
        r = self._find_card_once(ctx, rec, list_region, loop, regions, threshold)
        if ctx.should_stop():
            return False
        if r == "stopped":
            return False
        if r == "completed":
            ctx.log("该活动卡片显示「完成」，判定本号本任务已完成，结束周常循环。", level="hit")
            return False
        if r != "join_clicked":
            reason = "活动卡片未找到（列表整段翻完）" if r == "abort_no_card" else "认出卡片但没找到「参加」按钮"
            ctx.log(f"领任务中止：{reason}（活动不可参加/已参加）。（已截图存证）", level="error")
            self._abort_capture(ctx, regions)
            return False

        # 点完「参加」→ 角色自动寻路到 NPC → 等对话框出「参加活动」按钮（每个活动模板不同）。
        # 海底世界没有这一步（NEEDS_CONFIRM=False）：自动寻路后直接弹「选择玩法」界面。
        if self.NEEDS_CONFIRM:
            npc_to = loop.get("npc_dialog_sec", 60)
            if not self._click_when(ctx, "confirm", "参加活动", regions, threshold, npc_to):
                ctx.log("等 NPC 对话框「参加活动」按钮超时，中止。", level="error")
                self._abort_capture(ctx, regions)
                return False
            ctx.log("已点「参加活动」，等进入任务场景…")
        # 门派闯关：点完「参加活动」后还要点一下「领取任务」（只在开关打开时走，且不阻断流程）
        if self.NEEDS_CLAIM_TASK:
            self._do_claim_task(ctx, loop, regions, threshold)
        # 海底世界：点完「参加」自动寻路后直接弹「选择玩法」界面 → 点玩法 → 点公共「确认」
        # （user 2026-11-19；2026-12-30 确认没有 NPC「参加活动」按钮这一步）
        if self.NEEDS_SELECT_PLAY:
            if not self._do_select_play(ctx, loop, regions, threshold):
                return False
        enter_wait = loop.get("enter_wait_sec", 30)
        if not self._wait_task_enter(ctx, loop, regions, threshold, enter_wait):
            ctx.log(f"{enter_wait:.0f}s 内没等到任务迹象（战斗/进入战斗/小闹钟），中止。", level="error")
            self._abort_capture(ctx, regions)
            return False
        return True

    def _do_claim_task(self, ctx, loop, regions, threshold):
        """门派闯关：点完 NPC「参加活动」后再点「领取任务」。返回是否点到。

        claim_task 是**必标**模板（没标 preflight 就拦住不让跑），所以这里「没标」只可能是
        标完之后模板文件被删了之类的意外——仍只提示不崩，绝不因为它把整轮流程带走。"""
        if not (self.flags or {}).get("claim_task"):
            ctx.log("⚠「领取任务」模板读不到（本该由 preflight 拦住）→ 跳过这一步继续。", level="warn")
            return False
        wait = float(loop.get("claim_task_sec", 5.0))
        if self._click_when(ctx, "claim_task", "领取任务", regions, threshold, wait):
            return True
        ctx.log(f"{wait:.0f}s 内没看到「领取任务」按钮 → 跳过（可能已直接进任务场景）。")
        return False

    def _do_select_play(self, ctx, loop, regions, threshold):
        """海底世界：点完活动卡片「参加」自动寻路到 NPC 后直接弹「选择玩法」界面 → 点玩法
        → 点公共「确认」按钮（没有单独的 NPC「参加活动」按钮步骤）。

        两步都用 _click_when（等按钮出现就点、超时返回 False）。任一步超时 = 中止整轮并截图存证
        （和领任务其它步骤同规格——这两步是进任务场景的必经环节，缺了后面等不到任务迹象也是中止）。
        确认按钮复用全局共享 gg_next（tasks.shared.templates.「确定按钮」，与抓鬼同款），不单独标。
        """
        sel_wait = float(loop.get("select_play_sec", 20))
        if not self._click_when(ctx, "select_play", "选择玩法", regions, threshold, sel_wait):
            ctx.log(f"等「选择玩法」界面超时（{sel_wait:.0f}s），中止。", level="error")
            self._abort_capture(ctx, regions)
            return False
        ok_wait = float(loop.get("select_play_confirm_sec", 15))
        if not self._click_when(ctx, "gg_next", "确认", regions, threshold, ok_wait):
            ctx.log(f"点完「选择玩法」后等公共「确认」按钮超时（{ok_wait:.0f}s），中止。", level="error")
            self._abort_capture(ctx, regions)
            return False
        return True

    # ---- 找卡片 → 点「参加」：返回 "join_clicked" / "completed" / "abort_no_card" / "abort_no_join" / "stopped" ----
    def _find_card_once(self, ctx, rec, list_region, loop, regions, threshold):
        tpl = self.flags.get("card")
        # 找活动卡片直接用全局识别阈值（原「卡片专属阈值 card_match_threshold」已并入全局阈值）。
        card_cut = threshold

        def grab_rect():
            return (ctx.window.region_to_screen_rect(list_region)
                    if list_region else ctx.window.rect())

        def probe(scene, rect):
            hit = vision.match(scene, tpl, card_cut,
                               template_name="card", task_name=self.name, window_rect=rect) if scene is not None else None
            if hit is None:
                rec["_join_warned"] = False
                rec["_nudges"] = 0
                return scan.SCROLL, None
            entry_xy = (rect[0] + hit[0], rect[1] + hit[1])
            # 认出卡片后连确认几次「参加」（卡片贴列表边缘被裁/按钮错位时 _find_join_ready 自动微滚补全）
            for _ in range(max(1, int(loop.get("join_confirm_tries", 3)))):
                r = self._find_join_ready(ctx, rec, list_region, entry_xy, threshold, loop, entry_tpl=tpl)
                if r == "completed":
                    ctx.log(f"找到活动卡片（{hit[2]:.3f}）且显示「完成」标识，判定本号该周常已完成。", level="hit")
                    return scan.ACCEPT, {"completed": True}
                if r is not None and r != "nudged":
                    self.click_after_hit(ctx, r[0], r[1])
                    ctx.log(f"找到活动卡片（{hit[2]:.3f}）→ 点「参加」（{r[2]:.3f}），开始寻路到 NPC。",
                            level="hit")
                    self._interruptible_sleep(ctx, self._jitter(0.5, ctx))
                    return scan.ACCEPT, {"join": True}
                if r == "nudged":
                    return scan.STAY, None
                self._interruptible_sleep(ctx, self._jitter(0.15, ctx))
            ctx.log("认出活动卡片但连确认多次都没识别到其「参加」按钮 → 判不可参加，中止"
                    "（OCR 识别「参加」失败请看日志/留证截图）。", level="warn")
            # 判定中止前再强制存一张「标注了查找范围」的留证图（不受 8s 节流影响，
            # 保证中止现场一定有一张能看出查找列/行带/OCR 文字框的图）。
            self._capture_join_unknown(ctx, list_region, entry_xy, loop, force=True)
            return scan.ACCEPT, {"abort_no_join": True}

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
        if res.stopped:
            return "stopped"
        if res.found:
            if res.payload and res.payload.get("completed"):
                return "completed"
            return "join_clicked" if res.payload and res.payload.get("join") else "abort_no_join"
        ctx.log("活动列表翻找活动卡片多次未果。", level="warn")
        return "abort_no_card"

    # ---- 等「任务迹象」出现（进任务场景）：timeout 内任一迹象即算进了 ----
    def _wait_task_enter(self, ctx, loop, regions, threshold, timeout):
        deadline = time.time() + timeout
        scene_rect = self._scene_rect(ctx, regions)
        while not ctx.should_stop():
            cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
            if self._any_signal(ctx, cur, scene_rect, threshold):
                ctx.log("任务迹象已出现，进入做任务阶段。", level="hit")
                return True
            if time.time() > deadline:
                return False
            self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
        return False

    # ==================================================================
    # 做任务阶段的「任务迹象」判定：战斗标识 / 进入战斗 / 小闹钟 任一在
    # ==================================================================
    def _any_signal(self, ctx, cur, rect, threshold):
        if cur is None:
            return False
        if self.flags.get("battle_flag") is not None \
                and ui_state.is_present(cur, self.flags, "battle_flag", threshold):
            return True
        if self._match_scene(cur, rect, "enter", threshold) is not None:
            return True
        if self._match_scene(cur, rect, "clock", threshold) is not None:
            return True
        return False

    # ==================================================================
    # 工具
    # ==================================================================
    def _back_to_main(self, ctx):
        """开新一轮前先把窗口带回主界面（ESC 逐层关面板）；失败打日志不拦流程。"""
        self._focus(ctx)
        try:
            st = ui_state.back_to_main_screen(ctx.cfg, ctx.window)
        except Exception as e:
            ctx.log(f"回主界面异常（已忽略，仍尝试开活动）：{e}", level="warn")
            return
        if st is True:
            ctx.log("已回到主界面，再开新一轮。")
        elif st is None:
            ctx.log("无法判断主界面（大概率没标定「商城图标」），照旧开新一轮。", level="warn")
        else:
            ctx.log("回主界面兜底未成功（面板没关掉或商城图标没认到），仍尝试开活动。", level="warn")

    def _abort_capture(self, ctx, regions):
        """中止存证截图（状态下发前抓一张现场图，方便核对该号卡在哪）。"""
        try:
            self._save_capture(ctx, self._grab_scene(ctx, regions), "weekly_abort")
        except Exception:
            pass

    def _load_flags(self, tc):
        templates = tc.get("templates", {})
        return {k: vision.load_template(templates.get(k)) if templates.get(k) else None
                for k in self._FLAG_KEYS}

    def _scene_rect(self, ctx, regions):
        region = regions.get("scene")
        return ctx.window.region_to_screen_rect(region) if region else ctx.window.rect()

    def _grab_scene(self, ctx, regions):
        rect = self._scene_rect(ctx, regions)
        return ctx.window.grab_screen(rect) if rect else None

    def _match_scene(self, cur, scene_rect, flag_key, threshold):
        """在整张 scene 里匹配 flag_key，命中返回屏幕绝对 (x,y,score)，否则 None。"""
        tpl = self.flags.get(flag_key)
        if cur is None or tpl is None or scene_rect is None:
            return None
        m = vision.match(cur, tpl, threshold, template_name=flag_key, task_name=self.name, window_rect=scene_rect, diagnose_on_miss=True)
        if m is None:
            return None
        return (scene_rect[0] + m[0], scene_rect[1] + m[1], m[2])

    def _click_when(self, ctx, flag_key, label, regions, threshold, timeout):
        deadline = time.time() + timeout
        last_diag = 0.0
        scene_rect = self._scene_rect(ctx, regions)
        while not ctx.should_stop():
            cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
            hit = self._match_scene(cur, scene_rect, flag_key, threshold)
            if hit is not None:
                self.click_after_hit(ctx, hit[0], hit[1], scene=cur, rect=scene_rect)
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

    def _focus(self, ctx):
        try:
            ctx.window.activate()
        except Exception:
            pass
