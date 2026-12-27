# -*- coding: utf-8 -*-
"""OCR 文字识别封装（RapidOCR / PP-OCRv6 ONNX 模型，离线、随包携带）。

用途：读取商品价格列这种「规整数字」文本（替代旧 core/digits.py），也用于秘境任务栏
「通关」这类中文短词的关键词判定。
为什么不用 RapidOCR 的默认全流程：检测+方向分类+识别三模型串起来约 1.1s/帧，秒抢场景太慢；
本模块自己用 OpenCV 做行切分（布局规则、横向投影即可），每行只跑识别模型：
  · 首次初始化（只加载 20MB 的 rec 模型）约 1.2s；
  · 单条短词 ~17ms；10 行价格约 0.16s/帧。
引擎全局单例、延迟初始化：不跑本任务就不会付出加载模型的开销。

对外入口：
  is_available()                     —— 依赖/模型是否就绪（preflight 用，便宜）
  preload_async() / preload_det_async() —— 后台预热识别引擎 / 检测兜底引擎（任务开局调用，避免首次 OCR 卡点击）
  preload_sync()                     —— 同步等识别引擎完成预热（关键循环开始前用）
  read_prices(scene_bgr, min_conf)   —— [(价格, 行中心y, 置信度), ...]
  read_text_boxes(scene_bgr, min_conf) —— [(原文, 置信度, 中心x, 中心y), ...]（通用中文短词）
  find_text_boxes(scene_bgr, keyword, min_conf, exact=True) —— 定位匹配关键词的文字框
  read_line_texts(scene_bgr, min_conf) —— [(原文, 置信度), ...]（整图当一行直接送 rec，跳过二值化/切行）
  find_line_text(scene_bgr, keyword, min_conf, exact=True) —— 直接按整图识别并匹配关键词
  find_text_boxes_full(scene_bgr, keyword, min_conf, exact=True) —— 完整检测+识别整图文字并定位关键词中心（按钮文字兜底）
  read_texts(scene_bgr, min_conf)    —— [(原文, 置信度, 行中心y), ...]（兼容旧调用）
  contains_text(scene_bgr, keyword)  —— (是否命中, 命中行详情)，用于「通关」这类文字判定
  diagnose_region(...)               —— 读价失败时的诊断图与中间量
"""

import importlib.util
import os
import re
import threading
import time
import unicodedata

import cv2
import numpy as np

from . import vision

_engine = None
_init_error = None
_det_engine = None
_det_init_error = None
# 引擎初始化加锁：后台预热与主循环首次调用可能并发，避免重复加载模型；
# 预热线程持锁直到模型就绪并跑完一次空图推理，主循环此时会等锁拿到已热引擎，不会并发调用同一模型。
_engine_lock = threading.Lock()
_det_engine_lock = threading.Lock()
_preload_lock = threading.Lock()
_preload_thread = None
_det_preload_lock = threading.Lock()
_det_preload_thread = None


def is_available():
    """依赖是否装好（只查 find_spec，不加载模型，开销极小）。"""
    for mod in ("rapidocr", "onnxruntime"):
        try:
            if importlib.util.find_spec(mod) is None:
                return False
        except (ImportError, ValueError):
            return False
    return True


def _build_engine():
    """构造只加载识别模型的 RapidOCR 实例（可能抛异常，由调用方记录错误）。"""
    from rapidocr import RapidOCR
    return RapidOCR(params={
        "Global.use_det": False,       # 行切分自己做，跳过检测模型
        "Global.use_cls": False,       # 价格都是正向数字，跳过方向分类
        "Global.log_level": "ERROR",   # 别把模型加载日志刷进用户日志面板
    })


def get_engine():
    """惰性构造只加载识别模型的 RapidOCR 单例；失败抛 RuntimeError（带原始异常信息）。"""
    global _engine, _init_error
    if _engine is not None:
        return _engine
    if _init_error is not None:
        raise RuntimeError(_init_error)
    with _engine_lock:
        if _engine is not None:
            return _engine
        if _init_error is not None:
            raise RuntimeError(_init_error)
        try:
            _engine = _build_engine()
        except Exception as e:
            _init_error = f"OCR 引擎初始化失败（请确认已安装 rapidocr）：{e}"
            raise RuntimeError(_init_error) from e
        return _engine


def preload_async():
    """后台预热识别引擎（加载模型 + 跑一次空图推理），返回预热线程或 None。

    首次 get_engine + 首次推理在冷启动时可能阻塞数秒；若等到副本内轮询第一帧
    `_check_complete_by_ocr` 才同步触发，会卡住同一帧的「小闹钟」等点击。任务开局先调用本函数，
    让模型在后台提前就绪；预热失败不抛异常，后续首次真正使用时会按原有错误路径报出。"""
    global _preload_thread
    if _engine is not None or _init_error is not None or not is_available():
        return None
    with _preload_lock:
        if _preload_thread is not None and _preload_thread.is_alive():
            return _preload_thread
        if _engine is not None or _init_error is not None:
            return None

        def _warm():
            global _engine, _init_error
            if _engine is not None or _init_error is not None:
                return
            with _engine_lock:
                if _engine is not None or _init_error is not None:
                    return
                try:
                    eng = _build_engine()
                    # 首帧推理还会做一次性的运行期初始化（实测可达 2s+），一并热身；
                    # 预热完成前不写 _engine，保证主循环 get_engine 会等锁而不会拿到半热引擎并发调用。
                    try:
                        eng(np.zeros((32, 128, 3), dtype=np.uint8))
                    except Exception:
                        pass
                    _engine = eng
                except Exception as e:
                    _init_error = f"OCR 引擎初始化失败（请确认已安装 rapidocr）：{e}"

        t = threading.Thread(target=_warm, name="ocr-preload", daemon=True)
        _preload_thread = t
        t.start()
        return t


def preload_sync():
    """同步等待识别引擎完成加载+首帧热身并返回引擎（失败抛 RuntimeError）。

    用于「进入关键循环前必须确保 OCR 已就绪、否则首个节拍会被同步初始化卡住」的场景
    （如抢非珍品开始轮询读价前）：若后台已预热过则立即返回。"""
    t = preload_async()
    if t is not None:
        t.join()
    return get_engine()


def _build_det_engine():
    """构造【完整检测+识别】RapidOCR 实例（可能抛异常，由调用方记录错误）。"""
    from rapidocr import RapidOCR
    return RapidOCR(params={
        "Global.use_det": True,
        "Global.use_cls": False,
        "Global.log_level": "ERROR",
    })


def get_det_engine():
    """惰性构造【完整检测+识别】RapidOCR 单例（只用于模板未命中时的文字按钮定位兜底）。

    默认 rec-only 引擎便宜，但必须先按固定几何裁好区域；整窗找任意位置的按钮文字需要
    det 模型先检测文字框。初始化/单帧比 rec-only 慢，故仅兜底路径按需加载，不拖慢常规识别。"""
    global _det_engine, _det_init_error
    if _det_engine is not None:
        return _det_engine
    if _det_init_error is not None:
        raise RuntimeError(_det_init_error)
    with _det_engine_lock:
        if _det_engine is not None:
            return _det_engine
        if _det_init_error is not None:
            raise RuntimeError(_det_init_error)
        try:
            _det_engine = _build_det_engine()
        except Exception as e:
            _det_init_error = f"OCR 检测引擎初始化失败（请确认已安装 rapidocr）：{e}"
            raise RuntimeError(_det_init_error) from e
        return _det_engine


def preload_det_async():
    """后台预热【检测+识别】引擎（加载模型 + 跑一次空图推理），返回预热线程或 None。

    用于「整理背包」等模板兜底路径：避免真正需要整图 OCR 定位按钮时才冷启动、卡住当前点击。
    与 preload_async 一样失败不抛异常，后续首次真正使用 get_det_engine 时按原错误路径报出。"""
    global _det_preload_thread
    if _det_engine is not None or _det_init_error is not None or not is_available():
        return None
    with _det_preload_lock:
        if _det_preload_thread is not None and _det_preload_thread.is_alive():
            return _det_preload_thread
        if _det_engine is not None or _det_init_error is not None:
            return None

        def _warm_det():
            global _det_engine, _det_init_error
            if _det_engine is not None or _det_init_error is not None:
                return
            with _det_engine_lock:
                if _det_engine is not None or _det_init_error is not None:
                    return
                try:
                    eng = _build_det_engine()
                    try:
                        eng(np.zeros((120, 160, 3), dtype=np.uint8))
                    except Exception:
                        pass
                    _det_engine = eng
                except Exception as e:
                    _det_init_error = f"OCR 检测引擎初始化失败（请确认已安装 rapidocr）：{e}"

        t = threading.Thread(target=_warm_det, name="ocr-det-preload", daemon=True)
        _det_preload_thread = t
        t.start()
        return t


def _binarize(gray):
    """Otsu 二值化成「字=白、底=黑」；亮/暗字都兜底（极值是反色再试一次）。"""
    if gray is None or gray.size == 0:
        return None, False
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ratio = float(np.count_nonzero(bw)) / bw.size
    if ratio < 0.002 or ratio > 0.6:
        _, inv = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        inv_ratio = float(np.count_nonzero(inv)) / inv.size
        if 0.002 <= inv_ratio <= 0.6 and abs(inv_ratio - ratio) > 0.05:
            bw, ratio = inv, inv_ratio
    return bw, 0.002 <= ratio <= 0.6


def _clean_ink(bw, min_h=6):
    """剔掉连通域噪点（逗号/小点/紧贴左右边的细竖线），返回只保留文字墨迹的二值图。"""
    n, _lab, stats, _cent = cv2.connectedComponentsWithStats(bw, 8)
    clean = np.zeros_like(bw)
    bw_h, bw_w = bw.shape[:2]
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if h < min_h or area < 8 or w < 1:
            continue
        if w <= 2 and (x <= 1 or x + w >= bw_w - 1):
            continue
        clean[y:y + h, x:x + w] = 255
    return clean


def _row_bands(bw, min_h=6, gap_merge=4):
    """横向投影找文字行：返回 [(y0, y1), ...]（含端点）。

    价格列的行间距远大于字内空隙；字内偶有断层（如「1」的冠部）用 gap_merge 合并。
    连通域噪点（逗号/小点）先按面积和高度剔掉，避免它们单独撑出一条伪行；
    紧贴裁剪区左右边的细竖线（窗口/面板边框）不是文字，且会纵向桥接相邻文字行，一并剔掉。
    """
    clean = _clean_ink(bw, min_h=min_h)
    proj = (clean > 0).sum(axis=1)
    bands, start = [], None
    for y, on in enumerate(proj > 0):
        if on and start is None:
            start = y
        elif not on and start is not None:
            bands.append([start, y - 1])
            start = None
    if start is not None:
        bands.append([start, len(proj) - 1])
    merged = []
    for b in bands:
        if not merged:
            merged.append(b[:])
            continue
        prev = merged[-1]
        gap = b[0] - prev[1] - 1
        prev_h = prev[1] - prev[0] + 1
        cur_h = b[1] - b[0] + 1
        # 两个各自都有完整行高、且间隔 >=2px 的带视为相邻两行，不合并
        # （任务栏等紧凑 UI 两行文字间距可能只有 2~3px，不能按 gap_merge 桥接）
        both_rows = prev_h >= min_h * 2 and cur_h >= min_h * 2 and gap >= 2
        if gap <= gap_merge and not both_rows:
            prev[1] = b[1]
        else:
            merged.append(b[:])
    return [(y0, y1) for y0, y1 in merged if y1 - y0 + 1 >= min_h]


def _row_crop(scene_bgr, bw, band, pad=3, target_h=40):
    """按一条文字行的前景包围盒做紧贴裁剪并放大到 target_h，返回 (裁剪图, 行中心y)。"""
    crop, _cx, cy = _row_crop_box(scene_bgr, bw, band, pad=pad, target_h=target_h)
    return crop, cy


def _row_crop_box(scene_bgr, bw, band, pad=3, target_h=40, clean=None):
    """按一条文字行的前景包围盒做紧贴裁剪并放大到 target_h。

    返回 (裁剪图, 中心x, 中心y)：cx/cy 是前景墨迹包围盒在 scene_bgr 局部坐标里的中心；
    裁剪图为空/无前景时返回 (None, None, None)。"""
    y0, y1 = band
    mask = clean if clean is not None else _clean_ink(bw)
    ys, xs = np.where(mask[y0:y1 + 1] > 0)
    if len(xs) == 0:
        return None, None, None
    x0, x1 = int(xs.min()), int(xs.max())
    iy0, iy1 = y0 + int(ys.min()), y0 + int(ys.max())
    h, w = scene_bgr.shape[:2]
    left, right = max(0, x0 - pad), min(w, x1 + 1 + pad)
    top, bottom = max(0, iy0 - pad), min(h, iy1 + 1 + pad)
    crop = scene_bgr[top:bottom, left:right]
    if crop.size == 0:
        return None, None, None
    scale = max(1.0, float(target_h) / crop.shape[0])
    crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return crop, (x0 + x1) / 2.0, (iy0 + iy1) / 2.0


def parse_price(text):
    """把 OCR 文本转成整数价格；认不出返回 None。

    支持千分位逗号（1,500）、货币符号（¥500）、「万」后缀（12万 / 1.5万）。
    只取连续数字部分，避免 OCR 把边框/图标认成字母时整行作废。
    """
    if not text:
        return None
    t = str(text).strip().replace(",", "").replace("，", "").replace(" ", "")
    if not t:
        return None
    try:
        if "万" in t:
            head = t.split("万", 1)[0]
            m = re.search(r"\d+(?:\.\d+)?", head)
            if not m:
                return None
            return int(round(float(m.group()) * 10000))
        digits = re.sub(r"\D", "", t)
        return int(digits) if digits else None
    except (ValueError, OverflowError):
        return None


def read_prices(scene_bgr, min_conf=0.5):
    """识别价格区域里的所有数字行。

    返回 [(price:int, row_cy:float, confidence:float), ...]，按行从上到下；
    置信度低于 min_conf 或解析不出数字的行直接跳过（宁可不买也不瞎买）。
    """
    if scene_bgr is None or scene_bgr.size == 0:
        return []
    gray = cv2.cvtColor(scene_bgr, cv2.COLOR_BGR2GRAY)
    bw, has_ink = _binarize(gray)
    if not has_ink or bw is None:
        return []
    bands = _row_bands(bw)
    if not bands:
        return []
    engine = get_engine()
    out = []
    for band in bands:
        crop, cy = _row_crop(scene_bgr, bw, band)
        if crop is None:
            continue
        try:
            res = engine(crop)
        except Exception:
            continue
        if not res or not res.txts:
            continue
        text, score = res.txts[0], float(res.scores[0])
        if score < min_conf:
            continue
        price = parse_price(text)
        if price is None:
            continue
        out.append((price, cy, score))
    return out


def _norm_text(text):
    """NFKC + 去空白：全角/半角、行内空格不影响「通关」这类关键词匹配。"""
    if not text:
        return ""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text))).lower()


def read_text_boxes(scene_bgr, min_conf=0.0):
    """按行识别文本并返回每行墨迹框中心：[(原文, 置信度, 中心x, 中心y), ...]。

    与 read_prices 共用二值化/切行/裁剪，但不做数字解析——中文短词（如任务栏「通关」、
    活动卡片「参加」）也走同一套 RapidOCR 单例，典型一行约 17ms。cx/cy 为 scene_bgr
    局部坐标下的前景墨迹包围盒中心（不是裁剪放大后图像的中心）。"""
    if scene_bgr is None or scene_bgr.size == 0:
        return []
    gray = cv2.cvtColor(scene_bgr, cv2.COLOR_BGR2GRAY)
    bw, has_ink = _binarize(gray)
    if not has_ink or bw is None:
        return []
    bands = _row_bands(bw)
    if not bands:
        return []
    clean = _clean_ink(bw)
    engine = get_engine()
    out = []
    for band in bands:
        crop, cx, cy = _row_crop_box(scene_bgr, bw, band, clean=clean)
        if crop is None:
            continue
        try:
            res = engine(crop)
        except Exception:
            continue
        if not res or not res.txts:
            continue
        score = float(res.scores[0])
        if score < min_conf:
            continue
        out.append((str(res.txts[0]), score, cx, cy))
    return out


def find_text_boxes(scene_bgr, keyword, min_conf=0.6, exact=True):
    """在图中按行 OCR 找含 keyword 的文字框，返回 [(原文, 置信度, 中心x, 中心y), ...]。

    匹配前做 NFKC + 去空白；exact=True 要求归一化后整行完全等于关键词（活动列表
    按钮区里精确认「参加」，避免「已参加/参加活动」类文字误命中），False 为子串匹配。"""
    key = _norm_text(keyword)
    if not key:
        return []
    out = []
    for text, score, cx, cy in read_text_boxes(scene_bgr, min_conf=min_conf):
        norm = _norm_text(text)
        if (norm == key) if exact else (key in norm):
            out.append((text, score, cx, cy))
    return out


def read_line_texts(scene_bgr, min_conf=0.0, target_h=40):
    """把整张图当一行文字直接送 rec 模型（不做二值化/切行/连通域）。

    适合已按固定几何裁好的窄横条（如活动卡片右侧「参加」按钮区）：背景亮度/颜色
    怎么变都不影响识别。只把高度等比放大到 target_h（不缩小）后调一次模型。
    返回 [(原文, 置信度), ...]（通常一条），过滤低于 min_conf 的结果。"""
    if scene_bgr is None or scene_bgr.size == 0:
        return []
    crop = scene_bgr
    h = int(crop.shape[0])
    if h > 0:
        scale = max(1.0, float(target_h) / float(h))
        if scale > 1.0:
            crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    engine = get_engine()
    res = engine(crop)
    if not res:
        return []
    txts = getattr(res, "txts", None) or []
    scores = getattr(res, "scores", None) or []
    out = []
    for i, text in enumerate(txts):
        try:
            score = float(scores[i])
        except (IndexError, TypeError, ValueError):
            score = 0.0
        if score < min_conf:
            continue
        out.append((str(text), score))
    return out


def find_line_text(scene_bgr, keyword, min_conf=0.6, exact=True, target_h=40):
    """整图直接识别并匹配 keyword，返回 [(原文, 置信度), ...]。

    匹配前做 NFKC + 去空白；exact=True 要求归一化后整行完全等于关键词（「参加」按钮
    区域里防「已参加/参加活动」误命中），False 为子串匹配。"""
    key = _norm_text(keyword)
    if not key:
        return []
    out = []
    for text, score in read_line_texts(scene_bgr, min_conf=min_conf, target_h=target_h):
        norm = _norm_text(text)
        if (norm == key) if exact else (key in norm):
            out.append((text, score))
    return out


def find_text_boxes_full(scene_bgr, keyword, min_conf=0.8, exact=True):
    """整图完整检测+识别，定位文字等于/包含 keyword 的文字框，返回 [(原文, 置信度, 中心x, 中心y), ...]。

    用于模板未标定或未命中时，按按钮文字（如物品详情里的「更多」「摆摊出售」）兜底定位。
    与 read_text_boxes 的区别：不做 Otsu/切行（复杂游戏画面上容易整图无前景/很慢），直接走
    RapidOCR det+rec；典型一帧约 1.5s，只在模板 miss 的兜底路径调用。
    匹配前 NFKC + 去空白；exact=True 要求整框文字完全等于关键词（防把说明/标题里的词误当按钮）。"""
    if scene_bgr is None or scene_bgr.size == 0:
        return []
    key = _norm_text(keyword)
    if not key:
        return []
    engine = get_det_engine()
    res = engine(scene_bgr)
    if not res:
        return []
    txts = getattr(res, "txts", None) or ()
    scores = getattr(res, "scores", None) or ()
    boxes = getattr(res, "boxes", None)
    if boxes is None:
        return []
    out = []
    for i, text in enumerate(txts):
        try:
            score = float(scores[i])
            if score < min_conf:
                continue
            norm = _norm_text(text)
            if not ((norm == key) if exact else (key in norm)):
                continue
            pts = np.asarray(boxes[i], dtype=float).reshape(-1, 2)
            cx = float(pts[:, 0].mean())
            cy = float(pts[:, 1].mean())
        except (IndexError, TypeError, ValueError):
            continue
        out.append((str(text), score, cx, cy))
    return out


def read_texts(scene_bgr, min_conf=0.0):
    """按行识别文本：返回 [(原文, 置信度, 行中心y), ...]（兼容旧调用，内部复用 read_text_boxes）。"""
    return [(text, score, cy) for text, score, _cx, cy in read_text_boxes(scene_bgr, min_conf=min_conf)]


def contains_text(scene_bgr, keyword, min_conf=0.6):
    """图中任一行识别文本包含 keyword 即命中。返回 (bool, detail)；detail=(原文, 置信度, y)。"""
    key = _norm_text(keyword)
    if not key:
        return False, None
    for text, score, cy in read_texts(scene_bgr, min_conf=min_conf):
        if key in _norm_text(text):
            return True, (text, score, cy)
    return False, None


def diagnose_region(scene_bgr, min_conf=0.5, save_dir=None):
    """读价失败时的诊断：返回中间量 + 落盘标注图（每行画框并写 OCR 原文/分数）。"""
    info = {"n_rows": 0, "rows": [], "annotated": None, "raw_image": None, "reason": ""}
    if scene_bgr is None or scene_bgr.size == 0:
        info["reason"] = "场景图为空"
        return info
    gray = cv2.cvtColor(scene_bgr, cv2.COLOR_BGR2GRAY)
    bw, has_ink = _binarize(gray)
    if not has_ink or bw is None:
        info["reason"] = "二值化无前景（价格区域可能框错/无数字）"
        return info
    bands = _row_bands(bw)
    info["n_rows"] = len(bands)
    if not bands:
        info["reason"] = "横向投影没切出文字行"
        return info
    annotated = scene_bgr.copy()
    engine = None
    for y0, y1 in bands:
        crop, cy = _row_crop(scene_bgr, bw, (y0, y1))
        if crop is None:
            continue
        text, score, price = "", 0.0, None
        try:
            engine = engine or get_engine()
            res = engine(crop)
            if res and res.txts:
                text, score = res.txts[0], float(res.scores[0])
                price = parse_price(text)
        except Exception as e:
            text = f"ERR:{e}"
        ys, xs = np.where(bw[y0:y1 + 1] > 0)
        x0, x1 = (int(xs.min()), int(xs.max())) if len(xs) else (0, scene_bgr.shape[1] - 1)
        color = (0, 200, 0) if (price is not None and score >= min_conf) else (0, 0, 255)
        cv2.rectangle(annotated, (x0, y0), (x1, y1), color, 1)
        cv2.putText(annotated, f"{text[:14]} {score:.2f}", (x0, max(10, y0 - 2)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.32, color, 1, cv2.LINE_AA)
        info["rows"].append((int(cy), text, round(score, 3), price))
    info["reason"] = "已逐行识别，见标注图"
    if save_dir is not None:
        try:
            os.makedirs(str(save_dir), exist_ok=True)
            stamp = time.strftime("%H%M%S")
            ap = os.path.join(str(save_dir), f"ocr_diag_{stamp}_box.png")
            rp = os.path.join(str(save_dir), f"ocr_diag_{stamp}_raw.png")
            if vision.save_image(ap, annotated):
                info["annotated"] = vision.dated_path(ap)
            if vision.save_image(rp, scene_bgr):
                info["raw_image"] = vision.dated_path(rp)
        except Exception as e:
            info["save_error"] = str(e)
    return info
