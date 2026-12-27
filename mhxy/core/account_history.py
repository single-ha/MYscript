# -*- coding: utf-8 -*-
"""
账号库（登录游戏用）：最多标定 10 个账号的账号卡片/头像图；账号下可添加多个角色，
选最多 5 条「账号+角色」登录目标进登录队列。纯逻辑、零 GUI 依赖，可单测；
UI 薄壳见 ui/account_gallery.py（仿队长ID 库 ui/leader_gallery.py）。

与队长ID 库（core/leader_history.py）同样的「固定物理槽 + config 记列表」思路，但语义不同：
  · 队长ID 库是「当前1 + 历史3」的**单选激活**（切谁就覆盖激活图 tm_leader_id.png）；
  · 账号库是**多账号 + 账号下多角色**，每个账号/角色一张独立的图、谁也不覆盖谁。
- 10 个固定物理账号槽 templates/tm_login_account0..9.png（纯 ASCII 名，避开中文路径坑）。
  槽位号 = 账号的稳定身份：删除某账号只腾出它的槽，下次标定复用该槽（不会串号）。
- **账号卡只标一次，角色卡按账号下每个角色各标一张**（2026-12-27 多角色改版）：
    · 账号卡片   templates/tm_login_account{slot}.png      ——「选择账号」列表里那张卡/头像（每账号 1 张）
    · 角色卡片   templates/tm_login_char{slot}_{char}.png  ——该账号下某个角色在角色列表里的卡
  登录流程里两步选人：先点账号卡、后点该账号对应的角色卡；同一账号多个角色共用同一张账号卡。
- 框选暂存：标定时 calibrate_template_direct 写到 templates/tm_login_account_pick.png /
  tm_login_char_pick.png，add_account / add_character / 重标 立刻把它字节复制进槽
  （复制成功才删暂存图）。
- config（tasks.login 下，只碰这些键，不整块回写）：
    account_library = [{slot, name, characters: [{id, name}, ...]}, ...]
                       账号库，slot 0..9，name 用户可改（默认 账号N）；
                       characters 是该账号下的角色列表，id 0..LOGIN_CHARS_PER_ACCOUNT-1
    login_targets   = [{account: slot, char: id}, ...]
                       登录队列（**按点击顺序**、最多 5 条；空=没选；同一账号可多选几个角色）
  旧版 accounts=[slot,...] + tm_login_char{slot}.png 由 config.load_config 一次性迁移。
  读写一律走【原始】tasks.login 命名空间（不经 task_config），故绝不会把「任务配置」页共享标定
  （活动/背包列表区、战斗标识/小闹钟）顺手抄进本任务——那正是 CLAUDE.md 记的污染坑。
"""

import os

from . import config as cfg_mod
from . import vision
from .config import LOGIN_ACCOUNT_SLOTS, LOGIN_CHARS_PER_ACCOUNT, LOGIN_MAX_ACCOUNTS

TASK = "login"
PICK_REL = "templates/tm_login_account_pick.png"   # 框选暂存图（账号卡片，标定写这里，库里立刻复制走）
SLOT_REL = "templates/tm_login_account{}.png"      # 账号卡片物理槽 0..9
CHAR_PICK_REL = "templates/tm_login_char_pick.png" # 框选暂存图（角色卡片，登录流程选角色用）
CHAR_SLOT_REL = "templates/tm_login_char{}_{}.png" # 角色卡片物理槽：账号槽 + 角色 id
LEGACY_CHAR_SLOT_REL = "templates/tm_login_char{}.png"  # 旧版每账号一张角色卡（迁移用）
MAX_SLOTS = LOGIN_ACCOUNT_SLOTS                    # 账号库容量（10）
MAX_CHARS = LOGIN_CHARS_PER_ACCOUNT                # 每个账号最多角色数（10）
MAX_PICK = LOGIN_MAX_ACCOUNTS                      # 登录队列上限（5 条账号+角色目标）


# ----------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------
def slot_rel(slot):
    """账号槽位号 -> 账号卡片模板相对路径。"""
    return SLOT_REL.format(int(slot))


def char_slot_rel(slot, char_id=0):
    """(账号槽位号, 角色 id) -> 角色卡片模板相对路径。"""
    return CHAR_SLOT_REL.format(int(slot), int(char_id))


def legacy_char_slot_rel(slot):
    """旧版角色卡片路径（仅迁移/清理用）。"""
    return LEGACY_CHAR_SLOT_REL.format(int(slot))


def default_name(slot):
    return "账号%d" % (int(slot) + 1)


def default_char_name(char_id):
    return "角色%d" % (int(char_id) + 1)


def _safe_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _abs(rel):
    return rel if os.path.isabs(rel) else str(cfg_mod.PROJECT_ROOT / rel)


def _ns(cfg):
    """取**原始** tasks.login 命名空间 dict（不经 task_config，避免共享标定被顺手写进来）。"""
    return (cfg.get("tasks", {}) or {}).setdefault(TASK, {})


def _commit(cfg, ns):
    cfg_mod.set_task_config(cfg, TASK, ns)
    cfg_mod.save_config(cfg)


def _copy(src_rel, dst_rel):
    img = vision.load_template(src_rel)
    if img is None:
        return False
    return bool(vision.save_image(dst_rel, img))


def _remove(rel):
    try:
        p = _abs(rel)
        if os.path.exists(p):
            os.remove(p)
    except OSError:
        pass


def _normalize_characters(raw):
    """原始 characters 列表 -> 去重、按 id 升序、补齐默认名的规范列表。"""
    out, seen = [], set()
    for c in (raw or []):
        if not isinstance(c, dict):
            continue
        cid = _safe_int(c.get("id"))
        if cid is None or not 0 <= cid < MAX_CHARS or cid in seen:
            continue
        seen.add(cid)
        name = (c.get("name") or "").strip() or default_char_name(cid)
        out.append({"id": cid, "name": name})
    out.sort(key=lambda x: x["id"])
    return out


def _parse_target(v):
    """dict / tuple 目标 -> (account, char) 或 None。"""
    if isinstance(v, dict):
        a = _safe_int(v.get("account"))
        c = _safe_int(v.get("char", v.get("char_id")))
    elif isinstance(v, (list, tuple)) and len(v) >= 2:
        a, c = _safe_int(v[0]), _safe_int(v[1])
    else:
        return None
    if a is None or c is None:
        return None
    return a, c


def _valid_targets(raw, lib):
    """按当前库过滤/去重登录目标，保留原顺序，最多 MAX_PICK 条。"""
    char_ids = {it["slot"]: {c["id"] for c in it["characters"]} for it in (lib or [])}
    out, seen = [], set()
    for v in (raw or []):
        pair = _parse_target(v)
        if pair is None:
            continue
        a, c = pair
        if a not in char_ids or c not in char_ids[a]:
            continue
        key = (a, c)
        if key in seen:
            continue
        seen.add(key)
        out.append({"account": a, "char": c})
        if len(out) >= MAX_PICK:
            break
    return out


# ----------------------------------------------------------------------
# 读
# ----------------------------------------------------------------------
def get_library(cfg):
    """账号库列表 [{slot, name, characters:[{id, name}, ...]}, ...]，按 slot 升序。"""
    ns = _ns(cfg)
    items, seen = [], set()
    for it in (ns.get("account_library") or []):
        if not isinstance(it, dict):
            continue
        slot = _safe_int(it.get("slot"))
        if slot is None or not 0 <= slot < MAX_SLOTS or slot in seen:
            continue
        seen.add(slot)
        name = (it.get("name") or "").strip() or default_name(slot)
        items.append({
            "slot": slot,
            "name": name,
            "characters": _normalize_characters(it.get("characters")),
        })
    items.sort(key=lambda x: x["slot"])
    return items


def get_names(cfg):
    """{account_slot: account_name} 便于渲染。"""
    return {it["slot"]: it["name"] for it in get_library(cfg)}


def get_account(cfg, slot):
    """按账号槽位取规范化账号项（含 characters）；不存在返回 None。"""
    s = _safe_int(slot)
    for it in get_library(cfg):
        if it["slot"] == s:
            return it
    return None


def get_character(cfg, slot, char_id):
    """取某账号下某个角色项；不存在返回 None。"""
    acc = get_account(cfg, slot)
    if acc is None:
        return None
    cid = _safe_int(char_id)
    for c in acc["characters"]:
        if c["id"] == cid:
            return c
    return None


def target_label(cfg, target):
    """登录目标 -> 日志/界面显示名「账号名/角色名」。"""
    pair = _parse_target(target)
    if pair is None:
        return "未知目标"
    a, c = pair
    acc = get_account(cfg, a)
    if acc is None:
        return "账号%d/角色%d" % (a + 1, c + 1)
    for ch in acc["characters"]:
        if ch["id"] == c:
            return f"{acc['name']}/{ch['name']}"
    return f"{acc['name']}/{default_char_name(c)}"


def slot_exists(slot):
    """该账号槽的账号卡图是否真的在磁盘上（config 有记录但图丢了也要如实反映）。"""
    return os.path.exists(_abs(slot_rel(slot)))


def char_slot_exists(slot, char_id=0):
    """该账号下某角色的角色卡片图是否真的在磁盘上（登录流程「选角色」一步要用它）。"""
    return os.path.exists(_abs(char_slot_rel(slot, char_id)))


def free_slots(cfg):
    used = {it["slot"] for it in get_library(cfg)}
    return [s for s in range(MAX_SLOTS) if s not in used]


def free_char_ids(account):
    """给定账号项，返回其下尚未占用的角色 id 列表（升序）。"""
    used = {c["id"] for c in (account.get("characters") or [])}
    return [i for i in range(MAX_CHARS) if i not in used]


def get_selection(cfg):
    """登录队列 = 有序登录目标列表 [{account, char}, ...]（最多 MAX_PICK 条）。
    自动剔除库里已删账号/角色，保证删账号或删角色不会留下悬空选择。"""
    lib = get_library(cfg)
    return _valid_targets(_ns(cfg).get("login_targets"), lib)


def is_full(cfg):
    return len(get_library(cfg)) >= MAX_SLOTS


# ----------------------------------------------------------------------
# 写：账号
# ----------------------------------------------------------------------
def add_account(cfg, name=None):
    """把刚标定好的暂存图（PICK_REL）收进库里第一个空槽。返回 (ok, msg)。

    库满（10 个）时拒绝——用户拍板「最多标定 10 个账号」，宁可明确拒绝也不偷偷挤掉旧的。"""
    lib = get_library(cfg)
    free = free_slots(cfg)
    if not free:
        return False, f"账号库已满（最多 {MAX_SLOTS} 个），请先删除不用的账号再标定。"
    if not os.path.exists(_abs(PICK_REL)):
        return False, "没拿到刚框选的账号图（标定未成功？）。"
    slot = free[0]
    if not _copy(PICK_REL, slot_rel(slot)):
        return False, "保存账号图失败。"
    _remove(PICK_REL)                      # 暂存图已进槽，删掉免得留一份容易混淆的重复图
    lib.append({"slot": slot, "name": (name or "").strip() or default_name(slot),
                "characters": []})
    _commit(cfg, _write_back(cfg, lib))
    return True, f"已加入账号库：{lib[-1]['name']}（共 {len(lib)}/{MAX_SLOTS} 个）"


def _write_back(cfg, lib):
    """把库列表写回命名空间（规范 characters 并剔除队列里已不存在的账号/角色）。"""
    ns = _ns(cfg)
    clean = []
    for it in sorted(lib, key=lambda x: int(x["slot"])):
        clean.append({
            "slot": int(it["slot"]),
            "name": (it.get("name") or "").strip() or default_name(it["slot"]),
            "characters": _normalize_characters(it.get("characters")),
        })
    ns["account_library"] = clean
    ns["login_targets"] = _valid_targets(ns.get("login_targets"), clean)
    ns.pop("accounts", None)
    return ns


def rename(cfg, slot, name):
    """改账号名（空名=回默认「账号N」）。"""
    lib = get_library(cfg)
    hit = False
    for it in lib:
        if it["slot"] == int(slot):
            it["name"] = (name or "").strip() or default_name(it["slot"])
            hit = True
            break
    if hit:
        _commit(cfg, _write_back(cfg, lib))
    return hit


def delete_account(cfg, slot):
    """删除账号：删账号卡片 + 它下面所有角色卡片文件 + 移出库，并清掉队列里相关目标。返回 (ok, msg)。"""
    slot = int(slot)
    lib = get_library(cfg)
    acc = next((it for it in lib if it["slot"] == slot), None)
    if acc is None:
        return False, "这个账号不在库里。"
    for ch in acc["characters"]:
        _remove(char_slot_rel(slot, ch["id"]))
    _remove(legacy_char_slot_rel(slot))
    lib = [it for it in lib if it["slot"] != slot]
    _remove(slot_rel(slot))
    _commit(cfg, _write_back(cfg, lib))
    return True, "已删除该账号（含其角色卡）。"


def _recal(cfg, src_rel, dst_rel):
    """用暂存图覆盖已有标定（重标不换槽、不换名）。"""
    return bool(_copy(src_rel, dst_rel))


def recalibrate(cfg, slot):
    """重标某个账号的账号卡：拿新框的图覆盖它的槽（身份/名字/角色/队列位置都不变）。"""
    if not os.path.exists(_abs(PICK_REL)):
        return False, "没拿到刚框选的账号图（标定未成功？）。"
    if not _recal(cfg, PICK_REL, slot_rel(int(slot))):
        return False, "保存账号图失败。"
    _remove(PICK_REL)
    return True, "已更新该账号的图。"


# ----------------------------------------------------------------------
# 写：账号下的角色
# ----------------------------------------------------------------------
def add_character(cfg, slot, name=None):
    """把刚框选好的角色卡片图（CHAR_PICK_REL）存为该账号下的一个新角色。返回 (ok, msg)。"""
    slot = int(slot)
    lib = get_library(cfg)
    acc = next((it for it in lib if it["slot"] == slot), None)
    if acc is None:
        return False, "这个账号不在库里。"
    free = free_char_ids(acc)
    if not free:
        return False, f"该账号角色已达上限（最多 {MAX_CHARS} 个），请先删除不用的角色。"
    if not os.path.exists(_abs(CHAR_PICK_REL)):
        return False, "没拿到刚框选的角色图（标定未成功？）。"
    cid = free[0]
    if not _copy(CHAR_PICK_REL, char_slot_rel(slot, cid)):
        return False, "保存角色图失败。"
    _remove(CHAR_PICK_REL)
    cname = (name or "").strip() or default_char_name(cid)
    acc["characters"].append({"id": cid, "name": cname})
    _commit(cfg, _write_back(cfg, lib))
    return True, f"已为账号「{acc['name']}」添加角色：{cname}"


def recalibrate_character(cfg, slot, char_id):
    """重标某账号下某个角色的角色卡（只换图，不改 id/名字/队列位置）。返回 (ok, msg)。"""
    if not os.path.exists(_abs(CHAR_PICK_REL)):
        return False, "没拿到刚框选的角色图（标定未成功？）。"
    if get_character(cfg, slot, char_id) is None:
        return False, "这个角色不在账号下。"
    if not _recal(cfg, CHAR_PICK_REL, char_slot_rel(slot, char_id)):
        return False, "保存角色图失败。"
    _remove(CHAR_PICK_REL)
    return True, "已更新该角色的图。"


def rename_character(cfg, slot, char_id, name):
    """改角色名（只用于日志显示；空名=回默认「角色N」）。"""
    slot, char_id = int(slot), int(char_id)
    lib = get_library(cfg)
    acc = next((it for it in lib if it["slot"] == slot), None)
    if acc is None:
        return False
    hit = False
    for c in acc["characters"]:
        if c["id"] == char_id:
            c["name"] = (name or "").strip() or default_char_name(char_id)
            hit = True
            break
    if hit:
        _commit(cfg, _write_back(cfg, lib))
    return hit


def delete_character(cfg, slot, char_id):
    """删除账号下的某个角色：删角色卡文件 + 从账号角色列表移除 + 从登录队列摘掉。返回 (ok, msg)。"""
    slot, char_id = int(slot), int(char_id)
    lib = get_library(cfg)
    acc = next((it for it in lib if it["slot"] == slot), None)
    if acc is None:
        return False, "这个账号不在库里。"
    if not any(c["id"] == char_id for c in acc["characters"]):
        return False, "这个角色不在账号下。"
    acc["characters"] = [c for c in acc["characters"] if c["id"] != char_id]
    _remove(char_slot_rel(slot, char_id))
    _commit(cfg, _write_back(cfg, lib))
    return True, "已删除该角色。"


def save_char(cfg, slot):
    """兼容旧调用：该账号还没有角色 0 就新增，否则重标角色 0。新代码请用 add_character /
    recalibrate_character 明确指定角色。"""
    if get_character(cfg, slot, 0) is None:
        return add_character(cfg, slot)
    return recalibrate_character(cfg, slot, 0)


# ----------------------------------------------------------------------
# 写：登录队列
# ----------------------------------------------------------------------
def set_selected(cfg, targets):
    """直接设登录队列（有序、超上限截断、剔除库里不存在的账号/角色）。
    targets 可为 [{account, char}, ...] 或 [(account, char), ...]。返回实际存下的队列。"""
    ns = _ns(cfg)
    out = _valid_targets(targets, get_library(cfg))
    ns["login_targets"] = out
    ns.pop("accounts", None)
    _commit(cfg, ns)
    return out


def toggle_selected(cfg, slot, char_id):
    """点一下切「这个账号下的这个角色要不要进登录队列」：已选则移出，未选则按点击顺序追加到末尾。
    返回 (ok, msg, queue)。已满 MAX_PICK 时拒绝（明确提示，不静默丢弃）。"""
    slot, char_id = int(slot), int(char_id)
    if get_character(cfg, slot, char_id) is None:
        return False, "这个角色不在账号下。", get_selection(cfg)
    queue = get_selection(cfg)
    target = {"account": slot, "char": char_id}
    if target in queue:
        queue.remove(target)
        ok, msg = True, "已从登录队列移出。"
    else:
        if len(queue) >= MAX_PICK:
            return False, f"最多选 {MAX_PICK} 个登录目标（已选满）。先移掉一个再选。", queue
        queue.append(target)
        ok, msg = True, "已加入登录队列。"
    return ok, msg, set_selected(cfg, queue)


def clear_selection(cfg):
    """清空登录队列（账号库里的账号/角色都留着，只是不登录）。"""
    ns = _ns(cfg)
    ns["login_targets"] = []
    ns.pop("accounts", None)
    _commit(cfg, ns)
    return []
