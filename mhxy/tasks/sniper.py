# -*- coding: utf-8 -*-
"""
抢关注任务（内部名仍叫 sniper）：循环刷新摆摊/关注列表，命中监控清单里的装备就立刻点它→购买→确认。

设计取舍（用户已拍板）：命中即抢，不做 OCR 比价（模板匹配认不了“任意低于X价”）。
所有点击走拟人化鼠标，间隔带抖动、偶尔走神。
"""

import time

from ..core import vision
from ..core.config import BUY_BUTTON_TPL_KEY, match_threshold
from .base import Task, register


@register
class SniperTask(Task):
    name = "sniper"
    title = "抢关注"
    description = "盯关注列表，目标装备一出现就秒下单"

    # 抢关注停在商城/摆摊界面，开跑前绝不能 ESC 关面板回主界面（否则商城被关）；弹窗守卫同理——
    # 商城右上角自带「×」，会被当成弹窗点掉，一并挂起。
    ENSURE_MAIN_ON_START = False
    POPUP_GUARD_OFF = True

# 标定向导用：区域项即原 REGION_ITEMS；抢关注有「装备清单」卡片，无标志模板。
    CALIBRATION = {
        "regions": [
            ("listing", "货架/列表区域", "留空=整个窗口当检测区(推荐)；想提速/避免误识可框小一点", True),
            ("market_tab_region", "商城标签页区域", "摆摊界面顶部一横排页签所在的滚动区域；找「关注」页签时在这里滚动"),
        ],
        "templates": [
            ("market_ui", "摆摊界面标识(可选)", "摆摊/关注列表界面上独有的标题或图标（仅该界面才有、要独特）；标了启动进场会先检测："
             "已在摆摊界面就跳过进商城、直接开始刷新抢货，没在则照常自动进商城。不标=每次都走自动进商城（兼容旧版）", True),
            ("market_tab", "摆摊页签", "点开商城后顶部的页签（如「摆摊」）；自动进商城的最后一步点它。"
             "不标=跳过这步（需手动已在摆摊页）"),
            ("focus_tab", "「关注」页签", "摆摊页签条里的「关注」；启动时在标签页区域滚动找到并点它"),
            ("buy_want", "「我要购买」按钮", "进入「关注」页后的「我要购买」按钮"),
            ("refresh_1", "「坊」标识", "刷新：依次点它 + 「摊」标识，不点条目进货架；没识别到「坊」时改点「摊」"),
            ("refresh_2", "「摊」标识", "刷新：先点「坊」标识之后点它；没识别到「摊」时改点「坊」"),
            # 「购买」按钮(buy_button) 已迁「任务配置」页「全局共享标定」卡（tasks.shared.buy_button），
            # 抢关注下单与红/蓝不足补充守卫共用同一张；这里不再单列，旧标定由 _migrate_shared_buy_button
            # 自动搬到公共标定、无需重标。confirm_button（二次确认）仍是抢关注私有。
            ("confirm_button", "确认购买按钮", "二次确认弹窗的按钮，没有可不标"),
        ],
        "watchlist": True,
    }

    # ---- 任务专用窗口选择（每次运行前由页面勾选并注入本次运行配置，不进配置文件、不看全局 targets）----
    @staticmethod
    def _sniper_targets(ctx):
        return (ctx.task_cfg("sniper").get("targets") or {})

    @staticmethod
    def _has_sniper_selection(targets):
        if targets.get("multi_indices"):
            return True
        si = targets.get("single_index")
        return ((not targets.get("multi")) and isinstance(si, int)
                and not isinstance(si, bool) and si >= 0)

    def _selected_windows(self, ctx):
        """按抢关注自己选的窗口解析（不看全局 cfg["targets"]）。"""
        targets = self._sniper_targets(ctx)
        if not self._has_sniper_selection(targets):
            return []
        return ctx.select_windows(targets=targets)

    def _is_multi_selection(self, ctx):
        targets = self._sniper_targets(ctx)
        return bool(targets.get("multi")) or len(targets.get("multi_indices") or []) > 1

    @staticmethod
    def _watch_item_enabled(it):
        """监控清单条目的开关状态：旧配置没有 enabled 字段时默认打开（兼容旧行为）。"""
        return bool((it or {}).get("enabled", True))

    @classmethod
    def _enabled_watch_items(cls, tc):
        """只取监控清单里打开开关的道具（执行任务时仅监控这些）。"""
        return [it for it in ((tc or {}).get("watchlist") or []) if cls._watch_item_enabled(it)]

    def preflight(self, ctx):
        tc = ctx.task_cfg(self.name)
        problems = []
        # listing 留空=整窗检测，不再强制标定
        if not tc.get("templates", {}).get("refresh_1"):
            problems.append("『「坊」标识』未标定 —— 刷新要靠它与「摊」标识")
        if not tc.get("templates", {}).get("refresh_2"):
            problems.append("『「摊」标识』未标定 —— 刷新要靠它与「坊」标识")
        watchlist = tc.get("watchlist", [])
        enabled_items = self._enabled_watch_items(tc)
        if not watchlist:
            problems.append("监控清单为空 —— 请在标定向导框选候选装备并点「加入监控」")
        elif not enabled_items:
            problems.append("监控清单里没有打开开关的装备 —— 请在「抢关注」页打开至少一件装备的监控开关")
        for it in enabled_items:
            if vision.load_template(it.get("template")) is None:
                problems.append(f"模板图丢失：{it.get('template')}（{it.get('name','?')}）")
        targets = self._sniper_targets(ctx)
        if not self._has_sniper_selection(targets):
            problems.append("抢关注还没选择窗口 —— 请在「抢关注」页「选择窗口：」处勾选要操作的号"
                            "（与侧栏「选择窗口」互相独立）")
        elif not self._selected_windows(ctx):
            problems.append("没找到抢关注所选窗口 —— 请确认游戏已打开，并在「抢关注」页重新勾选")
        return (len(problems) == 0), problems

    def _run(self, ctx):
        tc = ctx.task_cfg(self.name)
        loop = tc["loop"]
        regions = tc["regions"]
        dry_run = False

        watchlist = tc.get("watchlist") or []
        watched = self._enabled_watch_items(tc)   # 只监控打开开关的道具
        off_count = len(watchlist) - len(watched)
        templates = [(it, vision.load_template(it.get("template"))) for it in watched]
        templates = [(it, tpl) for it, tpl in templates if tpl is not None]

        threshold = loop["match_threshold"]
        refresh_interval = loop["refresh_interval_sec"]
        cooldown = loop["after_buy_cooldown_sec"]
        # 命中后「下单那一下」用更激进的速度倍率（只在抢的瞬间生效，巡航点击仍保持常速拟人化）
        snipe_speed = ctx.cfg.get("humanize", {}).get("snipe_speed", 3.0)
        listing = regions.get("listing")        # 空=整窗检测
        # 把每轮要用的参数打包，传给 _snipe_one_round（避免一长串形参）
        pkg = (loop, regions, listing, templates, threshold, cooldown, snipe_speed, dry_run)

        multi = self._is_multi_selection(ctx)
        switch_delay = ctx.cfg.get("targets", {}).get("switch_delay_sec", 0.15)

        if not self._is_admin():
            ctx.log("⚠ 当前非管理员权限：游戏窗口在前台时鼠标可能无法移动/点击（UIPI 拦截）。"
                    "请用『以管理员身份运行』重开。", level="warn")

        contexts = self._resolve_contexts(ctx, multi)
        if not contexts:
            ctx.log("没找到抢关注所选窗口，已停止 —— 请确认游戏已打开，并在「抢关注」页重新勾选。",
                    level="error")
            return

        off_txt = f"（另有 {off_count} 件开关关闭不监控）" if off_count > 0 else ""
        ctx.log(f"启动完成：{('多开轮转 ' + str(len(contexts)) + ' 个号') if multi else '单号'}，"
                f"监控 {len(templates)} 件装备{off_txt}，阈值 {threshold}，检测区："
                f"{'整窗' if not listing else '手动框选'}")
        ctx.log("演练模式（只识别不下单）" if dry_run else "★ 实战模式：命中会真正下单 ★",
                level="warn" if not dry_run else "info")

        # 自动进商城（取消「运行前必须手动打开商城」的限制）：每个号先回主界面再点商城图标。
        for wctx in contexts:
            if ctx.should_stop():
                break
            self._open_market(wctx, regions)

        rounds = 0
        while not ctx.should_stop():
            # 窗口可能被关/移动：多开时若有窗口失效就重新枚举选择
            contexts = self._ensure_contexts(ctx, contexts, multi)
            if not contexts:
                self._interruptible_sleep(ctx, 2.0)
                continue

            for wctx in contexts:
                if ctx.should_stop():
                    break
                if not self._prepare_window(wctx, multi):
                    continue
                wctx.mouse.maybe_idle()
                self._snipe_one_round(wctx, pkg, refresh_interval)
                # 多开：号与号之间留个小间隔，别太机械
                if multi and len(contexts) > 1:
                    self._interruptible_sleep(ctx, self._jitter(switch_delay, ctx))

            rounds += 1
            # 一整轮（所有号过一遍）之间留间隔（带抖动）
            self._interruptible_sleep(ctx, self._jitter(refresh_interval, ctx))

        ctx.log(f"已停止。共循环 {rounds} 轮。")

    # ---- 多开轮转：窗口上下文的构建与维护 ----
    def _resolve_contexts(self, ctx, multi, wins=None):
        """按本次运行注入的专用窗口选择包成「要轮转的上下文」列表（不看全局 targets）。
        单开→复用主 ctx 并把它绑到选中的那个窗口；多开→每个号一个子上下文(带「号N」标签)。"""
        wins = self._selected_windows(ctx) if wins is None else wins
        if not wins:
            return []
        if multi:
            return [ctx.make_child(w, f"号{self._window_no(w, i)}") for i, w in enumerate(wins)]
        ctx.window = wins[0]        # 单开：直接操作选中的那个窗口（不再每轮 locate 选最大）
        return [ctx]

    def _ensure_contexts(self, ctx, contexts, multi):
        """每轮开头校验窗口是否还在；任一失效（被关/最小化）就重新枚举选择。"""
        if contexts and all(c.window.rect() is not None for c in contexts):
            return contexts
        fresh = self._resolve_contexts(ctx, multi)
        if not fresh:
            ctx.log("暂时没检测到目标窗口，等待…", level="warn")
        elif len(fresh) != len(contexts):
            ctx.log(f"目标窗口数变化：现 {len(fresh)} 个。", level="info")
        return fresh

    def _prepare_window(self, wctx, multi):
        """操作某个号前的准备：校验窗口有效，并把它切到前台，确保点击落在这个号身上。
        单开也要切（GUI 点「运行」时前台是脚本窗口，不切会点到脚本界面上）；切前台失败
        （被系统拒绝焦点抢占）就跳过该号本轮、下轮重试。"""
        if wctx.window.rect() is None:
            return False
        if not wctx.window.activate():
            return False
        if wctx.should_stop():
            return False
        return True

    def _snipe_one_round(self, ctx, pkg, refresh_interval):
        """对单个号跑「一轮」：重进货架 → 等加载 → 识别 → 命中下单。"""
        loop, regions, listing, templates, threshold, cooldown, snipe_speed, dry_run = pkg
        # 刷新 = 依次点 标定的「「坊」标识 →「摊」标识」（货架不会自动上新，必须这步重刷）。
        if not self._enter_shelf(ctx):
            self._interruptible_sleep(ctx, self._jitter(refresh_interval, ctx))
            return

        # 截检测区并匹配（listing 空=整窗）。自适应等加载：画面一静止就识别。
        list_rect = ctx.detection_rect(listing)
        if list_rect is None:
            self._interruptible_sleep(ctx, 0.5)
            return
        scene = self._wait_shelf_loaded(ctx, list_rect, loop)
        if scene is None:
            return

        for it, tpl in templates:
            if ctx.should_stop():
                break
            hit = vision.match(scene, tpl, threshold)
            if hit is None:
                continue
            cx, cy, score = hit
            screen_xy = (list_rect[0] + cx, list_rect[1] + cy)
            ctx.log(f"★ 命中【{it['name']}】相似度 {score:.3f} @ {screen_xy}", level="hit")

            if dry_run:
                ctx.log("  [演练] 不下单。确认无误后到设置里切换为实战。")
            else:
                self._buy_sequence(ctx, screen_xy, snipe_speed)
                ctx.log("  已执行购买动作序列（极速）。")
                self._interruptible_sleep(ctx, cooldown)
            break  # 一轮处理一件即可

    # ---- 内部小工具（_is_admin/_jitter/_frame_diff/_click_region/_save_capture/_interruptible_sleep 已上移 Task 基类）----
    def _already_on_market(self, ctx):
        """启动进场前判断「是否已在摆摊/关注界面」（可选 market_ui 标识）。

        标了 market_ui 就在整窗匹配该标识：命中=True（已在摆摊界面，跳过进场直接刷新）。
        未标定/模板缺失/窗口失效/未命中均返回 False——交回原自动进商城流程，保证不标时零回归。
        用整窗而非 listing 区：标识可能是面板标题等不在检测区内的元素（同 _click_market_tab 取整窗）。"""
        tc = ctx.task_cfg(self.name)
        tpl_path = (tc.get("templates") or {}).get("market_ui")
        rect = ctx.window.rect()
        if not tpl_path or rect is None:
            return False
        img = vision.load_template(tpl_path)
        if img is None:
            return False
        scene = ctx.window.grab_screen(rect)
        if scene is None:
            return False
        return vision.match(scene, img, match_threshold(ctx.cfg)) is not None

    def _open_market(self, ctx, regions):
        """自动进商城：先回主界面（ESC 关面板），再点「商城图标」进入商城——省去运行前手动开商城的一步。
        依赖共享标定「商城图标」(tasks.shared.templates.shop_icon)；未标定/模板缺失/屏幕上没识别到
        → 打日志说明并按现状继续（相当于仍要求手动停在商城界面），绝不瞎点。
        例外：若标了可选「摆摊界面标识」(market_ui) 且开局就识别到已在摆摊界面，则短路返回、不回主界面重开
        （见开头 _already_on_market）；未标该标识时仍照旧先回主界面再重新打开，保持逻辑简单可靠。"""
        cfg = ctx.cfg or {}
        # 先检测是否已在摆摊/关注界面（可选 market_ui 标识）：在就跳过自动进商城，主循环直接进刷新抢货，
        # 省去「回主界面→点商城→切摆摊→进关注」一整套。未标定该标识则维持旧行为（每次都自动进商城）。
        if self._already_on_market(ctx):
            ctx.log("已识别到「摆摊界面标识」，当前就在摆摊界面，跳过进场、直接开始刷新。", level="hit")
            return True
        tpl_path = (cfg.get("tasks", {}) or {}).get("shared", {}).get("templates", {}).get("shop_icon")
        if not tpl_path:
            ctx.log("未标定「商城图标」（任务配置页·全局共享标定），无法自动进商城——本次需手动停在商城界面再运行。",
                    level="warn")
            return False
        from ..ui import ui_state
        tpl_img = vision.load_template(tpl_path)
        if not ctx.window.activate():
            ctx.log("切前台失败，跳过自动进商城（本轮仍会重试切前台）。", level="warn")
            return False
        rect = ctx.window.rect()
        if tpl_img is None or rect is None:
            ctx.log("商城图标模板缺失或窗口失效，跳过自动进商城。", level="warn")
            return False
        ui_state.back_to_main_screen(cfg, ctx.window)      # ESC 逐层关面板回主界面
        self._interruptible_sleep(ctx, self._jitter(0.4, ctx))
        scene = ctx.window.grab_screen(rect)
        if scene is None:
            ctx.log("截图失败，跳过自动进商城。", level="warn")
            return False
        hit = vision.match(scene, tpl_img, match_threshold(cfg))
        if hit is None:
            ctx.log("主界面上没识别到商城图标，跳过自动进商城（若误判可到「任务配置」页核对全局共享标定）。",
                    level="warn")
            return False
        cx, cy, score = hit
        sx, sy = rect[0] + cx, rect[1] + cy
        ctx.mouse.human_move(sx, sy)
        ctx.mouse.click(sx, sy)
        ctx.log(f"已自动进入商城 @ ({sx},{sy}) 相似度 {score:.3f}", level="info")
        self._interruptible_sleep(ctx, self._jitter(1.0, ctx))   # 等商城界面打开
        # 最后一步：点「摆摊」页签（可选，未标定=跳过，需确保已停在摆摊页）。
        self._click_market_tab(ctx)
        # 启动阶段进「关注」页：在标签页区域滚动找「关注」页签→点它→点「我要购买」。
        # 失败不阻断——本轮起每轮仍按「坊→摊」刷新跑，只是停留在普通摆摊列表。
        self._enter_focus_tab(ctx)
        return True

    def _scroll_tab_find(self, ctx, tab_key, label):
        """在「商城标签页区域」滚动查找某个页签模板：先向下翻、翻完没找到再向上翻。
        找到返回 (屏幕x, y, score)，未标定/模板缺失/翻完没有 → None。滚动只在标签页区域内进行。"""
        tc = ctx.task_cfg(self.name)
        tpl_path = (tc.get("templates") or {}).get(tab_key)
        tab_region = (tc.get("regions") or {}).get("market_tab_region")
        if not tpl_path or not tab_region:
            ctx.log(f"未标定「{label}」页签或「商城标签页区域」，跳过找页签。", level="warn")
            return None
        img = vision.load_template(tpl_path)
        if img is None:
            ctx.log(f"「{label}」页签模板缺失，跳过找页签。", level="warn")
            return None
        from ..core import scan

        def grab_rect():
            return ctx.window.region_to_screen_rect(tab_region)

        def probe(scene, rect):
            hit = vision.match(scene, img, match_threshold(ctx.cfg))
            if hit is None:
                return scan.SCROLL, None
            return scan.ACCEPT, (rect[0] + hit[0], rect[1] + hit[1], hit[2])

        def sleep(sec):
            self._interruptible_sleep(ctx, self._jitter(sec, ctx))

        for step in (-3, 3):          # 先下后上，双向各翻一遍
            res = scan.scroll_search(
                grab_rect=grab_rect, probe=probe, mouse=ctx.mouse,
                grab_fn=ctx.window.grab_screen,
                should_stop=ctx.should_stop, sleep=sleep,
                scroll_step=step, max_tries=8, settle_sec=0.35,
                reset_to_top=False, label=f"标签页区域找「{label}」")
            if res.found:
                return res.payload
            if ctx.should_stop():
                return None
        return None

    def _enter_focus_tab(self, ctx):
        """启动阶段进「关注」页：滚动找「关注」页签 → 点它 → 点「我要购买」。
        任一步缺标定/找不到 → 诊断日志后跳过（本轮起仍按普通摆摊列表 + 每轮「坊→摊」刷新跑，不中断）。"""
        found = self._scroll_tab_find(ctx, "focus_tab", "关注")
        if found is None:
            ctx.log("未找到「关注」页签，跳过进关注页（仍按普通摆摊列表跑）。", level="warn")
            return False
        fx, fy, score = found
        ctx.mouse.human_move(fx, fy)
        ctx.mouse.click(fx, fy)
        ctx.log(f"已点「关注」页签 @ ({fx},{fy}) 相似度 {score:.3f}", level="info")
        self._interruptible_sleep(ctx, self._jitter(0.8, ctx))
        if self._click_template(ctx, "buy_want"):
            ctx.log("已点「我要购买」。", level="info")
            self._interruptible_sleep(ctx, self._jitter(0.8, ctx))
            return True
        ctx.log("未识别到「我要购买」按钮，跳过（仍按普通摆摊列表跑）。", level="warn")
        return False

    def _click_market_tab(self, ctx):
        """自动进商城的收尾：识别「摆摊」页签模板并点击。
        未标定/模板缺失/当前屏没识别到 → 打日志并跳过（不瞎点）。"""
        tc = ctx.task_cfg(self.name)
        tab_path = (tc.get("templates") or {}).get("market_tab")
        rect = ctx.window.rect()
        if not tab_path or rect is None:
            ctx.log("未标定「摆摊」页签，跳过点页签（若不在摆摊页请手动切过去）。", level="warn")
            return False
        img = vision.load_template(tab_path)
        if img is None:
            ctx.log("「摆摊」页签模板缺失，跳过点页签。", level="warn")
            return False
        scene = ctx.window.grab_screen(rect)
        hit = vision.match(scene, img, match_threshold(ctx.cfg)) if scene is not None else None
        if hit is None:
            ctx.log("没识别到「摆摊」页签，跳过（已在商城界面也可继续识别）。", level="warn")
            return False
        tx, ty, score = hit
        mx, my = rect[0] + tx, rect[1] + ty
        ctx.mouse.human_move(mx, my)
        ctx.mouse.click(mx, my)
        ctx.log(f"已点「摆摊」页签 @ ({mx},{my}) 相似度 {score:.3f}", level="info")
        self._interruptible_sleep(ctx, self._jitter(0.6, ctx))
        return True

    def _click_template(self, ctx, key, threshold=None, speed=None, timeout=0.0):
        """在窗口内找某「标志模板」并拟人点击其中心。
        - threshold 不传=全局识别阈值 cfg["match_threshold"]（0.9）。
        - timeout > 0：轮询匹配，命中即点击；被停止或超时返回是否已点击(True/False)。
        - timeout <= 0：单次匹配（保持原行为），返回是否已点击(True/False)。
        供「坊/摊」标识刷新、购买/确认按钮这些会移动/变化的元素使用。"""
        if threshold is None:
            threshold = match_threshold(ctx.cfg)
        tc = ctx.task_cfg(self.name)
        tpl_path = (tc.get("templates") or {}).get(key)
        # 「购买」按钮已迁公共标定（tasks.shared.buy_button）：优先读公共，旧 sniper 位置保留兼容兜底。
        if key == BUY_BUTTON_TPL_KEY and not tpl_path:
            tpl_path = ((((ctx.cfg or {}).get("tasks", {}) or {}).get("shared", {}) or {})
                        .get("templates", {}) or {}).get(BUY_BUTTON_TPL_KEY)
        rect = ctx.window.rect()
        if not tpl_path or rect is None:
            return False
        img = vision.load_template(tpl_path)
        if img is None:
            return False
        start = time.time()
        poll = 0.12
        while True:
            if ctx.should_stop():
                return False
            scene = ctx.window.grab_screen(rect)
            hit = vision.match(scene, img, threshold) if scene is not None else None
            if hit is not None:
                cx, cy, _ = hit
                ctx.mouse.click(rect[0] + cx, rect[1] + cy, speed=speed)
                return True
            if timeout <= 0.0:
                return False
            if time.time() - start > timeout:
                return False
            time.sleep(poll)

    def _click_refresh_with_fallback(self, ctx, primary, fallback, pname, fname):
        """刷新步骤识别点击：先找 primary 标识；没识别到就改找 fallback 标识兜底。
        停止返回 False；两者都没识别到打 warn 返回 False。"""
        if self._click_template(ctx, primary):
            return True
        if ctx.should_stop():
            return False
        if self._click_template(ctx, fallback):
            ctx.log(f"没识别到「{pname}」标识，改点「{fname}」标识。", level="info")
            return True
        ctx.log(f"没识别到「{pname}」和「{fname}」标识，无法刷新。", level="warn")
        return False

    def _enter_shelf(self, ctx):
        """刷新动作：依次点 标定的「坊」标识 →「摊」标识（模板识别点击，不再点条目进货架）；
        任一步没识别到就改识别并点击另一个标识兜底（找坊→改找摊；找摊→改找坊）。
        等加载交给 _wait_shelf_loaded 自适应处理，这里只负责点击。
        缺标定/两者都识别不到/被停止则返回 False（主循环会跳过本轮识别）。"""
        tc = ctx.task_cfg(self.name)
        tpls = tc.get("templates") or {}
        if not tpls.get("refresh_1") or not tpls.get("refresh_2"):
            ctx.log("「坊/摊」标识未标定，无法刷新。", level="warn")
            return False
        if not self._click_refresh_with_fallback(ctx, "refresh_1", "refresh_2", "坊", "摊"):
            return False
        ctx.mouse.sleep(0.25, 0.5)                 # 两步之间留点间隔
        if ctx.should_stop():
            return False
        if not self._click_refresh_with_fallback(ctx, "refresh_2", "refresh_1", "摊", "坊"):
            return False
        return not ctx.should_stop()

    def _wait_shelf_loaded(self, ctx, list_rect, loop):
        """自适应等货架加载：先等一个最短时间，再每隔一小段截图比上一帧，
        画面一旦静止（两帧几乎无差异）就认为加载完、立即返回该帧用于识别；
        始终不超过 shelf_load_wait_sec（上限/超时）。被停止则返回 None。"""
        min_w = self._jitter(loop.get("shelf_load_min_sec", 0.25), ctx)
        max_w = max(min_w, loop.get("shelf_load_wait_sec", 1.2))
        STABLE_DIFF = 1.5        # 两帧平均像素差低于此即视为画面静止（加载完成）
        POLL = 0.06              # 轮询间隔

        self._interruptible_sleep(ctx, min_w)
        if ctx.should_stop():
            return None
        prev = ctx.window.grab_screen(list_rect)
        deadline = time.time() + max(0.0, max_w - min_w)
        while time.time() < deadline:
            if ctx.should_stop():
                return None
            time.sleep(POLL)
            cur = ctx.window.grab_screen(list_rect)
            if cur is None:
                return prev
            if self._frame_diff(prev, cur) < STABLE_DIFF:
                return cur       # 画面静止 → 加载完成，立即识别
            prev = cur
        return prev

    def _buy_sequence(self, ctx, hit_xy, speed=None):
        """命中后的下单序列。speed 传入『极速』倍率，让这一连串点击尽量快——抢货成败就在这里。
        购买/确认按钮都是标志模板（会变化/弹窗），走 _click_template 视觉匹配点击。"""
        ctx.mouse.click(hit_xy[0], hit_xy[1], speed=speed)      # 点中装备
        self._snipe_sleep(0.18, speed)
        # 购买：有时弹窗有微小延迟，先轮询 0.6s 尝试点到再继续
        if not self._click_template(ctx, "buy_button", speed=speed, timeout=0.6):
            ctx.log("未识别到『购买』按钮，跳过本次下单。", level="warn")
            return False
        ctx.log("已点「购买」。", level="info")
        self._snipe_sleep(0.18, speed)
        confirm_timeout = (ctx.task_cfg(self.name).get("loop") or {}).get("confirm_timeout_sec", 1.5)
        if self._click_template(ctx, "confirm_button", speed=speed, timeout=confirm_timeout):
            ctx.log("已点「确认购买」。", level="info")
            return True
        # 确认超时：只告警，不做 Esc
        if ctx.cfg.get("debug_log"):
            try:
                rect = ctx.window.rect()
                if rect is not None:
                    scene = ctx.window.grab_screen(rect)
                    if scene is not None:
                        ctx.debug_snapshot(
                            "sniper_confirm_fail",
                            scene=scene,
                            rect=rect,
                            note="sniper: confirm button not found",
                            filename="sniper_confirm_fail.png",
                        )
            except Exception:
                pass
        ctx.log("未识别到『确认』按钮，本次购买可能未完成！", level="warn")
        return False

    @staticmethod
    def _snipe_sleep(base, speed):
        """下单中间的极短等待，按极速倍率压缩（仍留一点随机抖动，避免完全等距）。"""
        import random
        spd = max(0.2, float(speed)) if speed else 1.0
        s = base / spd
        time.sleep(max(0.0, s * (1 + random.uniform(-0.2, 0.2))))
