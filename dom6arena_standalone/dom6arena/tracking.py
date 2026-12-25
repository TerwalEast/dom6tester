"""Trace source roster rows through arena allocation, battle and the hosted world."""
from __future__ import annotations

import struct

from .arena import army_writer, commander_io, god_records
from . import recruitment_cost

SIDES = ("player", "enemy")


def marked(request):
    """Merge overlapping groups only for the writer. Preserve each group's membership."""
    groups = request.get("tracks", [])
    refs = {}
    names = set()
    if not isinstance(groups, list):
        raise ValueError("关键单位设置无效")
    for group in groups:
        side, name = group["side"], group["name"]
        if (side not in SIDES or not isinstance(name, str) or not 0 < len(name.strip()) <= 64
                or (side, name.strip()) in names or not group.get("sources")
                or group.get("role", "all") not in ("all", "slave", "master", "cast")
                or not isinstance(group.get("spell", ""), str)
                or (group.get("role") == "cast" and not group.get("spell", "").strip())):
            raise ValueError("请检查关键单位分组、名称和法术")
        names.add((side, name.strip()))
        seen = set()
        for source in group["sources"]:
            province, key, ids = source["province"], source["key"], source["ids"]
            pick = next((p for p in request[side]["picks"] if p["province"] == province), None)
            if (not pick or province in seen or not key or not isinstance(ids, list) or not ids
                    or any(type(i) is not int or i < 0 for i in ids) or len(set(ids)) != len(ids)):
                raise ValueError(f"省 {province} 的关键单位名单无效")
            seen.add(province)
            ref = refs.setdefault((side, province), dict(key=key, ids=set()))
            if key != ref["key"] or key != (pick.get("selection") or {}).get("key", key):
                raise ValueError(f"省 {province} 的关键单位名单已变化，请重新选择")
            ref["ids"].update(ids)
    return {k: dict(key=v["key"], ids=sorted(v["ids"])) for k, v in refs.items()}


def before(save, prepared):
    """Read the actual pre-host commander number and spell slots, including gods."""
    raw = (save / "ftherlnd").read_bytes()
    table = god_records.ftherlnd_unit_table(raw)
    if not table:
        raise ValueError("无法核对战前单位编号")
    base, stride, count = table
    units = {}
    for side in SIDES:
        nation = prepared[side + "_nation"]
        for (province, index), uid in prepared["tracked"][side].items():
            off = base + stride * (uid - 1)
            if not 1 <= uid <= count or struct.unpack_from("<H", raw, off + 64)[0] != nation:
                continue
            kind = struct.unpack_from("<H", raw, off + 32)[0]
            unit = dict(uid=uid, nation=nation, type=kind, orders=[])
            if struct.unpack_from("<I", raw, off + 28)[0] == 0xffffffff:
                com = army_writer.find_com(raw, *table, uid)
                if com:
                    unit["cnr"] = com[0]
                    slots = struct.unpack_from("<5H", com[5][-commander_io.COM_TAIL:], commander_io.T_SPELL_SCRIPTS)
                    slots = prepared.get("scripts", {}).get(uid, slots)
                    unit["orders"] = [s for s in slots if 0 < s < commander_io.T_SPELL_SLOT_MAX]
            units[f"{side}:{province}:{index}"] = unit
    return units


def outcome(unit, raw, table, province):
    """A vacated slot establishes a loss, never its cause or round."""
    if not table:
        return "dead" if unit["death"] else "unknown"
    base, stride, count = table
    if not 1 <= unit["uid"] <= count:
        # The host truncates vacant slots at the end of its table.
        return "dead" if unit["death"] else "unknown"
    off = base + stride * (unit["uid"] - 1)
    kind, hp, place = struct.unpack_from("<Hhh", raw, off + 32)
    nation = struct.unpack_from("<H", raw, off + 64)[0]
    if not kind and not hp and place in (0, -1):
        return "dead" if unit["death"] else "lost"
    # A fallen pretender retains its chassis and a negative location.
    if unit["death"] and hp <= 0 and place < 0:
        return "dead"
    if (kind != unit["type_id"] or nation != unit["nation"] or hp <= 0
            or place <= 0 or unit["death"]):
        return "unknown"
    return "alive" if place == province else "retreated"


def after(save, targets, analysis, province):
    raw = (save / "ftherlnd").read_bytes()
    table = god_records.ftherlnd_unit_table(raw)
    start = {(u["nation"], u["uid"]): u for u in analysis["participants"] if u["starting"]}
    observations = {}
    for key, target in targets.items():
        row = start.get((target["nation"], target["uid"]))
        if not row:
            continue
        if row["type_id"] != target["type"]:
            observations[key] = {"state": "unmatched"}
            continue
        state = outcome(row, raw, table, province)
        data = dict(id=row["id"], uid=row["uid"], type_id=row["type_id"],
                    type=row.get("type"), name=row["name"], state=state)
        if row.get("escaped"):
            data["escaped"] = True
        if state in ("dead", "lost"):
            data["gold"] = recruitment_cost.gold_price(row["type_id"], row["commander"])[0]
            if state == "dead":
                d = row["death"]
                data["death"] = {k: d.get(k) for k in ("cause", "source", "round", "line", "evidence_kind", "after")}
        if row["commander"] or row.get("casts"):
            data.update(orders=target["orders"], casts=row.get("casts", []))
        if row.get("fatigue"):
            data["fatigue"] = sorted(row["fatigue"].items())
        observations[key] = data
    return dict(units=observations, spells=analysis["spells"], log=analysis["log_matched"],
                rounds=analysis["rounds"], unlinked=analysis["unlinked_casts"])
