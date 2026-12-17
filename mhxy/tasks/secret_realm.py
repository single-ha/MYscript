# -*- coding: utf-8 -*-
"""
秘境降妖任务（游戏自带自动战斗，脚本只做导航 + 监控 + 关键点击）。

用户描述的真实流程（每个号一轮）：

  开「活动」(快捷键 Alt+C) → 在活动列表里找到那张活动卡片 → 点该行【右侧的「参加」按钮】
  → 弹出对话框 → 点「秘境降妖」选项
  → (可选) 若出现「选择副本」界面 → 点【屏幕左下角】的「进入」按钮
     ⚠ 几个副本的「进入」按钮长得一模一样，只能靠【位置】区分——故只在 scene 的左下角比例框里匹配。
     「确定」只在【选了副本】后才弹（不选副本没有确认键）。
→ 点「确定」(选了副本才有)→ 点「继续挑战」
   ⚠ 等「继续挑战」超时（默认 20s 还没出现）= 今日秘境已完成（次数用完/无后续关卡可战），
     不再续跑，直接判定该号本任务完成、进入下个任务（日常里即切换下一步）。
   → 没有「挑战」按钮、也不会自动战斗：任务栏区域标定（nav_region）的中心
     → 角色自动寻路到 NPC → 自动战斗开始（点完继续挑战后画面右侧出现的是该任务栏条目）
   → 难度关卡不再自动：实时盯「进入战斗」按钮，一出现就点它续战（累计点击数）。
  → 结束判定（转「离开」）四条：
     ①命中「失败」标志 → 先点掉失败结算，「离开」按钮才点得到；
     ②用 OCR 在任务栏区域(nav_region)识别到「通关」→ 一轮秘境已打完，立刻判本轮结束、去点「离开」
       （连续 2 次命中才确认，避免过场闪帧误判；不必等战斗次数凑满或非战斗计时）；
     ③累计点「进入战斗」达 N 次（N = 难度关卡战斗次数，配置卡可调）后、当前处于非战斗态
       且**非战斗态已连续维持 10s 以上**（防止过场/切换动画被误判为战斗结束）
       （未匹配到共享「战斗界面标志」battle_flag）→ 点「离开」退出秘境。
        注意：每次点完「进入战斗」先等约 1s 再判战斗态，避免过场被误判为已结束。
      ④单轮计时超过 battle_timeout_sec（默认 3600s）仍未结束 → 强制切「离开」收尾。
  → 每个号只进一次秘境（不再重开活动多轮）。

★ 多开轮转（用户要求「多号之间每一步都轮转」）：
  每个号各持一份状态(record)，主循环对每个号【各推进一小步】(非阻塞)，号与号之间逐步轮转——
  这样 号1 在自动战斗时，可以去把 号2/号3 也开起来，再回头照看 号1。鼠标光标全局唯一，故单线程轮转、
  操作某号前先 activate() 切前台。单开=列表只有一个号、同走这套轮转。

导航靠 ctx.send_hotkey(动作名)（键位在 config.hotkeys，用户可按游戏「系统设置-快捷键」核对）。

停止：①所有号都结束（各自点完「离开」）②时间上限分钟(安全网) ③手动停止/鼠标甩左上角 failsafe。
任务始终实跑（无演练模式）；先预飞自检模板齐全再开跑。
"""

import time

from ..core import vision
from ..core import ocr as ocr_mod
from ..core import window as win_mod
from ..core import rotation
from ..core import scan
from ..core import input as input_mod
from ..ui import ui_state
from .base import Task, register

# 每个号的状态机状态（非阻塞：每访问一次只推进一步）
S_OPEN_ACTIVITY = "OPEN_ACTIVITY"   # 发活动快捷键
S_FIND_CARD = "FIND_CARD"           # 活动列表里滚轮找卡片 → 点「参加」
S_SELECT = "SELECT"                 # 等对话框 → 点「秘境降妖」
S_DUNGEON = "DUNGEON"               # (可选)等「选择副本」→ 点左下角「进入」；超时无则跳过
S_CONFIRM = "CONFIRM"               # (选了副本才有)点「确定」
S_CONTINUE = "CONTINUE"             # 点「继续挑战」
S_NAV = "NAV"                       # 点右侧任务栏秘境条目寻路到NP→开始自动战斗 → 进战斗监控
S_BATTLE = "BATTLE"                 # 自动战斗中：盯「进入战斗」续战 + 判失败/超时
S_LEAVE = "LEAVE"                   # 失败/超时后：点「离开」收尾本轮

# 模板键（用 sr_ 前缀，避免与运镖/宝图同名模板在磁盘互相覆盖——存盘按 templates/tm_<key>.png）。
# 战斗标识与「参加」按钮走公共共享模板 tasks.shared.templates（「任务配置」页「全局共享标定」卡标定，全任务共用），
# task_config 已把它们叠加进本任务 templates，用同 key（battle_flag / join_button）读，不必各自标。
_FLAG_KEYS = ["sr_entry", "sr_select", "sr_dungeon_enter", "sr_confirm",
              "sr_continue", "sr_enter_battle", "sr_leave",
              "sr_fail", "battle_flag", "join_button"]
# 必备：缺失则 preflight 阻断。（通关改由 nav_region 的 OCR 判定，sr_clear 模板标定已删除。）
# 参加按钮 join_button 走共享注入，也列入此表让 preflight 一并拦截（缺失时指路到「全局共享标定」卡）。
_REQUIRED_FLAGS = ["sr_entry", "sr_select",
                   "sr_continue", "sr_enter_battle", "sr_leave",
                   "join_button"]


@register
class SecretRealmTask(Task):
    name = "secret_realm"
    title = "秘境降妖"
    description = "自动开活动→参加→秘境降妖→选副本/确定/继续挑战/点任务栏区域中心寻路→盯进入战斗续战，失败或难度关卡战满即离开（支持多开轮转）"
    CHAINS_PER_WINDOW = True   # 可做「日常·每窗口独立链」

    CALIBRATION = {
        "regions": [
            ("scene", "主识别区", "留空=整个窗口当识别区(推荐)；对话框/各按钮/失败等标志都在这里找", True),
            # activity_list 已在「任务配置」页「全局共享标定」卡统一标定（全任务共用），见 tasks.shared
            ("nav_region", "任务栏区域", "点「继续挑战」后画面右侧任务栏里的当前秘境任务条目所在区域；"
                                        "脚本直接点这个区域的中心触发寻路（原来框 sr_nav 模板的标定已删除）"),
        ],
        "templates": [
            ("sr_entry", "活动卡片入口", "活动列表里要点「参加」的那张卡片，框图标+文字、要独特"),
            # 「参加」按钮已统一到「任务配置」页「全局共享标定」卡（join_button），这里不再单列，旧标定自动迁移
            ("sr_select", "「秘境降妖」选项", "点参加后弹出的对话框里那个「秘境降妖」选项/按钮"),
            ("sr_dungeon_enter", "「进入」按钮", "若有「选择副本」界面，框左下角那个「进入」按钮。"
                                                       "几个进入长得一样，运行时只在左下角比例框里找；没有选副本环节可不标", True),
            ("sr_confirm", "「确定」按钮", "选完副本后弹出的「确定」按钮；不选副本就没有这一步，可不标", True),
            ("sr_continue", "「继续挑战」按钮", "确定后出现的「继续挑战」按钮"),
            # 右侧任务栏不再框模板：改在「区域」页标 nav_region，运行直接点区域中心。
            ("sr_enter_battle", "「进入战斗」按钮", "难度关卡处不再自动、需要手动点的「进入战斗」按钮（监控期一出现就点）"),
            ("sr_leave", "「离开」按钮", "失败/通关后点的「离开」按钮，点它退出秘境"),
            ("sr_fail", "「失败」标志", "战斗失败时屏幕上的「失败」字样/弹窗，判定该退出（先点它结算，离开才点得到）", True),
            # 战斗界面标志 battle_flag 走「任务配置」页「全局共享标定」卡统一标定（全任务共用），
            # 用于判「非战斗态」（结束判定）：未匹配到它=非战斗。
        ],
        "watchlist": False,
    }

    # ------------------------------------------------------------------
    def preflight(self, ctx):
        tc = ctx.task_cfg(self.name)
        problems = []
        regions = tc.get("regions", {})
        templates = tc.get("templates", {})

        # activity_list 属公共区域（全任务共用），在「任务配置」页标定；task_config 已把 tasks.shared 叠加进来，直接读即可
        for rk, label in [("activity_list", "活动列表区域"), ("activity_card", "活动列表卡片大小")]:
            if not regions.get(rk):
                problems.append(f"『{label}』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（所有任务共用）")

        # 右侧任务栏改为区域点击：不再靠 sr_nav 模板，必须标出 nav_region 才能点中心寻路。
        if not regions.get("nav_region"):
            problems.append("『任务栏区域』未标定 —— 请在秘境标定向导里框选右侧任务栏的秘境任务条目区域")

        for tk in _REQUIRED_FLAGS:
            path = templates.get(tk)
            if not path or vision.load_template(path) is None:
                if tk == "join_button":
                    problems.append("『参加按钮』未标定 —— 请到「任务配置」页「全局共享标定」卡框选（全任务共用）")
                else:
                    problems.append(f"模板『{tk}』缺失或加载失败 —— 请在标定向导里框选裁图")

        if not ctx.hotkeys.get("open_activity"):
            problems.append("打开『活动』缺快捷键：请在 config.hotkeys.open_activity 填上（如 alt+c）")

        if not ctx.select_windows():
            problems.append(f"没找到/没选中目标窗口（标题含「{ctx.window.title_substr}」）"
                            "，请先打开游戏并在「选择窗口」里选好")

        # 可选模板缺失只提示
        for tk, label in [("sr_dungeon_enter", "选副本-进入"), ("sr_confirm", "确定(选副本后才有)"),
                          ("sr_fail", "失败"), ("battle_flag", "战斗界面标志(判非战斗态/结束)")]:
            if not templates.get(tk) or vision.load_template(templates.get(tk)) is None:
                ctx.log(f"提示：可选模板『{tk}』({label})未标定，将降级处理（可靠性略降）。", level="warn")

        # 通关判定完全依赖 OCR（nav_region 里认「通关」）：依赖缺失应明确拦截而不是静默降级。
        if not ocr_mod.is_available():
            problems.append("OCR 依赖不可用（需 rapidocr + onnxruntime）—— 无法用任务栏区域识别『通关』结束判定")

        return (len(problems) == 0), problems

    # ------------------------------------------------------------------
    def _run(self, ctx):
        tc = ctx.task_cfg(self.name)
        loop = tc["loop"]
        regions = tc["regions"]
        dry_run = False
        threshold = loop["match_threshold"]
        self.flags = self._load_flags(tc)
        self.battle_rounds = max(1, int(loop.get("battle_rounds", 3)))

        multi = ctx.cfg.get("targets", {}).get("multi", False)
        switch_delay = ctx.cfg.get("targets", {}).get("switch_delay_sec", 0.15)
        tick = loop.get("tick_interval_sec", 0.5)

        time_limit = loop.get("time_limit_min", 0) or 0
        start_ts = time.time()
        deadline = start_ts + time_limit * 60 if time_limit > 0 else None

        if not self._is_admin():
            ctx.log("⚠ 当前非管理员权限：游戏在前台时鼠标/键盘注入可能被 UIPI 拦截。"
                    "请用『以管理员身份运行』重开。", level="warn")

        contexts = self._resolve_contexts(ctx, multi)
        if not contexts:
            ctx.log("没找到/没选中目标窗口，已停止。", level="error")
            return

        if dry_run:
            ctx.log("演练模式：只对各号当前屏幕做『各标志识别自检』，不发快捷键/不点关键操作。"
                    + ("多号逐个扫描。" if multi else ""), level="warn")
            self._dry_run_selfcheck(ctx, contexts, multi, regions, threshold, switch_delay, deadline)
            return

        ctx.log(f"★ 实战模式：{('多开轮转 ' + str(len(contexts)) + ' 个号' if multi else '单号')}，"
                f"难度关卡战斗次数 {self.battle_rounds}，号与号之间逐步轮转 ★", level="warn")
        if time_limit > 0:
            ctx.log(f"时间上限 {time_limit} 分钟（到点自停）。每号每轮终止条件是 失败 或 时长超时。")

        records = [self._new_record(c) for c in contexts]
        rotation.run_rotation(self._make_rotation(
            ctx, records,
            lambda rec: self._step_once(rec["ctx"], rec, loop, regions, threshold),
            multi, switch_delay, tick, time_limit))

        if all(r["done"] for r in records):
            ctx.log("所有号都已跑满轮数/结束。")
        total = sum(r["runs"] for r in records)
        ctx.log(f"已停止。共完成 {total} 轮秘境，用时 {(time.time() - start_ts) / 60:.1f} 分钟。")

    # ------------------------------------------------------------------
    # 日常·每窗口独立链：暴露「单窗口一份 record + 单步推进函数」
    # ------------------------------------------------------------------
    def make_chain_driver(self, wctx):
        """给定单窗口上下文，返回 (record, step_fn)。step_fn() 推进该窗口本任务状态机一步
        （沿用 run() 同款 _step_once），record["done"]=本任务在该窗口完成。
        与 run() 共用 _new_record/_step_once，不自跑 rotation、不切前台（由日常总轮转统一切）。

        ⚠ 日常链不走 _run()，所以本任务自己的 time_limit_min 必须在这里兜住：
        到点先切 S_LEAVE 走正常「离开」收尾（未进秘境就直接结束），离开流程再超时
        step_timeout_sec+5s 才强制 done，避免把号留在副本里或卡死日常链。"""
        tc = wctx.task_cfg(self.name)
        loop = tc["loop"]
        regions = tc["regions"]
        threshold = loop["match_threshold"]
        self.flags = self._load_flags(tc)
        self.battle_rounds = max(1, int(loop.get("battle_rounds", 3)))
        rec = self._new_record(wctx)
        try:
            time_limit = float(loop.get("time_limit_min", 0) or 0)
        except (TypeError, ValueError):
            time_limit = 0.0
        deadline = time.time() + time_limit * 60 if time_limit > 0 else None
        try:
            leave_grace = max(5.0, float(loop.get("step_timeout_sec", 20)) + 5.0)
        except (TypeError, ValueError):
            leave_grace = 25.0
        timeup_logged = False

        def step_once():
            nonlocal timeup_logged
            now = time.time()
            if deadline and now >= deadline:
                if not timeup_logged:
                    timeup_logged = True
                    rec["timeup"] = True
                    wctx.log(f"已达秘境时间上限 {time_limit:g} 分钟，切到「离开」收尾。", level="warn")
                    if rec.get("entered_battle"):
                        self._goto(rec, S_LEAVE)
                    else:
                        wctx.log("尚未进入秘境战斗，时间上限到 → 直接结束该号。", level="warn")
                        rec["done"] = True
                if rec.get("done"):
                    return
                if not rec.get("t_timeup"):
                    rec["t_timeup"] = now
                if now - rec["t_timeup"] >= leave_grace:
                    wctx.log("时间上限后的离开收尾超时，强制结束该号。", level="warn")
                    rec["done"] = True
                    return
                self._step_once(wctx, rec, loop, regions, threshold)
                return
            self._step_once(wctx, rec, loop, regions, threshold)

        return rec, step_once

    # ------------------------------------------------------------------
    # 多开轮转：上下文与每号状态记录
    # ------------------------------------------------------------------
    def _resolve_contexts(self, ctx, multi):
        """按选择把目标窗口包成「要轮转的上下文」列表。
        单开→复用主 ctx 并绑到选中的那个窗口；多开→每号一个子上下文(带「号N」标签，日志自动加前缀)。"""
        wins = ctx.select_windows()
        if not wins:
            return []
        if multi:
            return [ctx.make_child(w, f"号{self._window_no(w, i)}") for i, w in enumerate(wins)]
        ctx.window = wins[0]
        return [ctx]

    @staticmethod
    def _new_record(wctx):
        """每个号一份独立状态。轮转时按 state 各推进一步，互不干扰。"""
        return {"ctx": wctx, "state": S_OPEN_ACTIVITY, "t_state": 0.0,
                "t_battle": 0.0, "t_diag": 0.0, "scrolls": 0,
                "picked_dungeon": False, "entered_battle": False,
                "eb_clicks": 0, "t_eb": 0.0, "t_non_battle": 0.0,
                "t_clear_ocr_check": 0.0, "t_clear_ocr_hit1": 0.0,
                "timeup": False, "t_timeup": 0.0,
                "runs": 0, "recover": 0, "done": False, "dead_logged": False}

    @staticmethod
    def _goto(rec, state):
        rec["state"] = state
        rec["t_state"] = time.time()

    @staticmethod
    def _state_elapsed(rec):
        return time.time() - rec["t_state"]

    # ------------------------------------------------------------------
    # 单步推进：按这个号的 state 做【一小步】非阻塞动作，然后立刻返回（好轮转到下一个号）
    # ------------------------------------------------------------------
    def _step_once(self, ctx, rec, loop, regions, threshold):
        st = rec["state"]
        if st == S_OPEN_ACTIVITY:
            self._do_open_activity(ctx, rec, loop, regions, threshold)
        elif st == S_FIND_CARD:
            self._do_find_card(ctx, rec, loop, regions, threshold)
        elif st == S_SELECT:
            self._do_select(ctx, rec, loop, regions, threshold)
        elif st == S_DUNGEON:
            self._do_dungeon(ctx, rec, loop, regions, threshold)
        elif st == S_CONFIRM:
            self._do_confirm(ctx, rec, loop, regions, threshold)
        elif st == S_CONTINUE:
            self._do_continue(ctx, rec, loop, regions, threshold)
        elif st == S_NAV:
            self._do_nav(ctx, rec, loop, regions, threshold)
        elif st == S_BATTLE:
            self._do_battle(ctx, rec, loop, regions, threshold)
        elif st == S_LEAVE:
            self._do_leave(ctx, rec, loop, regions, threshold)

    # ---- 开活动 ----
    def _do_open_activity(self, ctx, rec, loop, regions, threshold):
        self._focus(ctx)
        if not ctx.send_hotkey("open_activity"):
            ctx.log("打不开活动界面（open_activity 快捷键未配置），放弃该号。", level="error")
            rec["done"] = True
            return
        ctx.log("已打开活动，翻找秘境降妖卡片…")
        # 先确认「活动」界面真的弹好了再翻卡片（标了 activity_ui_flag 生效；未标/超时退回原固定等待）。
        if not self._wait_activity_ui(ctx, threshold, loop.get("activity_ui_wait_sec", 3.0)):
            self._interruptible_sleep(ctx, self._jitter(0.6, ctx))
        # 切到「日常活动」标签再找卡：各号各自记住上次页签，停在别的标签时面板开着却没有秘境卡
        # （daily_activity_tab 未标定/匹配失败静默跳过，与抓鬼/副本一致）。
        self._click_daily_activity_tab(ctx, threshold)
        rec["scrolls"] = 0
        self._goto(rec, S_FIND_CARD)

    # ---- 找卡片 → 点「参加」----
    #   用户要求：滚轮查找在【同一个号】上一气呵成跑完（找到/翻完才轮转下个号），不在滚动中途返回。
    #   故用内部 while 把整段查找做完再返回；每滚一屏后自等 scroll_settle_sec 让画面落定。仍勤查 should_stop。
    def _do_find_card(self, ctx, rec, loop, regions, threshold):
        list_region = regions.get("activity_list")

        def grab_rect():
            return (ctx.window.region_to_screen_rect(list_region)
                    if list_region else ctx.window.rect())

        def probe(scene, rect):
            hit = vision.match(scene, self.flags.get("sr_entry"), threshold,
                               template_name="sr_entry", task_name=self.name, window_rect=rect) if scene is not None else None
            if hit is None:
                rec["_join_warned"] = False
                rec["_nudges"] = 0
                return scan.SCROLL, None
            cx, cy, score = hit
            entry_xy = (rect[0] + cx, rect[1] + cy)
            r = self._find_join_ready(ctx, rec, list_region, entry_xy, threshold, loop,
                                      entry_tpl=self.flags.get("sr_entry"))
            if r == "completed":
                ctx.log(f"找到卡片（{score:.3f}）且显示「完成」标识，判定该号今日已完成。", level="hit")
                return scan.ACCEPT, {"completed": True}
            if r is not None and r != "nudged":
                self.click_after_hit(ctx, r[0], r[1])
                ctx.log(f"找到卡片（{score:.3f}）→ 点「参加」（{r[2]:.3f}），等对话框。", level="hit")
                return scan.ACCEPT, r
            if r != "nudged":
                # 卡片完整显示仍没找到「参加」→ 告警一次+原地重试（走 scroll_search 的 STAY）。
                if not rec["_join_warned"]:
                    rec["_join_warned"] = True
                    ctx.log("认出卡片但「参加」按钮一直没出现（已自动微滚补全；检查公共标定 join_button 模板/阈值），原地重试。", level="warn")
            # 认出条目但没找到参加：不滚动（会滚走目标），原地重试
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
            if isinstance(res.payload, dict) and res.payload.get("completed"):
                rec["done"] = True
                return
            self._goto(rec, S_SELECT)
            return
        if res.stopped:
            return
        ctx.log("翻找秘境降妖卡片多次未果。", level="warn")
        self._recover_window(ctx, rec, loop, regions)

    # ---- 等对话框 → 点「秘境降妖」（必备，超时则恢复）----
    def _do_select(self, ctx, rec, loop, regions, threshold):
        if self._try_click(ctx, rec, regions, threshold, "sr_select", "秘境降妖", S_DUNGEON):
            return
        if self._state_elapsed(rec) > loop.get("dialog_timeout_sec", 30):
            ctx.log("等「秘境降妖」对话框超时。", level="warn")
            self._recover_window(ctx, rec, loop, regions)

    # ---- (可选)选副本：点左下角「进入」；短超时内没出现就跳过 ----
    def _do_dungeon(self, ctx, rec, loop, regions, threshold):
        tpl = self.flags.get("sr_dungeon_enter")
        if tpl is None:
            rec["picked_dungeon"] = False
            self._goto(rec, S_CONTINUE)
            return
        box = loop.get("dungeon_enter_box", [0.0, 0.5, 0.55, 1.0])
        hit = self._match_subregion(ctx, regions, tpl, threshold,
                                    (box[0], box[2]), (box[1], box[3]))
        if hit is not None:
            self.click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"选择副本：点左下角「进入」（{hit[2]:.3f}）。", level="hit")
            rec["picked_dungeon"] = True
            self._interruptible_sleep(ctx, self._jitter(0.5, ctx))
            self._goto(rec, S_CONFIRM)
            return
        if self._state_elapsed(rec) > loop.get("dungeon_select_wait_sec", 6):
            ctx.log("未出现「选择副本-进入」，跳过（本次无需选副本）。")
            rec["picked_dungeon"] = False
            self._goto(rec, S_CONTINUE)

    # ---- 「确定」：只在选了副本后才会出现；点不到就超时跳过（容错）----
    def _do_confirm(self, ctx, rec, loop, regions, threshold):
        if not rec["picked_dungeon"]:
            # 没选副本就没有确认键，直接进继续挑战（理论上不会进到这分支，双保险）
            self._goto(rec, S_CONTINUE)
            return
        if self._try_click(ctx, rec, regions, threshold, "sr_confirm", "确定", S_CONTINUE):
            return
        if self._state_elapsed(rec) > loop.get("step_timeout_sec", 20):
            ctx.log("等「确定」超时，继续。", level="warn")
            self._goto(rec, S_CONTINUE)

    # ---- 「继续挑战」（超时=今日秘境已完成：判该号完成、不续跑，进下个任务）----
    def _do_continue(self, ctx, rec, loop, regions, threshold):
        if self._try_click(ctx, rec, regions, threshold, "sr_continue", "继续挑战", S_NAV, post_click_sleep=1.0):
            return
        if self._state_elapsed(rec) > loop.get("step_timeout_sec", 20):
            ctx.log("等「继续挑战」超时 → 判定该号秘境已完成（今日次数用完/无后续关卡可战），"
                    "不再续跑，进入下个任务。", level="warn")
            rec["done"] = True

    # ---- 点任务栏区域中心寻路到NPC → 自动战斗开始（不再匹配 sr_nav 模板）----
    #   首击常被游戏当成「聚焦/选中」吞掉，需隔 nav_double_gap_sec 补点一次。
    def _do_nav(self, ctx, rec, loop, regions, threshold):
        # 右侧任务栏不再靠模板匹配：直接点任务栏区域标定的中心。区域是窗口内 [x,y,w,h]。
        nav_region = regions.get("nav_region")
        nav_rect = ctx.window.region_to_screen_rect(nav_region) if nav_region else None
        center = ctx.window.region_center_screen(nav_region) if nav_region else None
        if center is None:
            if self._state_elapsed(rec) > loop.get("step_timeout_sec", 20):
                ctx.log("任务栏区域未标定或窗口无效，无法点击寻路；仍进入战斗监控（靠 进入战斗/失败 兜底）。",
                        level="warn")
                self._enter_battle(rec)
            return

        x, y = center
        scene_rect = self._scene_rect(ctx, regions)
        cur = ctx.window.grab_screen(scene_rect)
        self._diag_nav(ctx, cur, scene_rect, loop, "区域中心", (x, y), nav_rect)  # [调试] 仅开关开时走
        self._diag_click(ctx, cur, scene_rect, loop, "任务栏区域", (x, y))
        self._click_at_verified(ctx, x, y, "任务栏区域")
        ctx.log(f"点任务栏区域中心寻路到NPC（区域={tuple(nav_rect) if nav_rect else None}, 点=({x},{y})）。",
                level="hit")
        gap = loop.get("nav_double_gap_sec", 0.3)
        if gap > 0:
            self._interruptible_sleep(ctx, self._jitter(gap, ctx))
            self._diag_click(ctx, cur, scene_rect, loop, "任务栏区域(补点)", (x, y))
            self._click_at_verified(ctx, x, y, "任务栏区域(补点)")
            ctx.log(f"补点「任务栏区域」（防首击被吞，间隔 {gap:.1f}s）。", level="hit")
        self._diag_nav_postclick(ctx, loop, regions, threshold)   # [调试] 仅调试开关开时走
        self._enter_battle(rec)

    # ---- [调试] 秘境寻路（S_NAV）诊断：仅 config.debug_log 打开时走；关时零开销 ----
    def _click_at_verified(self, ctx, x, y, label):
        """点一次 (x,y)；调试开关开时记录点击前后光标位置，确认 SendInput 是否真的移动了鼠标
        （排除「日志已打但鼠标没动」）。关时行为与 ctx.mouse.click 完全一致、零额外开销。"""
        self.pause_before_click(ctx)   # 识别命中后停 0.5~1.5s 再点（下面两个分支共用这一次）
        if not self._debug_on(ctx):
            ctx.mouse.click(x, y)
            return
        try:
            before = input_mod.get_cursor()
        except Exception:
            before = None
        ctx.mouse.click(x, y)
        try:
            after = input_mod.get_cursor()
        except Exception:
            after = None
        moved = (before is not None and after is not None and before != after)
        ctx.log(f"[调试] 点击「{label}」目标=({int(x)},{int(y)}) 光标 {before}→{after} "
                f"{'✓已移动' if moved else '✗未移动（SendInput 被拦/坐标无效/被前台占用）'}", level="debug")

    def _nav_debug_ready(self, ctx, loop):
        """S_NAV 诊断是否该走：DEBUG 开关开、且未超本次运行存图上限。"""
        if not self._debug_on(ctx):
            return False
        if getattr(self, "_nav_dbg_n", 0) >= int(loop.get("nav_debug_max_shots", 8)):
            return False
        return True

    def _diag_nav(self, ctx, scene, scene_rect, loop, tag, point, nav_rect=None):
        """[调试] 记录 S_NAV 一步的点击目标/窗口/光标状态并存一张标注截图，定位
        「点了任务栏区域中心却不寻路」。只在调试开关开时执行（节流 + 每次运行限量存图）。
        节流键 nav_debug_cooldown_sec(默认5s)、限量 nav_debug_max_shots(默认8张/次运行)。"""
        if not self._nav_debug_ready(ctx, loop):
            return
        now = time.time()
        if now - getattr(self, "_nav_dbg_ts", 0.0) < float(loop.get("nav_debug_cooldown_sec", 5.0)):
            return
        self._nav_dbg_ts = now
        try:
            wrect = ctx.window.rect()
            try:
                fg = ctx.window.is_foreground()
            except Exception:
                fg = None
            try:
                cursor = input_mod.get_cursor()
            except Exception:
                cursor = None
            local = ((int(point[0]) - scene_rect[0], int(point[1]) - scene_rect[1])
                     if point and scene_rect else None)
            nav_txt = tuple(int(v) for v in nav_rect) if nav_rect else None
            ctx.log(
                f"[调试] S_NAV[{tag}] 前台={fg} 光标={cursor} 窗口rect={tuple(wrect) if wrect else None} "
                f"scene={tuple(scene.shape[:2]) if scene is not None else None} "
                f"scene_rect={tuple(scene_rect) if scene_rect else None} "
                f"点击目标(屏幕)={tuple(int(v) for v in point) if point else None} 局部={local} "
                f"nav_region(屏幕)={nav_txt}", level="debug")
            if scene is None or point is None:
                return
            # 区域中心点击没有模板分数：用区域宽高在调试图上画一个框，只标点击十字和区域。
            marks = []
            tpl_wh = None
            if nav_rect is not None and scene_rect is not None and len(nav_rect) >= 4:
                rw, rh = int(nav_rect[2]), int(nav_rect[3])
                if rw > 0 and rh > 0:
                    marks = [(int(nav_rect[0] - scene_rect[0] + rw // 2),
                              int(nav_rect[1] - scene_rect[1] + rh // 2), 1.0)]
                    tpl_wh = (rw, rh)
            if getattr(self, "_nav_dbg_n", 0) < int(loop.get("nav_debug_max_shots", 8)):
                ctx.debug_click_snapshot(
                    "left", point[0], point[1],
                    scene=scene, rect=scene_rect, note="S_NAV_region_center",
                    hits=marks, tpl_wh=tpl_wh,
                )
                self._nav_dbg_n = getattr(self, "_nav_dbg_n", 0) + 1
        except Exception as e:
            ctx.log(f"[调试] S_NAV 诊断异常（忽略）：{e}", level="debug")

    def _diag_nav_postclick(self, ctx, loop, regions, threshold):
        """[调试] 点完任务栏区域中心后，隔 nav_debug_postclick_sec 再截一帧比帧差，判断「点了之后画面
        是否在动」（寻路会让角色移动/镜头变化）；并报告是否已出现「进入战斗」。只在调试开关开时执行。"""
        if not self._debug_on(ctx):
            return
        try:
            scene_rect = self._scene_rect(ctx, regions)
            wait = float(loop.get("nav_debug_postclick_sec", 1.0))
            a = ctx.window.grab_screen(scene_rect)
            self._interruptible_sleep(ctx, self._jitter(wait, ctx))
            b = ctx.window.grab_screen(scene_rect)
            diff = self._frame_diff(a, b) if (a is not None and b is not None) else None
            thresh = float(loop.get("nav_debug_postclick_diff", 2.0))
            moved = (diff is not None and diff >= thresh)
            eb = self._match_scene(b, scene_rect, "sr_enter_battle", threshold) if b is not None else None
            diff_txt = "None" if diff is None else f"{diff:.2f}"
            ctx.log(f"[调试] S_NAV 点击后 {wait:.1f}s 帧差={diff_txt} → "
                    f"{'画面在动(疑似已寻路)' if moved else '画面几乎没动(疑似点击被吞/未寻路)'}"
                    f"；进入战斗={'-' if eb is None else f'{eb[2]:.3f}'}", level="debug")
        except Exception as e:
            ctx.log(f"[调试] S_NAV 点击后诊断异常（忽略）：{e}", level="debug")

    # ---- [调试] 点击诊断截图：点击任务栏区域中心/补点存一张（共用 nav_debug_max_shots 上限）----
    def _diag_click(self, ctx, scene, scene_rect, loop, label, point):
        """保存点击诊断截图（仅 debug_log 开启时），类似 dbg_nav_..._命中 只存一张。
        现在点的是任务栏区域中心：没有模板/分数，截图只标点击十字。共用 nav_debug_max_shots 上限。"""
        if not self._debug_on(ctx):
            return
        if getattr(self, "_nav_dbg_n", 0) >= int(loop.get("nav_debug_max_shots", 8)):
            return
        if scene is None or scene_rect is None or point is None:
            return
        try:
            note = "nav_region_reclick" if "补点" in label else "nav_region_click"
            ctx.debug_click_snapshot(
                "left", point[0], point[1],
                scene=scene, rect=scene_rect, note=note,
            )
            self._nav_dbg_n = getattr(self, "_nav_dbg_n", 0) + 1
        except Exception as e:
            ctx.log(f"[调试] 点击诊断异常：{e}", level="debug")

    def _enter_battle(self, rec):
        rec["entered_battle"] = True
        rec["t_battle"] = time.time()
        self._goto(rec, S_BATTLE)

    def _check_clear_by_ocr(self, ctx, rec, loop, regions, cur, scene_rect):
        """在任务栏区域(nav_region)用 OCR 找「通关」：连续 2 次命中才确认，返回是否该去点「离开」。

        - 只裁剪 nav_region，不扫整窗；复用已抓的 cur，不额外抓屏。
        - 按 clear_ocr_gap_sec 节流并作为两次确认间隔，中途任一次没认到就重新计数。
        - 完全替代旧 sr_clear 模板，无需额外标定。
        """
        if not ocr_mod.is_available():
            if not rec.get("clear_ocr_no_dep_logged"):
                ctx.log("OCR 依赖不可用（rapidocr/onnxruntime）→ 无法用任务栏区域识别「通关」结束判定。",
                        level="warn")
                rec["clear_ocr_no_dep_logged"] = True
            return False

        now = time.time()
        interval = max(0.2, float(loop.get("clear_ocr_gap_sec", 1.0)))
        if now - rec.get("t_clear_ocr_check", 0.0) < interval:
            return False
        rec["t_clear_ocr_check"] = now

        nav_region = regions.get("nav_region")
        if not nav_region or cur is None or scene_rect is None:
            return False
        nav_rect = ctx.window.region_to_screen_rect(nav_region)
        if nav_rect is None:
            return False
        sh, sw = cur.shape[:2]
        x0 = max(0, int(nav_rect[0] - scene_rect[0]))
        y0 = max(0, int(nav_rect[1] - scene_rect[1]))
        x1 = min(sw, x0 + int(nav_rect[2]))
        y1 = min(sh, y0 + int(nav_rect[3]))
        if x1 - x0 < 8 or y1 - y0 < 8:
            return False
        crop = cur[y0:y1, x0:x1]

        try:
            hit, detail = ocr_mod.contains_text(
                crop, "通关", min_conf=float(loop.get("clear_ocr_min_conf", 0.8)))
        except Exception as e:
            if not rec.get("clear_ocr_error_logged"):
                ctx.log(f"[OCR] 任务栏通关识别异常（忽略本次）：{e}", level="warn")
                rec["clear_ocr_error_logged"] = True
            return False

        if not hit:
            if rec.get("t_clear_ocr_hit1", 0.0) > 0:
                ctx.log("[OCR] 任务栏「通关」复核中断（本次未认到），重新计数。", level="debug")
            rec["t_clear_ocr_hit1"] = 0.0
            return False

        text, score, _cy = detail
        first = rec.get("t_clear_ocr_hit1", 0.0)
        if first <= 0:
            rec["t_clear_ocr_hit1"] = now
            ctx.log(f"[OCR] 任务栏识别到「通关」（原文={text!r} 置信={score:.3f}），"
                    f"{interval:.1f}s 后复核。", level="debug")
            return False
        if now - first + 1e-6 < interval:
            return False
        ctx.log(f"[OCR] 任务栏连续 2 次识别到「通关」（复核原文={text!r} 置信={score:.3f}）"
                "→ 判定本轮打完，去点「离开」。", level="hit")
        rec["t_clear_ocr_hit1"] = 0.0
        return True

    # ---- 战斗监控：判失败 / OCR判通关 / 单轮超时 / 点「进入战斗」续战 / 战满 N 次且非战斗态则结束 ----
    def _do_battle(self, ctx, rec, loop, regions, threshold):
        scene_rect = self._scene_rect(ctx, regions)
        cur = ctx.window.grab_screen(scene_rect)

        # 1) 判定失败：先点掉「失败」结算，「离开」按钮才点得到
        fail = self._match_scene(cur, scene_rect, "sr_fail", threshold)
        if fail is not None:
            ctx.log(f"判定失败（{fail[2]:.3f}）→ 先点掉「失败」结算，转去点「离开」。", level="hit")
            self.click_after_hit(ctx, fail[0], fail[1])
            self._interruptible_sleep(ctx, self._jitter(0.5, ctx))
            self._goto(rec, S_LEAVE)
            return

        # 1.5) OCR 判定通关：在 nav_region 认「通关」，连续 2 次命中才确认；放在「进入战斗」续点之前，
        #   避免通关结算画面上残留可点元素时被误续。未命中则继续走续战/战斗次数判定。
        if self._check_clear_by_ocr(ctx, rec, loop, regions, cur, scene_rect):
            self._goto(rec, S_LEAVE)
            return

        # 1.8) 单轮战斗超时：从 _enter_battle 起算，挂够 battle_timeout_sec 仍未自然结束就切「离开」。
        #   放在失败/OCR通关之后，让自然结束条件优先；0=不限。
        try:
            battle_to = float(loop.get("battle_timeout_sec", 0) or 0)
        except (TypeError, ValueError):
            battle_to = 0.0
        t_battle = rec.get("t_battle", 0.0)
        if battle_to > 0 and t_battle > 0 and time.time() - t_battle >= battle_to:
            ctx.log(f"单轮秘境已挂 {battle_to / 60:.1f} 分钟仍未结束 → 强制切「离开」收尾。", level="warn")
            self._goto(rec, S_LEAVE)
            return

        # 2) 难度关卡：未战满 N 次时，出现「进入战斗」就点它续战（累计点击数）
        eb = self._match_scene(cur, scene_rect, "sr_enter_battle", threshold)
        if eb is not None and rec["eb_clicks"] < self.battle_rounds:
            self.click_after_hit(ctx, eb[0], eb[1])
            rec["eb_clicks"] += 1
            rec["t_eb"] = time.time()
            ctx.log(f"难度关卡：点「进入战斗」（{eb[2]:.3f}）"
                    f"（第 {rec['eb_clicks']}/{self.battle_rounds} 次），等 1s 再判战斗态。", level="hit")
            self._interruptible_sleep(ctx, self._jitter(1.0, ctx))
            return

        # 3) 结束判定：累计点「进入战斗」满 N 次、且当前为非战斗态（未匹配到共享「战斗界面标志」
        #    battle_flag）且非战斗态已连续维持 10s 以上 → 点「离开」退出。点完进入战斗后先等 1s
        #    再判，避免过场被误判为已结束。
        now = time.time()
        in_battle = ui_state.is_present(cur, self.flags, "battle_flag", threshold)
        if in_battle:
            rec["t_non_battle"] = 0.0          # 重新进战斗：非战斗计时清零
        elif rec["t_non_battle"] == 0.0:
            rec["t_non_battle"] = now          # 首次进入非战斗态：开始计时
        if (rec["eb_clicks"] >= self.battle_rounds and not in_battle
                and rec["t_non_battle"] > 0
                and (now - rec["t_non_battle"]) >= 10.0):
            ctx.log(f"已点「进入战斗」{rec['eb_clicks']}/{self.battle_rounds} 次且非战斗态已持续 10s → "
                    f"判定本轮结束，去点「离开」。", level="hit")
            self._goto(rec, S_LEAVE)
            return

        # 4) 否则：自动战斗中/过场——节流打印诊断
        now = time.time()
        if now - rec["t_diag"] >= 10.0:
            st = "战斗中" if in_battle else "自动推进/过场"
            ctx.log(f"监控…{st}（已 {now - rec['t_battle']:.0f}s；进入战斗 {rec['eb_clicks']}/{self.battle_rounds}）")
            rec["t_diag"] = now

    # ---- 失败/超时后：点「离开」收尾本轮（超时容错按结束处理）----
    def _do_leave(self, ctx, rec, loop, regions, threshold):
        scene_rect = self._scene_rect(ctx, regions)
        cur = ctx.window.grab_screen(scene_rect)
        hit = self._match_scene(cur, scene_rect, "sr_leave", threshold)
        if hit is not None:
            self.click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"点「离开」（{hit[2]:.3f}）退出秘境。", level="hit")
            self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
            self._finish_run(ctx, rec)
            return
        if self._state_elapsed(rec) > loop.get("step_timeout_sec", 20):
            ctx.log("等「离开」按钮超时，按本轮结束处理。", level="warn")
            self._finish_run(ctx, rec)

    def _finish_run(self, ctx, rec):
        """本轮秘境收尾：每号只进一次秘境，点完「离开」即判定该号结束。"""
        rec["runs"] += 1
        rec["done"] = True
        ctx.log("已点「离开」退出秘境，该号本任务完成。", level="hit")

    def _recover_window(self, ctx, rec, loop, regions):
        """某号卡死兜底：截图存证 + 计数；超上限放弃该号。
        仅在【尚未进入战斗】时回开活动重试；已进秘境后卡死直接放弃该号（避免在秘境内反复重开活动）。"""
        rec["recover"] += 1
        ctx.log(f"卡住（第 {rec['recover']}/{loop.get('max_stuck_recover', 3)} 次），尝试恢复…", level="warn")
        self._save_capture(ctx, self._grab_scene(ctx, regions), f"stuck_{rec['state']}")
        if rec["recover"] >= loop.get("max_stuck_recover", 3):
            ctx.log("多次卡死仍无进展，放弃该号。", level="error")
            rec["done"] = True
            return
        if not rec["entered_battle"]:
            self._focus(ctx)
            if ctx.send_hotkey("close_panel"):
                self._interruptible_sleep(ctx, self._jitter(0.25, ctx))
            self._goto(rec, S_OPEN_ACTIVITY)
        else:
            ctx.log("已在秘境战斗中卡死，放弃该号。", level="warn")
            rec["done"] = True

    # ------------------------------------------------------------------
    # 工具
    # ------------------------------------------------------------------
    def _focus(self, ctx):
        """把游戏窗口切到前台——键盘快捷键(SendInput)只发给有焦点的窗口，发键前必须先激活。"""
        try:
            ctx.window.activate()
        except Exception:
            pass

    def _try_click(self, ctx, rec, regions, threshold, flag_key, label, next_state, post_click_sleep=0.3):
        """在 scene 里找某按钮，命中就点它并切到 next_state，返回是否点到（非阻塞，一次扫描）。
        post_click_sleep: 点击后等待秒数（带抖动），默认 0.3s；继续挑战可传 1.0。"""
        scene_rect = self._scene_rect(ctx, regions)
        cur = ctx.window.grab_screen(scene_rect)
        hit = self._match_scene(cur, scene_rect, flag_key, threshold)
        if hit is not None:
            self.click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"点「{label}」（{hit[2]:.3f}）。", level="hit")
            self._interruptible_sleep(ctx, self._jitter(post_click_sleep, ctx))
            self._goto(rec, next_state)
            return True
        return False

    def _find_join_on_row(self, ctx, list_region, entry_screen_xy, threshold, loop):
        """统一实现见 base.Task._find_join_in_column（整列枚举取距离卡片行最近那枚「参加」）。
        秘境降妖卡片为 sr_entry；参加按钮用公共标定 join_button。"""
        return self._find_join_in_column(ctx, list_region, entry_screen_xy, threshold, loop,
                                          self.flags.get("join_button"),
                                          self.flags.get("sr_entry"),
                                          max_follow_cap=self._join_row_half(ctx, loop))

    def _load_flags(self, tc):
        templates = tc.get("templates", {})
        return {k: vision.load_template(templates.get(k)) if templates.get(k) else None
                for k in _FLAG_KEYS}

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

    def _match_subregion(self, ctx, regions, tpl, threshold, x_frac, y_frac):
        """只在 scene 的比例子区域内匹配 tpl（用于「进入」这类需按位置区分的同款按钮）。
        x_frac/y_frac 为 (起,止) 的 0~1 比例。命中返回屏幕 (x,y,score)，否则 None。"""
        rect = self._scene_rect(ctx, regions)
        if rect is None or tpl is None:
            return None
        scene = ctx.window.grab_screen(rect)
        if scene is None:
            return None
        sh, sw = scene.shape[:2]
        x0 = max(0, int(sw * x_frac[0]))
        x1 = min(sw, int(sw * x_frac[1]))
        y0 = max(0, int(sh * y_frac[0]))
        y1 = min(sh, int(sh * y_frac[1]))
        if x1 - x0 < 1 or y1 - y0 < 1:
            return None
        crop = scene[y0:y1, x0:x1]
        m = vision.match(crop, tpl, threshold)
        if m is None:
            return None
        cx, cy, score = m
        return (rect[0] + x0 + cx, rect[1] + y0 + cy, score)

    def _dry_run_selfcheck(self, ctx, contexts, multi, regions, threshold, switch_delay, deadline):
        """演练：周期性对【每个号】当前屏幕识别各标志，报告命中，便于验证模板/阈值。"""
        keys = [("sr_entry", "活动卡片"), ("join_button", "参加"), ("sr_select", "秘境降妖"),
                ("sr_dungeon_enter", "选副本-进入"), ("sr_confirm", "确定"),
                ("sr_continue", "继续挑战"),
                ("sr_enter_battle", "进入战斗"), ("sr_leave", "离开"),
                ("sr_fail", "失败"), ("battle_flag", "战斗")]
        while not ctx.should_stop():
            if deadline and time.time() >= deadline:
                ctx.log("演练时间上限到，停止。")
                break
            for wctx in contexts:
                if ctx.should_stop():
                    break
                if wctx.window.rect() is None:
                    continue
                if multi:
                    wctx.window.activate()
                scene = self._grab_scene(wctx, regions)
                found = []
                for key, label in keys:
                    tpl = self.flags.get(key)
                    if tpl is None:
                        continue
                    hit = vision.match(scene, tpl, threshold) if scene is not None else None
                    if hit is not None:
                        found.append(f"{label}({hit[2]:.2f})")
                if found:
                    wctx.log("识别到：" + "、".join(found), level="hit")
                else:
                    wctx.log("当前屏幕未识别到任何已标定标志（请打开对应界面再看）。")
                if multi and len(contexts) > 1:
                    self._interruptible_sleep(ctx, self._jitter(switch_delay, ctx))
            self._interruptible_sleep(ctx, self._jitter(1.5, ctx))
