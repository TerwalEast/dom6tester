"""Translate a writable plan's current game into normal player/army selections."""
from __future__ import annotations

import hashlib
import shutil
import struct

from . import battlefield, chronicle, desktop_map, lineage, plans, research, roster, scenario, tracking, trn_parse
from .arena import army_sources, army_writer, commander_io, god_records, independent
from .turn_sources import checked_orders


def province_units(raw, nation, province):
    """Return only occupied world slots, including mounts for replay checks."""
    base, stride, count = god_records.ftherlnd_unit_table(raw)
    for uid in range(1, count + 1):
        off = base + (uid - 1) * stride
        kind = struct.unpack_from("<H", raw, off + 32)[0]
        if (not kind or struct.unpack_from("<H", raw, off + 36)[0] != province
                or struct.unpack_from("<H", raw, off + 64)[0] != nation):
            continue
        yield uid, off, kind


def independent_army(save, province):
    raw = (save / "ftherlnd").read_bytes()
    table = god_records.ftherlnd_unit_table(raw)
    units, uids, squads, troops = [], {}, {}, []
    for uid, off, kind in province_units(raw, 0, province):
        if struct.unpack_from("<i", raw, off + 81)[0] > 0:
            continue
        com = army_writer.find_com(raw, *table, uid)
        if not com:
            troops.append((uid, kind, struct.unpack_from("<I", raw, off + 28)[0]))
            continue
        i = uids[uid] = len(units)
        for j, squad in enumerate(com[4]):
            if squad != 0xffffffff:
                squads[squad] = i, j
        name = com[3].encode("latin1").decode("utf-8", errors="replace")
        gear = [item for item in commander_io.items_of(com[5]) if 0 < item < 65535]
        units.append([kind, None, None, name, gear])
    leaders = len(units)
    for uid, kind, squad in troops:
        uids[uid] = len(units)
        leader, slot = squads.get(squad, (-1, None))
        units.append([kind, leader, slot, "", []])
    if not units:
        return None, {}
    pick = dict(kind="scout", copy="scout", nation=0, province=province, phase="before",
                title=f"方案独立军 · {len(units)} 单位", formation=dict(
                    version=1, base="plan", extra="none", units=units))
    ids = [member.identity() for member in independent.members(pick)]
    pick["selection"] = dict(key=roster.fingerprint(ids), ids=list(range(len(units))),
                             total=len(units), commanders=leaders)
    return pick, uids


def _army(side, meta, views, save):
    spec = meta["settings"][side]
    nation = spec["nation"]
    deploy = meta["world"]["deployment"].get(side, {})
    sea = desktop_map.battle_mask(meta["settings"]["terrain"]) & scenario.SEA
    province = deploy.get("province", (5 if sea else 4) if side == "player" else (6 if sea else 3))
    if nation == 0:
        return independent_army(save, province)
    if nation not in views:
        return None, {}
    path = views[nation]
    raw = path.read_bytes()
    rows = army_sources.own_candidates(raw, province, nation)
    ids = [(r["type"], r["uid"]) for r in rows]
    indices = [i for i,r in enumerate(rows) if r["uid"] != deploy.get("placeholder")]
    if not indices:
        return None, {}
    _, stale, order_hash = checked_orders(path, raw, [])
    if stale:
        raise ValueError(f"{path.stem}.2h 与当前回合不符，请先在游戏里保存命令")
    key = roster.fingerprint(ids)
    leaders = commander_io.commander_offsets(raw, trn_parse.national_unit_offsets(raw), len(raw)) or {}
    selection = dict(key=key, ids=indices, total=len(ids),
                     commanders=sum(rows[i]["uid"] in leaders for i in indices))
    pick = dict(kind="own", copy="own", province=province, nation=nation, trn=path.name,
                turn_hash=hashlib.sha256(raw).hexdigest(), order_hash=order_hash, phase="before",
                title=f"方案部队 · {len(indices)} 单位", selection=selection)
    return pick, {rows[i]["uid"]: i for i in indices}


def current(folder, data, *, roster_ids=None):
    save = plans.save_folder(folder, data)
    turn, views = plans.view_files(save)
    req = data["settings"]
    levels = research.read_levels(save)
    result = dict(terrain=req["terrain"], attacker=req["attacker"],
                  conditions=req.get("conditions", {}), tracks=[])
    for side in chronicle.SIDES:
        spec = req[side]
        nation = spec["nation"]
        pick, uids = _army(side, data, views, save)
        if roster_ids is not None:
            roster_ids[side] = {i: uid for uid, i in uids.items()}
        tech = {k: levels[nation][name] for k, name in research.ALIASES.items()} if nation in levels else {}
        # The units in the plan already have their inherited state applied.
        # Future edits (e.g. HP and XP granted by Debug) should survive rebuilding.
        result[side] = dict(nation=nation, picks=[pick] if pick else [], research=tech,
                            inherit=dict(xp=True, health=True, hero=True))
        if pick and pick.get("selection") and uids:
            refs = data["world"]["deployment"].get(side, {}).get("tracked", [])
            refs = {(p, i): uids[uid] for p, i, uid in refs if uid in uids}
            for group in req.get("tracks", []):
                if group["side"] != side:
                    continue
                marked = sorted({refs[s["province"],i] for s in group["sources"] for i in s["ids"]
                                 if (s["province"], i) in refs})
                if marked:
                    src = dict(province=pick["province"], ids=marked, key=pick["selection"]["key"])
                    result["tracks"].append(dict(group, sources=[src]))
    if turn != data["world"]["initial_turn"]:
        defender = "enemy" if req["attacker"] == "player" else "player"
        if result[defender]["picks"]:
            place = result[defender]["picks"][0]["province"]
            raw = (save / "ftherlnd").read_bytes()
            try:
                body, _ = battlefield._land(raw, place, req[defender]["nation"])
                field = battlefield._read(raw, body, req["player"]["nation"], req["enemy"]["nation"])
                result["conditions"] = battlefield.validate(field)
            except (ValueError, TypeError):
                result["conditions"] = {}
    return result


def selected_view(output, entry, name):
    with plans.LOCK:
        folder = plans.directory(output, entry)
        plans.require_idle(folder)
        data = plans.record(folder)
        plans.update_world(folder, data)
        world = data["world"]
        if name not in world["files"]:
            raise ValueError("该方案内没有此国家的回合")
        pick = plans.overview(folder, data, detail=True)
        pick.update(hash=world["hash"], config=current(folder, data))
        return plans.checked(plans.save_folder(folder, data), name), pick


def request(output, entry, engine, count):
    folder = plans.directory(output, entry)
    data = plans.record(folder)
    name = data["world"]["files"][0]
    path, plan = selected_view(output, entry, name)
    req = plan["config"]
    if not all(req[k]["picks"] for k in chronicle.SIDES):
        raise ValueError("方案里有部队已离开出战省，请载入方案确认参战名单")
    req.update(turn=str(path), engine=str(engine), mode="auto", count=count,
               nation_names=data["settings"].get("nation_names", {}),
               plan_sources={"player":dict(id=entry, hash=plan["hash"])})
    return req


def _verify_original(req, current):
    """Closing over the complete world leaves no room for a second roster."""
    issues = []
    if req["terrain"] != current["terrain"] or req["attacker"] != current["attacker"]:
        issues.append("地形或攻守")
    if req.get("conditions", {}) != current.get("conditions", {}):
        issues.append("战场设置")
    for side, label in (("player", "我方"), ("enemy", "敌方")):
        spec, expected = req[side], current[side]
        if not expected["picks"] or len(spec["picks"]) != 1:
            issues.append(label + "参战省份")
            continue
        pick, original = spec["picks"][0], expected["picks"][0]
        fields = ("kind", "nation", "trn", "province", "formation", "turn_hash", "order_hash")
        if (spec["nation"] != expected["nation"] or any(pick.get(k) != original.get(k) for k in fields)
                or any((pick.get("selection") or {}).get(k) != original["selection"].get(k) for k in ("key", "ids"))):
            issues.append(label + "名单")
        if spec.get("research", {}) != expected["research"]:
            issues.append(label + "科研")
        if spec["nation"] and not all(spec.get("inherit", {}).get(k, True) for k in expected["inherit"]):
            issues.append(label + "继承设置")
    if issues:
        raise ValueError("原局测试要求保持方案中的" + "、".join(issues) + "。请刷新方案或关闭原局测试。")


def _original_world(req, folder, data):
    indices = {}
    cfg = current(folder, data, roster_ids=indices)
    _verify_original(req, cfg)
    world = data["world"]
    deployment = world.setdefault("deployment", {})
    refs = tracking.marked(req)
    for side in chronicle.SIDES:
        pivot = deployment.setdefault(side, {})
        province = pivot["province"] = cfg[side]["picks"][0]["province"]
        marked = refs.get((side, province), {}).get("ids", ())
        if any(i not in indices[side] for i in marked):
            raise ValueError("关键单位名单已变化，请刷新方案再测试")
        pivot["tracked"] = [[province, i, indices[side][i]] for i in marked]
        pivot["manual"] = list(indices[side].values())
    return world


def copy_original(source, target, world, *, version=None):
    game = world.get("game", "")
    if not lineage.TRIAL.fullmatch(game):
        raise ValueError("方案的世界编号无效")
    archive = version or chronicle.checked(source, "world.zip")
    maps = "maps" if version else "world_maps"
    plans.copy_files(chronicle.checked(source, maps, game), target / "world_maps" / game)
    shutil.copyfile(archive, target / "world.zip")


def bind(req, output, job, turn, other):
    """Capture only server-resolved plan sources, and keep both sides' ancestry."""
    links = {}
    for side, src in req.pop("plan_sources", {}).items():
        folder = plans.directory(output, src["id"])
        data = plans.record(folder)
        path = turn if side == "player" else other
        if path.parent != plans.save_folder(folder, data).resolve():
            raise ValueError("方案与读取的回合来源不一致")
        if req.get("original"):
            if side != "player" or other != turn or req["mode"] != "auto":
                raise ValueError("原局结算仅限同一份方案中的双方")
            req["arena_world"] = _original_world(req, folder, data)
        revision = plans.freeze(folder, data, src["hash"])
        link = dict(id=src["id"], revision=revision["number"], title=chronicle.notes_for(folder)["title"],
                    turn=revision["turn"], hash=revision["hash"])
        links[side] = link
        if side == "player":
            req.update(parent=src["id"], parent_revision=link["revision"],
                       origin_turn=data["settings"].get("origin_turn", data["settings"].get("source_turn")),
                       lineage=data["settings"]["lineage"])
            if req.get("original"):
                copy_original(folder, job, data["world"], version=plans.version_file(folder, link["revision"]))
        elif req.get("opponent"):
            req["opponent"].update(game=link["title"], source_turn=link["turn"])
    if req.get("original") and "player" not in links:
        raise ValueError("请先载入一份可编辑的战术方案")
    if links:
        req["plan_links"] = links
