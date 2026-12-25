"""Host an isolated copy of a playable plan without rebuilding its world."""
from __future__ import annotations

import struct

from .. import arena_maps, chronicle, config, lineage, moddata, plans, plan_runs, prebattle_orders, savecrc, trn_parse
from ..arena import arena_mods, army_writer, commander_io, god_records
from ..turn_sources import checked_orders, previous_arena_orders


def _clear_empty_slots(raw, table, provinces):
    """Old arena builds left some live, type-zero independent slots behind."""
    base, stride, count = table
    empty = set()
    for i in range(count):
        off = base + i * stride
        if (struct.unpack_from("<H", raw, off + 32)[0] == 0
                and struct.unpack_from("<H", raw, off + 36)[0] in provinces
                and struct.unpack_from("<H", raw, off + 64)[0] == 0
                and struct.unpack_from("<i", raw, off + 66)[0] == -1):
            army_writer._free_unit_slot(raw, off, stride)
            empty.add(i + 1)
    if empty:
        army_writer.scrub_commanders(raw, *table, empty, set())
    return len(empty)


def _orders(path, ids, target):
    """Let the engine apply the whole .2h, including scripts and inventories.
    Only the strategic mission of a participating commander is superseded.
    """
    turn = path.read_bytes()
    orders, stale, _ = checked_orders(path, turn, [])
    if stale:
        if not previous_arena_orders(turn, path.with_suffix(".2h").read_bytes()):
            raise ValueError(f"{path.stem}.2h 已过期，无法原局结算")
    if not orders:
        orders = prebattle_orders.build(turn, path.parent.name)
        path.with_suffix(".2h").write_bytes(orders)
    offsets = commander_io.commander_offsets(orders, trn_parse.national_unit_offsets(orders), len(orders))
    if offsets is None:
        raise ValueError(f"无法读取 {path.stem}.2h 的指挥官命令，请在游戏中重新保存")
    buf = bytearray(orders)
    scripts = {}
    for uid in ids & offsets.keys():
        record = commander_io.commander_at(orders, *offsets[uid])
        tail = record["end"] - commander_io.COM_TAIL
        buf[tail + commander_io.T_ORDER] = 0
        struct.pack_into("<I", buf, tail + commander_io.T_PROV, target)
        scripts[uid] = struct.unpack_from("<5H", buf, tail + commander_io.T_SPELL_SCRIPTS)
    if buf != orders:
        path.with_suffix(".2h").write_bytes(savecrc.fix(bytes(buf)))
    return scripts


def prepare(job, request, name, progress):
    if request["mode"] != "auto" or request.get("opponent"):
        raise ValueError("原局测试需要一份完整的战术方案")
    world = request["arena_world"]
    game = world["game"]
    if not lineage.TRIAL.fullmatch(game):
        raise ValueError("无效的原局地图编号")
    progress("正在展开原局副本 · 保留方案存档和游戏内命令")
    save = config.save_dir(name)
    plans.unpack_world(chronicle.checked(job, "world.zip"), save)
    if plans.fingerprint(save) != world["hash"]:
        raise ValueError("原局快照校验失败，请从方案重新开始")
    maps = config.maps_dir() / game
    plans.copy_files(chronicle.checked(job, "world_maps", game), maps)
    arena_maps.expand(maps)
    mods = arena_mods.resolve_mods(request["mods"])
    commander_io.set_item_limit(mods)
    item_names = moddata.apply(mods, arena_mods.installed_mods())

    turn, views = plans.view_files(save)
    if turn != world["turn"]:
        raise ValueError("方案世界和所选回合不一致")
    attacker = request["attacker"]
    defender = "player" if attacker == "enemy" else "enemy"
    positions = world["deployment"]
    target = positions[defender]["province"]
    field = dict(province=target, defender=request[defender]["nation"])
    raw = bytearray((save / "ftherlnd").read_bytes())
    table = god_records.ftherlnd_unit_table(raw)
    if not table:
        raise ValueError("无法读取方案的世界单位表")
    cleared = _clear_empty_slots(raw, table, {positions[k]["province"] for k in chronicle.SIDES})
    if cleared:
        progress(f"本次副本已清除旧版生成的 {cleared} 个空占位")
    result = dict(mods=mods, item_names=item_names, tracked={}, manual_units={}, placeholder_gods={},
                  present_gods={}, standby_nation=world.get("standby"), scripts={}, expected={})
    for side in chronicle.SIDES:
        placement = positions[side]
        nation, province = request[side]["nation"], placement["province"]
        result[side + "_nation"] = nation
        result[side + "_province"] = province
        result["placeholder_gods"][nation] = placement.get("placeholder")
        result["tracked"][side] = {(p, i): uid for p, i, uid in placement.get("tracked", [])}
        units = {uid: kind for uid, _, kind in plan_runs.province_units(raw, nation, province)}
        if not units or not set(placement["manual"]).issubset(units):
            raise ValueError(f"国家 {nation} 的出阵部队与原局不符，请刷新方案")
        if placement.get("placeholder") in units:
            raise ValueError("测试局预留的神已移动到交战省份，请在游戏中将其移出或改用重建测试")
        result["manual_units"][nation] = set(units)
        # The original pretender may have left the province in a later turn.
        # All present units (including any actual god) are already selected.
        result["present_gods"][nation] = None
        result["expected"][nation] = units
        if nation == 0:
            result["independents"] = units
        else:
            result["scripts"].update(_orders(views[nation], set(units), target))
        for uid in units:
            com = army_writer.find_com(raw, *table, uid)
            if com:
                tail = com[2] + commander_io.COM_BODY - commander_io.COM_TAIL
                raw[tail + commander_io.T_ORDER] = 0
                struct.pack_into("<I", raw, tail + commander_io.T_PROV, target)
    (save / "ftherlnd").write_bytes(raw)
    return result, field
