# -*- coding: utf-8 -*-
"""
图像识别。模板匹配 + 兼容中文路径的图片读写。与具体玩法无关，所有任务通用。
"""

import os
import threading
import time
import datetime

import numpy as np
import cv2

from .config import PROJECT_ROOT, CAPTURES_DIR, CAPTURES_DEBUG_DIR


def _abspath(path):
    if os.path.isabs(path):
        return path
    return str(PROJECT_ROOT / path)


# ---- 模板图内存缓存（P1：避免重复从磁盘读取+cv2.imdecode 解码）----
# 同一模板在运行期会被反复调用（如各任务的按钮匹配循环、各任务 _load_flags 初始化时各读一次），
# 缓存避免重复读盘解码，仅首次产生磁盘 I/O。
_template_cache = {}
_template_lock = threading.Lock()


def clear_template_cache():
    """清空模板内存缓存。标定/重载模板后调用，避免拿到旧图。"""
    with _template_lock:
        _template_cache.clear()


# ---- 匹配结果「按帧」缓存（P2：同一帧内同一 (template, threshold) 只跑一次 matchTemplate）----
# ⚠ 只缓存【最近一帧】，并强引用该帧与其模板对象：
#   numpy 数组的 id() 就是对象地址；数组释放后地址会被下一次 grab() 的新帧复用。若像早期实现那样
#   按 id 长期缓存，新帧会命中旧帧的结果——按钮早已消失却仍返回旧命中坐标，任务就会对同一位置
#   无限连点（2026-10-29 引入、2026-10-30 踩坑：副本内反复点「跳过剧情/小闹钟」同一位置）。
#   强引用最近一帧 → 其地址不会被回收复用；换帧必是另一个对象（identity 判等）→ 必然 miss 重算。
#   同帧内 skip/clock 等多个模板共用同一个 scene 时仍能命中，性能收益保留；最多多留一张图内存。
_MISSING = object()
_match_memo_scene = None      # 强引用：最近一次参与缓存的帧（防 id 被回收复用）
_match_memo = {}              # key: (id(template_bgr), threshold, kind) -> (template_bgr, result)
_match_cache_lock = threading.Lock()


def _match_cache_get(scene_bgr, template_bgr, threshold, kind="match"):
    with _match_cache_lock:
        if scene_bgr is not _match_memo_scene:
            return _MISSING
        entry = _match_memo.get((id(template_bgr), threshold, kind))
        # 模板对象也做 identity 校验（entry 里持有强引用，保证 id 未被复用）
        if entry is None or entry[0] is not template_bgr:
            return _MISSING
        return entry[1]


def _match_cache_put(scene_bgr, template_bgr, threshold, result, kind="match"):
    global _match_memo_scene, _match_memo
    with _match_cache_lock:
        if scene_bgr is not _match_memo_scene:
            _match_memo_scene = scene_bgr
            _match_memo = {}
        _match_memo[(id(template_bgr), threshold, kind)] = (template_bgr, result)


def _with_daily_dir(path):
    """captures/captures_debug 下的输出自动落到 YYYY-MM-DD 子目录。"""
    try:
        p = os.path.abspath(path)
        np = os.path.normcase(p)
        day = datetime.datetime.now().strftime("%Y-%m-%d")
        for root in (CAPTURES_DIR, CAPTURES_DEBUG_DIR):
            r = os.path.normcase(os.path.abspath(str(root)))
            if os.path.commonpath([np, r]) == r:
                rel = os.path.relpath(p, str(root))
                return str(root / day / rel)
    except Exception:
        pass
    return path


def get_captures_dir(debug: bool = False):
    """返回截图目录：debug=True 用 captures_debug/，否则用 captures/"""
    return CAPTURES_DEBUG_DIR if debug else CAPTURES_DIR


def dated_path(path):
    """返回该路径按日期归档后的**真实**落盘路径（captures/captures_debug 下会插入 YYYY-MM-DD 子目录）。
    与 save_image 实际写入的位置一致，供日志/返回给调用方显示。"""
    return _with_daily_dir(_abspath(path))


def load_template(path):
    """读取模板图（兼容中文路径）。失败返回 None。

    同一路径的模板在运行期会被反复调用，首次读取后缓存入内存，
    后续命中直接返回，避免重复磁盘 I/O + cv2.imdecode 解码。
    """
    p = _abspath(path)
    with _template_lock:
        if p in _template_cache:
            return _template_cache[p]
    if not os.path.exists(p):
        return None
    data = np.fromfile(p, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    with _template_lock:
        _template_cache[p] = img
    return img


def save_image(path, img):
    """保存图片（兼容中文路径）。"""
    p = _with_daily_dir(_abspath(path))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    ext = os.path.splitext(p)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if ok:
        buf.tofile(p)
    return ok


# 匹配失败诊断留证的限流：同（任务, 模板）秒内最多一张（防轮询轰炸）。
_DIAG_THROTTLE_SEC = 8.0
_diag_last_ts = {}

# 留证日志出口钩子：底层 vision 不依赖 GUI/ctx，由 TaskContext 初始化时注入 set_diag_logger；
# 未注入（如独立工具脚本）时回退 print，保证消息不丢。
_diag_logger = None


def set_diag_logger(fn):
    """注入留证日志回调 fn(msg, level)。传 None 恢复成 print 兜底。"""
    global _diag_logger
    _diag_logger = fn


def _diag_log(msg, level="warn"):
    if _diag_logger is not None:
        try:
            _diag_logger(msg, level)
            return
        except Exception:
            pass
    print(msg)


def _diag_ascii(value):
    """cv2.putText 只能画 ASCII；中文等非 ASCII 转义成 \\uXXXX，信息不丢。"""
    return str(value).encode("unicode_escape").decode("ascii")


def _safe_fname(value):
    """把任务/模板名转成 Windows 合法文件名片段（账号名可能带 : * ? 等字符）。"""
    bad = '<>:"/\\|?*'
    out = "".join("_" if (c in bad or ord(c) < 32) else c for c in str(value))
    return out.strip() or "unknown"


def _write_diagnostic(scene_bgr, template_name, task_name, threshold, window_rect, max_val,
                      best_loc=None, tpl_wh=None):
    """纯落盘：把一帧诊断图 + 图内信息条 + 最高分区域红框写进 captures/YYYY-MM-DD/。

    原来另写一个同名 .json 元数据的做法已移除（user 2026-11-29）：任务/模板/阈值/
    窗口矩形/时间画在 PNG 顶部；最高分放在红框旁的 best= 标注里，不再重复写 max/diff。

    与节流无关——调用方（_save_match_diagnostic / MissDiagnostic.flush）自行决定何时调用。
    文件名带毫秒时间戳，物理上不会覆盖既有文件。"""
    if scene_bgr is None:
        return
    try:
        now = datetime.datetime.now()
        day = now.strftime("%Y-%m-%d")
        ts = now.strftime("%H%M%S_%f")[:-3]
        safe_template = _safe_fname(template_name)
        safe_task = _safe_fname(task_name)
        fname = f"match_fail_{safe_task}_{safe_template}_{day}_{ts}.png"
        fpath = str(CAPTURES_DIR / day / fname)
        os.makedirs(os.path.dirname(fpath), exist_ok=True)

        # 信息直接画进 PNG：max/diff 已由红框旁的 best= 标注承担，顶部只留阈值和背景信息。
        img = scene_bgr.copy()
        h, w = img.shape[:2]
        lines = [
            f"task={_diag_ascii(task_name)} tpl={_diag_ascii(template_name)}",
            f"thr={float(threshold):.3f}",
            f"rect={_diag_ascii(window_rect)} ts={now.isoformat(timespec='milliseconds')}",
        ]
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 0.42
        pad = 4
        line_h = 15
        band_h = min(h, pad * 2 + line_h * len(lines))
        cv2.rectangle(img, (0, 0), (w - 1, band_h - 1), (0, 0, 0), -1)
        for i, line in enumerate(lines):
            y = min(h - 2, pad + line_h * i + 11)
            cv2.putText(img, line, (pad, y), font, font_scale,
                        (255, 255, 255), 1, cv2.LINE_AA)

        # 红框圈出【最高分但没过阈值】的那一块。best_loc 是模板左上角在 scene 内的坐标，
        # tpl_wh 是模板 (宽, 高)，二者由 match/match_multi 在算 minMaxLoc 时一并带过来。
        if best_loc is not None and tpl_wh:
            try:
                bx, by = int(best_loc[0]), int(best_loc[1])
                bw, bh = int(tpl_wh[0]), int(tpl_wh[1])
                x0, y0 = max(0, bx), max(0, by)
                x1, y1 = min(w - 1, bx + bw - 1), min(h - 1, by + bh - 1)
                if x0 <= x1 and y0 <= y1:
                    cv2.rectangle(img, (x0, y0), (x1, y1), (0, 0, 255), 2)
                    lx = max(0, min(x0, max(0, w - 160)))
                    ly = max(band_h + 12, y0 - 4)
                    ly = min(ly, h - 2)
                    cv2.putText(img, f"best={float(max_val):.3f}@({bx},{by})",
                                (lx, ly), font, font_scale, (0, 0, 255), 1, cv2.LINE_AA)
            except Exception:
                pass

        ext = ".png"
        ok, buf = cv2.imencode(ext, img)
        if ok:
            buf.tofile(fpath)
            _diag_log(f"[诊断] 匹配失败已留证：{fpath}  (模板={template_name}, 任务={task_name}, "
                      f"阈值={threshold:.2f}, 最高分={max_val:.3f})", level="warn")
    except Exception as e:
        _diag_log(f"[诊断] 保存匹配失败截图异常：{e}", level="warn")


# ---- 任务级延迟留证（重试/轮询统一走这里）----
# 开启后，该任务内所有 diagnose_on_miss 失败只按 (任务,模板) 暂存最佳帧，不立即落盘；
# 任务收尾 end_deferred_diagnostics() 才把仍未命中的各落一张。这样中间重试失败不产生截图
# （user 2026-11-29 拍板：有重试机制的只有最后一次重试仍未识别到才截图留证）。
_deferred_tasks = set()          # 按任务名单独开启的任务
_deferred_all = False            # 全局开启（runner 一次运行开始时开、结束时关；日常链子任务名各异，必须全局）
_deferred_miss = {}              # (task, template) -> MissDiagnostic


def begin_deferred_diagnostics(task_name=None):
    """开启延迟留证：task_name=None 表示全局（整次运行），否则只针对某任务。
    开启后匹配失败只暂存最佳帧，不立即落盘。"""
    global _deferred_all
    if task_name:
        _deferred_tasks.add(task_name)
    else:
        _deferred_all = True


def _is_deferred(task_name):
    return _deferred_all or task_name in _deferred_tasks


def end_deferred_diagnostics(task_name=None, flush=True):
    """结束延迟留证：把暂存的失败按模板各落一张最佳帧（flush=True）或全部丢弃。

    已命中的模板在 MissDiagnostic 里标记为 hit，不会落盘——所以只有「整轮重试仍没认出」的
    模板才会留证，正是「最后一次失败才截图」。task_name=None 表示收尾全局（整次运行）。"""
    global _deferred_all
    if task_name:
        targets = [(t, tp) for (t, tp) in _deferred_miss if t == task_name]
        _deferred_tasks.discard(task_name)
    else:
        targets = list(_deferred_miss)
        _deferred_all = False
    for key in targets:
        d = _deferred_miss.get(key)
        if d is None:
            continue
        if flush:
            d.flush()
        else:
            d.mark_hit()
        _deferred_miss.pop(key, None)


def _note_hit(task_name, template_name):
    """命中时把该 (任务,模板) 的暂存作废（延迟留证模式下）。"""
    if _is_deferred(task_name):
        d = _deferred_miss.get((task_name, template_name))
        if d is not None:
            d.mark_hit()


def _save_match_diagnostic(scene_bgr, template_name, task_name, threshold, window_rect, max_val,
                           best_loc=None, tpl_wh=None):
    """诊断失败入口：延迟留证模式只暂存最佳帧；否则即时落盘并按（任务,模板）节流。"""
    if scene_bgr is None:
        return
    if _is_deferred(task_name):
        key = (task_name, template_name)
        d = _deferred_miss.get(key)
        if d is None:
            d = _deferred_miss[key] = MissDiagnostic(task_name, template_name, threshold, window_rect)
        d.observe(scene_bgr, max_val, window_rect, best_loc, tpl_wh)
        return
    _now = time.time()
    _key = (task_name, template_name)
    if _now - _diag_last_ts.get(_key, 0.0) < _DIAG_THROTTLE_SEC:
        return
    _diag_last_ts[_key] = _now
    _write_diagnostic(scene_bgr, template_name, task_name, threshold, window_rect, max_val,
                      best_loc, tpl_wh)


class MissDiagnostic:
    """重试 / 轮询场景的「最后一次失败才留证」。

    循环内每次匹配失败只把【得分最高的那一帧】留在内存（不落盘）；任一轮命中即丢弃；
    只有调用方在整轮重试**彻底失败**后调用 flush() 才落盘一张。这样中间重试失败不产生截图。

    用法：
        diag = vision.MissDiagnostic(task, template, threshold, rect)
        for attempt in range(max_tries):
            m = vision.match(scene, tpl, threshold, miss_diag=diag)   # 不传 diagnose_on_miss
            if m is not None:
                ...                       # 命中，diag 内部已 mark_hit，自动作废
                break
        else:
            diag.flush()                  # 整轮失败 → 才落盘一张「最像的一帧」
    """
    __slots__ = ("task_name", "template_name", "threshold", "window_rect",
                 "best_score", "best_scene", "best_loc", "tpl_wh", "hit", "_flushed")

    def __init__(self, task_name="", template_name="", threshold=0.0, window_rect=None):
        self.task_name = task_name or ""
        self.template_name = template_name or ""
        self.threshold = float(threshold)
        self.window_rect = window_rect
        self.best_score = -1.0
        self.best_scene = None
        self.best_loc = None        # 最高分模板左上角 (x, y)，scene 局部坐标
        self.tpl_wh = None          # 模板 (宽, 高)，用于在 best_scene 上画框
        self.hit = False
        self._flushed = False

    def observe(self, scene_bgr, max_val, window_rect=None, best_loc=None, tpl_wh=None):
        """匹配失败时记录候选（只保留得分最高那帧的副本 + 该帧的框位置）。由 match/match_multi 自动调用。"""
        if self.hit or scene_bgr is None:
            return
        score = float(max_val)
        if score >= self.best_score:
            self.best_score = score
            try:
                self.best_scene = scene_bgr.copy()   # 抓图帧会被复用/覆盖，必须深拷贝
            except Exception:
                self.best_scene = None
            self.best_loc = best_loc
            self.tpl_wh = tpl_wh
            if window_rect is not None:
                self.window_rect = window_rect

    def mark_hit(self):
        """任一轮命中：丢弃暂存，整轮不再留证。"""
        self.hit = True
        self.best_scene = None

    def flush(self):
        """整轮重试彻底失败 → 落盘最佳帧一张。返回是否真的落了盘。
        绕过节流是刻意的：flush 只会在最终失败时由调用方调用一次，不存在刷盘风险。"""
        if self.hit or self._flushed or self.best_scene is None:
            return False
        self._flushed = True
        _write_diagnostic(self.best_scene, self.template_name, self.task_name,
                          self.threshold, self.window_rect, self.best_score,
                          self.best_loc, self.tpl_wh)
        self.best_scene = None
        return True


def match(scene_bgr, template_bgr, threshold, template_name="", task_name="", window_rect=None,
           diagnose_on_miss=False, miss_diag=None, **_):
    """
    在 scene 里找 template。命中返回 (cx, cy, score)，cx/cy 为命中中心相对 scene 左上角；
    未命中返回 None。

    miss_diag: 可选的 MissDiagnostic。命中时作废它、失败时只把最佳帧记入内存（不落盘）；
               重试彻底失败后由调用方 diag.flush() 落盘一张。重试场景请用这个而非 diagnose_on_miss。
    """
    if scene_bgr is None or template_bgr is None:
        return None
    th, tw = template_bgr.shape[:2]
    if scene_bgr.shape[0] < th or scene_bgr.shape[1] < tw:
        return None
    # 同一帧内同一 (scene, template, threshold) 复用缓存，避免重复 matchTemplate 全图扫描
    cached = _match_cache_get(scene_bgr, template_bgr, threshold, kind="match")
    if cached is not _MISSING:
        if cached is not None:
            _note_hit(task_name, template_name)
            if miss_diag is not None:
                miss_diag.mark_hit()
        return cached
    res = cv2.matchTemplate(scene_bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    if max_val >= threshold:
        result = (max_loc[0] + tw // 2, max_loc[1] + th // 2, float(max_val))
        _match_cache_put(scene_bgr, template_bgr, threshold, result, kind="match")
        _note_hit(task_name, template_name)
        if miss_diag is not None:
            miss_diag.mark_hit()
        return result
    # 匹配失败 → 延迟留证记入内存 / 即时留证（仅无重试的一次性匹配用 diagnose_on_miss）
    if miss_diag is not None:
        miss_diag.observe(scene_bgr, max_val, window_rect, max_loc, (tw, th))
    if diagnose_on_miss:
        _save_match_diagnostic(scene_bgr, template_name, task_name, threshold, window_rect,
                               max_val, max_loc, (tw, th))
    _match_cache_put(scene_bgr, template_bgr, threshold, None, kind="match")
    return None


def match_multi(scene_bgr, template_bgr, threshold, max_hits=32, nms_iou=0.4, sort_origin_top_left=True,
                template_name="", task_name="", window_rect=None, diagnose_on_miss=False,
                miss_diag=None, **_):
    """在 scene 里找 template 的【所有】命中点（多个同款按钮——如进副本列表里几个长一样的「进入」）。

    - 用 TM_CCOEFF_NORMED 全图扫，取所有 >= threshold 的局部峰值（非极大值抑制 NMS 防同一按钮重复圈中）
    - 每个命中返回 (cx, cy, score)，相对 scene 左上角
    - sort_origin_top_left=True 时按【先 y 后 x（先上后下、同行先左后右）】排序——即按行列排好，
      界面依此「第 N 个命中=第 N 个同款按钮」来定位。
    - 没超 threshold 返回空列表 []。miss_diag 语义同 match：命中作废、失败只记内存、由调用方 flush。
    """
    if scene_bgr is None or template_bgr is None:
        return []
    th, tw = template_bgr.shape[:2]
    if scene_bgr.shape[0] < th or scene_bgr.shape[1] < tw:
        return []
    # 同一帧内同一 (scene, template, threshold) 复用缓存
    cached = _match_cache_get(scene_bgr, template_bgr, threshold, kind="match_multi")
    if cached is not _MISSING:
        if cached:
            _note_hit(task_name, template_name)
            if miss_diag is not None:
                miss_diag.mark_hit()
        return cached
    res = cv2.matchTemplate(scene_bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
    # 全局最高分及其左上角：失败留证要用它画红框；原来诊断分数写死 0.0 的问题一并修正。
    _, max_val, _, max_loc = cv2.minMaxLoc(res)

    # 局部极大值（邻居不比自己大才算峰值），再把低于阈值的滤掉
    ys, xs = np.where(res >= threshold)
    if ys.size == 0:
        # 完全无峰值 → 延迟留证记内存 / 即时留证（无重试一次性匹配）
        if miss_diag is not None:
            miss_diag.observe(scene_bgr, max_val, window_rect, max_loc, (tw, th))
        if diagnose_on_miss:
            _save_match_diagnostic(scene_bgr, template_name, task_name, threshold, window_rect,
                                   max_val, max_loc, (tw, th))
        _match_cache_put(scene_bgr, template_bgr, threshold, [], kind="match_multi")
        return []
    peaks = []
    for y, x in zip(ys, xs):
        v = float(res[y, x])
        y0, y1 = max(0, y - 1), min(res.shape[0], y + 2)
        x0, x1 = max(0, x - 1), min(res.shape[1], x + 2)
        if v >= float(res[y0:y1, x0:x1].max()):
            peaks.append((x + tw / 2, y + th / 2, v))
    if not peaks:
        if miss_diag is not None:
            miss_diag.observe(scene_bgr, max_val, window_rect, max_loc, (tw, th))
        if diagnose_on_miss:
            _save_match_diagnostic(scene_bgr, template_name, task_name, threshold, window_rect,
                                   max_val, max_loc, (tw, th))
        _match_cache_put(scene_bgr, template_bgr, threshold, [], kind="match_multi")
        return []

    # NMS：命中框按得分从高到低，凡与已接受结果重叠过大(IoU 超 nms_iou)就丢弃
    hits = sorted(peaks, key=lambda p: p[2], reverse=True)
    accepted = []
    for (cx, cy, s) in hits:
        ok = True
        for (ax, ay, _) in accepted:
            ix = min(cx + tw / 2, ax + tw / 2) - max(cx - tw / 2, ax - tw / 2)
            iy = min(cy + th / 2, ay + th / 2) - max(cy - th / 2, ay - th / 2)
            if ix > 0 and iy > 0:
                inter = ix * iy
                union = tw * th * 2 - inter
                if union > 0 and inter / union > nms_iou:
                    ok = False
                    break
        if ok:
            accepted.append((int(cx), int(cy), s))
        if len(accepted) >= max_hits:
            break
    if not accepted:
        # NMS 后全被过滤 → 延迟留证记内存 / 即时留证
        if miss_diag is not None:
            miss_diag.observe(scene_bgr, max_val, window_rect, max_loc, (tw, th))
        if diagnose_on_miss:
            _save_match_diagnostic(scene_bgr, template_name, task_name, threshold, window_rect,
                                   max_val, max_loc, (tw, th))
        _match_cache_put(scene_bgr, template_bgr, threshold, [], kind="match_multi")
        return []
    if sort_origin_top_left:
        # 先 y（上→下）、再 x（左→右），即按行列排好
        accepted.sort(key=lambda p: (p[1], p[0]))
    else:
        accepted.sort(key=lambda p: p[2], reverse=True)
    _note_hit(task_name, template_name)
    if miss_diag is not None:
        miss_diag.mark_hit()
    _match_cache_put(scene_bgr, template_bgr, threshold, accepted, kind="match_multi")
    return accepted


def frame_diff(a, b):
    """两帧平均像素绝对差。形状不一致返回大值（视为仍在变化/不静止）。
    用于「画面是否静止」和「列表滚不动了=到顶/到底」判定。"""
    if a is None or b is None or a.shape != b.shape:
        return 999.0
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())


def best_score(scene_bgr, template_bgr):
    """诊断用：返回 template 在 scene 里的【最高匹配分】(不卡阈值)及命中中心 (score, (cx, cy))。
    尺寸不符/空图返回 (0.0, None)。用来判断「模板根本不在画面里(分很低)」还是「在画面里但阈值太高」。"""
    if scene_bgr is None or template_bgr is None:
        return (0.0, None)
    th, tw = template_bgr.shape[:2]
    if scene_bgr.shape[0] < th or scene_bgr.shape[1] < tw:
        return (0.0, None)
    res = cv2.matchTemplate(scene_bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    return (float(max_val), (max_loc[0] + tw // 2, max_loc[1] + th // 2))


def _odd_ksize(k):
    """把高斯核边长规整为合法奇数：<=1 视为关闭返回 0；偶数取最近的不小于 3 的奇数（cv2 偶数核会抛错）。"""
    try:
        k = int(k)
    except (TypeError, ValueError):
        return 0
    if k <= 1:
        return 0
    return k if k % 2 == 1 else k + 1


def soft_match(scene_bgr, template_bgr, threshold, blur_ksize=3):
    """双边模糊归一化匹配：模板和场景【都】先做一次同档轻微高斯模糊再比 TM_CCOEFF_NORMED。

    用途（队长ID 多开渲染差异，2026-11-27 实测定案）：各客户端抗锯齿/字体柔化度不同，同一名字模板
    在清晰号 ~0.90、最柔的号只有 0.79 卡 0.85 阈值。两边都模糊到同一柔化档后，柔化号回到 0.89、
    清晰号仍近满分，且队长名与其他好友名的区分度仍有 ~0.46（不会误匹配）。命中几何中心不变。

    blur_ksize<=1（经 _odd_ksize 规整）= 关闭，退化为与 vision.match 等价的原始匹配。
    返回同 match：命中 (cx, cy, score)（相对 scene 左上），未命中/不可用返回 None。"""
    if scene_bgr is None or template_bgr is None:
        return None
    th, tw = template_bgr.shape[:2]
    if scene_bgr.shape[0] < th or scene_bgr.shape[1] < tw:
        return None
    k = _odd_ksize(blur_ksize)
    if k:
        scene_bgr = cv2.GaussianBlur(scene_bgr, (k, k), 0)
        template_bgr = cv2.GaussianBlur(template_bgr, (k, k), 0)
    res = cv2.matchTemplate(scene_bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    if max_val >= threshold:
        return (max_loc[0] + tw // 2, max_loc[1] + th // 2, float(max_val))
    return None


def soft_best_score(scene_bgr, template_bgr, blur_ksize=3):
    """soft_match 的不卡阈值诊断版：返回 (最高分, 命中中心)，与 soft_match 用同一套模糊参数，
    保证失败留证打印的分和实际匹配口径一致。不可用返回 (0.0, None)。"""
    if scene_bgr is None or template_bgr is None:
        return (0.0, None)
    th, tw = template_bgr.shape[:2]
    if scene_bgr.shape[0] < th or scene_bgr.shape[1] < tw:
        return (0.0, None)
    k = _odd_ksize(blur_ksize)
    if k:
        scene_bgr = cv2.GaussianBlur(scene_bgr, (k, k), 0)
        template_bgr = cv2.GaussianBlur(template_bgr, (k, k), 0)
    res = cv2.matchTemplate(scene_bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    return (float(max_val), (max_loc[0] + tw // 2, max_loc[1] + th // 2))


def sqdiff_score(scene_bgr, template_bgr):
    """返回 TM_SQDIFF_NORMED 的最小值（0=逐像素相同，越小越像）。场景/模板不可用返回 1.0。

    用途：区分**同一元素的两态外观**（如「拓印」按钮的未完成↔完成态）。两态差异往往只是**局部亮度**
    变化（未完成处偏灰、完成处偏白），整体亮度近乎一样——TM_CCOEFF_NORMED 会减均值、对均匀亮度不敏感，
    **分不开两态**（实测两个模板在两种状态下都能 ~0.98 命中）。SQDIFF 直接比像素值、对亮度敏感，可清晰判别。

    ⚠ SQDIFF 对像素对齐极敏感，需模板与画面渲染逐像素一致（同分辨率窗口、无损截屏）。
    """
    if scene_bgr is None or template_bgr is None:
        return 1.0
    th, tw = template_bgr.shape[:2]
    if scene_bgr.shape[0] < th or scene_bgr.shape[1] < tw:
        return 1.0
    res = cv2.matchTemplate(scene_bgr, template_bgr, cv2.TM_SQDIFF_NORMED)
    return float(cv2.minMaxLoc(res)[0])


def save_debug_image(scene, path, col_x0=None, col_x1=None,
                     card_xy=None, hits=None, tpl_wh=None, note="",
                     click_kind=None, card_color=None,
                     row_y0=None, row_y1=None,
                     ocr_x0=None, ocr_x1=None, ocr_y0=None, ocr_y1=None):
    """诊断用：在 scene 副本上画标注并存到 path（绝对/相对均可）。坐标均为 scene 局部坐标。
    只画几何 + ASCII 文本（cv2 不支持中文）。返回是否保存成功。
      col_x0/col_x1：卡片所在列左右边界 → 黄色竖带（列内找「参加」的范围）
      row_y0/row_y1：本行带上下边界 → 紫色横带（只认该行按钮的纵向容差范围）
      ocr_x0/ocr_x1/ocr_y0/ocr_y1：实际 OCR 裁剪区域 → 青色矩形（参与识别的像素范围）
      card_xy：卡片中心/点击点 → 十字（默认红；click_kind/card_color 可覆盖）
      hits：[(cx,cy,score)] 低阈值候选 → 框（≥0.7 绿、否则橙）+ 分数
      tpl_wh：(w,h) 命中框尺寸，缺省不画框
      note：左上角 ASCII 备注"""
    if scene is None:
        return False
    img = scene.copy()
    h, w = img.shape[:2]
    click_colors = {
        "left": (0, 255, 0),     # 绿
        "double": (0, 255, 255), # 黄
        "right": (0, 165, 255),  # 橙
    }
    if col_x0 is not None and col_x1 is not None:
        cv2.rectangle(img, (int(col_x0), 0), (int(col_x1) - 1, h - 1), (0, 255, 255), 1)
    if row_y0 is not None and row_y1 is not None:
        bx0 = int(col_x0) if col_x0 is not None else 0
        bx1 = int(col_x1) - 1 if col_x1 is not None else w - 1
        cv2.rectangle(img, (max(0, bx0), max(0, int(row_y0))),
                      (min(w - 1, bx1), min(h - 1, int(row_y1))), (255, 0, 255), 1)
    if (ocr_x0 is not None and ocr_x1 is not None
            and ocr_y0 is not None and ocr_y1 is not None):
        cv2.rectangle(img, (max(0, int(ocr_x0)), max(0, int(ocr_y0))),
                      (min(w - 1, int(ocr_x1)), min(h - 1, int(ocr_y1))), (255, 255, 0), 1)
    if tpl_wh and hits:
        tw, th = int(tpl_wh[0]), int(tpl_wh[1])
        for (cx, cy, s) in hits:
            x0, y0 = int(cx - tw / 2), int(cy - th / 2)
            x1, y1 = int(cx + tw / 2), int(cy + th / 2)
            color = (0, 200, 0) if s >= 0.7 else (255, 120, 0)
            cv2.rectangle(img, (x0, y0), (x1, y1), color, 1)
            cv2.putText(img, f"{s:.2f}", (x0, max(12, y0 - 2)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)
    if card_xy is not None:
        marker_color = card_color or click_colors.get(click_kind, (0, 0, 255))
        cv2.drawMarker(img, (int(card_xy[0]), int(card_xy[1])),
                       marker_color, cv2.MARKER_CROSS, 18, 2)
    if note:
        cv2.putText(img, note, (4, max(12, h - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
    return save_image(path, img)
