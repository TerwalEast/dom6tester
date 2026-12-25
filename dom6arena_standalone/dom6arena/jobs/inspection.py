"""Read-only map, research and battle report queries."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
import hashlib
import re
import struct

from ..arena import army_sources, commander_io, god_records
from .. import arena_maps
from .. import gamedata, moddata, research, trn_parse
from .. import battle_costs, battlefield, desktop_map, map_landmarks
from .. import pretender_info
from ..turn_sources import inspection_mods
from ..portable_paths import basename
from ..platform_paths import map_roots


def map_assets(save, raw):
    """Locate .map/.d6m pairs by the current turn's plane entries."""
    # Surface maps may be installed under maps/ while generated caves travel
    # with the turn. Prefer that turn's own copy for each plane separately.
    planes = {}
    endings = (b".d6m", b".D6m", b".d6M", b".D6M")
    expected = sum(raw.count(bytes(b ^ 79 for b in ext) + b"O") for ext in endings)
    for folder in dict.fromkeys(map_roots(save)):
        if not folder.is_dir():
            continue
        maps = sorted(folder.glob("*.map")) + sorted(folder.glob("*/*.map"))
        for path in maps:
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            match = re.search(r'^\s*#imagefile[ \t]+"?([^"\r\n]+?)"?\s*$', text, re.M)
            if not match:
                continue
            name = match[1]
            if not name.lower().endswith(".d6m"):
                continue
            encoded = bytes(value ^ 79 for value in name.encode()) + b"O"
            at = raw.find(encoded)
            if at < 0 or at + len(encoded) + 9 > len(raw):
                continue
            image = arena_maps.resolve(path.parent / basename(name))
            if not image.is_file():
                continue
            first, last = struct.unpack_from("<II", raw, at + len(encoded) + 1)
            if not 0 < first <= last <= 65535:
                continue
            planes.setdefault(first, {
                "map": str(path), "image": str(image), "first": first, "last": last,
                "title": "地表" if first == 1 else f"地下 / 位面 {first}–{last}",
            })
        if planes and len(planes) >= expected:
            break
    if planes:
        return [planes[first] for first in sorted(planes)]
    raise ValueError("找不到本回合引用的 .d6m 地图。请确认地图文件已下载到本机。")


def land_info(raw, provinces, anchors=None, *, locations=None):
    """Read the active turn's province records outside the archived battles."""
    spans = trn_parse.vcr_ranges(raw)
    anchors = anchors or {}
    return {str(p): record for p in provinces
            if (record := battlefield.current_land(raw, p, spans, anchors.get(p),
                                                   locations=locations)) is not None}


def standing_armies(raw, nation, ids):
    """Current soldiers and commanders, preserving file order for tied types."""
    groups = defaultdict(Counter)
    records = army_sources.without_debug(raw, trn_parse.current_unit_records(raw))
    for r in records:
        if r["nation"] != nation or r["province"] not in ids or r["hp"] <= 0:
            continue
        # Ordinary units and riders have these two sentinel values. Positive
        # references are separate mount records. Zero and other values can
        # come from misaligned hits in the province or equipment tables.
        if struct.unpack_from("<i", raw, r["pos"] + 85)[0] in (-1, -2):
            groups[r["province"]][r["type"]] += 1
    return groups


def scout_summary(report):
    """Keep the headline, reported counts and inferred counts separate."""
    text = report.text.strip()
    if text.startswith(("province ", "besieging enemy army ")):
        text = "The " + text
    # A singular, unnamed pretender sighting is separate from the main list.
    # Preserve its name without guessing between several possible chassis.
    names = {gamedata.units()[kind].name for kind, _ in report.units}
    extra = [name for name in re.findall(r"\b[Aa]n? ([^.]+?) was also seen in the army,", text)
             if name not in names]
    budget = max(0, report.total - len(extra)) if report.total is not None else None
    entries = army_sources.estimated_scout_units(replace(report, total=budget))
    units = [dict(id=kind, name=gamedata.units()[kind].name,
                  count=count, estimated=observed is None)
             for (kind, count), (_, observed) in zip(entries, report.units)]
    units.extend(dict(id=None, name=name, count=1, estimated=False) for name in extra)
    return dict(text=text, total=report.total, units=units, unmatched=report.unmatched)


def map_armies(raw, nation, provinces, standing):
    """Build map markers and intelligence solely from the active observer.

    Other turn files and historical battle picks remain independent sources
    in the army picker. They cannot provide a count, a type or a fallback here.
    """
    scouts = trn_parse._intel_index(raw)
    for key, province in provinces.items():
        if province.get("hidden") or not province.get("terrain"):
            continue
        num = int(key)
        troops = standing.get(num)
        if troops:
            province["own_units"] = sum(troops.values())
        owner = province.get("owner")
        fort = (province.get("fort") or {}).get("owner")
        report = trn_parse.scout_report(raw, num) if num in scouts else None
        main = trn_parse.scout_intel(raw, num) if report else None
        if report:
            province["scout_report"] = scout_summary(report)
            if not owner:
                # The first two types come from numeric intel. Other IDs in
                # the regular scout preview are only name-based suggestions.
                province["scout_report"]["confirmed"] = list(main or {})
                province["scout_report"]["leaders"] = [
                    dict(id=kind, name=gamedata.units()[kind].name, personal=personal)
                    for kind, personal in report.commanders]
            if report.units:
                province["scout"] = report.total or True

        # A scout in foreign land must not displace the army it observes.
        # At a besieged home fort the field army is the useful map marker,
        # even when there are far more friendly soldiers behind the walls.
        besieged = fort == nation and owner != nation and (owner is not None or report is not None)
        if besieged:
            province["besieged"] = True
        if owner != nation and (report or besieged):
            province["army"] = dict(kind="scout", count=report.total if report else None,
                                    types=Counter(main).most_common(2))
        elif troops:
            province["army"] = dict(kind="own", count=province["own_units"],
                                    types=troops.most_common(2))


def independent_context(raw, provinces, anchors, locations):
    """Add opening conditions only to visible, potentially independent reports."""
    targets = {int(k): p for k, p in provinces.items()
               if not p.get("hidden") and not p.get("owner") and p.get("scout_report")}
    if not targets:
        return
    settings = {}
    start = research.settings_offset(raw)
    if start is not None and start + 33 <= len(raw):
        era, = struct.unpack_from("<H", raw, start + 31)
        if era in (1, 2, 3):
            settings["era"] = era
        if raw[start + 8] <= 25:
            settings["strength"] = raw[start + 8]

    for num, p in targets.items():
        ctx = p["independent"] = dict(settings)
        if num in anchors:
            ctx["original"] = hex(anchors[num].mask)
            if anchors[num].population is not None:
                ctx["initial"] = anchors[num].population
        if num in locations:
            _, _, sites, points, _ = locations[num]
            if points in (0, 1, 2, 3):
                ctx["vp"] = points
            ctx["sites"] = [s for s in sites if s not in (0, 65535)]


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
    item_names = {}
    snapshot = {"turn": struct.unpack_from("<I", raw, 14)[0], "turn_hash": hashlib.sha256(raw).hexdigest(),
                "nation": own,
                **research_overview(turn, raw, own)}
    try:
        installed, artwork = inspection_mods(raw, turn.parent.parent.parent, engine)
        names = [path.name for path in installed]
        sources = {path.name: [path] for path in installed}
        before = gamedata.units().copy()
        item_names = moddata.apply(names, sources)
        snapshot["flag_colors"] = moddata.flag_colors(artwork)
        commander_io.set_item_limit(names, sources)
        planes = map_assets(turn.parent, raw)
    except (OSError, ValueError) as exc:
        # National records and replay costs do not require map pixels.
        snapshot.update(planes=[], map_error=str(exc), provinces={}, reports={},
                        nations={str(n): nation.name for n, nation in gamedata.nations().items()})
    else:
        ids = {p for plane in planes for p in range(plane["first"], plane["last"] + 1)}
        trn_parse.set_map_provinces(ids)
        snapshot["modified_units"] = {
            n: dict(name=u.name, hp=u.hp, paths=dict(zip("FAWESDNGBH", u.paths)))
            for n, u in gamedata.units().items() if before.get(n) != u
        }
    snapshot["designs"] = pretender_info.overview(turn, raw)
    snapshot["participants"] = sorted(set(snapshot["participants"]).union(snapshot["designs"]))
    views = list(research.matching_turns(turn, raw))
    snapshot["battle_costs"] = battle_costs.turn_costs(views, item_names)
    if "map_error" in snapshot:
        return snapshot
    anchors = {}
    for plane in planes:
        anchors.update(desktop_map.terrain_anchors(plane["image"], plane["map"], plane["first"]))
    locations = {}
    provinces = land_info(raw, sorted(ids), anchors, locations=locations)
    map_landmarks.attach(provinces, locations, snapshot["participants"])
    for num, anchor in anchors.items():
        province = provinces.get(str(num), {})
        if num in ids and not province.get("hidden") and not province.get("terrain"):
            terrain = desktop_map.terrain_key(anchor.mask)
            if terrain:
                provinces.setdefault(str(num), {})["terrain"] = terrain
    standing = standing_armies(raw, own, ids)
    map_armies(raw, own, provinces, standing)
    independent_context(raw, provinces, anchors, locations)
    reports = {}
    seen = set()
    for path, data, nation in views:
        source = dict(trn=path.name, turn_hash=hashlib.sha256(data).hexdigest())
        if nation not in seen:
            seen.add(nation)
            units = standing if path == turn else standing_armies(data, nation, ids)
            # The selected army's own turn can see a province hidden in
            # the primary view. Do not use a previous battle there.
            local = provinces if path == turn else land_info(data, units, anchors)
            for province, counts in units.items():
                amount = sum(counts.values())
                info = provinces.setdefault(str(province), {})
                info.setdefault("forces", []).append(dict(source, kind="own", copy="own",
                    province=province, nation=nation, count=amount,
                    field=local.get(str(province), {}).get("field"),
                    terrain=local.get(str(province), {}).get("terrain")))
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
