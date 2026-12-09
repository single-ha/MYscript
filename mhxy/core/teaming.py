# -*- coding: utf-8 -*-
"""
组队（可复用的跨窗口握手编排）。

组队不是「每个号各跑同一条独立状态机」，而是几个号有时序依赖的握手：
  队长：开队伍 → 创建队伍 → 点「申请」标签页(切到入队申请列表) → 在申请页见「同意」就点、点够人数 → 右键关队伍弹窗
  队员：开好友 → (可选)点「联系人」页签 → 滚轮找队长ID → 点其右侧箭头 → 申请入队 → 右键关好友弹窗

注意（用户拍板的真实流程）：建好队伍后队员默认就能申请，「申请」不是「开放入队」按钮，
而是队长队伍面板里的一个**标签页**——必须点它切过去才能看到队员的入队申请、才能逐个同意。
关键时序：队长要「创建队伍 → 立刻切「申请」标签页」一气呵成，期间队员被门控不动，
**点完「申请」（或等不到「申请」超时兜底）才置 team_ready=True** 放队员去申请。
这样队长切前台做这两步时不会被队员抢去前台/鼠标打断（踩过的坑：建队即置 team_ready，
队员马上抢前台、队长迟迟点不到「申请」；更早的坑则是只在点到「申请」后才置位、
一旦找不到「申请」队员就永远不动——故现在超时也兜底置位）。

但它仍融入项目「非阻塞轮转 + activate 切前台」框架：每个号各持一份 record、按角色走不同状态分支，
编排器（本类）持有共享标志 team_ready / joined 作为号间信号量来协调时序——
队长把「创建+申请」做完才置 team_ready=True，队员在此之前被门控空转（不抢鼠标、不开界面）；
队员申请后队长在 C_ACCEPT 见「同意」就点、joined++，直到点够人数（队员数）。

本类与具体任务、与 GUI 完全解耦，只依赖 ctx（含 window/mouse/cfg/log/stop）。
未来「师门组队/帮派组队」等任务都可 self.team = TeamFormation(...) 复用。
core 不依赖 tasks 层，故 _jitter/_sleep 在类内自带一份等价实现。
"""

import re
import time
import random
import datetime

import cv2

from . import vision
from . import window as win_mod
from . import rotation
from . import scan
from .config import CAPTURES_DIR, match_threshold
from .input import TEAM_CLICK_DELAY


# 组队标定 spec（单一真相源；calibrate_dialog 与 DungeonTask 都引用，避免漂移）
TEAM_CALIBRATION = {
    "regions": [
        ("team_panel", "队伍面板区", "队伍界面那片区域，创建/申请/接受 按钮都在这里找"),
        ("friend_list", "好友列表区", "好友界面里那片列表，滚轮在此翻找队长ID"),
    ],
    "templates": [
        ("team_create", "「创建队伍」按钮", "队伍面板里的「创建队伍」按钮，框按钮本身、要独特"),
        ("team_apply", "「申请」标签页", "队伍面板里的「申请」标签页——点它切过去才能看到队员的入队申请列表，框这个页签"),
        ("team_accept", "「同意」按钮", "切到申请标签页后，队员申请那行右侧的「同意」按钮，见即点、不认申请人"),
        ("team_apply_join", "「申请入队」按钮", "队员点队长右侧箭头后弹出的「申请入队」按钮"),
        ("team_contact", "「联系人」页签(可选)", "好友面板顶部的「联系人」页签——队员打开好友后先点它切到联系人列表，"
                                              "再滚轮找队长。不标=沿用旧行为（开好友后直接在当前列表找队长，兼容旧版）", True),
        ("team_arrow", "队长ID右侧箭头(可选)", "好友列表里ID右侧的箭头按钮；在命中右侧小范围内找它。"
                                          "不标则用固定偏移兜底点击"),
        ("leader_id", "队长ID", "队员据此在好友列表定位队长，框队长名字、要独特"),
        ("team_quit", "解散·「退出队伍」按钮", "解散队伍用：队伍面板里的「退出队伍」按钮，框按钮本身、要独特"),
    ],
    "watchlist": False,
}

# 全部模板键
_TPL_KEYS = ["team_create", "team_apply", "team_accept", "team_apply_join", "team_contact",
             "team_arrow", "leader_id", "team_quit"]
# preflight 用：必备区域 / 必备模板（team_arrow 可选，缺失走固定偏移兜底）
TEAM_REQUIRED_REGIONS = ["team_panel", "friend_list"]
TEAM_REQUIRED_TEMPLATES = ["team_create", "team_apply", "team_accept", "team_apply_join", "leader_id"]
# 解散队伍必备模板（team_button 可选——缺则跳过那一步直接找「退出队伍」）
DISBAND_REQUIRED_TEMPLATES = ["team_quit"]

# 标定对话框实际列出的模板键（TEAM_CALIBRATION 去掉在「标定队长ID」里单独处理的 leader_id），
# 与 calibrate_dialog 的 exclude 保持同源；GUI 卡片文本的模板计数以此为准（对话框几款就写几）。
TEAM_CALIB_TPL_KEYS = [it[0] for it in TEAM_CALIBRATION["templates"] if it[0] != "leader_id"]

# 队长状态链
C_OPEN_TEAM = "C_OPEN_TEAM"   # 发 open_team 开队伍面板
C_CREATE = "C_CREATE"         # 点「创建队伍」→ 立刻去切申请页（队员仍门控、不抢前台）
C_APPLY = "C_APPLY"           # 点「申请」标签页 → 置 team_ready 放队员去申请（超时也兜底置位）
C_ACCEPT = "C_ACCEPT"         # 在申请页见「同意」就点，点够人数
C_CLOSE = "C_CLOSE"           # 右键关队伍弹窗
# 队员状态链
M_WAIT_READY = "M_WAIT_READY"     # 门控：队长没就绪前不动
M_OPEN_FRIEND = "M_OPEN_FRIEND"   # 发 open_friend 开好友面板
M_CONTACT = "M_CONTACT"           # 点「联系人」页签（可选：标了 team_contact 才点，否则直接进找队长）
M_FIND_LEADER = "M_FIND_LEADER"   # 滚轮找队长ID → 点右侧箭头
M_APPLY_JOIN = "M_APPLY_JOIN"     # 点「申请入队」
M_CLOSE = "M_CLOSE"               # 右键关好友弹窗
# 解散队伍状态链（每号同一套流程，不分队长队员）
D_OPEN = "D_OPEN"                 # 发 open_team 开队伍面板
D_QUIT = "D_QUIT"                 # 找「退出队伍」→ 点击 → 右键关面板；约1s 内找不到则直接关面板


class TeamFormation:
    """跨窗口组队编排器。给 leader_ctx（用于 should_stop/cfg/全局日志）、
    assignments=[(wctx, role), ...]（队长建议放第 0 位）、组队全局配置块、dry_run。
    调 run_until_formed() 跑到组队成功/超时/停止，返回 (ok, reason)。"""

    ROLE_CAPTAIN = "captain"
    ROLE_MEMBER = "member"

    def __init__(self, leader_ctx, assignments, team_cfg, dry_run=False):
        self.lead = leader_ctx
        self.cfg = leader_ctx.cfg
        self.team_cfg = team_cfg or {}
        self.dry_run = dry_run
        self.loop = self.team_cfg.get("loop", {})
        self.regions = self.team_cfg.get("regions", {})
        self.threshold = match_threshold(self.cfg)   # 全局唯一识别阈值（默认 0.9）
        self.tpl = self._load_templates(self.team_cfg)
        self.member_count = sum(1 for _, r in assignments if r == self.ROLE_MEMBER)
        # 共享握手标志（编排器持有，号与号之间据此同步时序）
        self.team_ready = False     # 队长已建队并「申请」开放，队员才能开始申请
        self.joined = 0             # 队长已点过的「接受」次数（≈已入队人数）
        self._arrow_diag_ts = {}    # 箭头匹配失败留证节流：窗口标签 -> 上次时间戳（避免每帧刷盘/刷屏）
        self._leader_diag_ts = {}   # 队长ID 翻找失败留证节流：窗口标签 -> 上次时间戳（同上）
        self.records = [self._new_record(wctx, role) for wctx, role in assignments]

    # ------------------------------------------------------------------
    # 初始化辅助
    # ------------------------------------------------------------------
    @staticmethod
    def _load_templates(team_cfg):
        templates = team_cfg.get("templates", {})
        return {k: (vision.load_template(templates.get(k)) if templates.get(k) else None)
                for k in _TPL_KEYS}

    @staticmethod
    def _new_record(wctx, role):
        return {"ctx": wctx, "role": role,
                "state": C_OPEN_TEAM if role == TeamFormation.ROLE_CAPTAIN else M_WAIT_READY,
                "t_state": 0.0, "scrolls": 0, "recover": 0,
                "done": False, "ok": False, "dead_logged": False, "fg_warned": False,
                "ensured_main": False}

    # ------------------------------------------------------------------
    # 拟人化等待/抖动（core 不依赖 tasks，故自带一份等价实现）
    # ------------------------------------------------------------------
    def _jitter(self, base):
        r = self.cfg.get("humanize", {}).get("interval_jitter", 0.4)
        return max(0.05, base * (1 + random.uniform(-r, r)))

    def _sleep(self, seconds):
        """可被停止打断的等待。"""
        end = time.time() + seconds
        while time.time() < end:
            if self.lead.should_stop():
                return
            time.sleep(min(0.05, max(0.0, end - time.time())))

    def _click_after_hit(self, ctx, x, y):
        """组队/找人：识别命中后停 0.3~0.6s 再点（短停顿——组队是连贯握手，长停顿会
        拖垮多开节奏；user 拍板 2026-10-20）。可急停，急停后不再点。"""
        if self.lead.should_stop():
            return
        self._sleep(random.uniform(*TEAM_CLICK_DELAY))
        if self.lead.should_stop():
            return
        ctx.mouse.click(x, y)

    @staticmethod
    def _goto(rec, state):
        rec["state"] = state
        rec["t_state"] = time.time()

    @staticmethod
    def _elapsed(rec):
        return time.time() - rec["t_state"]

    # ------------------------------------------------------------------
    # 主循环
    # ------------------------------------------------------------------
    def run_until_formed(self):
        """逐号 activate + 连续推进到等待点才让出，直到组队成功/超时/停止。返回 (ok, reason)。

        轮转骨架走 core/rotation.py 的通用推进器（切一次前台后把本号能自主做完的步连续做完，
        撞到等待点——门控未就绪/没找到目标/已 done——才让出切下一号），组队特有的语义
        （dry_run 自检、队长 vs 队员窗口消失差异、joined 成功判据）经回调留在本方法里。"""
        multi = self.cfg.get("targets", {}).get("multi", False)
        switch_delay = self.cfg.get("targets", {}).get("switch_delay_sec", 0.15)
        tick = self.loop.get("tick_interval_sec", 0.5)
        overall = self.loop.get("form_timeout_sec", 180) or 0

        if self.dry_run:
            return self._dry_run_selfcheck(multi, switch_delay)

        self._captain_gone = False

        def on_window_gone(rec):
            # 队长窗口没了 → 整体中止；队员窗口没了 → 节流打一次日志、标记 done、其余继续。
            if rec["role"] == self.ROLE_CAPTAIN:
                self.lead.log("队长窗口不见了，组队无法继续。", level="error")
                self._captain_gone = True
                return "abort"
            if not rec["dead_logged"]:
                rec["ctx"].log("队员窗口不见了，跳过该号（其余继续）。", level="warn")
                rec["dead_logged"] = True
            rec["done"] = True
            return "done"

        def on_activate_fail(rec):
            if not rec["fg_warned"]:
                rec["ctx"].log("未能切到前台（系统拒绝焦点抢占），本轮跳过、下轮重试。", level="warn")
                rec["fg_warned"] = True

        def step_once(rec):
            rec["fg_warned"] = False   # 能进到这里说明 activate 成功了，重置节流标志
            self._step_once(rec)

        rc = rotation.RotationConfig(
            records=self.records, step_once=step_once,
            should_stop=self.lead.should_stop, log=self.lead.log,
            on_window_gone=on_window_gone, on_activate_fail=on_activate_fail,
            multi=multi, switch_delay=switch_delay, tick=tick, overall_timeout=overall,
            timeout_msg=f"组队总超时 {overall}s 未成形 → 降级结束。",
            jitter_ratio=self.cfg.get("humanize", {}).get("interval_jitter", 0.4))
        result = rotation.run_rotation(rc)

        if result == "aborted" and self._captain_gone:
            return False, "captain_window_gone"
        if self.lead.should_stop():
            return False, "stopped"
        if self.joined >= self.member_count:
            self.lead.log(f"★ 组队成功：{self.joined}/{self.member_count} 名队员已入队。", level="hit")
            return True, "formed"
        self.lead.log(f"组队未达人数：{self.joined}/{self.member_count} 入队。", level="warn")
        return False, "not_enough"

    def _step_once(self, rec):
        """按该号当前 state 推进【一小步】后立刻返回（好轮转到下一个号）。"""
        # 首次轮到该号（轮转已把它切到前台）：先确保它回到主界面——不在就逐层 ESC 关掉遗留面板，
        # 否则后面发的队伍/好友快捷键在子面板里不生效。本步只做这一件事，下一步再进状态机。
        if not rec.get("ensured_main"):
            rec["ensured_main"] = True
            self._ensure_main_screen(rec)
            return
        handlers = {
            C_OPEN_TEAM: self._cap_open, C_CREATE: self._cap_create,
            C_APPLY: self._cap_apply, C_ACCEPT: self._cap_accept, C_CLOSE: self._cap_close,
            M_WAIT_READY: self._mem_wait, M_OPEN_FRIEND: self._mem_open,
            M_CONTACT: self._mem_contact,
            M_FIND_LEADER: self._mem_find, M_APPLY_JOIN: self._mem_apply, M_CLOSE: self._mem_close,
        }
        h = handlers.get(rec["state"])
        if h is not None:
            h(rec)

    def _ensure_main_screen(self, rec):
        """首次操作某号前把它带回主界面（复用 ui_state.back_to_main_screen：逐层 ESC 关面板直到认出商城图标）。

        未标定「商城图标」→ 返回 None，不盲按 Esc、静默跳过（向后兼容：不标也照常组队）；
        连按仍回不去 → 只告警、不阻断，交后续状态机自行处理。core 不依赖 tasks，故此处懒加载 ui_state。"""
        from ..ui import ui_state
        ctx = rec["ctx"]
        st = ui_state.back_to_main_screen(self.cfg, ctx.window)
        if st is True:
            ctx.log("已在主界面，开始组队。", level="info")
        elif st is None:
            ctx.log("无法判定主界面（未标定「商城图标」），跳过回主界面这步。", level="info")
        else:
            ctx.log("连按 Esc 仍未回主界面（可能有弹窗卡住），照常尝试组队。", level="warn")

    # ------------------------------------------------------------------
    # 队长分支
    # ------------------------------------------------------------------
    def _cap_open(self, rec):
        ctx = rec["ctx"]
        if not ctx.send_hotkey("open_team"):
            ctx.log("队长：打不开队伍界面（open_team 未配置），组队放弃。", level="error")
            rec["done"] = True
            return
        ctx.log("队长：已开队伍界面，准备创建队伍…")
        self._sleep(self._jitter(0.6))
        self._goto(rec, C_CREATE)

    def _cap_create(self, rec):
        ctx = rec["ctx"]
        hit = self._find_in_region(ctx, "team_panel", "team_create")
        if hit is not None:
            self._click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"队长：点「创建队伍」（{hit[2]:.2f}），立刻切「申请」标签页。", level="hit")
            # 注意：此处【不】置 team_ready——队员继续门控，让队长趁前台一气呵成把「申请」也点了，
            # 不被队员抢前台/鼠标打断。team_ready 改到 _cap_apply 点完「申请」（或超时兜底）才置。
            self._sleep(self._jitter(0.6))
            self._goto(rec, C_APPLY)
            return
        if self._elapsed(rec) > self.loop.get("create_timeout_sec", 15):
            ctx.log("队长：没找到「创建队伍」（可能已在队中），直接去切「申请」标签页。", level="warn")
            self._goto(rec, C_APPLY)

    def _cap_apply(self, rec):
        ctx = rec["ctx"]
        # 「申请」是队伍面板里的标签页，点它切过去才能看到队员的入队申请列表。
        # 点完（或等不到超时兜底）才置 team_ready 放队员去申请——在此之前队员被门控、不抢前台，
        # 保证队长「创建→申请」两步一气呵成，不被队员切前台/抢鼠标打断。
        hit = self._find_in_region(ctx, "team_panel", "team_apply")
        if hit is not None:
            self._click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"队长：点「申请」标签页（{hit[2]:.2f}），队伍已开放，放队员去申请。", level="hit")
            self.team_ready = True
            self._sleep(self._jitter(0.5))
            self._goto(rec, C_ACCEPT)
            return
        # 诊断：连找几秒还没「申请」，抓一张 team_panel 区域图 + 报最高匹配分（只抓一次），
        # 帮判断到底是「申请页根本没出现/被弹窗挡住(分很低)」还是「在画面里但阈值卡太高(分接近阈值)」。
        if not rec.get("diag_apply") and self._elapsed(rec) > 2.5:
            rec["diag_apply"] = True
            self._diag_dump(ctx, "team_panel", "team_apply", "cap_apply")
        if self._elapsed(rec) > self.loop.get("create_timeout_sec", 15):
            ctx.log("队长：没找到「申请」标签页，仍按已开放处理，放队员申请并开始找同意。", level="warn")
            self.team_ready = True
            self._goto(rec, C_ACCEPT)

    def _cap_accept(self, rec):
        ctx = rec["ctx"]
        if self.joined >= self.member_count:
            self._goto(rec, C_CLOSE)
            return
        # 「同意」按钮在申请标签页内（队员申请那一行右侧）→ 在 team_panel 区域内找
        hit = self._find_in_region(ctx, "team_panel", "team_accept")
        if hit is not None:
            self._click_after_hit(ctx, hit[0], hit[1])
            self.joined += 1
            ctx.log(f"队长：点「同意」（{hit[2]:.2f}），已接受 {self.joined}/{self.member_count}。", level="hit")
            self._sleep(self._jitter(0.4))
            rec["t_state"] = time.time()      # 接受到人就刷新计时，防止误超时
            if self.joined >= self.member_count:
                self._goto(rec, C_CLOSE)
            return
        if self._elapsed(rec) > self.loop.get("accept_timeout_sec", 90):
            ctx.log(f"队长：等申请超时，仅 {self.joined}/{self.member_count} 入队，收尾关窗。", level="warn")
            self._goto(rec, C_CLOSE)

    def _cap_close(self, rec):
        ctx = rec["ctx"]
        self._close_panel(ctx, "team_panel")
        ctx.log("队长：右键关闭队伍弹窗，完成。", level="hit")
        rec["ok"] = self.joined >= self.member_count
        rec["done"] = True

    # ------------------------------------------------------------------
    # 队员分支
    # ------------------------------------------------------------------
    def _mem_wait(self, rec):
        # 门控：队长没把队建好开放前，队员不动（不抢鼠标、不开界面）
        if self.team_ready:
            self._goto(rec, M_OPEN_FRIEND)

    def _mem_open(self, rec):
        ctx = rec["ctx"]
        if not ctx.send_hotkey("open_friend"):
            ctx.log("队员：打不开好友界面（open_friend 未配置），该号放弃。", level="error")
            rec["done"] = True
            return
        ctx.log("队员：已开好友界面，先切「联系人」页签再翻找队长ID…")
        self._sleep(self._jitter(0.6))
        rec["scrolls"] = 0
        self._goto(rec, M_CONTACT)

    def _mem_contact(self, rec):
        """点开好友面板后先切到「联系人」页签（可选 team_contact 模板）。

        未标定 team_contact → 沿用旧行为、直接进滚轮找队长（向后兼容，老配置零回归）；
        标定了就在整窗找该页签并点击，点到（或超时兜底）才进找队长，避免停在非联系人列表里空翻。
        页签在好友面板顶部、位置随面板布局漂移，故用整窗匹配（同 team_apply_join 的处理）。"""
        ctx = rec["ctx"]
        if self.tpl.get("team_contact") is None:
            self._goto(rec, M_FIND_LEADER)
            return
        hit = self._find_full(ctx, "team_contact")
        if hit is not None:
            self._click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"队员：点「联系人」页签（{hit[2]:.2f}），再滚轮找队长ID。", level="hit")
            self._sleep(self._jitter(0.5))
            rec["scrolls"] = 0
            self._goto(rec, M_FIND_LEADER)
            return
        # 没找到且没超时：state 不变 → 轮转器让出切下一号，下轮再试；超时则兜底直接找队长，不卡死。
        if self._elapsed(rec) > self.loop.get("contact_timeout_sec", 5):
            ctx.log("队员：没找到「联系人」页签，按已在联系人列表处理，直接找队长。", level="warn")
            self._goto(rec, M_FIND_LEADER)

    def _mem_find(self, rec):
        """滚轮找队长ID（走通用 scan.scroll_search：先滚到顶→逐屏向下→帧差判到底/max_tries 兜底）。
        命中后点其右侧箭头按钮 → 进申请入队。翻完/超时仍找不到则放弃该号（不拖累其他队员）。"""
        ctx = rec["ctx"]
        leader_tpl = self.tpl.get("leader_id")
        if leader_tpl is None:
            ctx.log("队员：leader_id 模板未标定，放弃该号。", level="error")
            rec["done"] = True
            return
        deadline = rec["t_state"] + self.loop.get("find_leader_timeout_sec", 60)
        # 队长ID 双边模糊归一化（默认开，核 3；置 1/0 关闭）：消除多开各客户端字体柔化度差异，
        # 让最柔的号也能过阈值，而清晰号不受损、全局阈值不动。详见 vision.soft_match。
        blur_k = self.loop.get("leader_match_blur", 3)
        # 队长ID 找不到的留证（与箭头同款思路，先证据后调参）：probe 每屏都跑、最多十余屏，不能每屏刷盘，
        # 只在内存里累计【全程不卡阈值的最高分】并留那一屏画面副本，失败收尾时统一存一张「最像的一屏」，
        # 用来区分「压根没翻到（分很低）/ 翻到了但没认出（分接近阈值）/ 区域标错（绿点不在队长ID 上）」。
        best = {"score": -1.0, "xy": None, "rect": None, "scene": None, "screens": 0}

        def probe(scene, rect):
            hit = vision.soft_match(scene, leader_tpl, self.threshold, blur_k) if scene is not None else None
            if hit is None:
                if scene is not None:
                    bs, bxy = vision.soft_best_score(scene, leader_tpl, blur_k)
                    best["screens"] += 1
                    if bs > best["score"]:
                        best.update(score=bs, xy=bxy, rect=rect, scene=scene.copy())
                return scan.SCROLL, None
            lx, ly, score = rect[0] + hit[0], rect[1] + hit[1], hit[2]
            arrow = self._find_arrow_on_row(ctx, "friend_list", (lx, ly))
            if arrow is None:        # 仅当区域取不到（窗口没了）才会是 None → 不滚，交下一轮 grab_rect=None 收尾
                return scan.STAY, None
            self._click_after_hit(ctx, arrow[0], arrow[1])
            if arrow[2] > 0:
                ctx.log(f"队员：找到队长（{score:.2f}）→ 点右侧箭头（{arrow[2]:.2f}），准备申请入队。", level="hit")
            else:
                ctx.log(f"队员：找到队长（{score:.2f}）→ 行内没匹配到箭头模板，按右侧固定偏移兜底点击。",
                        level="warn")
            self._sleep(self._jitter(0.5))
            return scan.ACCEPT, arrow

        res = scan.scroll_search(
            grab_rect=lambda: self._region_rect(ctx, "friend_list"),
            probe=probe,
            mouse=ctx.mouse,
            grab_fn=ctx.window.grab_screen,
            should_stop=lambda: self.lead.should_stop() or time.time() > deadline,
            sleep=lambda s: self._sleep(self._jitter(s)),
            scroll_step=self.loop.get("scroll_step", -3),
            max_tries=max(1, self.loop.get("scroll_max_tries", 10)),
            settle_sec=self.loop.get("scroll_settle_sec", 0.35),
            reset_to_top=self.loop.get("scroll_reset_top", True),
            end_diff=self.loop.get("scroll_end_diff", 2.0),
            reset_max=self.loop.get("scroll_reset_max", 20),
            log=ctx.log,
            label="好友列表",
        )
        if res.found:
            self._goto(rec, M_APPLY_JOIN)
        elif self.lead.should_stop():
            return            # 手动停止，保留状态
        else:                 # exhausted / 超时 / 窗口没了 → 放弃该号
            # 超时被折进 should_stop 后 scan 返回 stopped，故先单独判超时，避免这条提示被吞掉。
            if time.time() > deadline:
                ctx.log("队员：找队长ID超时，放弃该号。", level="warn")
            elif res.outcome != "stopped":
                ctx.log("队员：翻找队长ID多次未果，放弃该号。", level="warn")
            self._dump_leader_miss(ctx, best, res)
            rec["done"] = True

    def _mem_apply(self, rec):
        ctx = rec["ctx"]
        # 「申请入队」多是点箭头后弹出的小菜单，未必落在 friend_list 区内 → 整窗找更稳
        hit = self._find_full(ctx, "team_apply_join")
        if hit is not None:
            self._click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"队员：点「申请入队」（{hit[2]:.2f}）。", level="hit")
            self._sleep(self._jitter(0.5))
            self._goto(rec, M_CLOSE)
            return
        if self._elapsed(rec) > self.loop.get("apply_timeout_sec", 15):
            ctx.log("队员：没找到「申请入队」按钮，超时收尾。", level="warn")
            self._goto(rec, M_CLOSE)

    def _mem_close(self, rec):
        ctx = rec["ctx"]
        self._close_panel(ctx, "friend_list")
        ctx.log("队员：右键关闭好友弹窗，完成。", level="hit")
        rec["ok"] = True
        rec["done"] = True

    # ------------------------------------------------------------------
    # 解散队伍（每号同一套流程，不分队长队员；用通用轮转逐号推进）
    # ------------------------------------------------------------------
    def run_disband(self):
        """解散队伍：每个窗口（无论队长队员）跑同一套流程——
        开队伍面板 → 找「退出队伍」点击 → 右键关面板；约 1s 内找不到「退出队伍」则认为本就不在队、
        直接关面板收尾。各号独立、无号间握手，故复用通用轮转推进器（每号一份 record、走
        同一条 D_OPEN→D_QUIT 状态链）。返回 (ok, reason)：ok=所有在场号都已退队/收尾。"""
        multi = self.cfg.get("targets", {}).get("multi", False)
        switch_delay = self.cfg.get("targets", {}).get("switch_delay_sec", 0.15)
        tick = self.loop.get("tick_interval_sec", 0.5)
        overall = self.loop.get("disband_timeout_sec", 60) or 0

        if self.dry_run:
            return self._dry_run_disband(multi, switch_delay)

        records = [self._new_disband_record(rec["ctx"]) for rec in self.records]

        def on_window_gone(rec):
            if not rec["dead_logged"]:
                rec["ctx"].log("解散：窗口不见了，跳过该号（其余继续）。", level="warn")
                rec["dead_logged"] = True
            rec["done"] = True
            return "done"

        def on_activate_fail(rec):
            if not rec["fg_warned"]:
                rec["ctx"].log("解散：未能切到前台，本轮跳过、下轮重试。", level="warn")
                rec["fg_warned"] = True

        def step_once(rec):
            rec["fg_warned"] = False
            self._disband_step(rec)

        rc = rotation.RotationConfig(
            records=records, step_once=step_once,
            should_stop=self.lead.should_stop, log=self.lead.log,
            on_window_gone=on_window_gone, on_activate_fail=on_activate_fail,
            multi=multi, switch_delay=switch_delay, tick=tick, overall_timeout=overall,
            timeout_msg=f"解散队伍总超时 {overall}s → 结束。",
            jitter_ratio=self.cfg.get("humanize", {}).get("interval_jitter", 0.4))
        rotation.run_rotation(rc)

        if self.lead.should_stop():
            return False, "stopped"
        done_n = sum(1 for r in records if r["ok"])
        ok = done_n >= len(records) and len(records) > 0
        self.lead.log(f"★ 解散队伍：{done_n}/{len(records)} 个号已退队/收尾。",
                      level="hit" if ok else "warn")
        return ok, "disbanded" if ok else "partial"

    @staticmethod
    def _new_disband_record(wctx):
        return {"ctx": wctx, "role": None, "state": D_OPEN, "t_state": 0.0,
                "done": False, "ok": False, "dead_logged": False, "fg_warned": False}

    def _disband_step(self, rec):
        """按该号当前 state 推进【一小步】后立刻返回（好轮转到下一个号）。"""
        h = {D_OPEN: self._db_open, D_QUIT: self._db_quit}.get(rec["state"])
        if h is not None:
            h(rec)

    def _db_open(self, rec):
        ctx = rec["ctx"]
        if not ctx.send_hotkey("open_team"):
            ctx.log("解散：打不开队伍界面（open_team 未配置），跳过该号。", level="error")
            rec["done"] = True
            return
        ctx.log("解散：已开队伍界面，找「退出队伍」…")
        self._sleep(self._jitter(0.6))
        self._goto(rec, D_QUIT)

    def _db_quit(self, rec):
        ctx = rec["ctx"]
        hit = self._find_in_region(ctx, "team_panel", "team_quit")
        if hit is not None:
            self._click_after_hit(ctx, hit[0], hit[1])
            ctx.log(f"解散：点「退出队伍」（{hit[2]:.2f}），关面板收尾。", level="hit")
            self._sleep(self._jitter(0.5))
            self._close_panel(ctx, "team_panel")
            rec["ok"] = True
            rec["done"] = True
            return
        # 约 1s 内没找到「退出队伍」→ 认为本就不在队，直接关面板收尾（也算成功，结果都是「不在队」）。
        if self._elapsed(rec) > self.loop.get("disband_quit_wait_sec", 1.0):
            ctx.log("解散：没找到「退出队伍」（可能本就不在队），直接关面板收尾。", level="warn")
            # 留证：关面板前抓一张 team_panel 区域图 + 报 team_quit 最高匹配分，便于事后区分
            # 「真不在队(分很低)」还是「在队但识别 miss/被挡/阈值太严(分接近阈值)」。失败不影响退队。
            try:
                self._diag_dump(ctx, "team_panel", "team_quit", "disband_no_quit")
            except Exception as e:
                ctx.log(f"解散：诊断截图保存失败（忽略，继续收尾）：{e}", level="warn")
            self._close_panel(ctx, "team_panel")
            rec["ok"] = True
            rec["done"] = True

    def _dry_run_disband(self, multi, switch_delay):
        keys = [("team_quit", "退出队伍")]
        self.lead.log("解散演练：对每个号识别「退出队伍」标志，验证模板/阈值，不发快捷键/不点。", level="warn")
        rounds = 0
        while not self.lead.should_stop() and rounds < 1000:
            rounds += 1
            for rec in self.records:
                if self.lead.should_stop():
                    break
                ctx = rec["ctx"]
                if ctx.window.rect() is None:
                    continue
                if multi:
                    ctx.window.activate()
                rect = ctx.window.rect()
                scene = ctx.window.grab_screen(rect) if rect else None
                found = []
                for tpl_key, label in keys:
                    tpl = self.tpl.get(tpl_key)
                    if tpl is None or scene is None:
                        continue
                    hit = vision.match(scene, tpl, self.threshold)
                    if hit is not None:
                        found.append(f"{label}({hit[2]:.2f})")
                if found:
                    ctx.log("识别到：" + "、".join(found), level="hit")
                else:
                    ctx.log("当前屏幕未识别到退队标志（请打开队伍面板再看）。")
                if multi and len(self.records) > 1:
                    self._sleep(self._jitter(switch_delay))
            self._sleep(self._jitter(1.5))
        return True, "dry_run"

    # ------------------------------------------------------------------
    # 识别/点击工具
    # ------------------------------------------------------------------
    def _region_rect(self, ctx, key):
        region = self.regions.get(key)
        return ctx.window.region_to_screen_rect(region) if region else ctx.window.rect()

    def _find_in_region(self, ctx, region_key, tpl_key):
        """在某标定区域内匹配模板，命中返回屏幕绝对 (x,y,score)，否则 None。"""
        tpl = self.tpl.get(tpl_key)
        rect = self._region_rect(ctx, region_key)
        if tpl is None or rect is None:
            return None
        scene = ctx.window.grab_screen(rect)
        if scene is None:
            return None
        m = vision.match(scene, tpl, self.threshold)
        if m is None:
            return None
        return (rect[0] + m[0], rect[1] + m[1], m[2])

    def _find_full(self, ctx, tpl_key):
        """在整窗范围内匹配模板（弹出菜单位置不定时用）。"""
        tpl = self.tpl.get(tpl_key)
        rect = ctx.window.rect()
        if tpl is None or rect is None:
            return None
        scene = ctx.window.grab_screen(rect)
        if scene is None:
            return None
        m = vision.match(scene, tpl, self.threshold)
        if m is None:
            return None
        return (rect[0] + m[0], rect[1] + m[1], m[2])

    def _find_arrow_on_row(self, ctx, region_key, leader_screen_xy):
        """在队长ID命中【行/卡片】的右侧找箭头按钮(team_arrow)。返回屏幕 (x, y, score)。
        参照 secret_realm._find_join_on_row 的「按行」思路抗布局漂移、不串到别人那行：
        - 横向：从队长名字的【右边缘】一直扫到该区域【右缘】（整行右半部分都找）。
          注意 match() 返回的是模板【中心】，名字模板有几十像素宽，老逻辑从中心起算只取 80px
          常够不到更靠右的箭头 → 「认出队长却找不到箭头」。改成扫到行尾，彻底消除这个够不着。
          （arrow_band_w>0 时仍按它当上限裁，便于个别布局收窄；默认 0=扫到区域右缘。）
        - 纵向（已踩坑修）：好友是【卡片】不是单行——卡片高 ≈ 队长ID 模板高的 ~2 倍，
          队长ID 落在卡片【中上】，箭头落在卡片偏下，且与队长ID 并不在同一水平线。
          老逻辑只取「以队长ID 的 Y 为中心、~1.6 模板高」的带，下边界够不到偏下的箭头
          → 「认出队长却匹配不到箭头、兜底又按队长ID 的 Y 点歪」。
          改成按卡片几何撑开竖直带、覆盖【整张卡片】：卡片高 = 模板高 × arrow_card_ratio(默认 2.0)，
          队长ID 在卡片内的纵向位置 = arrow_leader_pos(默认 0.4，即中上)，据此把带从卡片顶撑到卡片底；
          兜底点也落到【卡片纵向中心】而非队长ID 的 Y。排版不同改这俩 config 即可，不必改代码。
          下边界恰停在本卡片底，不会串到下一张卡片的箭头。"""
        rect = self._region_rect(ctx, region_key)
        if rect is None:
            return None
        rx, ry = rect[0], rect[1]
        lx, ly = leader_screen_xy
        leader_tpl = self.tpl.get("leader_id")
        name_w = leader_tpl.shape[1] if leader_tpl is not None else 64
        row_h = leader_tpl.shape[0] if leader_tpl is not None else 32
        right_edge_x = lx + name_w // 2          # 队长名字的右边缘（屏幕坐标）
        # 卡片几何：卡片高、队长ID 在卡片内的纵向位置（从顶算的占比）→ 推卡片顶/底/中心相对队长ID 的偏移
        # arrow_card_ratio 默认 3.0（2026-11-27 由 2.0 上调，见 _migrate_teaming_arrow_card_ratio）：
        # 实测好友卡片高约为名字模板高的 ~3.7 倍、右侧圆形箭头按钮直径就有 ~3 倍，旧值 2.0 推出的
        # 裁剪带只有约 2 倍模板高，会把圆按钮上下削平 → 箭头分总差一点（带内 0.84 < 阈值 0.85）。
        card_ratio = float(self.loop.get("arrow_card_ratio", 3.0))
        leader_pos = min(0.95, max(0.05, float(self.loop.get("arrow_leader_pos", 0.4))))
        card_h = max(row_h, int(row_h * card_ratio))
        top_off = int(leader_pos * card_h)           # 队长ID 上方到卡片顶
        bot_off = int((1.0 - leader_pos) * card_h)   # 队长ID 下方到卡片底
        mid_off = int((0.5 - leader_pos) * card_h)   # 队长ID 到卡片纵向中心（箭头大致在此）
        # 兜底：箭头匹配不到时点「名字右边缘 + offset_x，卡片纵向中心」（Y 不再用队长ID 的 Y）
        fallback = (right_edge_x + int(self.loop.get("arrow_offset_x", 28)), ly + mid_off, 0.0)
        arrow_tpl = self.tpl.get("team_arrow")
        if arrow_tpl is None:
            return fallback
        scene = ctx.window.grab_screen(rect)
        if scene is None:
            return fallback
        sh, sw = scene.shape[:2]
        ly_local = int(ly - ry)
        y0 = max(0, ly_local - top_off)            # 卡片顶
        y1 = min(sh, ly_local + bot_off)           # 卡片底（恰停在本卡片，不串下一张）
        # 硬兜底（2026-11-27）：无论卡片几何参数怎么配，裁剪带高度都不得小于「箭头模板高 + 上下余量」，
        # 否则圆按钮会被上下削平、匹配分永远差一点。以卡片纵向中心(ly_local+mid_off)为基准向上下对称撑开，
        # 再 clamp 到截图边界；带高仍小于一张卡片，不会串到上下张卡片的箭头。
        arrow_h = int(arrow_tpl.shape[0])
        min_band_h = arrow_h + 16
        if (y1 - y0) < min_band_h:
            cy_card = ly_local + mid_off
            half = min_band_h // 2
            y0 = max(0, cy_card - half)
            y1 = min(sh, cy_card + (min_band_h - half))
        x0 = max(0, int(right_edge_x - rx) - 2)            # 从名字右边缘起（留 2px 容差）
        band_w = int(self.loop.get("arrow_band_w", 0))
        x1 = min(sw, x0 + band_w) if band_w > 0 else sw    # 0=扫到区域右缘（整行右半部分）
        if y1 - y0 < 1 or x1 - x0 < 1:
            return fallback
        crop = scene[y0:y1, x0:x1]
        m = vision.match(crop, arrow_tpl, self.threshold)
        if m is None:
            # 失败留证（节流）：存「裁剪带」+「整片好友列表」，并打印裁剪带内最高分，
            # 用来区分「分数差一点（阈值太严）」还是「箭头根本不在这条带里（卡片几何/区域标定问题）」。
            best, best_xy = vision.best_score(crop, arrow_tpl)
            self._dump_arrow_miss(ctx, rect, scene, (x0, y0, x1, y1), best, best_xy)
            return fallback
        cx, cy, score = m
        return (rx + x0 + cx, ry + y0 + cy, score)

    @staticmethod
    def _diag_stem(ctx, tag):
        """生成物理上不撞名的留证文件名主干（不含扩展名/目录）。

        带「窗口标签 + 毫秒时间戳」：多号同秒失败时窗口标签区分各号，同号同毫秒再靠毫秒位区分，
        杜绝旧的秒级 %H%M%S 命名在多开轮转时互相覆盖。
        label 做文件名安全清洗（中文保留，仅剔 Windows 非法字符与空白），拿不到标签时用 win 兜底。"""
        label = getattr(ctx, "label", None) or f"win{id(ctx)}"
        safe_label = re.sub(r'[\\/:*?"<>|\s]+', "_", str(label)).strip("_") or f"win{id(ctx)}"
        ts = datetime.datetime.now().strftime("%H%M%S_%f")[:-3]
        return f"diag_{tag}_{safe_label}_{ts}"

    def _dump_arrow_miss(self, ctx, rect, scene, band, best, best_xy, min_interval=5.0):
        """箭头模板在队长卡片带里没匹配到时的诊断留证（每窗口 min_interval 秒最多一次）。
        band=(x0,y0,x1,y1) 为相对 friend_list 截图的裁剪带；best 为带内不卡阈值的最高分。"""
        label = getattr(ctx, "label", None) or str(id(ctx))
        now = time.time()
        if now - self._arrow_diag_ts.get(label, 0.0) < min_interval:
            return
        self._arrow_diag_ts[label] = now
        x0, y0, x1, y1 = band
        stem = self._diag_stem(ctx, "arrow_miss")
        crop_raw = str(CAPTURES_DIR / f"{stem}_band.png")
        full_raw = str(CAPTURES_DIR / f"{stem}_list.png")
        try:
            annotated = scene.copy()
            cv2.rectangle(annotated, (x0, y0), (x1 - 1, y1 - 1), (0, 0, 255), 1)
            if best_xy is not None:
                bx, by = best_xy
                cv2.circle(annotated, (x0 + bx, y0 + by), 4, (0, 200, 0), 1)
            ok1 = vision.save_image(crop_raw, scene[y0:y1, x0:x1])
            ok2 = vision.save_image(full_raw, annotated)
        except Exception as e:
            ctx.log(f"队员：箭头留证失败：{e}", level="warn")
            return
        if not (ok1 and ok2):
            return
        crop_path, full_path = vision.dated_path(crop_raw), vision.dated_path(full_raw)
        ctx.log(f"队员：箭头模板在队长卡片带内未过阈值（带内最高分 {best:.2f} / 阈值 {self.threshold:.2f}）。"
                f"裁剪带截图 {crop_path}，红框=裁剪带、绿点=最高分位置；整片好友列表 {full_path}。"
                "若分差一点可调阈值/重标箭头；若绿点不在箭头上则是卡片几何或好友列表区域标定问题。",
                level="warn")

    def _dump_leader_miss(self, ctx, best, res, min_interval=5.0):
        """翻完整段好友列表都没认出队长ID 时的诊断留证（每窗口 min_interval 秒最多一次）。
        best 是 probe 在所有滚动屏里累计的【不卡阈值最高分】+ 那一屏画面；res 给滚动覆盖情况。
        一张「全程最像的一屏」好友列表截图，绿点=最高分位置，绿框=该位置按模板尺寸估的名字范围。"""
        label = getattr(ctx, "label", None) or str(id(ctx))
        now = time.time()
        if now - self._leader_diag_ts.get(label, 0.0) < min_interval:
            return
        self._leader_diag_ts[label] = now
        scene, bxy, score = best.get("scene"), best.get("xy"), best.get("score")
        # 一屏都没 probe 到（区域始终取不到/抓图全失败）：没有画面可存，只打日志点出方向。
        if scene is None or bxy is None or score < 0:
            ctx.log(f"队员：队长ID 留证无可用画面（共 probe {best.get('screens', 0)} 屏，"
                    f"滚动 {res.scrolls} 屏、reached_end={res.reached_end}）；"
                    "多为 friend_list 区域取不到或抓图失败，先查窗口/区域标定。", level="warn")
            return
        leader_tpl = self.tpl.get("leader_id")
        th, tw = (leader_tpl.shape[:2] if leader_tpl is not None else (16, 68))
        stem = self._diag_stem(ctx, "leader_miss")
        raw = str(CAPTURES_DIR / f"{stem}.png")
        raw_frame = str(CAPTURES_DIR / f"{stem}_raw.png")
        try:
            annotated = scene.copy()
            bx, by = bxy
            cv2.rectangle(annotated, (bx - tw // 2, by - th // 2),
                          (bx + tw // 2, by + th // 2), (0, 200, 0), 1)
            cv2.circle(annotated, (bx, by), 4, (0, 200, 0), 1)
            # 同时存一份【未标注原始帧】：标注图的绿框会污染名字像素、无法离线干净复算匹配分，
            # 原始帧才能拿去和候选模板重算/重标（与箭头留证「裁剪带+整片」两份的思路一致）。
            ok1 = vision.save_image(raw, annotated)
            ok2 = vision.save_image(raw_frame, scene)
        except Exception as e:
            ctx.log(f"队员：队长ID 留证失败：{e}", level="warn")
            return
        if not (ok1 and ok2):
            return
        path, raw_path = vision.dated_path(raw), vision.dated_path(raw_frame)
        cover = "已滚到底（整段翻完）" if res.reached_end else \
                f"max_tries 用尽（仅滚 {res.scrolls} 屏，可能没翻完，见 scroll 日志帧差）"
        eff_k = vision._odd_ksize(self.loop.get("leader_match_blur", 3))
        blur_note = "双边模糊归一化 k=%d" % eff_k if eff_k else "原始匹配（未模糊）"
        ctx.log(f"队员：队长ID 全程最高匹配分 {score:.2f} / 阈值 {self.threshold:.2f}"
                f"（{blur_note}，共看 {best['screens']} 屏、{cover}）。标注图 {path}（绿点/绿框=最高分位置）、"
                f"未标注原始帧 {raw_path}（可离线复算/重标）。分接近阈值→重标 leader_id 或放宽阈值；"
                "分很低且绿点不在队长ID 上→查 friend_list 区域/联系人页签/滚动覆盖。",
                level="warn")

    def _diag_dump(self, ctx, region_key, tpl_key, tag):
        """诊断：抓该区域截图存到 captures/，并打印模板在区域内的最高匹配分（不卡阈值）。
        分很低(≈0.2~0.5)=模板根本不在这片画面里（区域标错/被弹窗挡/页面没切过去）；
        分接近阈值(≈0.7~0.84)=在画面里但阈值太严或模板有点漂移。看截图即可定位。"""
        rect = self._region_rect(ctx, region_key)
        if rect is None:
            return
        scene = ctx.window.grab_screen(rect)
        if scene is None:
            return
        tpl = self.tpl.get(tpl_key)
        score = vision.best_score(scene, tpl)[0] if tpl is not None else 0.0
        raw = str(CAPTURES_DIR / f"{self._diag_stem(ctx, tag)}.png")
        if not vision.save_image(raw, scene):
            return
        path = vision.dated_path(raw)
        ctx.log(f"诊断：『{tpl_key}』在 {region_key} 区域最高匹配分={score:.2f}（阈值 {self.threshold:.2f}）；"
                f"该区域截图已存 {path}，可打开比对。", level="warn")

    def _close_panel(self, ctx, region_key):
        """右键关弹窗：右键点该区域中心；区域未标定则用 close_panel(Esc) 兜底。"""
        rect = self._region_rect(ctx, region_key)
        if rect is None:
            ctx.send_hotkey("close_panel")
            return
        cx, cy = rect[0] + rect[2] // 2, rect[1] + rect[3] // 2
        ctx.mouse.right_click(cx, cy)
        self._sleep(self._jitter(0.3))

    # ------------------------------------------------------------------
    # 演练：只识别各号角色相关标志，不发快捷键/不点
    # ------------------------------------------------------------------
    def _dry_run_selfcheck(self, multi, switch_delay):
        cap_keys = [("team_create", "创建队伍"), ("team_apply", "申请标签页"), ("team_accept", "同意")]
        mem_keys = [("leader_id", "队长ID"), ("team_contact", "联系人页签"),
                    ("team_arrow", "箭头"), ("team_apply_join", "申请入队")]
        self.lead.log("组队演练：对每个号识别其角色相关标志，验证模板/阈值，不发快捷键/不点。", level="warn")
        rounds = 0
        while not self.lead.should_stop() and rounds < 1000:
            rounds += 1
            for rec in self.records:
                if self.lead.should_stop():
                    break
                ctx = rec["ctx"]
                if ctx.window.rect() is None:
                    continue
                if multi:
                    ctx.window.activate()
                rect = ctx.window.rect()
                scene = ctx.window.grab_screen(rect) if rect else None
                keys = cap_keys if rec["role"] == self.ROLE_CAPTAIN else mem_keys
                found = []
                for tpl_key, label in keys:
                    tpl = self.tpl.get(tpl_key)
                    if tpl is None or scene is None:
                        continue
                    hit = vision.match(scene, tpl, self.threshold)
                    if hit is not None:
                        found.append(f"{label}({hit[2]:.2f})")
                if found:
                    ctx.log("识别到：" + "、".join(found), level="hit")
                else:
                    ctx.log("当前屏幕未识别到该角色标志（请打开对应界面再看）。")
                if multi and len(self.records) > 1:
                    self._sleep(self._jitter(switch_delay))
            self._sleep(self._jitter(1.5))
        return True, "dry_run"
