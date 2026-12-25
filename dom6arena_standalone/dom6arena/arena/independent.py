"""Resolve a chosen independent formation into stable, source-local units."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import struct

from .. import gamedata, roster
from . import commander_io

BOOK = Path(__file__).resolve().parents[1] / "desktop_web" / "independent.json"
MAX_UNITS = 10000
MAX_LEADERS = 64
RANDOM_TYPES = {
    "batch": frozenset(range(191, 197)),
    "individual": frozenset([*range(453, 462), 468, 466, 467, 487, 488, 530, 636, 637, 659]),
}


@lru_cache(maxsize=1)
def formations():
    return {row["id"]: row for row in json.loads(BOOK.read_text(encoding="utf-8"))["rows"]}


@dataclass(frozen=True)
class Member:
    kind: int
    leader: int | None = None  # local index, including zero
    slot: int | None = None    # 0 is bodyguard, 1..4 are line squads
    name: str = ""
    gear: tuple = ()

    def identity(self):
        return self.kind, self.leader, self.slot, self.name, self.gear


def _number(value, maximum):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f"独立军编制需要 0 到 {maximum} 之间的整数")
    return value


def _unit(value):
    if type(value) is not int or value <= 0 or value not in gamedata.units():
        raise ValueError("独立军包含未知或无效的单位编号")
    return value


def _squads(group, troops, copies):
    """Validate each troop line against its actual leader, including random pools."""
    rules = group.get("troops", [])
    if not isinstance(troops, list) or len(troops) > len(rules) * 18:
        raise ValueError("独立军分队列表无效")
    lines = {}
    for entry in troops:
        if not isinstance(entry, dict):
            raise ValueError("独立军分队无效")
        i = _number(entry.get("line"), len(rules) - 1)
        kind = _unit(entry.get("id"))
        n = _number(entry.get("count"), MAX_UNITS)
        target = rules[i][1]
        if kind not in RANDOM_TYPES.get(target, (target,)):
            raise ValueError(f"该编制不包含此兵种 #{kind}")
        types = lines.setdefault(i, {})
        if kind in types or (types and target != "individual"):
            raise ValueError("同一分队中有重复的兵种或多次整批抽取")
        types[kind] = n

    slot = 0
    guards = 0
    for i, types in sorted(lines.items()):
        if not sum(types.values()):
            continue
        role = rules[i][0]
        if role == "g":
            guards += 1
            if sum(types.values()) > 5 * copies:
                raise ValueError("每名指挥官最多带 5 名护卫")
        elif role != "x" or not slot:
            slot += 1
        if slot + guards > 4:
            raise ValueError("独立军分队超出四队上限")
        for kind, n in types.items():
            if n:
                yield 0 if role == "g" else slot, kind, n


def members(pick):
    """Expand the same numbered groups for the roster, preview and arena.

    The client supplies quantities and catalogue keys only. Derive names,
    roles, allowed troop types and guaranteed equipment from the local book.
    """
    plan = pick.get("formation")
    if (pick.get("kind") != "scout" or type(pick.get("nation")) is not int or pick["nation"] != 0
            or not isinstance(plan, dict) or plan.get("version") != 1):
        raise ValueError("推测编制仅适用于独立势力侦察报告")
    if plan.get("base") == "plan":
        # Nation zero has no .trn. The plan stores the exact roster of the
        # independent province, including unassigned troops and promoted men.
        units = []
        rows = plan.get("units")
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_UNITS:
            raise ValueError("方案中的独立军名单无效")
        for row in rows:
            if not isinstance(row, list) or len(row) != 5:
                raise ValueError("独立军单位记录无效")
            kind, leader, slot, name, gear = row
            if not isinstance(name, str) or len(name.encode()) > 64 or "\0" in name:
                raise ValueError("独立军指挥官名称无效")
            if not isinstance(gear, list) or len(gear) > 23:
                raise ValueError("独立军装备无效")
            if leader is not None:
                if name or gear or type(leader) is not int:
                    raise ValueError("独立军分队无效")
                if leader != -1:
                    if units[_number(leader, len(units)-1)].leader is not None:
                        raise ValueError("独立军所属指挥官无效")
                    _number(slot, 4)
            units.append(Member(_unit(kind), leader, slot, name, tuple(_number(i, 65534) for i in gear)))
        return units
    rows = {}
    for key, empty in (("base", "off"), ("extra", "none")):
        rid = plan.get(key)
        if rid == empty:
            continue
        row = formations().get(rid) if isinstance(rid, str) else None
        if row is None or isinstance(row["pool"], int) != (key == "base"):
            raise ValueError("找不到对应的独立军编制，请重新选择")
        rows[rid] = row
    groups = plan.get("groups")
    if not isinstance(groups, list) or len(groups) > sum(len(r["groups"]) for r in rows.values()):
        raise ValueError("独立军指挥官列表无效")

    units = []
    seen = set()
    leaders = mages = 0
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("row"), str):
            raise ValueError("独立军指挥官来源无效")
        row = rows.get(group["row"])
        if not row:
            raise ValueError("独立军指挥官不属于选中的编制")
        i = _number(group.get("index"), len(row["groups"]) - 1)
        template = row["groups"][i]
        kind = _unit(group.get("id"))
        if kind != template["id"] or (row["id"], i) in seen:
            raise ValueError("独立军指挥官编号错误或重复")
        seen.add((row["id"], i))
        copies = _number(group.get("count"), MAX_LEADERS)
        leaders += copies
        if row.get("mages"):
            mages += copies
        if leaders > MAX_LEADERS or mages > 6:
            raise ValueError("独立军最多 64 名指挥官，法师团最多 6 人")
        if not copies:
            continue
        squads = list(_squads(template, group.get("troops"), copies))
        if len(units) + copies + sum(n for _, _, n in squads) > MAX_UNITS:
            raise ValueError(f"单省独立军不能超过 {MAX_UNITS} 人")
        name = template.get("name") or gamedata.units()[kind].name
        gear = tuple(a[0] for a in template.get("gear", []) if isinstance(a, list) and a[1] == 100)
        for k in range(copies):
            leader = len(units)
            units.append(Member(kind, name=name, gear=gear))
            for slot, troop, n in squads:
                # The UI edits totals. Spread a shared troop line evenly.
                size = n // copies + (k < n % copies)
                units.extend([Member(troop, leader, slot)] * size)
    if not leaders:
        raise ValueError("独立军至少需要一名指挥官")
    return units


def selected(pick, units):
    ids = roster.selected(pick, [u.identity() for u in units])
    if pick["formation"].get("base") != "plan" and not any(units[i].leader is None for i in ids):
        raise ValueError(f"省 {pick['province']} 的推测独立军至少需保留一名指挥官")
    return ids


def equipment(tail, gear):
    """Use the vanilla commander item slots for certain awards only."""
    if not gear:
        return
    from .. import inspector
    items = inspector.items()
    hand, misc = 0, 17
    for item in gear:
        category = items.get(item, ("", ""))[1]
        if category in ("1-h wpn", "2-h wpn", "shield"):
            slot = hand
            hand += 2 if category == "2-h wpn" else 1
        elif category == "misc":
            slot = misc
            misc += 1
        else:
            slot = {"helm": 12, "crown": 12, "armor": 15, "boots": 16}.get(category)
        if slot is None or item > commander_io.ITEM_MAX_ID:
            raise ValueError(f"无法装备独立军谱中的道具 #{item}")
        struct.pack_into("<H", tail, commander_io.T_ITEMS + 2 * slot, item)


def commander_tail(kind, gear):
    tail = bytearray(commander_io.COM_TAIL)
    tail[commander_io.T_PATHS:commander_io.T_PATHS + 10] = bytes(gamedata.units()[kind].paths)
    struct.pack_into("<5h", tail, commander_io.T_SPELL_SCRIPTS, *([-1] * 5))
    equipment(tail, gear)
    return tail
