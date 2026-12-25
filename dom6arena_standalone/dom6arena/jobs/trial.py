"""Build and execute a single trial in an isolated worker."""
from __future__ import annotations

import gzip
import json
import shutil
import struct
import time

from ..arena import army_writer, battle_reports, builder, commander_io, god_records, independent, map_setup
from .. import battlelog, config, research, runner, savecrc, scenario, trn_parse
from .. import battle_costs, battle_details, battlefield, desktop_map, tracking
from .. import combat_journal, plans, platforms, prebattle_orders, veterans
from ..platform_paths import engine_file
from .files import dump, load
from .progress import TrialProgress


EMPTY = 0xFFFFFFFF


def arena_parameters(request, game, source, mods):
    marked = tracking.marked(request)
    terrain = desktop_map.battle_mask(request["terrain"])
    player, enemy = (int(request[key]["nation"]) for key in ("player", "enemy"))
    if player == enemy:
        raise ValueError("双方需选择不同的国家")
    attacker = request["attacker"]
    start_a = 5 if player in map_setup.SEA_NATIONS else 1
    start_b = 6 if enemy in map_setup.SEA_NATIONS else 2
    place_a, place_b = (5, 6) if terrain & scenario.SEA else (4, 3)
    battlefield = place_b if attacker == "player" else place_a
    settings = {"name": game, "map": "ww21duel", "era": 2,
                "battlefield": {"province": battlefield, "mask": terrain,
                                "defender": enemy if attacker == "player" else player,
                                "owners": {place_a: player, place_b: enemy}}}
    config_data = {"arena": settings, "mods": mods}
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
            options.append(item)
        if not options:
            raise ValueError("双方都需要至少一个部队来源")
        base = next((p for p in options if p["kind"] == "own"),
                    next((p for p in options if p["kind"] == "scout"), options[0]))
        other = request.get("opponent") if key == "enemy" else None
        view = (other or request)["turn_name"]
        config_data[key] = {"save": "Opponent" if other else source.name, "nation": side["nation"],
                            "trn": base.get("trn", view), "battle_trn": view, "start_province": start,
                            "target_province": place,
                            "picks": options}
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
            profiles[key] = research.normalize_levels(side["research"])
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
    base, stride, count = god_records.ftherlnd_unit_table(raw)
    reserves = {}
    for side in ("player", "enemy"):
        nation = prepared[f"{side}_nation"]
        province = prepared[f"{side}_province"]
        expected = sum(len(p["selection"]["ids"]) for p in request[side]["picks"]
                       if p.get("selection") is not None)
        expected += sum(len(independent.members(p)) for p in request[side]["picks"]
                        if "formation" in p and p.get("selection") is None)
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
            com = army_writer.find_com(raw, base, stride, count, uid)
            if not com or struct.unpack_from("<H", raw, offset + 64)[0] != nation:
                raise ValueError(f"无法确认国家 {nation} 的占位神")
            struct.pack_into("<HH", raw, offset + 36, reserve, reserve)
            struct.pack_into("<I", raw, com[2] + commander_io.COM_BODY - commander_io.COM_TAIL
                             + commander_io.T_PROV, reserve)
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
        com = army_writer.find_com(raw, base, stride, count, uid) if commander else None
        tail = com[2] + commander_io.COM_BODY - commander_io.COM_TAIL if com else None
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
                    com = commander_io.checked_trn_com(data, record["uid"]) if match[2] else None
                    veterans.apply(buf, record["pos"] + 4, match[1],
                                   com["end"] - commander_io.COM_TAIL if com else None)
                reserve = reserves.get((record["nation"], record["uid"]))
                if reserve is None:
                    continue
                struct.pack_into("<HH", buf, record["pos"] + 40, reserve, reserve)
                com = commander_io.checked_trn_com(data, record["uid"])
                if com:
                    struct.pack_into("<I", buf, com["end"] - commander_io.COM_TAIL + commander_io.T_PROV, reserve)
            if data != buf:
                turn.write_bytes(savecrc.fix(bytes(buf)))


def deploy(save, nation, origin, destination, placeholder, manual=(), pretender=None, *, progress=None):
    world = save / "ftherlnd"
    raw = bytearray(world.read_bytes())
    base, stride, count = god_records.ftherlnd_unit_table(raw)
    units = {}
    for uid in range(1, count + 1):
        offset = base + (uid - 1) * stride
        if struct.unpack_from("<H", raw, offset + 36)[0] != origin:
            continue
        if struct.unpack_from("<H", raw, offset + 64)[0] == nation:
            units[uid] = (offset, struct.unpack_from("<I", raw, offset + 28)[0],
                          army_writer.find_com(raw, base, stride, count, uid))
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
    # The host gives mounts and extra crew (e.g. elephant spearmen) their
    # own records without squad numbers. Follow every deployed rider, including
    # formed troops and commanders, regardless of record order or selection mode.
    dependents = {}
    for uid, (offset, _, _) in units.items():
        master, = struct.unpack_from("<i", raw, offset + 81)
        if master > 0:
            dependents.setdefault(master, []).append(uid)
    pending = list(moved)
    while pending:
        for uid in dependents.get(pending.pop(), ()):
            if uid not in moved:
                moved.add(uid)
                pending.append(uid)
    if not moved:
        raise ValueError("进攻方没有编队可出战")
    if not leaders:
        raise ValueError("自动进攻需要至少一名指挥官，可从任一参战省份选择未带兵的指挥官")
    for uid in moved:
        offset, _, commander = units[uid]
        struct.pack_into("<H", raw, offset + 36, destination)
        if commander:
            tail = commander[2] + commander_io.COM_BODY - commander_io.COM_TAIL
            struct.pack_into("<I", raw, tail + commander_io.T_PROV, destination)
    world.write_bytes(raw)
    if progress:
        # The replay validator needs every UID, while the roster counts a
        # rider, mount and crew as one selection.
        linked = sum(uid in moved for group in dependents.values() for uid in group)
        extra = f" · 另有坐骑及乘员 {linked}" if linked else ""
        progress(f"进攻方出战 {len(moved) - linked} · 其中指挥官 {len(leaders)}{extra}")
    return moved, len(leaders), len(units) - len(moved)


def read_result(save, log, attacker, defender, province, moved, leader_count, detail_path=None, *,
                request=None, terrain=None, targets=None, item_names=None, independents=None, expected_units=None):
    winner = battlelog.outcome(log, attacker, defender, province)
    reports = {}
    post = {}
    replay = None
    for turn in sorted(save.glob("*.trn")):
        raw = turn.read_bytes()
        if savecrc.fix(raw) != raw:
            raise ValueError(f"{turn.name} 校验失败")
        for report in trn_parse.battle_reports(raw, province):
            if (report["attacker"], report["defender"]) != (attacker, defender):
                continue
            view = research.file_nation(raw)
            if view in reports:
                raise ValueError(f"国家 {view} 的回放中存在重复战报")
            snapshots = battle_reports.scan_vcr_snapshots(
                raw, report["vcr"], report["bcd"], attacker, validate_province=province)
            actual = {uid for uid, unit in snapshots.items() if unit["province"] == province}
            if actual != moved or sum(report["start_commanders"][attacker].values()) != leader_count:
                raise ValueError("回放的进攻名单与编队不一致")
            if expected_units:
                defenders = battle_reports.scan_vcr_snapshots(raw, report["vcr"], report["bcd"], defender)
                for nation, records in ((attacker, snapshots), (defender, defenders)):
                    present = {uid: rec["type"] for uid, rec in records.items() if rec["province"] == province}
                    if not expected_units[nation].items() <= present.items():
                        raise ValueError(f"原局国家 {nation} 的回放缺少出阵单位或兵种改变，请核对方案")
            if 0 in (attacker, defender):
                neutral = (snapshots if attacker == 0 else
                           battle_reports.scan_vcr_snapshots(raw, report["vcr"], report["bcd"], 0))
                roster = {uid: unit["type"] for uid, unit in neutral.items() if unit["province"] == province}
                expected = ({uid: kind for uid, kind in (independents or {}).items() if uid in moved}
                            if attacker == 0 else independents)
                if not expected or roster != expected:
                    raise ValueError(f"独立势力参战名单不符，预期 {len(expected or {})}，回放 {len(roster)}")
            if request is not None:
                report["conditions"] = battlefield.at_battle(
                    raw, report["vcr"], province, defender, request["player"]["nation"],
                    request["enemy"]["nation"], request.get("conditions", {}), terrain=terrain)
            reports[view] = report
            post[view] = battle_costs.current_army(raw)
            if replay is None:
                replay = raw
    if not battlelog.matching_reports(reports, attacker, defender):
        raise ValueError("参战国家的回放缺失或数据不一致")
    report = next(iter(reports.values()))
    if any(r.get("conditions") != report.get("conditions") for r in reports.values()):
        raise ValueError("双方回放中的开战省防、人口类型、神域或天平不一致")
    if 0 in (attacker, defender):
        # A later counterattack can occur in the same province. Match the
        # unique battle by seed and winner, then require its exact VCR views.
        expected = {"province": province, "seed": report["seed"], "winner": winner}
        block = combat_journal.replay_block(log, expected)
        combat_journal.check_host(block.text, expected, attacker, defender)
    opening = battle_costs.starting_army(replay, report)
    analysis = (battle_details.analyze(replay, report, log, province, targets=targets)
                if detail_path is not None else {})
    retreats = battle_costs.retreat_deaths(analysis)
    sides = {}
    losses = {}
    costs = {}
    for nation in (attacker, defender):
        cost = battle_costs.account(report, nation, opening, post.get(nation),
                                    retreats=retreats, item_names=item_names)
        rows = cost.pop("rows")
        costs[nation] = cost
        totals = {}
        for key, group in (("units", rows), ("commanders", [r for r in rows if r["commander"]])):
            totals[f"starting_{key}"] = sum(r["before"] for r in group)
            totals[f"lost_{key}"] = sum(r["lost"] for r in group)
        totals["gold_loss"] = cost["gold"]
        totals["unpriced_losses"] = cost["unpriced"]
        sides[nation] = totals
        losses[nation] = rows
    extra = {}
    if detail_path is not None:
        if targets is not None:
            extra["tracking"] = tracking.after(save, targets, analysis, province)
        battle_details.write(detail_path, {"losses": losses, "costs": costs, **analysis})
    return {"seed": report["seed"], "winner": winner, "province": province, "sides": sides,
            "conditions": report.get("conditions"), **extra}


def worker(job, attempt):
    request = json.loads(load(job / "request.json"))
    settings = battlefield.validate(request.get("conditions", {}))
    name = f"{job.name}_{attempt:03d}"
    work = job / "work" / name
    run_dir = work / "run"
    data = work / "user-data"
    run_dir.mkdir(parents=True)
    engine = engine_file(request["engine"])
    shutil.copytree(job / "mods", data / "mods")
    if not request.get("original"):
        shutil.copytree(job / "source", data / "savedgames" / "Source")
        if request.get("opponent"):
            shutil.copytree(job / "opponent", data / "savedgames" / "Opponent")
    run = config.EngineRun(engine, run_dir, data, work / "builder")
    with config.isolated_run(run):
        _build_trial(request, name, work, run, settings)


def _build_trial(request, name, work, run, settings):
    progress = TrialProgress(work)
    original = request.get("original") is True
    if original:
        from .original import prepare
        prepared, field = prepare(work.parent.parent, request, name, progress)
        stem = request["arena_world"]["game"]
    else:
        values = arena_parameters(request, name, run.data / "savedgames" / "Source", request["mods"])
        prepared = builder.prepare(values, progress=progress)
        field = values["arena"]["battlefield"]
        stem = name
    progress("正在核对参战名单、地形和科研")
    save = config.save_dir(name)
    if not original:
        finish_rosters(save, request, prepared, values)
    generated = config.maps_dir() / stem
    terrain = desktop_map.terrain_anchors(generated / (stem + ".d6m"), generated / (stem + ".map"),
                                         1).get(field["province"])
    if not terrain or desktop_map.terrain_key(terrain.mask) != request["terrain"]:
        raise ValueError("测试地图未应用指定地形")
    conditions = battlefield.prepare(save, field["province"], field["defender"],
                                     prepared["player_nation"], prepared["enemy_nation"],
                                     {} if original else settings, terrain=terrain)
    levels = research.read_levels(save)
    for key in ("player", "enemy"):
        for school, expected in request[key]["research"].items():
            if levels[prepared[f"{key}_nation"]][research.ALIASES.get(school, school)] != expected:
                raise ValueError("战前存档未应用指定科研")
    result = {"game": name, "research": levels, "mode": request["mode"], "conditions": conditions,
              "player": prepared["player_nation"], "enemy": prepared["enemy_nation"],
              "turn": struct.unpack_from("<I", (save / "ftherlnd").read_bytes(), 14)[0]}
    if prepared.get("standby_nation"):
        progress(f"独立势力 {len(prepared['independents'])} 个单位 · 国家 {prepared['standby_nation']} 留在场外")
        result["standby_nation"] = prepared["standby_nation"]
        result["research"] = {n: v for n, v in levels.items() if n != prepared["standby_nation"]}
    if not original and not (work.parent.parent / "world.zip").exists():
        deployment = {
            side: dict(province=prepared[side + "_province"],
                       manual=sorted(prepared["manual_units"][result[side]]),
                       god=prepared["present_gods"].get(result[side]),
                       placeholder=prepared["placeholder_gods"].get(result[side]),
                       tracked=[[p, i, uid] for (p, i), uid in prepared["tracked"][side].items()])
            for side in ("player", "enemy")
        }
        if request["mode"] == "prebattle":
            result["deployment"] = deployment
        else:
            # Keep one *actual* pre-host state per batch. Racing workers can
            # prepare candidates, but only the first validated one is retained.
            key = plans.pack_world(save, work / "world.zip")
            result["opening"] = dict(format=plans.FORMAT, game=name, hash=key, deployment=deployment,
                                     initial_turn=result["turn"], standby=result.get("standby_nation"))
    if request["mode"] == "prebattle":
        progress("正在生成战前命令文件")
        prebattle_orders.ensure_prebattle(save, result)
    else:
        side = request["attacker"]
        other = "enemy" if side == "player" else "player"
        attacker, defender = prepared[f"{side}_nation"], prepared[f"{other}_nation"]
        origin, province = prepared[f"{side}_province"], prepared[f"{other}_province"]
        moved, leader_count, held = deploy(save, attacker, origin, province, prepared["placeholder_gods"][attacker],
                                           prepared["manual_units"][attacker], prepared["present_gods"][attacker],
                                           progress=progress)
        targets = tracking.before(save, prepared) if request.get("tracks") else None
        capture = platforms.require_capture() if request.get("capture") is True else None
        progress(f"正在结算战斗 · {attacker} 进攻 {defender} · 省份 {province}")
        started = time.perf_counter()
        log, _ = runner.host_turn(name, mods=prepared["mods"], capture=capture)
        result["host_seconds"] = round(time.perf_counter() - started, 3)
        if "hostack 1" not in log:
            status = next((s.strip() for s in log.splitlines()
                           if "Game Victory:" in s or "hostack " in s), "无 hostack")
            raise ValueError(f"战斗结算失败（{status[:120]}）")
        if original and "failed reading 2h file" in log:
            for side in ("player", "enemy"):
                nation = request[side]["nation"]
                if (request[side]["picks"][0].get("order_hash")
                        and f"failed reading 2h file from {nation}," in log):
                    raise ValueError(f"游戏未能读取国家 {nation} 的原局命令")
        if not original and research.read_levels(save) != levels:
            raise ValueError("战斗结算后科研等级发生变化")
        hosted_turn = struct.unpack_from("<I", (save / "ftherlnd").read_bytes(), 14)[0]
        if hosted_turn != result["turn"] + 1:
            raise ValueError("自动战斗没有推进到下一回合")
        progress("正在校验引擎日志和独立势力名单" if 0 in (attacker, defender) else "正在校验双方回放")
        result.update(read_result(save, log, attacker, defender, province, moved, leader_count,
                                  work / "battle.json.gz", request=request, terrain=terrain, targets=targets,
                                  item_names=prepared.get("item_names"), independents=prepared.get("independents"),
                                  expected_units=prepared.get("expected")))
        result.update(turn=hosted_turn, held=held)
        if original:
            result.update(world_game=stem, original=True)
            if stem != name:
                generated.rename(config.maps_dir() / name)
        if capture is not None:
            result["combat"] = combat_journal.finish(
                capture, run.cwd, work / "combat.json.gz", log, result, attacker, defender)
        (work / "host.log.gz").write_bytes(gzip.compress(log.encode(), compresslevel=5))
    (save / "lastnation").write_bytes(struct.pack("<I", prepared["player_nation"] or prepared["enemy_nation"]))
    dump(work / "result.json", result)
