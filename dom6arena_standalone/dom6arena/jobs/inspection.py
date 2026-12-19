"""Read-only map, research and battle report queries."""
from __future__ import annotations

from collections import Counter
import hashlib
import re
import struct

from ..arena import army_sources, god_records
from .. import gamedata, moddata, research, trn_parse
from .. import battlefield, desktop_map
from .. import pretender_info
from ..turn_sources import source_mods
from ..portable_paths import basename
from ..platform_paths import map_roots
from .files import load


def map_assets(save, raw):
    """Locate .map/.d6m pairs by the current turn's plane entries."""
    for folder in map_roots(save):
        if not folder.is_dir():
            continue
        planes = {}
        maps = sorted(folder.glob("*.map")) + sorted(folder.glob("*/*.map"))
        for path in maps:
            match = re.search(r'^#imagefile\s+"?([^"\r\n]+?)"?\s*$', load(path), re.M)
            if not match:
                continue
            name = match[1]
            encoded = bytes(value ^ 79 for value in name.encode()) + b"O"
            at = raw.find(encoded)
            if at < 0 or at + len(encoded) + 9 > len(raw):
                continue
            image = path.parent / basename(name)
            if image.suffix.lower() != ".d6m" or not image.is_file():
                continue
            first, last = struct.unpack_from("<II", raw, at + len(encoded) + 1)
            if not 0 < first <= last <= 65535:
                continue
            planes.setdefault(first, {
                "map": str(path), "image": str(image), "first": first, "last": last,
                "title": "地表" if first == 1 else f"地下 / 位面 {first}–{last}",
            })
        if planes:
            return [planes[first] for first in sorted(planes)]
    raise ValueError("找不到本回合引用的 .d6m 地图。请确认地图文件已下载到本机。")


def land_info(raw, provinces, anchors=None):
    """Read visible land records outside the archived battles."""
    spans = trn_parse.vcr_ranges(raw)
    anchors = anchors or {}
    return {str(p): record for p in provinces
            if (record := battlefield.current_land(raw, p, spans, anchors.get(p))) is not None}


def research_overview(turn, raw, own):
    # The design array contains hundreds of empty national slots. A named
    # pretender identifies a participant even on turns with no battle replays.
    profiles, conflicts = research.turn_profiles(turn, raw)
    participants = set(profiles) | conflicts | {own}
    try:
        designs = god_records.design_array(raw)[2]
    except (AssertionError, ValueError, IndexError, OverflowError, struct.error):
        designs = []
    participants.update(d["nation"] for d in designs if d["nation"] >= 5 and d["god"].strip())
    return {"research": profiles, "participants": sorted(participants),
            "difficulty": research.difficulty(raw), "research_costs": research.COSTS,
            "research_conflicts": sorted(conflicts)}


def inspect(turn, engine=None):
    raw = turn.read_bytes()
    own = research.file_nation(raw)
    snapshot = {"turn": struct.unpack_from("<I", raw, 14)[0], "turn_hash": hashlib.sha256(raw).hexdigest(),
                "nation": own, **research_overview(turn, raw, own)}
    try:
        planes = map_assets(turn.parent, raw)
        installed = source_mods(raw, turn.parent.parent.parent, engine)
    except (OSError, ValueError) as exc:
        # Research and national designs are available even without a map.
        snapshot.update(planes=[], map_error=str(exc), provinces={}, reports={},
                        nations={str(n): nation.name for n, nation in gamedata.nations().items()})
    else:
        ids = {p for plane in planes for p in range(plane["first"], plane["last"] + 1)}
        trn_parse.set_map_provinces(ids)
        before = gamedata.units().copy()
        moddata.apply([path.name for path in installed], {path.name: [path] for path in installed})
        snapshot["modified_units"] = {
            n: dict(name=u.name, hp=u.hp, paths=dict(zip("FAWESDNGBH", u.paths)))
            for n, u in gamedata.units().items() if before.get(n) != u
        }
    snapshot["designs"] = pretender_info.overview(turn, raw)
    snapshot["participants"] = sorted(set(snapshot["participants"]).union(snapshot["designs"]))
    if "map_error" in snapshot:
        return snapshot
    anchors = {}
    for plane in planes:
        anchors.update(desktop_map.terrain_anchors(plane["image"], plane["map"], plane["first"]))
    provinces = land_info(raw, sorted(ids), anchors)
    for num, anchor in anchors.items():
        if num in ids and not provinces.get(str(num), {}).get("terrain"):
            terrain = desktop_map.terrain_key(anchor.mask)
            if terrain:
                provinces.setdefault(str(num), {})["terrain"] = terrain
    for province in trn_parse._intel_index(raw):
        if province not in ids:
            continue
        estimate = trn_parse.scout_report(raw, province)
        if estimate.units:
            provinces.setdefault(str(province), {})["scout"] = estimate.total or True
    reports = {}
    seen = set()
    for path, data, nation in research.matching_turns(turn, raw):
        source = dict(trn=path.name, turn_hash=hashlib.sha256(data).hexdigest())
        if nation not in seen:
            seen.add(nation)
            records = army_sources.without_debug(data, trn_parse.current_unit_records(data))
            units = Counter(r["province"] for r in records
                            if r["nation"] == nation and r["province"] in ids
                            and struct.unpack_from("<i", data, r["pos"] + 85)[0] <= 0)
            # The selected army's own turn can see a province hidden in
            # the primary view. Do not use a previous battle there.
            local = provinces if path == turn else land_info(data, units, anchors)
            for province, amount in units.items():
                info = provinces.setdefault(str(province), {})
                info.setdefault("forces", []).append(dict(source, kind="own", copy="own",
                    province=province, nation=nation, count=amount,
                    field=local.get(str(province), {}).get("field"),
                    terrain=local.get(str(province), {}).get("terrain")))
                if nation == own:
                    info["own_units"] = amount
        collect_reports(reports, data, ids, source, nation, anchors)
    choices = {p: [pick for battle in rows.values() for pick in battle.values()]
               for p, rows in reports.items()}
    return {**snapshot, "planes": planes,
            "provinces": provinces, "reports": choices,
            "nations": {str(n): nation.name for n, nation in gamedata.nations().items()}}


def collect_reports(reports, raw, ids, source, observer, anchors=None):
    """Merge copies by battle identity, retaining the per-file report index."""
    for province in sorted(ids):
        for seq, report in enumerate(trn_parse.battle_reports(raw, province)):
            if struct.unpack_from("<I", raw, report["vcr"] + 31)[0]:
                continue
            key = report["seed"], report["attacker"], report["defender"]
            field, terrain = battlefield.reported_land(raw, report["vcr"], province, (anchors or {}).get(province))
            for role in ("attacker", "defender"):
                nation = report[role]
                if nation not in gamedata.nations():
                    continue
                counts = [sum(report[phase][nation].values()) for phase in ("start", "end")]
                if counts[0]:
                    rows = reports.setdefault(str(province), {})
                    battle = rows.setdefault(key, {})
                    if role in battle and observer != nation:
                        continue
                    number = next(iter(battle.values()))["number"] if battle else len(rows)
                    battle[role] = dict(source, kind="battle", province=province,
                        seq=seq, nation=nation, copy=role, attacker=report["attacker"],
                        defender=report["defender"], seed=report["seed"], counts=counts,
                        number=number, field=field, terrain=terrain)
