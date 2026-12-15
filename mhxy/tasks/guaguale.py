# -*- coding: utf-8 -*-
"""
刮刮乐（单人任务，可单独跑，也可进「日常·个人组」每窗口独立链）。

流程（每个所选窗口各刮一遍即完成今日刮刮乐）：
  先确认当前号在主界面（不在就用 ui_state.back_to_main_screen 逐层 Esc/右键带回主界面，
  最多 loop.ready_max 轮；判不了主界面时照旧开跑，别把没标的配置卡死）→
  主界面点「福利」按钮 → 点「打开刮刮乐」按钮 → 若标了可选「刮刮乐界面标识」(scratch_ui) 则
  轮询等识别到刮奖界面真打开（识别到才刮、超时留截图跳过该号，绝不空刮；没标则照旧点完固定等约 1 秒）
  【补点：点完「福利」若迟迟不出现「打开刮刮乐」而「福利」按钮仍在画面里，说明首击可能被游戏
  当「聚焦/选中」吞掉、面板没开，则隔 loop.welfare_nudge_gap_sec 补点一次，最多 loop.welfare_nudge_max
  次；补点不重置整体超时，补点也仍等不到才按 loop.step_timeout_sec 中止】
  → 在标定的「刮奖区域」里**一笔连贯斜蛇形**
  逐段扫（按住一次不抬笔，方向逐段交替：左→右、右→左、左→右……，纵向下沉均摊在每次横向扫动里、
  到边立即反向、没有独立的竖直下移段），整块区域**只刮一遍**即完成
  （user 2026-11-20 拍板：不再刮完后从上到下再刮第二遍，折角也不要先向下挪再反向），
  所有鼠标落点都限定在标定区域附近、但**允许左右边缘随机探出框外**（最多约框宽 1/10，
  user 2026-12-10 拍板：不再硬钳回框内，保证最外圈也刮干净）→
  有「节日奖励」按钮（今天有得领）就点它 → 等「领取节日奖励」按钮出现再点 → 等领奖弹窗
  里的「奖励」图标出现再点（点了才真领奖）→ 等游戏弹出的「使用」按钮出现并点它
  （走公共共享模板 flag_next_map，「任务配置」页「全局共享标定」卡里标，宝图同款通用；
  超时没弹=直接收尾）→
  收尾：优先点共享「面板关闭按钮」(panel_close) 关层（领奖弹窗/刮奖界面/福利面板，最多
  loop.close_tries 层），找不到或没标就降级 ui_state.back_to_main_screen 逐层 Esc 回主界面。
没有「节日奖励」按钮（今天没有/已领过）→ 直接进收尾。

实现：非阻塞轮转状态机（每号一份 record，_step_once 只推一小步），run() 逐号把状态机一直
推到 done；make_chain_driver() 把同一套状态机交给「日常·多开每窗口独立链」。其中刮奖这一步
（S_SCRATCH）在一次调用内**按住一笔连贯蛇形刮完整块区域、只刮一遍**——逐点移动间仍频繁查
should_stop()，可随时停；其余状态步仍是「一步一小动作」的非阻塞推进。
刮奖是几秒的长连续动作，频繁切前台反而低效，故 CHAIN_SEQUENTIAL=True（日常多开时逐号做完；
日常链对它走 blocking 连推，这一步内不再回主循环，避免行间触发弹窗守卫/切台把笔抬起）。

标定：`scratch_area`「刮奖区域」是唯一必标区域（scene 留空=整窗当识别区）；`welfare`「福利」
按钮、`open_scratch`「打开刮刮乐」按钮两张模板必标；`scratch_ui`「刮刮乐界面标识」与节日奖励
三张模板（festival_btn/claim_festival/reward_icon）**全部可选**——scratch_ui 没标就照旧点完固定
等 1 秒再刮，节日奖励任一没标就整段跳过领奖、直接收尾，均不拖累就绪度。
"""

import random
import time

from ..core import vision
from ..ui import ui_state
from ..core.config import FLAG_NEXT_MAP_TPL_KEY
from .base import Task, register

_NS = "guaguale"

# 状态机状态（非阻塞：每访问一次只推进一小步）
S_READY = "READY"                # 开刮前先确认在主界面（不在就逐层 Esc/右键兜底回来）
S_WELFARE = "WELFARE"            # 主界面找「福利」按钮并点
S_OPEN = "OPEN"                  # 等并点「打开刮刮乐」按钮
S_UI_WAIT = "UI_WAIT"            # 点完按钮，等可选「刮刮乐界面标识」出现才开刮（没标该模板则跳过、照旧固定等待）
S_SCRATCH = "SCRATCH"            # 一次调用内按住一笔连贯斜蛇形刮完整块区域、只刮一遍（折角立即反向、无竖直段）
S_FESTIVAL = "FESTIVAL"          # 等「节日奖励」按钮（可选；超时=直接收尾）
S_CLAIM_WAIT = "CLAIM_WAIT"      # 点完节日奖励，等「领取节日奖励」按钮出现
S_CLAIM = "CLAIM"                # 点「领取节日奖励」
S_REWARD = "REWARD"              # 等领奖弹窗里的「奖励」图标并点（点了才领奖）
S_USE = "USE"                    # 点完「奖励」图标，等游戏弹「使用」按钮并点（公共共享模板，可选）
S_CLOSE = "CLOSE"                # 收尾关面板回主界面

# 必标模板 / 节日奖励三张可选模板（成组：任一没标就整段跳过领奖分支）
_REQ_TPL = [("welfare", "福利按钮"), ("open_scratch", "打开刮刮乐按钮")]
_FESTIVAL_TPL = ("festival_btn", "claim_festival", "reward_icon")
# 点完「奖励」图标后等弹出的「使用」按钮：不标在刮刮乐里——走公共共享标定
# tasks.shared.templates.flag_next_map（宝图同款），task_config 已把该键叠加进本任务 templates。
_USE_TPL_KEY = FLAG_NEXT_MAP_TPL_KEY


@register
class GuagualeTask(Task):
    name = _NS
    title = "刮刮乐"
    description = "对每个所选窗口：主界面点「福利」→「打开刮刮乐」→ 刮奖区域刮开 → 顺手领节日奖励（有就领）"
    CHAINS_PER_WINDOW = True   # 可做「日常·每窗口独立链」
    # 刮奖是几秒的长连续动作，切前台会打断节奏、也切不回来几次 → 多开时逐号做完再换号
    CHAIN_SEQUENTIAL = True

    CALIBRATION = {
        "regions": [
            ("scene", "主识别区", "留空=整个窗口当识别区(推荐)；「福利」「打开刮刮乐」等按钮都在这里找", True),
            ("scratch_area", "刮奖区域", "刮刮乐界面里那块要刮开的银色/灰色区域——把整块刮奖面积框住，脚本就在这块里来回扫"),
        ],
        "templates": [
            ("welfare", "福利按钮", "主界面上的「福利」图标/按钮，框图标+文字，要和其他按钮区分开"),
            ("open_scratch", "打开刮刮乐按钮", "福利面板里那个「打开刮刮乐」按钮，框按钮本身、要独特"),
            ("scratch_ui", "刮刮乐界面标识", "点「打开刮刮乐」后刮奖界面上独有的标题/图标（仅刮奖界面才有、要独特）；标了就等识别到它才开刮，避免界面没加载完就空刮。没标=照旧点完固定等 1 秒再刮", True),
            ("festival_btn", "节日奖励按钮", "刮奖界面上的「节日奖励」入口按钮；没标=今天没有节日奖励可领时直接收尾，不影响跑", True),
            ("claim_festival", "领取节日奖励按钮", "点开节日奖励后出现的「领取节日奖励」按钮；跟上一项配套，没标就跳过领奖", True),
            ("reward_icon", "奖励图标", "点完「领取节日奖励」弹出的领奖弹窗里的「奖励」图标，点它才真正领奖；配套可选，没标就跳过", True),
        ],
        "watchlist": False,
    }

    def preflight(self, ctx):
        problems = []
        tc = ctx.task_cfg(_NS)
        templates = tc.get("templates", {})
        regions = tc.get("regions", {})
        if not regions.get("scratch_area"):
            problems.append("没框「刮奖区域」—— 请点「标定（刮刮乐）」把整块要刮的区域框住")
        for key, label in _REQ_TPL:
            if not templates.get(key) or vision.load_template(templates.get(key)) is None:
                problems.append(f"模板『{label}』缺失或加载失败 —— 请点「标定（刮刮乐）」框选")
        missing_opt = [k for k in _FESTIVAL_TPL if not templates.get(k)]
        if missing_opt and len(missing_opt) < len(_FESTIVAL_TPL):
            # 标了一部分：说明用户想领但会卡在某一步 → 明确提示补标，但不拦跑
            problems.append("「节日奖励」三张模板（节日奖励按钮/领取节日奖励按钮/奖励图标）只标了一部分，"
                            "会领不到奖 —— 请把三张都标齐，或三张都不标（不领）")
        # 公共「使用」按钮（点完「奖励」图标等弹出的那个）不进 preflight：没标时运行期只
        # 白等到超时才收尾，不影响刮奖主流程，所以在 _do_use 里首次发现就警告（详见 _do_use）。
        if not ctx.select_windows():
            problems.append("没选到任何目标窗口 —— 请先「选择窗口」")
        return (len(problems) == 0), problems

    # ------------------------------------------------------------------
    def _run(self, ctx):
        tc = ctx.task_cfg(_NS)
        loop = tc.get("loop", {}) or {}
        regions = tc.get("regions", {}) or {}
        wins = ctx.select_windows()
        if not wins:
            ctx.log("没选到任何目标窗口，已停止。", level="error")
            return
        multi = ctx.cfg.get("targets", {}).get("multi", False) and len(wins) > 1
        self.flags = self._load_flags(tc)
        for i, w in enumerate(wins):
            if ctx.should_stop():
                break
            label = f"号{self._window_no(w, i)}" if multi else None
            child = ctx.make_child(w, label)
            # 切前台并校验（铁律）：activate 失败=没真正到前台，绝不在后台号瞎点，跳过该号。
            if not w.activate():
                child.log("切前台失败（系统拒绝焦点抢占），跳过该号。", level="warn")
                continue
            self._interruptible_sleep(child, self._jitter(0.3, child))
            try:
                rec = self._new_record(child, loop, regions)
                while not rec["done"] and not child.should_stop():
                    self._step_once(child, rec)
                    if rec["done"]:
                        break
                    self._interruptible_sleep(child, self._jitter(0.4, child))
            except Exception as e:
                child.log(f"该号刮刮乐异常，跳过：{e}", level="error")
        ctx.log("★ 刮刮乐结束。", level="hit")

    # ------------------------------------------------------------------
    # 每号状态机
    # ------------------------------------------------------------------
    @staticmethod
    def _new_record(wctx, loop, regions):
        # 注意：标定里的区域是**窗口内坐标**，这里原样存着，刮之前每行再用
        # wctx.window.region_to_screen_rect 换成屏幕坐标（窗口可能被挪动，别提前缓存屏幕坐标）。
        area = regions.get("scratch_area")
        gap = max(4, int(loop.get("scratch_line_gap", 10)))
        h = (area or (0, 0, 0, 0))[3]
        n_rows = max(1, int((h + gap - 1) // gap)) if h else 1
        return {"state": S_READY, "t_state": time.time(),
                "ready_tries": 0, "ready_max": max(1, int(loop.get("ready_max", 3))),
                "threshold": float(loop.get("match_threshold", 0.9)),
                "timeout": float(loop.get("step_timeout_sec", 20)),
                # 「福利」补点：首击偶发被游戏当聚焦/选中吞掉、福利面板没打开，导致「打开刮刮乐」一直
                # 不出现。没等到时若「福利」按钮仍在画面里，就隔 welfare_nudge_gap_sec 补点一次，最多
                # welfare_nudge_max 次（默认 2）；补点也仍等不到才按 step_timeout_sec 超时中止。
                "welfare_nudge_max": max(0, int(loop.get("welfare_nudge_max", 2))),
                "welfare_nudge_gap": max(0.2, float(loop.get("welfare_nudge_gap_sec", 1.5))),
                "welfare_nudges": 0,
                "welfare_nudge_ts": 0.0,
                "festival_wait": float(loop.get("festival_wait_sec", 4)),
                "claim_wait": 30.0,            # 点完节日奖励后等「领取节日奖励」按钮出现多久（硬编码，不开放配置）
                "reward_wait": float(loop.get("reward_icon_wait_sec", 6)),
                "use_wait": float(loop.get("use_wait_sec", 6)),
                "ui_wait": float(loop.get("step_timeout_sec", 20)),
                "regions": regions,
                "area": area, "n_rows": n_rows,
                "step": max(3, int(loop.get("scratch_sample_step", 8))),
                "speed": max(0.5, float(loop.get("scratch_speed", 2.2))),
                "close_tries": max(1, int(loop.get("close_tries", 3))),
                "festival_ok": all(wctx.task_cfg(_NS).get("templates", {}).get(k)
                                   for k in _FESTIVAL_TPL),
                "done": False}

    @staticmethod
    def _goto(rec, state):
        rec["state"] = state
        rec["t_state"] = time.time()

    def _step_once(self, ctx, rec):
        """推进一个很小的动作后返回（非阻塞，好轮转到下一个号/交回日常驱动）。"""
        st = rec["state"]
        if st == S_READY:
            self._do_ready(ctx, rec)
        elif st == S_WELFARE:
            self._do_welfare(ctx, rec)
        elif st == S_OPEN:
            self._do_open(ctx, rec)
        elif st == S_UI_WAIT:
            self._do_ui_wait(ctx, rec)
        elif st == S_SCRATCH:
            self._do_scratch(ctx, rec)
        elif st == S_FESTIVAL:
            self._do_festival(ctx, rec)
        elif st == S_CLAIM_WAIT:
            self._do_claim_wait(ctx, rec)
        elif st == S_CLAIM:
            self._do_claim(ctx, rec)
        elif st == S_REWARD:
            self._do_reward(ctx, rec)
        elif st == S_USE:
            self._do_use(ctx, rec)
        elif st == S_CLOSE:
            self._do_close(ctx, rec)

    def _do_ready(self, ctx, rec):
        """开刮前先确认该号在主界面（user 拍板 2026-10-28）。

        单跑时 base.run() 会先兜一次主界面，但「日常·每窗口独立链」只调 _step_once、不走 run()，
        上一条任务没收干净就会停在活动/背包/各种面板上，接着找「福利」必然找不到、白等超时。
        这里每步只判一次：在主界面=进下一步；不在=back_to_main_screen 逐层 Esc/右键带回；
        试满 ready_max 轮仍回不去就跳过该号（不瞎点）；判不了主界面（没标商城图标）时照旧开跑。
        """
        st = ui_state.is_main_screen(ctx.cfg, ctx.window)
        if st is True:
            ctx.log("已确认在主界面，开始找「福利」。", level="info")
            self._goto(rec, S_WELFARE)
            return
        if st is None:
            ctx.log("无法判断是否在主界面（大概率没标定「商城图标」）——本次照旧开跑；"
                    "建议在「任务配置」页「全局共享标定」卡补标。", level="warn")
            self._goto(rec, S_WELFARE)
            return
        rec["ready_tries"] += 1
        if rec["ready_tries"] > rec["ready_max"]:
            rect = ctx.window.rect()
            scene = ctx.window.grab_screen(rect) if rect is not None else None
            cap = self._save_capture(ctx, scene, "guaguale_main_screen_fail") if scene is not None else None
            ctx.log(f"连试 {rec['ready_max']} 轮都没回到主界面（现场截图 {cap}），跳过该号，不瞎点。",
                    level="error")
            rec["done"] = True
            return
        st2 = ui_state.back_to_main_screen(ctx.cfg, ctx.window)
        if st2 is True:
            ctx.log("已带回主界面，开始找「福利」。", level="hit")
            self._goto(rec, S_WELFARE)
        else:
            ctx.log(f"当前不在主界面，第 {rec['ready_tries']}/{rec['ready_max']} 轮带回未成功，稍后重试。",
                    level="warn")

    def _do_welfare(self, ctx, rec):
        """主界面找「福利」按钮并点 → 等刮刮乐入口按钮。"""
        scene_rect = self._scene_rect(ctx, rec["regions"])
        cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
        hit = self._match_scene(cur, scene_rect, "welfare", rec["threshold"])
        if hit is None:
            if time.time() - rec["t_state"] > rec["timeout"]:
                ctx.log(f"超 {rec['timeout']:.0f}s 没在画面里找到「福利」按钮——请确认已在主界面、"
                        "模板已标定。", level="error")
                rec["done"] = True
            return
        self.click_after_hit(ctx, hit[0], hit[1])
        ctx.log(f"点「福利」（{hit[2]:.3f}）。", level="hit")
        self._interruptible_sleep(ctx, self._jitter(0.8, ctx))
        # 补点计时从这次点击算起（首击偶发被游戏当聚焦/选中吞掉，见 _do_open）
        rec["welfare_nudges"] = 0
        rec["welfare_nudge_ts"] = time.time()
        self._goto(rec, S_OPEN)

    def _do_open(self, ctx, rec):
        """等并点「打开刮刮乐」按钮 → 进入刮奖界面（超时中止该号，绝不瞎点）。

        点完之后两条路：
          · 标了可选模板「刮刮乐界面标识」(scratch_ui) → 进 S_UI_WAIT 非阻塞轮询，识别到界面真打开了才刮；
          · 没标 → 保持旧行为，拟人固定等约 1 秒（_jitter）后直接进刮奖步（向后兼容老配置）。

        补点：首击「福利」偶发被游戏当成「聚焦/选中」吞掉、福利面板其实没打开，于是「打开刮刮乐」
        一直不出现、白等到 step_timeout_sec 才跳过该号。这里在超时前，若「福利」按钮仍能在画面里
        匹配到（=面板确实没开、点原处仍有效），就隔 welfare_nudge_gap_sec 补点一次，最多
        welfare_nudge_max 次；补点不重置整体超时 t_state，补点也仍等不到才按超时中止。"""
        scene_rect = self._scene_rect(ctx, rec["regions"])
        cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
        hit = self._match_scene(cur, scene_rect, "open_scratch", rec["threshold"])
        if hit is not None:
            self.click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"点「打开刮刮乐」（{hit[2]:.3f}）。", level="hit")
            if self.flags.get("scratch_ui") is not None:
                # 标了界面标识：不在这固定等，交给 S_UI_WAIT 轮询确认刮奖界面真加载好
                ctx.log("已点「打开刮刮乐」，等识别到「刮刮乐界面标识」再开刮…", level="info")
                self._goto(rec, S_UI_WAIT)
            else:
                # 没标界面标识：照旧固定等约 1 秒让界面落定
                self._interruptible_sleep(ctx, self._jitter(1.0, ctx))
                self._goto(rec, S_SCRATCH)
            return
        now = time.time()
        if now - rec["t_state"] > rec["timeout"]:
            ctx.log(f"超 {rec['timeout']:.0f}s 没等到「打开刮刮乐」按钮——可能福利面板没打开或"
                    "没认到，跳过该号。", level="error")
            rec["done"] = True
            return
        # 超时前给「福利」补点：仅当按钮仍在画面里才点（面板已开就别盲点），防首击被吞。
        if (rec["welfare_nudges"] < rec["welfare_nudge_max"]
                and now - rec["welfare_nudge_ts"] >= rec["welfare_nudge_gap"]):
            wf = self._match_scene(cur, scene_rect, "welfare", rec["threshold"])
            if wf is not None:
                rec["welfare_nudges"] += 1
                rec["welfare_nudge_ts"] = now
                self.click_after_hit(ctx, wf[0], wf[1])
                ctx.log(f"补点第 {rec['welfare_nudges']}/{rec['welfare_nudge_max']} 次「福利」"
                        f"（{wf[2]:.3f}，防首击被吞、福利面板没打开）。", level="hit")
                self._interruptible_sleep(ctx, self._jitter(0.6, ctx))

    def _do_ui_wait(self, ctx, rec):
        """点完「打开刮刮乐」后轮询等可选「刮刮乐界面标识」(scratch_ui) 出现，识别到才开刮。

        非阻塞：每访问一次只抓一帧匹配，没中就 return 等下一轮（由 run/日常链的节拍驱动），
        期间急停/弹窗守卫照常生效。只有标了 scratch_ui 才会进这个状态（见 _do_open）。
        超时仍没识别到=界面没真正打开（卡加载/被弹窗挡住/标识没标对），留诊断截图并跳过该号，
        绝不在没确认界面的情况下空刮。"""
        scene_rect = self._scene_rect(ctx, rec["regions"])
        cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
        if self._match_scene(cur, scene_rect, "scratch_ui", rec["threshold"]) is not None:
            ctx.log("已识别到「刮刮乐界面标识」，刮奖界面就绪，开始刮奖。", level="hit")
            self._goto(rec, S_SCRATCH)
            return
        if time.time() - rec["t_state"] > rec["ui_wait"]:
            cap = self._save_capture(ctx, cur, "guaguale_ui_flag_timeout") if cur is not None else None
            ctx.log(f"点了「打开刮刮乐」但超 {rec['ui_wait']:.0f}s 没识别到「刮刮乐界面标识」"
                    f"（现场截图 {cap}）——界面可能没打开或标识没标对，跳过该号、不空刮。", level="error")
            rec["done"] = True

    def _do_scratch(self, ctx, rec):
        """刮奖（user 2026-11-20 拍板）：**一次调用内按住一笔连贯蛇形刮完整块区域、只刮一遍**。

        与旧实现的区别：旧版每行「空走→按住→松开」、整块还按 scratch_passes 反复扫多遍；新版全程
        只 hold() 一次、release() 一次，行与行之间不抬笔——上一行的终点直接 scratch_to 到下一行
        （蛇形相邻行的端点正好在同一侧），形成一笔连贯的 S 形；行数走完即结束，绝不再从头刮第二遍。

        区域坐标：标定存的是窗口内坐标，这里先换成屏幕绝对坐标（★2026-10-27 修：此前直接把窗口内
        坐标当屏幕坐标用，刮的位置整体偏到窗口左上角外面去了）。
        移动用 mouse.scratch_to（user 2026-11-19：要随机、别死板直线）——每段带固定方向的正弦小弧线
        + 沿程微抖，配合 _serpentine_points 的连续斜蛇形采样，每次路径都不一样；摆幅远小于行间距，
        不会飘出本行、刮不干净边角。
        ★ 折角无竖直段（user 2026-11-20 两轮反馈：到边后不要先向下移一段再反向，要立刻向反方向走）：
        _serpentine_points 把纵向下沉均摊到每次横向扫动里（每半程只平缓下沉一个行间距、水平跨整块宽，
        斜率极小），折角端点去重、x 立即反向，整条路径没有任何「x 不变只变 y」的纯竖直段；整笔恒定
        速度（不在折角重新随机变速），沿点列统一节奏按住连续走，走出从上到下、左右来回的连续斜蛇形。
        ★ 蛇形走线：半程方向逐次交替——第 1 段左→右、第 2 段右→左、第 3 段左→右……（k%2）。
        ★ 边缘可探出标定框（user 2026-12-10）：line_to/scratch_to **不再传 bounds**，让
        _serpentine_points 随机出的左右边缘（最多探出约框宽 1/10）真实生效、把最外圈也刮到；
        代价是横向可能刮到框外一点，纵向仍按框内插值、基本不越界（user 明确允许）。
        ★ 可停：逐点移动间都查 ctx.should_stop()，急停会在 finally 里 release() 后退出。
        全程不调 _interruptible_sleep——那会跑弹窗守卫，可能把刮奖界面上同款样式的「×」误当弹窗
        点掉、中途把界面关了（同拓印挂起守卫的理由）。
        """
        area_rel = rec["area"]
        if not area_rel or rec["n_rows"] <= 0:
            ctx.log("「刮奖区域」没框/为空，无法刮奖，跳过该号。", level="error")
            rec["done"] = True
            return
        area = ctx.window.region_to_screen_rect(area_rel)     # 窗口内 -> 屏幕绝对
        if area is None:
            ctx.log("取不到窗口位置（窗口可能已关），刮奖跳过该号。", level="error")
            rec["done"] = True
            return
        n_rows = rec["n_rows"]
        # 一次性生成整块区域的【连续斜蛇形】点列：纵向下沉均摊到每次横向扫动，每段左右边缘各自随机、
        # 但折返点共用上一段端点（见 _serpentine_points），折角无纯竖直段、到边 x 立即反向。
        path = self._serpentine_points(area, n_rows, rec["step"])
        if len(path) < 2:
            ctx.log("刮奖区域过小（采样点不足），跳过该号。", level="error")
            rec["done"] = True
            return
        mouse = ctx.mouse
        ctx.log(f"开始刮奖：一笔连贯斜蛇形刮 {n_rows} 段、只刮一遍（共 {len(path)} 个落点，边缘可探出框）。",
                level="hit")
        # 整笔用同一个速度倍率：折角处不再重新随机变速，避免「走到边缘顿一下再反向」。
        speed = rec["speed"] * random.uniform(0.85, 1.3)
        # 空走到第一行起点（没按住，用大步长直达）；不传 bounds，随机探出框的边缘才真实生效。
        mouse.line_to(path[0][0], path[0][1], speed=speed, step_px=24)
        # 全程只按住一次：沿折线点列连续走（行内水平段 + 行间竖直折角都在内），不抬笔、不停顿，走完才松开。
        mouse.hold()
        try:
            for px, py in path[1:]:
                if ctx.should_stop():
                    break
                # 按住时 7px 一小步 + 正弦微摆弧线；不传 bounds，允许随机边缘探出标定框。
                mouse.scratch_to(px, py, speed=speed)
        finally:
            mouse.release()
        if ctx.should_stop():
            ctx.log("刮奖途中收到停止，已松开鼠标、结束该号。", level="warn")
            rec["done"] = True
            return
        ctx.log("刮奖完成（整块区域一笔连贯蛇形折线、只刮了一遍）。", level="hit")
        self._goto(rec, S_FESTIVAL)

    def _do_festival(self, ctx, rec):
        """等「节日奖励」按钮：三张可选模板没标齐 → 整段跳过；超时没出现 = 今天没得领 → 直接收尾。"""
        if not rec["festival_ok"]:
            self._goto(rec, S_CLOSE)
            return
        scene_rect = self._scene_rect(ctx, rec["regions"])
        cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
        hit = self._match_scene(cur, scene_rect, "festival_btn", rec["threshold"])
        if hit is not None:
            self.click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"点「节日奖励」（{hit[2]:.3f}），等领取按钮…", level="hit")
            self._interruptible_sleep(ctx, self._jitter(0.8, ctx))
            self._goto(rec, S_CLAIM_WAIT)
            return
        if time.time() - rec["t_state"] > rec["festival_wait"]:
            ctx.log("今天没有「节日奖励」可领（或已领过），跳过领奖、直接收尾。")
            self._goto(rec, S_CLOSE)

    def _do_claim_wait(self, ctx, rec):
        """点完节日奖励后等「领取节日奖励」按钮出现（界面有延迟，不等就瞎点容易点空）。"""
        scene_rect = self._scene_rect(ctx, rec["regions"])
        cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
        if self._match_scene(cur, scene_rect, "claim_festival", rec["threshold"]) is not None:
            self._goto(rec, S_CLAIM)
            return
        if time.time() - rec["t_state"] > rec["claim_wait"]:
            ctx.log(f"点了「节日奖励」但超 {rec['claim_wait']:.0f}s 没等到「领取节日奖励」按钮，"
                    "跳过领奖、直接收尾。", level="warn")
            self._goto(rec, S_CLOSE)

    def _do_claim(self, ctx, rec):
        """点「领取节日奖励」→ 等领奖弹窗里的「奖励」图标。"""
        scene_rect = self._scene_rect(ctx, rec["regions"])
        cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
        hit = self._match_scene(cur, scene_rect, "claim_festival", rec["threshold"])
        if hit is None:
            if time.time() - rec["t_state"] > rec["claim_wait"]:
                ctx.log("「领取节日奖励」按钮又不见了，跳过领奖、直接收尾。", level="warn")
                self._goto(rec, S_CLOSE)
            return
        self.click_after_hit(ctx, hit[0], hit[1])
        ctx.log(f"点「领取节日奖励」（{hit[2]:.3f}），等领奖弹窗里的「奖励」图标…", level="hit")
        self._interruptible_sleep(ctx, self._jitter(0.8, ctx))
        self._goto(rec, S_REWARD)

    def _do_reward(self, ctx, rec):
        """等领奖弹窗里的「奖励」图标并点（点了才真领奖）；点完等游戏弹「使用」按钮（user 2026-11-01）。
        超时跳过，不瞎点。"""
        scene_rect = self._scene_rect(ctx, rec["regions"])
        cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
        hit = self._match_scene(cur, scene_rect, "reward_icon", rec["threshold"])
        if hit is not None:
            self.click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"点「奖励」图标（{hit[2]:.3f}），节日奖励已领，等「使用」按钮…", level="hit")
            self._interruptible_sleep(ctx, self._jitter(1.0, ctx))
            self._goto(rec, S_USE)     # 点完奖励图标先等「使用」按钮，出现点了再收尾
            return
        if time.time() - rec["t_state"] > rec["reward_wait"]:
            ctx.log(f"超 {rec['reward_wait']:.0f}s 没等到领奖弹窗里的「奖励」图标，跳过、直接收尾。",
                    level="warn")
            self._goto(rec, S_CLOSE)

    def _do_use(self, ctx, rec):
        """点完「奖励」图标后游戏会弹「使用」按钮：等它出现并点击，才算真正用掉奖励，然后再收尾。
        用的公共共享模板 flag_next_map（「任务配置」页「全局共享标定」卡的「使用」按钮，
        与宝图挖完续挖同一个模板，标一次全通用）。超时没弹 → 不瞎点，直接收尾
        （收尾的关面板/回主界面会处理弹窗层）。"""
        scene_rect = self._scene_rect(ctx, rec["regions"])
        cur = ctx.window.grab_screen(scene_rect) if scene_rect else None
        hit = self._match_scene(cur, scene_rect, _USE_TPL_KEY, rec["threshold"])
        if hit is not None:
            self.click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"点「使用」按钮（{hit[2]:.3f}），刮刮乐流程完成，开始收尾。", level="hit")
            self._interruptible_sleep(ctx, self._jitter(1.0, ctx))
            self._goto(rec, S_CLOSE)
            return
        if self.flags.get(_USE_TPL_KEY) is None:
            # 没标公共「使用」按钮：点完奖励在这等也等不到识别 → 第一眼就说明原因，不傻等超时
            ctx.log("没标公共『使用』按钮（「任务配置」页「全局共享标定」卡，宝图同款，标一次全通用）——"
                    "点完「奖励」图标后无法确认/点它，直接收尾。(标上后可自动点)", level="warn")
            self._goto(rec, S_CLOSE)
            return
        if time.time() - rec["t_state"] > rec["use_wait"]:
            ctx.log(f"点完「奖励」图标后超 {rec['use_wait']:.0f}s 没等到「使用」按钮"
                    "（游戏没弹），直接收尾。", level="warn")
            self._goto(rec, S_CLOSE)

    def _do_close(self, ctx, rec):
        """收尾：优先点共享「面板关闭按钮」(panel_close) 逐层关（刮奖界面/福利面板等），
        找不到或没标定就降级 ui_state.back_to_main_screen 逐层 Esc 回主界面。"""
        closed = 0
        for _ in range(rec["close_tries"]):
            if ctx.should_stop():
                break
            hit = ui_state.find_panel_close(ctx.cfg, ctx.window)
            if hit is None:
                break
            self.click_after_hit(ctx, hit[0], hit[1])
            closed += 1
            self._interruptible_sleep(ctx, self._jitter(0.5, ctx))
        if closed:
            ctx.log(f"收尾关了 {closed} 层面板。", level="info")
        st = ui_state.is_main_screen(ctx.cfg, ctx.window)
        if st is True:
            ctx.log("该号刮刮乐完成，已回到主界面。", level="hit")
        elif st is None:
            ctx.log("无法判定主界面（大概率没标定「商城图标」），不盲按 Esc；按原流程收尾。",
                    level="warn")
        else:
            st2 = ui_state.back_to_main_screen(ctx.cfg, ctx.window)
            if st2 is True:
                ctx.log("该号刮刮乐完成，已回主界面。", level="hit")
            else:
                ctx.log("连按 Esc 仍未回主界面（可能有弹窗卡住），按原流程收尾。", level="warn")
        rec["done"] = True

    # ------------------------------------------------------------------
    # 日常·每窗口独立链：暴露「单窗口一份 record + 单步推进函数」
    # ------------------------------------------------------------------
    def make_chain_driver(self, wctx):
        """给定单窗口上下文，返回 (record, step_fn)。step_fn() 推进该窗口状态机一步。
        与 run() 共用 _new_record/_step_once；不切前台（由日常总轮转统一切）。"""
        tc = wctx.task_cfg(_NS)
        loop = tc.get("loop", {}) or {}
        regions = tc.get("regions", {}) or {}
        self.flags = self._load_flags(tc)
        rec = self._new_record(wctx, loop, regions)
        return rec, (lambda: self._step_once(wctx, rec))

    # ---- 识别/刮奖工具 ----
    def _load_flags(self, tc):
        templates = tc.get("templates", {})
        keys = _FESTIVAL_TPL + tuple(k for k, _ in _REQ_TPL) + ("scratch_ui", _USE_TPL_KEY)
        return {k: vision.load_template(templates.get(k)) if templates.get(k) else None
                for k in keys}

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
        m = vision.match(cur, tpl, threshold, template_name=flag_key, task_name=self.name,
                         window_rect=scene_rect, diagnose_on_miss=True)
        if m is None:
            return None
        return (scene_rect[0] + m[0], scene_rect[1] + m[1], m[2])

    @staticmethod
    def _serpentine_points(area, n_rows, step):
        """整块刮奖区域的【连续斜蛇形】一笔采样点（屏幕绝对坐标），按实际移动顺序返回扁平点列。

        user 2026-11-20（两轮反馈后的最终形态）：
          · 不要折角处的【独立竖直下移段】——上一版到右边缘后先垂直挪到下一行、再向左，看起来像
            「先向下移一段再向左」。本版把整列下沉**均摊到每次横向扫动里**：每个左→右 / 右→左半程
            只平缓下沉一个行间距，而水平跨整块宽 → 斜率极小（观感几乎是横移），到边后 x 立刻反向，
            整条路径里没有任何「x 不变、只变 y」的竖直段。
          · 【每段左右边缘各自随机】每个半程到达的那一侧转折列都重新取随机量：
              左边缘 = 区域左边界 + R，R ∈ [-w/10, +w/20]；
              右边缘 = 区域右边界 + R，R ∈ [-w/20, +w/10]；
            **R=0 时正好落在标定边界上**。左边缘负 R / 右边缘正 R = 向外探出（最多 w/10，会真实刮到
            框外，user 2026-12-10 允许）；反方向 = 向内缩（最多 w/20）。所以每段左右端点都
            不完全相同、整条路径更自然；但【折返点必须共用】——下一段直接从上一段到达的那个边缘点起笔，
            因此相邻两段在左右边缘仍是同一个点折返（不会各走各的、留缝或跳一下）。
          · 半程方向逐次交替（左→右、右→左……），共 n_rows 个半程从上到下连续刮完、只刮一遍。
          · 随机性：上面每段边缘的 R + mouse.scratch_to 的正弦弧线与沿程微抖；为保证折角同点、不产生
            竖直碎段，y 走确定性线性插值（不再逐行白噪声抖动）。纵向上下也内缩 1px（纵向基本不越界），
            横向探出部分由调用方不再钳制（见 _do_scratch）。"""
        x, y, w, h = area
        # 可落点范围：左右/上下各内缩 1px（方向兜底与纵向用）。
        lo_x, hi_x = x + 1, x + w - 1
        if hi_x - lo_x < 2:                                       # 极窄区域保底：至少留 2px 宽
            hi_x = lo_x + 2
        lo_y, hi_y = y + 1, y + h - 1
        if hi_y <= lo_y:                                          # 高度不足时退化到中线，避免除零/贴边
            lo_y = hi_y = y + h // 2
        row_gap = (hi_y - lo_y) / max(1, n_rows)
        step = max(1, int(step))
        # 边缘随机量：向外最多 w/10、向内最多 w/20；R=0 正好在标定边界上。
        out_max = w / 10.0
        in_max = w / 20.0

        def left_edge():
            # 左边缘 = 左边界 + R，R ∈ [-w/10, +w/20]；R=0 → 正好在左边界
            return int(round(x + random.uniform(-out_max, in_max)))

        def right_edge():
            # 右边缘 = 右边界 + R，R ∈ [-w/20, +w/10]；R=0 → 正好在右边界
            return int(round(x + w + random.uniform(-in_max, out_max)))

        path = []
        prev_end_x = None                                         # 上一段到达的边缘 x（折返点）
        for k in range(max(1, n_rows)):
            ya = int(round(lo_y + k * row_gap))                   # 本半程起 y
            yb = int(round(lo_y + (k + 1) * row_gap))             # 本半程止 y（下沉一个行间距）
            leftward = (k % 2 == 1)                               # 半程方向逐次交替
            if prev_end_x is None:
                start_x = right_edge() if leftward else left_edge()
            else:
                # 关键：从上一段的折返点起笔 → 相邻段在边缘共用同一个点，不产生缺口/跳跃。
                start_x = prev_end_x
            end_x = left_edge() if leftward else right_edge()     # 本段自己随机的新边缘
            # 保底：本段必须朝正确方向至少有 2px 位移（极窄区域的退化保护）。
            if leftward:
                if start_x - end_x < 2:
                    end_x = max(lo_x, start_x - 2)
            else:
                if end_x - start_x < 2:
                    end_x = min(hi_x, start_x + 2)
            d = end_x - start_x
            # 采样间距 ≤ step（向上取整），且 i=0 / i=n_seg 精确落在本段两端。
            n_seg = max(1, (abs(d) + step - 1) // step)
            for i in range(n_seg + 1):
                t = i / n_seg
                px = int(round(start_x + d * t))
                py = int(round(ya + (yb - ya) * t))               # 下沉均摊到每个横向采样点
                if path and path[-1] == (px, py):
                    # 折角端点与上一半程共享：去重 → 到边后 x 立即反向，杜绝零长度/纯竖直碎段。
                    continue
                path.append((px, py))
            prev_end_x = end_x
        return path

