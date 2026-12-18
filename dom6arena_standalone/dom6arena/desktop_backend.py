"""Isolated desktop jobs, shared by the graphical app and its acceptance checks."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import contextlib
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time

from . import arena_build, battlelog, config, gamedata, moddata, newgame, research, runner, savecrc, scenario, trn_parse
from . import battle_details, battlefield, chronicle, desktop_map, lineage, recruitment_cost, tracking
from . import combat_capture, prebattle_orders, pretender_info, veterans

MODS = Path.home() / ".dominions6" / "mods"
WORKSHOP = Path.home() / "Library/Application Support/Steam/steamapps/workshop/content/2511500"
EMPTY = 0xFFFFFFFF


def dump(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def load(path):
    return Path(path).read_text(encoding="utf-8")


def emit(**event):
    print(json.dumps(event, ensure_ascii=False), flush=True)


def source_mods(raw, root):
    index = {}
    for folder in (root / "mods", MODS, WORKSHOP, config.RESOURCES_DIR / "mods"):
        if folder.is_dir():
            for path in sorted(folder.glob("*/*.dm")) + sorted(folder.glob("*.dm")):
                index.setdefault(path.name, []).append(path)
    names, unknown = arena_build._save_mod_names(raw, index)
    missing = [name for name in unknown if not arena_build._arena_managed_mod(name)]
    if missing:
        raise ValueError("找不到存档所需 Mod：" + ", ".join(missing))
    return [index[name][0] for name in names if not arena_build._arena_managed_mod(name)]


def stage_mods(raw, root, destination):
    shutil.copytree(config.RESOURCES_DIR / "mods", destination)
    entries = []
    for path in source_mods(raw, root):
        folder = destination / path.stem
        folder.mkdir()
        for asset in path.parent.iterdir() if path.parent not in (root / "mods", MODS) else [path]:
            if asset.name.startswith("."):
                continue
            target = folder / asset.name
            if asset.is_dir():
                shutil.copytree(asset, target)
            elif asset.is_file():
                shutil.copy2(asset, target)
        entries.append(f"{folder.name}/{path.name}")
    # An explicit nonempty list selects the installed snapshot even without source mods.
    return entries + ["OneAge_EAMALA/OneAge_EAMALA.dm", "Debug6_normal_research.dm"]


def map_assets(save, raw):
    """Locate .map/.d6m pairs by the current turn's plane entries."""
    for folder in (save, save.parent.parent / "maps" / save.name, save.parent.parent / "maps"):
        if not folder.is_dir():
            continue
        planes = {}
        maps = sorted(folder.glob("*.map")) + sorted(folder.glob("*/*.map"))
        for path in maps:
            match = re.search(r'^#imagefile\s+"?([^"\r\n]+?)"?\s*$', load(path), re.M)
            if not match:
                continue
            name = match[1]
            image = path.parent / Path(name).name
            if image.suffix.lower() != ".d6m" or not image.is_file():
                continue
            encoded = bytes(value ^ 79 for value in name.encode()) + b"O"
            at = raw.find(encoded)
            if at < 0 or at + len(encoded) + 9 > len(raw):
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
        designs = arena_build._design_array(raw)[2]
    except (AssertionError, ValueError, IndexError, OverflowError, struct.error):
        designs = []
    participants.update(d["nation"] for d in designs if d["nation"] >= 5 and d["god"].strip())
    return {"research": profiles, "participants": sorted(participants),
            "research_conflicts": sorted(conflicts)}


def inspect(turn):
    raw = turn.read_bytes()
    own = research.file_nation(raw)
    snapshot = {"turn": struct.unpack_from("<I", raw, 14)[0], "turn_hash": hashlib.sha256(raw).hexdigest(),
                "nation": own, **research_overview(turn, raw, own)}
    try:
        planes = map_assets(turn.parent, raw)
        installed = source_mods(raw, turn.parent.parent.parent)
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
            records = arena_build._without_debug(data, trn_parse.current_unit_records(data))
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


def selected_turns(turn, raw, picks):
    if savecrc.fix(raw) != raw:
        raise ValueError(f"{turn.name} 文件校验失败，请重新获取回合文件")
    wanted = {turn.name}
    wanted.update(p.get("trn", turn.name) for p in picks)
    views = {}
    for path, data, nation in research.matching_turns(turn, raw):
        if path.name in wanted:
            views[path.name] = (path, data, nation, hashlib.sha256(data).hexdigest())
            if len(views) == len(wanted):
                break
    if views.keys() != wanted:
        raise ValueError("部队来源缺失或不属于同一局同一回合，请刷新存档")
    for pick in picks:
        path, _, nation, digest = views[pick.get("trn", turn.name)]
        if pick.get("turn_hash", digest) != digest or (pick["kind"] == "own" and pick["nation"] != nation):
            raise ValueError(f"{path.name} 已变更，请重新选择部队")
    return views


def paired_orders(path, raw):
    paired = path.with_suffix(".2h")
    if paired.is_symlink() or not paired.is_file():
        return None, False
    orders = paired.read_bytes()
    if (orders[14:18] != raw[14:18] or orders[22:30] != raw[22:30]
            or orders[:6] != raw[:6] or orders[10:14] != raw[10:14] or savecrc.fix(orders) != orders):
        return None, True
    return orders, False


def stage_source(turn, target, picks=(), *, metadata=None):
    raw = turn.read_bytes()
    views = selected_turns(turn, raw, picks)
    files = set(turn.parent.glob("*.map"))
    pinned = {}
    for path, data, _, _ in views.values():
        pinned[path] = data
        orders, _ = paired_orders(path, data)
        if orders:
            pinned[path.with_suffix(".2h")] = orders
    files.update(pinned)
    planes = map_assets(turn.parent, raw)
    if metadata is not None and planes:
        metadata["province_limit"] = max(p["last"] for p in planes)
    for plane in planes:
        files.add(Path(plane["map"]))
    target.mkdir()
    fingerprints = {}
    for path in sorted(files):
        data = path.read_bytes()
        if path in pinned and data != pinned[path]:
            raise ValueError("复制期间源存档发生变化，请重新开始。")
        (target / path.name).write_bytes(data)
        fingerprints[str(path)] = hashlib.sha256(data).hexdigest()
    if any(hashlib.sha256(Path(p).read_bytes()).hexdigest() != h for p, h in fingerprints.items()):
        raise ValueError("复制期间源存档发生变化，请重新开始。")
    return fingerprints


def native_environment(data, engine):
    assets = engine.parent / "data"
    bundled_assets = engine.parent.parent / "Resources" / "data"
    if not assets.is_dir() and bundled_assets.is_dir():
        assets = bundled_assets
    return {**os.environ, "DOM6_APPDATA": str(data), "DOM6_CONF": str(data),
            "DOM6_SAVE": str(data / "savedgames"), "DOM6_LOCALMAPS": str(data / "maps"),
            "DOM6_MODS": str(data / "mods"), "DOM6_DATA": str(assets)}


def arena_parameters(request, game, source, run_dir, mods):
    marked = tracking.marked(request)
    terrain = desktop_map.battle_mask(request["terrain"])
    player, enemy = (int(request[key]["nation"]) for key in ("player", "enemy"))
    if player == enemy:
        raise ValueError("双方需选择不同的国家")
    attacker = request["attacker"]
    start_a = 5 if player in arena_build._SEA_NATIONS else 1
    start_b = 6 if enemy in arena_build._SEA_NATIONS else 2
    place_a, place_b = (5, 6) if terrain & scenario.SEA else (4, 3)
    battlefield = place_b if attacker == "player" else place_a
    settings = {"name": game, "map": "ww21duel", "era": 2, "preserve_formations": True,
                "battlefield": {"province": battlefield, "mask": terrain,
                                "defender": enemy if attacker == "player" else player,
                                "owners": {place_a: player, place_b: enemy}}}
    config_data = {"arena": settings, "game_dir": str(run_dir), "mods": mods,
                   "debug_mod": "Debug6_normal_research.dm"}
    profiles = {}
    for key, start, place in (("player", start_a, place_a), ("enemy", start_b, place_b)):
        side = request[key]
        options = []
        for pick in side["picks"]:
            if pick["nation"] != side["nation"]:
                raise ValueError("选中的部队与国家不一致")
            item = dict(pick)
            item.pop("_track", None)
            if ref := marked.get((key, pick.get("province"))):
                item["_track"] = ref
            if item["kind"] == "battle":
                item["timing"] = {str(side["nation"]): item.pop("phase")}
            options.append(item)
        if not options:
            raise ValueError("双方都需要至少一个部队来源")
        base = next((p for p in options if p["kind"] == "own"),
                    next((p for p in options if p["kind"] == "scout"), options[0]))
        other = request.get("opponent") if key == "enemy" else None
        view = (other or request)["turn_name"]
        config_data[key] = {"save": "Opponent" if other else source.name, "nation": side["nation"],
                            "trn": base.get("trn", view), "battle_trn": view, "start_province": start,
                            "target_province": place, "_picks_ui": True,
                            "_battle_report_picks": options}
        if "inherit" in side:
            config_data[key]["inherit"] = veterans.options(side["inherit"])
        if limit := (other or request).get("province_limit"):
            config_data[key]["_province_limit"] = limit
        # Only a god present in the copied force belongs on the battlefield.
        # Sea capitals can double as a deployment province.
        reserve = start if start != place else (1 if key == "player" else 2)
        config_data[key]["reserve_province"] = reserve
        settings["battlefield"]["owners"][reserve] = side["nation"]
        if side["research"]:
            profiles[key] = ",".join(f"{school}={level}" for school, level in side["research"].items())
    if profiles:
        config_data["research_levels"] = profiles
    return config_data


def finish_rosters(save, request, prepared, values):
    """Check the prepared armies and withdraw mandatory placeholder gods.

    Keep them through the preparation host: without a commander the engine
    can send the whole garrison home before the actual test has even begun.
    """
    world = save / "ftherlnd"
    raw = bytearray(world.read_bytes())
    base, stride, count = arena_build._ftherlnd_unit_table(raw)
    reserves = {}
    for side in ("player", "enemy"):
        nation = prepared[f"{side}_nation"]
        province = prepared[f"{side}_province"]
        expected = sum(len(p["selection"]["ids"]) for p in request[side]["picks"]
                       if p.get("selection") is not None)
        present = 0
        for uid in prepared["manual_units"][nation]:
            offset = base + (uid - 1) * stride
            if (not 1 <= uid <= count or not struct.unpack_from("<H", raw, offset + 32)[0]
                    or struct.unpack_from("<H", raw, offset + 36)[0] != province
                    or struct.unpack_from("<H", raw, offset + 64)[0] != nation):
                raise ValueError(f"国家 {nation} 的手选单位未全部到达，请检查兵种、地形和来源")
            if struct.unpack_from("<i", raw, offset + 81)[0] <= 0:
                present += 1
        if present != expected:
            raise ValueError(f"国家 {nation} 手选 {expected} 个单位，实际生成 {present} 个，请检查重复来源或神祇")
        uid = prepared["placeholder_gods"][nation]
        reserve = values[side].get("reserve_province")
        if uid is not None and reserve:
            offset = base + (uid - 1) * stride
            com = arena_build._find_com(raw, base, stride, count, uid)
            if not com or struct.unpack_from("<H", raw, offset + 64)[0] != nation:
                raise ValueError(f"无法确认国家 {nation} 的占位神")
            struct.pack_into("<HH", raw, offset + 36, reserve, reserve)
            struct.pack_into("<I", raw, com[2] + arena_build.COM_BODY - arena_build.COM_TAIL
                             + arena_build.T_PROV, reserve)
            reserves[nation, uid] = reserve
    personal = {}
    for uid, (side, kind, state, commander) in prepared.get("personal", {}).items():
        nation = prepared[side + "_nation"]
        off = base + stride * (uid - 1)
        if (not 1 <= uid <= count or struct.unpack_from("<H", raw, off + 32)[0] != kind
                or struct.unpack_from("<H", raw, off + 64)[0] != nation
                or struct.unpack_from("<H", raw, off + 36)[0] != prepared[side + "_province"]):
            # Never assign a missing or transformed soldier's state to its replacement.
            print(f"状态未移植 · {side} #{uid} 形态或位置已变化")
            continue
        com = arena_build._find_com(raw, base, stride, count, uid) if commander else None
        tail = com[2] + arena_build.COM_BODY - arena_build.COM_TAIL if com else None
        veterans.apply(raw, off, state, tail)
        personal[nation, uid] = (kind, state, bool(com))
    if not reserves and not personal:
        return
    world.write_bytes(raw)
    if request["mode"] == "prebattle":
        # The client opens .trn directly. Keep both views consistent with
        # ftherlnd, leaving historical snapshots in the preparation replay alone.
        for turn in save.glob("*.trn"):
            data = turn.read_bytes()
            buf = bytearray(data)
            for record in trn_parse.current_unit_records(data):
                match = personal.get((record["nation"], record["uid"]))
                if match and match[0] == record["type"]:
                    com = arena_build._checked_trn_com(data, record["uid"]) if match[2] else None
                    veterans.apply(buf, record["pos"] + 4, match[1],
                                   com["end"] - arena_build.COM_TAIL if com else None)
                reserve = reserves.get((record["nation"], record["uid"]))
                if reserve is None:
                    continue
                struct.pack_into("<HH", buf, record["pos"] + 40, reserve, reserve)
                com = arena_build._checked_trn_com(data, record["uid"])
                if com:
                    struct.pack_into("<I", buf, com["end"] - arena_build.COM_TAIL + arena_build.T_PROV, reserve)
            if data != buf:
                turn.write_bytes(savecrc.fix(bytes(buf)))


def deploy(save, nation, origin, destination, placeholder, manual=(), pretender=None):
    world = save / "ftherlnd"
    raw = bytearray(world.read_bytes())
    base, stride, count = arena_build._ftherlnd_unit_table(raw)
    units = {}
    for uid in range(1, count + 1):
        offset = base + (uid - 1) * stride
        if struct.unpack_from("<H", raw, offset + 36)[0] != origin:
            continue
        if struct.unpack_from("<H", raw, offset + 64)[0] == nation:
            units[uid] = (offset, struct.unpack_from("<I", raw, offset + 28)[0],
                          arena_build._find_com(raw, base, stride, count, uid))
    chosen = set(manual)
    if pretender is not None:
        chosen.add(pretender)
    if placeholder in chosen or not chosen.issubset(units):
        raise ValueError("手动选择的单位未全部出现在出发省，请检查兵种、地形和来源")
    occupied = {squad for _, squad, commander in units.values() if squad != EMPTY and not commander}
    leaders = {uid for uid, (_, _, commander) in units.items()
               if uid != placeholder and commander and (uid in chosen or occupied.intersection(commander[4]))}
    active = {squad for uid in leaders for squad in units[uid][2][4] if squad != EMPTY}
    troops = {uid for uid, (_, squad, commander) in units.items() if not commander and squad in active}
    moved = leaders | troops | chosen
    # Move any mounts linked to selected riders, including report-only mounts.
    if chosen:
        moved.update(uid for uid, (offset, _, _) in units.items()
                     if struct.unpack_from("<i", raw, offset + 81)[0] in chosen)
    if not moved:
        raise ValueError("进攻方没有编队可出战")
    if not leaders:
        raise ValueError("自动进攻需要至少一名指挥官，可从任一参战省份选择未带兵的指挥官")
    for uid in moved:
        offset, _, commander = units[uid]
        struct.pack_into("<H", raw, offset + 36, destination)
        if commander:
            tail = commander[2] + arena_build.COM_BODY - arena_build.COM_TAIL
            struct.pack_into("<I", raw, tail + arena_build.T_PROV, destination)
    world.write_bytes(raw)
    return moved, len(leaders), len(units) - len(moved)


def read_result(save, log, attacker, defender, province, moved, leader_count, detail_path=None, *,
                request=None, terrain=None, targets=None):
    matches = [b for b in battlelog.scan(log).battles
               if (b.attacker_id, b.defender_id, b.province) == (attacker, defender, province)]
    if len(matches) != 1 or matches[0].winner_id not in (attacker, defender):
        raise ValueError("结算结果中缺少指定双方的唯一战报")
    reports = []
    replay = None
    for turn in sorted(save.glob("*.trn")):
        raw = turn.read_bytes()
        if savecrc.fix(raw) != raw:
            raise ValueError(f"{turn.name} 校验失败")
        for report in trn_parse.battle_reports(raw, province):
            if (report["attacker"], report["defender"]) != (attacker, defender):
                continue
            snapshots = arena_build._scan_vcr_snapshots(raw, report["vcr"], report["bcd"], attacker)
            actual = {uid for uid, unit in snapshots.items() if unit["province"] == province}
            if actual != moved or sum(report["start_commanders"][attacker].values()) != leader_count:
                raise ValueError("回放的进攻名单与编队不一致")
            if request is not None:
                report["conditions"] = battlefield.at_battle(
                    raw, report["vcr"], province, defender, request["player"]["nation"],
                    request["enemy"]["nation"], request.get("conditions", {}), terrain=terrain)
            reports.append(report)
            if replay is None:
                replay = raw
    if len(reports) != 2 or any(reports[0][key] != reports[1][key]
                               for key in ("seed", "start", "end", "start_commanders", "end_commanders")):
        raise ValueError("双方回放数据不一致")
    if reports[0].get("conditions") != reports[1].get("conditions"):
        raise ValueError("双方回放中的开战省防、人口类型、神域或天平不一致")
    report = reports[0]
    sides = {}
    losses = {}
    for nation in (attacker, defender):
        totals = {}
        for key, table in (("units", ""), ("commanders", "_commanders")):
            start, end = (sum(report[f"{phase}{table}"][nation].values()) for phase in ("start", "end"))
            totals[f"starting_{key}"] = start
            totals[f"lost_{key}"] = start - end
        rows = recruitment_cost.casualties(report, nation)
        totals["gold_loss"] = sum(row["gold_loss"] or 0 for row in rows)
        totals["unpriced_losses"] = sum(row["lost"] for row in rows if row["lost"] > 0 and row["unit_gold"] is None)
        sides[nation] = totals
        losses[nation] = rows
    extra = {}
    if detail_path is not None:
        analysis = battle_details.analyze(replay, report, log, province, targets=targets)
        if targets is not None:
            extra["tracking"] = tracking.after(save, targets, analysis, province)
        battle_details.write(detail_path, {"losses": losses, **analysis})
    return {"seed": report["seed"], "winner": matches[0].winner_id, "province": province, "sides": sides,
            "conditions": report.get("conditions"), **extra}


def worker(job, attempt):
    request = json.loads(load(job / "request.json"))
    settings = battlefield.validate(request.get("conditions", {}))
    name = f"{job.name}_{attempt:03d}"
    work = job / "work" / name
    run_dir = work / "run"
    data = work / "user-data"
    run_dir.mkdir(parents=True)
    engine = Path(request["engine"])
    os.environ.update(native_environment(data, engine))
    shutil.copytree(job / "mods", data / "mods")
    shutil.copytree(job / "source", data / "savedgames" / "Source")
    if request.get("opponent"):
        shutil.copytree(job / "opponent", data / "savedgames" / "Opponent")
    (run_dir / config.EXE_NAME).symlink_to(engine)
    config.OUTPUT_DIR = work / "builder"
    if sys.platform == "darwin":
        for flags in (newgame.NEWGAME_FLAGS, runner.HOST_FLAGS):
            flags.remove("--textonly")
            flags.extend(("--window", "--res", "640", "480", "--nosound", "--dbgfile"))
    newgame.NEWGAME_FLAGS.extend(("--norandres", "--nolvl9rest"))
    runner.HOST_FLAGS.append("--dumpfights")
    # Invoke the real executable while keeping each engine's log in its own cwd.
    newgame._exe = runner._exe = lambda: str(engine)
    values = arena_parameters(request, name, data / "savedgames" / "Source", run_dir, request["mods"])
    path = work / "arena.json"
    dump(path, values)
    prepared = arena_build.main(path)
    save = config.save_dir(name)
    finish_rosters(save, request, prepared, values)
    field = values["arena"]["battlefield"]
    generated = config.maps_dir() / name
    terrain = desktop_map.terrain_anchors(generated / (name + ".d6m"), generated / (name + ".map"),
                                         1).get(field["province"])
    if not terrain or desktop_map.terrain_key(terrain.mask) != request["terrain"]:
        raise ValueError("测试地图未应用指定地形")
    conditions = battlefield.prepare(save, field["province"], field["defender"],
                                     prepared["player_nation"], prepared["enemy_nation"], settings, terrain=terrain)
    levels = research.read_levels(save)
    for key in ("player", "enemy"):
        for school, expected in request[key]["research"].items():
            if levels[prepared[f"{key}_nation"]][research.ALIASES.get(school, school)] != expected:
                raise ValueError("战前存档未应用指定科研")
    result = {"game": name, "research": levels, "mode": request["mode"], "conditions": conditions,
              "player": prepared["player_nation"], "enemy": prepared["enemy_nation"],
              "turn": struct.unpack_from("<I", (save / "ftherlnd").read_bytes(), 14)[0]}
    if request["mode"] == "prebattle":
        # Snapshot only after all roster and province edits. Automatic hosting
        # instead deploys directly in ftherlnd and must not reload idle orders.
        prebattle_orders.ensure_prebattle(save, result)
    else:
        side = request["attacker"]
        other = "enemy" if side == "player" else "player"
        attacker, defender = prepared[f"{side}_nation"], prepared[f"{other}_nation"]
        origin, province = prepared[f"{side}_province"], prepared[f"{other}_province"]
        moved, leader_count, held = deploy(save, attacker, origin, province, prepared["placeholder_gods"][attacker],
                                           prepared["manual_units"][attacker], prepared["present_gods"][attacker])
        targets = tracking.before(save, prepared) if request.get("tracks") else None
        capture = request.get("capture") is True
        started = time.perf_counter()
        log, _ = runner.host_turn(name, mods=prepared["mods"], capture=capture)
        result["host_seconds"] = round(time.perf_counter() - started, 3)
        if "hostack 1" not in log or research.read_levels(save) != levels:
            raise ValueError("战斗结算失败或科研发生变化")
        hosted_turn = struct.unpack_from("<I", (save / "ftherlnd").read_bytes(), 14)[0]
        if hosted_turn != result["turn"] + 1:
            raise ValueError("自动战斗没有推进到下一回合")
        result.update(read_result(save, log, attacker, defender, province, moved, leader_count,
                                  work / "battle.json.gz", request=request, terrain=terrain, targets=targets))
        result.update(turn=hosted_turn, held=held)
        if capture:
            result["combat"] = combat_capture.finish(
                run_dir, work / "combat.json.gz", log, result, attacker, defender)
        (work / "host.log.gz").write_bytes(gzip.compress(log.encode(), compresslevel=5))
    (save / "lastnation").write_bytes(struct.pack("<I", prepared["player_nation"]))
    dump(work / "result.json", result)


def publish(job, row, compress=False):
    game = row["game"]
    work = job / "work" / game
    if compress:
        chronicle.pack_replay(job, game, work / "user-data")
    else:
        for kind in ("savedgames", "maps"):
            target = job / kind / game
            target.parent.mkdir(exist_ok=True)
            shutil.move(work / "user-data" / kind / game, target)
    log = work / "host.log.gz"
    if log.is_file():
        (job / "host_logs").mkdir(exist_ok=True)
        shutil.move(log, job / "host_logs" / f"{game}.log.gz")
    detail = work / "battle.json.gz"
    if detail.is_file():
        (job / "battle_details").mkdir(exist_ok=True)
        shutil.move(detail, job / "battle_details" / f"{game}.json.gz")
    combat = work / "combat.json.gz"
    if combat.is_file():
        (job / "combat_logs").mkdir(exist_ok=True)
        shutil.move(combat, job / "combat_logs" / f"{game}.json.gz")
    shutil.rmtree(work)


def stage_request(req, output, prefix="Arena"):
    tracking.marked(req)
    battlefield.validate(req.get("conditions", {}))
    desktop_map.battle_mask(req["terrain"])
    turn = Path(req.pop("turn")).resolve()
    second = req.pop("enemy_turn", None)
    enemy_hash = req.pop("enemy_hash", None)
    req.pop("opponent", None)
    other = Path(second).resolve() if second else turn
    if req["player"]["nation"] == req["enemy"]["nation"]:
        raise ValueError("双方需选择不同的国家")
    for side in ("player", "enemy"):
        if "inherit" in req[side]:
            req[side]["inherit"] = veterans.options(req[side]["inherit"])
    engine = Path(req["engine"]).expanduser().resolve()
    if not engine.is_file() or not os.access(engine, os.X_OK):
        raise ValueError("请选择可执行的 Dominions 6 游戏程序")
    req["engine"] = str(engine)
    req["turn_name"] = turn.name
    count = 1 if req["mode"] == "prebattle" else int(req["count"])
    if not 1 <= count <= 500 or req["mode"] not in ("prebattle", "auto"):
        raise ValueError("测试场数须为 1–500")
    if prefix == "Arena" and req["mode"] == "auto" and req.get("capture") is True:
        combat_capture.verify(engine)
    output.mkdir(parents=True, exist_ok=True)
    job = Path(tempfile.mkdtemp(prefix=prefix + time.strftime("%y%m%d") + "_", dir=output))
    if prefix == "Arena":
        emit(job=str(job), message="正在固定存档快照")
    picks = req["player"]["picks"] + (req["enemy"]["picks"] if other == turn else [])
    digests = stage_source(turn, job / "source", picks, metadata=req)
    if ((req.get("turn_hash") and req["turn_hash"] != digests[str(turn)])
            or (other == turn and enemy_hash and enemy_hash != digests[str(turn)])):
        raise ValueError("游戏回合在地图载入后有变化，请重新读取存档并确认部队选择。")
    raw = (job / "source" / turn.name).read_bytes()
    req["turn_hash"] = digests[str(turn)]
    req["observer"] = research.file_nation(raw)
    req["lineage"] = lineage.from_save(turn.parent, raw)
    req["source_turn"] = int.from_bytes(raw[14:18], "little")
    req["mods"] = stage_mods(raw, turn.parent.parent.parent, job / "mods")
    req["mod_hash"] = chronicle.mod_digest(job / "mods", req["mods"])
    if other != turn:
        metadata = {}
        hashes = stage_source(other, job / "opponent", req["enemy"]["picks"], metadata=metadata)
        if enemy_hash and enemy_hash != hashes[str(other)]:
            raise ValueError("敌方回合文件已更新，请重新选择敌方存档")
        enemy_raw = (job / "opponent" / other.name).read_bytes()
        if raw[10:14] != enemy_raw[10:14]:
            raise ValueError("两份存档的游戏版本不同")
        paths = source_mods(enemy_raw, other.parent.parent.parent)
        expected = req["mods"][:-2]
        names = [p.name for p in paths]
        original = [Path(s).name for s in expected]
        if names != original:
            raise ValueError("双方 Mod 或加载顺序不同。我方 " + (", ".join(original) or "原版")
                             + " · 敌方 " + (", ".join(names) or "原版"))
        for name, path in zip(expected, paths, strict=True):
            if (job / "mods" / name).read_bytes() != path.read_bytes():
                raise ValueError("双方同名 Mod 内容不同 · " + path.name)
        req["opponent"] = dict(game=other.parent.name, turn_name=other.name,
                               turn_hash=hashes[str(other)], source_turn=int.from_bytes(enemy_raw[14:18], "little"),
                               observer=research.file_nation(enemy_raw), hashes=hashes,
                               lineage=lineage.from_save(other.parent, enemy_raw), mods=names, **metadata)
    dump(job / "request.json", req)
    return job, digests, turn.parent.name


def save_plan(payload, output):
    req = payload["request"]
    notes = chronicle.clean_notes(payload)
    if not notes["title"]:
        raise ValueError("请给方案命名")
    job, hashes, source = stage_request(req, output, "Plan")
    chronicle.write_notes(job, notes)
    dump(job / "plan.json", {"settings": req, "source_hashes": hashes, "battles": {source: []}})
    return {"entry": job.name}


def series(payload, output):
    entries, count = payload["entries"], payload["count"]
    if (not isinstance(entries, list) or not entries or len(entries) != len(set(entries))
            or type(count) is not int or not 1 <= count <= 500):
        raise ValueError("请勾选方案并填写每组场数（1–500）")
    # Validate every input before creating the first job. One job at a time
    # keeps the existing four-engine concurrency limit across the whole series.
    prebattle = payload.get("prebattle") is True
    capture = not prebattle and payload.get("capture") is True
    if capture:
        combat_capture.verify(payload["engine"])
    if prebattle and (len(entries) != 1 or count != 1):
        raise ValueError("每次只能为一个方案生成一份战前存档")
    digest = chronicle.plan_digest(output, entries[0]) if prebattle else None
    plans = [chronicle.snapshot(output, entry, for_battle=not prebattle) for entry in entries]
    for _, settings, _, _ in plans:
        battlefield.validate(settings.get("conditions", {}))
    series_id = None
    for i, (parent, request, hashes, source) in enumerate(plans, 1):
        job = Path(tempfile.mkdtemp(prefix="Arena" + time.strftime("%y%m%d") + "_", dir=output))
        series_id = series_id or job.name
        notes = chronicle.notes_for(parent)
        title = notes["title"] or (source + " · " + parent.name[-8:])
        req = dict(request, count=count, parent=parent.name, engine=payload["engine"], capture=capture)
        if prebattle:
            req.update(mode="prebattle", compress=False, plan_digest=digest)
            label = title[:74] + " · 战前"
            emit(job=str(job), message="正在生成战前存档")
        else:
            req.update(mode="auto", series=series_id, series_index=i, compress=payload.get("compress") is True)
            label = title.removesuffix(" · 复测")[:74] + " · 复测" if parent.name.startswith("Arena") else title
            emit(job=str(job), group=i, title=title, message=f"正在测试第 {i} 组 · {title}")
        folders = ["source", "mods"]
        if req.get("opponent"):
            folders.append("opponent")
        for name in folders:
            shutil.copytree(parent / name, job / name)
        dump(job / "request.json", req)
        chronicle.write_notes(job, {"title": label, "tags": notes["tags"], "notes": notes["notes"]})
        trials(job, req, hashes, source)


def run(request_path, output):
    req = json.loads(load(request_path))
    job, hashes, source = stage_request(req, output)
    trials(job, req, hashes, source)


def trials(job, req, digests, source):
    count = 1 if req["mode"] == "prebattle" else int(req["count"])
    rows = []
    failures = []
    seeds = set()
    signature = None

    def trial(number):
        path = job / f"attempt-{number:03d}.log"
        with path.open("wb") as handle:
            process = subprocess.run([sys.executable, "-B", "-u", "-m", "dom6arena.desktop_backend", "worker", str(job), str(number)],
                                     stdout=handle, stderr=subprocess.STDOUT, timeout=300)
        if process.returncode:
            raise RuntimeError("\n".join(load(path).splitlines()[-9:]))
        return json.loads(load(job / "work" / f"{job.name}_{number:03d}" / "result.json"))

    limit = min(4, count)
    with ThreadPoolExecutor(max_workers=limit) as pool:
        pending = {}
        attempt = 0
        while len(rows) < count:
            while len(pending) < min(limit, count - len(rows)):
                attempt += 1
                pending[pool.submit(trial, attempt)] = attempt
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for work in done:
                number = pending.pop(work)
                try:
                    row = work.result()
                    if "seed" in row:
                        if row["seed"] in seeds:
                            raise ValueError("本批回放种子重复")
                        composition = {n: (s["starting_units"], s["starting_commanders"]) for n, s in row["sides"].items()}
                        if signature is not None and composition != signature:
                            raise ValueError("回放起始阵容和本批其它场次不一致")
                        signature = composition
                        seeds.add(row["seed"])
                except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
                    failures.append({"attempt": number, "error": str(error)})
                    emit(message=f"试跑 {number} 校验失败，准备补跑", error=str(error))
                    reason = str(error)
                    retryable = any(marker in reason for marker in
                                    ("unit2com inconsistency", "was not reached by the com chain",
                                     "种子重复", "起始阵容", "host failed", "名单与编队"))
                    if not retryable or len(failures) >= 12:
                        raise RuntimeError(f"生成失败，详见 {job}：\n{error}") from error
                    continue
                publish(job, row, req["mode"] == "auto" and req.get("compress") is True)
                row["attempt"] = number
                rows.append(row)
                for index, entry in enumerate(sorted(rows, key=lambda entry: entry["attempt"]), 1):
                    entry["battle"] = index
                ordered = sorted(rows, key=lambda r: r["attempt"])
                summary = {}
                if req["mode"] == "auto":
                    summary = {
                        "wins": dict(Counter(entry["winner"] for entry in ordered)),
                        "average_losses": {
                            nation: {
                                field: round(sum(entry["sides"][str(nation)][field] for entry in ordered) / len(ordered), 2)
                                for field in ("lost_units", "lost_commanders", "gold_loss", "unpriced_losses")
                            }
                            for nation in (row["player"], row["enemy"])
                        },
                    }
                dump(job / "batch_results.json", {"settings": req, "source_hashes": digests, "summary": summary,
                                                 "failures": failures, "battles": {source: ordered}})
                emit(message=f"已通过 {len(rows)} / {count} 场", result=row, summary=summary)
    emit(message="已完成", done=True, job=str(job))


def open_save(job, name, engine=None):
    if engine is None:
        engine = Path(json.loads(load(job / "request.json"))["engine"])
    viewer = Path(tempfile.mkdtemp(prefix="dom6-view-"))
    run = viewer / "run"
    run.mkdir()
    chronicle.copy_replay(job, name, viewer)
    shutil.copytree(job / "mods", viewer / "mods")
    with (run / "launch.log").open("wb") as log:
        process = subprocess.Popen(
            [str(engine), "--window", "--nosteam", "--nocredits",
             "--dbgfile", "-d", name], cwd=run, env=native_environment(viewer, engine),
            start_new_session=True, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        )
    log_path = run / "log.txt"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise ValueError(f"游戏启动失败，详见 {run}")
        if log_path.is_file() and f"playturn: {name}" in load(log_path):
            return
        time.sleep(.3)
    raise ValueError(f"游戏没有确认载入，详见 {run}")



def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("inspect", "preview", "run", "worker", "open", "plan", "series"))
    parser.add_argument("path", type=Path)
    parser.add_argument("other", nargs="?")
    parser.add_argument("--engine", type=Path)
    args = parser.parse_args()
    if args.action == "inspect":
        with contextlib.redirect_stdout(sys.stderr):
            result = inspect(args.path)
        emit(**result)
    elif args.action == "preview":
        from .deployment import preview
        with contextlib.redirect_stdout(sys.stderr):
            result = preview(args.path, json.load(sys.stdin))
        emit(**result)
    elif args.action == "run":
        run(args.path, Path(args.other).resolve())
    elif args.action == "plan":
        with contextlib.redirect_stdout(sys.stderr):
            result = save_plan(json.load(sys.stdin), args.path)
        emit(**result)
    elif args.action == "series":
        series(json.loads(load(args.path)), Path(args.other).resolve())
    elif args.action == "worker":
        worker(args.path, int(args.other))
    else:
        open_save(args.path, args.other, args.engine)


if __name__ == "__main__":
    main()
