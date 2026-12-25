"""Read-only preview of the source deployment orders used by the desktop builder."""
from collections import Counter, defaultdict
import hashlib
import struct

from .arena import army_sources, battle_reports, commander_io, god_records, independent
from . import gamedata, inspector, moddata, roster, trn_parse, veterans


# Role keys match the unit traits. The wearable effects were checked against
# flags in the local item table (the Inspector export omits those flags).
CIRCLE_SPELLS = {1263: "commaster", 1264: "comslave", 1381: "sabbathmaster",
                 1382: "sabbathslave", 284: "chorusmaster", 285: "chorusslave"}
CIRCLE_ITEMS = {96: "sabbathmaster", 224: "commaster", 367: "commaster",
                368: "comslave", 398: "sabbathslave"}


def circle_roles(kind, script, kit):
    """One entry per planned role, even for repeated spells or overlapping sources."""
    roles = {}
    template = gamedata.units().get(kind)
    if template:
        for role in sorted(template.circle_traits):
            roles[role] = ["trait"]
    if kit and any(path != "H" for path in kit["paths"]):
        for item in kit["items"]:
            role = CIRCLE_ITEMS.get(item["id"])
            # An item whose type was cleared is a mod override or unknown.
            if role and item["type"]:
                sources = roles.setdefault(role, [])
                if "item" not in sources:
                    sources.append("item")
    for spell in dict.fromkeys(script):
        if spell in CIRCLE_SPELLS:
            roles.setdefault(CIRCLE_SPELLS[spell], []).append("script")
    return roles


def unit_name(kind):
    unit = gamedata.units().get(kind)
    return unit.name if unit else f"单位 {kind}"


def _display_name(name):
    # Save writers keep one character per byte. Decode personal names
    # only for display so renamed commanders remain searchable.
    try:
        return name.encode("latin1").decode("utf-8")
    except UnicodeError:
        return name


def placements(records, unknown, province, attacking, pretenders=(), chosen=None):
    """Keep original roster ids when filtering or grouping overlapping markers."""
    squads = defaultdict(list)
    commanders = []
    if chosen is None:
        chosen = range(len(records))
    for i in chosen:
        kind, com, squad = records[i]
        if com:
            commanders.append((i, kind, com))
        elif squad is None:
            unknown += 1
        else:
            squads[squad].append(i)

    marks = []
    held = 0
    for leader, kind, com in commanders:
        tail = com["tail"]
        name = _display_name(com["name"])
        # Five signed x bytes, then five y bytes, in the original squad slot order.
        # The commander's personal x/y follow the four five-byte squad arrays.
        x, y = struct.unpack_from("bb", tail, commander_io.T_SQUAD_LAYOUT + 20)
        groups = []
        for slot, squad in enumerate(com["slots"]):
            if squad == 0xffffffff or squad not in squads:
                continue
            ids = squads.pop(squad)
            troops = Counter(records[i][0] for i in ids)
            names = Counter()
            for unit_id, n in troops.items():
                names[unit_name(unit_id)] += n
            groups.append(dict(kind="squad", slot=slot, name=name, province=province,
                               leader=leader, ids=ids,
                               x=struct.unpack_from("b", tail, 152 + slot)[0],
                               y=struct.unpack_from("b", tail, 157 + slot)[0],
                               count=sum(troops.values()), units=dict(names), leader_type=kind,
                               types=[[k, unit_name(k), n] for k, n in troops.items()]))
        stays = not groups and attacking and leader not in pretenders
        if stays:
            held += 1
        marks.append(dict(kind="commander", name=name, province=province,
                          leader=leader, ids=[leader],
                          x=x, y=y, count=1, held=stays, units={unit_name(kind): 1},
                          leader_type=kind, types=[[kind, unit_name(kind), 1]]))
        marks.extend(groups)
    unattached = sum(map(len, squads.values()))
    return dict(marks=marks, unknown=unknown, held=held + (unattached if attacking else 0),
                unplaced=0 if attacking else unattached)


def loadout(tail, item_names):
    """Read the same commander snapshot used for deployment without changing it."""
    carried = Counter(n for n in commander_io.items_of(tail) if n not in (0, 0xffff))
    items = []
    for number, count in carried.items():
        name, kind = inspector.items().get(number, ("", ""))
        if number in item_names:
            name, kind = item_names[number], ""
        items.append(dict(id=number, count=count, name=name or f"物品 #{number}", type=kind))
    paths = {p: tail[commander_io.T_PATHS + i] for i, p in enumerate(commander_io.PATH_LETTERS)
             if tail[commander_io.T_PATHS + i]}
    gems = {p: tail[commander_io.T_GEMS + i] for i, p in enumerate(commander_io.PATH_LETTERS[:-1])
            if tail[commander_io.T_GEMS + i]}
    return dict(items=items, gems=gems, paths=paths)


def turn_order(com, province):
    """Read a strategic order from the matching .2h, never a turn-start fallback."""
    if not com or not com.get("from_orders"):
        return None
    tail = com["tail"]
    code = tail[commander_io.T_ORDER]
    order = {"code": code}
    # 6.40 reuses this argument for spells, items, etc. It may also retain
    # a previous destination after a switch to a stationary order.
    if code in (1, 2, 46):  # Move, Hide/Sneak, Move and Patrol
        target = struct.unpack_from("<i", tail, commander_io.T_PROV)[0]
        if 0 < target <= trn_parse.province_max() and (code != 2 or target != province):
            order["destination"] = target
    return order


def describe(rows, identities, scout=False, item_names=None, *, scout_leaders=None, from_report=False):
    """Attach source-local leader/slot keys without exposing binary records."""
    scout_leaders = scout_leaders or {}
    owners = {}
    for i, (_, com, _) in enumerate(rows):
        if com:
            for slot, squad in enumerate(com["slots"], 1):
                if squad != 0xffffffff:
                    owners.setdefault(squad, (i, slot))
    units = []
    standard = {}
    traits = inspector.unit_traits()
    for i, ((kind, com, squad), (_, uid)) in enumerate(zip(rows, identities, strict=True)):
        # A battle already split commander and troop counts, even for
        # anonymous casualties. Only unidentified sightings need a type guess.
        guess = scout or (uid is None and not from_report)
        commander = bool(com) or i in scout_leaders or (
            guess and army_sources.unit_role(kind) in ("cmdr", "pretender"))
        leader, slot = owners.get(squad, (None, None)) if not commander else (None, None)
        unit = dict(id=i, uid=uid, type=kind, unit=unit_name(kind), commander=commander,
                    name=_display_name(com["name"] if com else scout_leaders.get(i, "")), spells=None,
                    leader=leader, slot=slot, script=[])
        if com and not com.get("estimated"):
            tail = com["tail"]
            orders = struct.unpack_from("<5h", tail, commander_io.T_SPELL_SCRIPTS)
            script = [spell for spell in orders if 0 < spell < commander_io.T_SPELL_SLOT_MAX]
            stance = tail[commander_io.T_STANCE]
            # A zero in an action slot means Cast. Only -1 is blank. A troop
            # or incomplete report has no personal orders and cannot be cleared.
            unit.update(orders=orders, stance=stance, target=tail[commander_io.T_STANCE + 1],
                        idle=stance == 0 and all(action == -1 for action in orders),
                        script=script, spells=len(script), loadout=loadout(tail, item_names or {}))
        elif not commander and kind in traits:
            entry = traits[kind]
            if entry["gear"] and entry["name"] == unit["unit"]:
                standard[kind] = entry["gear"]
        roles = circle_roles(kind, unit["script"], unit.get("loadout"))
        if roles:
            unit["roles"] = roles
        units.append(unit)
    leading = {unit["leader"] for unit in units if unit["leader"] is not None}
    for unit in units:
        unit["formed"] = unit["leader"] is not None or unit["id"] in leading
    carried = {item["id"] for u in units if "loadout" in u
               for item in u["loadout"]["items"] if item["type"]}
    notes = inspector.item_descriptions() if carried else {}
    return dict(units=units, standard=standard, key=roster.fingerprint(identities),
                itemNotes={n: notes[n] for n in carried if notes.get(n)})


def _independent_preview(pick, item_names, roster_only):
    """Use the writer's exact leader order, troop roles and item slots."""
    units = independent.members(pick)
    records = []
    for member in units:
        if member.leader is None:
            com = dict(name=member.name, tail=independent.commander_tail(member.kind, member.gear),
                       slots=[0xffffffff] * 5)
            records.append((member.kind, com, None))
        elif member.leader == -1:
            records.append((member.kind, None, None))
        else:
            squad = member.leader * 5 + member.slot + 1
            records[member.leader][1]["slots"][member.slot] = squad
            records.append((member.kind, None, squad))
    result = describe(records, [(u.kind, None) for u in units], item_names=item_names, from_report=True)
    result["key"] = roster.fingerprint([u.identity() for u in units])
    if not roster_only:
        chosen = independent.selected(pick, units)
        result.update(placements(records, 0, pick["province"], False, chosen=chosen))
    return dict(province=pick["province"], **result)


def preview(turn, query, engine=None):
    from .turn_sources import source_mods, selected_turns, checked_orders
    raw = turn.read_bytes()
    if hashlib.sha256(raw).hexdigest() != query["hash"]:
        raise ValueError("回合文件已更新，请重新读取存档")
    trn_parse.set_map_provinces(p for first, last in query["planes"] for p in range(first, last + 1))
    mods = source_mods(raw, turn.parent.parent.parent, engine)
    names = [path.name for path in mods]
    installed = {path.name: [path] for path in mods}
    item_names = moddata.apply(names, installed)
    commander_io.set_item_limit(names, installed)
    picks = query["player"] + query["enemy"]
    views = selected_turns(turn, raw, picks)
    commands = {}
    result = {"stale_orders": False}
    for side in ("player", "enemy"):
        sources = []
        for pick in query[side]:
            province, nation = pick["province"], pick["nation"]
            if "formation" in pick:
                sources.append(_independent_preview(pick, item_names, query.get("roster")))
                continue
            path, raw, _, _ = views[pick.get("trn", turn.name)]
            god = None
            records = []
            identities = []
            states = []
            mercenaries = set()
            scout_leaders = {}
            battle_loadouts = set()
            if pick["kind"] == "scout":
                identities = army_sources.scout_candidates(raw, province, nation, leaders=scout_leaders)
                records = [(kind, None, None) for kind, uid in identities]
            elif pick["kind"] == "own":
                if path not in commands:
                    orders, stale, digest = checked_orders(path, raw, picks)
                    result["stale_orders"] |= stale
                    commands[path] = (orders, army_sources.order_squads(orders), digest)
                orders, current_squads, digest = commands[path]
                god = army_sources.current_god(raw, nation)
                design = god_records.design_for_or_none(raw, nation) if god else None
                for r in army_sources.own_candidates(raw, province, nation):
                    if r["origin"] == trn_parse.MERCENARY_ORIGIN:
                        mercenaries.add(r["uid"])
                    states.append(veterans.read(raw, r["pos"] + 4))
                    identities.append((r["type"], r["uid"]))
                    squad = current_squads.get(r["uid"], struct.unpack_from("<I", raw, r["pos"] + 32)[0])
                    name = design["god"] if design and god == r["uid"] else ""
                    com = commander_io.source_com(orders, raw, r["uid"], god_name=name)
                    records.append((r["type"], com, squad))
            elif pick["kind"] == "battle":
                entry = {**pick, "timing": pick["phase"]}
                entry.pop("selection", None)
                entry.pop("_report_raw", None)
                _, report = battle_reports.selected_report(raw, entry)
                if report["seed"] != pick["seed"] or report[pick["copy"]] != nation:
                    raise ValueError("战报已变更，请重新选择部队")
                kinds, details = battle_reports.report_details(raw, [entry], "own" if side == "player" else "enemy")
                snaps = battle_reports.selected_snapshots(raw, entry)
                for kind, r in zip(kinds, details, strict=True):
                    states.append((r or {}).get("veteran"))
                    identities.append(battle_reports.roster_identity(kind, r))
                    if not r:
                        records.append((kind, None, None))
                        continue
                    com = r.get("com")
                    if com and not com.get("from_turn"):
                        battle_loadouts.add(len(records))
                    squad = r.get("report_squad")
                    if squad is None and r["pos"] is not None:
                        squad = struct.unpack_from("<I", raw, r["pos"] + 32)[0]
                    if squad is None:
                        squad = snaps.get(r["uid"], {}).get("squad")
                    records.append((kind, com, squad))
            else:
                raise ValueError("未知的部队来源")
            if pick["kind"] == "own":
                gods = {i for i, (_, uid) in enumerate(identities) if uid == god}
            elif pick["kind"] == "battle":
                gods = {i for i, row in enumerate(details) if row and row.get("pretender")}
            else:
                chassis = gamedata.pretenders().get(nation, set())
                gods = {i for i, (kind, _) in enumerate(identities) if kind in chassis}
            if gods:
                if pick["kind"] != "own":
                    design = god_records.design_for_or_none(raw, nation)
                for i in gods:
                    kind, com, squad = records[i]
                    if com and design and design["god"]:
                        records[i] = (kind, dict(com, name=design["god"]), squad)
            # The map and the roster editor must refer to the same snapshot,
            # including unplaced units that have no point on the map.
            source = describe(records, identities, pick["kind"] == "scout", item_names,
                              scout_leaders=scout_leaders, from_report=pick["kind"] == "battle")
            if pick["kind"] == "own":
                source["order_hash"] = digest
            for i, unit in enumerate(source["units"]):
                com = records[i][1]
                if unit["uid"] in mercenaries:
                    unit["mercenary"] = True
                unit["state"] = veterans.describe(states[i] if states else None, com)
                if pick["kind"] == "own" and (order := turn_order(com, province)):
                    unit["turn_order"] = order
                if pick["kind"] == "battle" and "loadout" in unit:
                    unit["loadout"]["source"] = "battle" if i in battle_loadouts else "turn"
            for i in gods:
                source["units"][i].update(pretender=True, commander=True)
            if not query.get("roster"):
                chosen = roster.selected(pick, identities)
                automatic = side == query["attacker"] and pick.get("selection") is None
                if pick["kind"] == "scout":
                    source.update(scout=True, marks=[], count=len(chosen))
                else:
                    source.update(placements(records, 0, province, automatic, gods, chosen))
            sources.append(dict(province=province, **source))
        result[side] = sources
    return result
