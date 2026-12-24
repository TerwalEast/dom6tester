"""Prepare one arena and host its administrative turn."""
from __future__ import annotations

import struct

from .. import blesses, config, gamedata, moddata, research, runner, trn_parse, veterans
from .commander_transfer import CommanderTransfer, Side
from .turn_patch import Designs, TurnPatch
from . import arena_mods, army_sources, army_writer, battle_reports, commander_io, god_records, layout, map_setup, turn_picks


def build(cfg: dict, indepstr: int = 0) -> dict:
    arena = cfg['arena']
    player_cfg = cfg['player']
    save_dir = config.save_dir(player_cfg['save'])
    game = arena['name']
    provinces = [int(p) for p in player_cfg['provinces']]
    enemy_cfg = cfg['enemy']
    enemy_dir = config.save_dir(enemy_cfg['save'])
    map_name = str(arena.get('map') or '').strip()
    sources = []
    for side, folder in ((player_cfg, save_dir), (enemy_cfg, enemy_dir)):
        sources.extend((folder, turn_picks.explicit_trn(side, folder)))
    map_setup.check_arena_outputs(game, map_name, sources)
    mods = arena_mods.resolve_mods(cfg['mods'])
    commander_io.set_item_limit(mods)
    # The save's own mods define monster ids the CSV export does not know and
    # rework vanilla ones.  Overlay them before any .trn/.2h byte is read: an
    # unknown id desynchronises the battle report's unit block.
    item_names = moddata.apply(mods, arena_mods.installed_mods())
    # Province ids are bounded by the source map, not by a guess: a 300
    # province cut hides every unit of a big map (sanguosha.map, 841
    # provinces, army at 556) while no bound at all lets the byte-step scan
    # pick up garbage.  Must happen before any .trn/.2h is read.  A
    # cross-save job has a different bound per input. Using the larger one
    # on a smaller map can admit a false occurrence of a real ID, changing
    # the order of rows and invalidating manual picks and tracking keys.
    province_map = trn_parse.map_provinces(save_dir)
    limits = {}
    if enemy_dir != save_dir:
        enemy_map = trn_parse.map_provinces(enemy_dir)
        # Isolated desktop workers stage only the selected turns/orders.
        # Full bytes distinguish same-named turns and identical nation IDs.
        for section, folder, ids in ((player_cfg, save_dir, province_map),
                                     (enemy_cfg, enemy_dir, enemy_map)):
            limit = section.get('_province_limit') or max(ids, default=trn_parse.DEFAULT_PROVINCE_MAX)
            names = {section.get('trn'), section.get('battle_trn')}
            names.update(p.get('trn') for p in section.get('picks') or [])
            for name in filter(None, names):
                path = turn_picks.explicit_trn({'trn': name}, folder)
                if not path:
                    continue
                for file in (path, path.with_suffix('.2h')):
                    if file.is_file():
                        limits[file.read_bytes()] = limit
        # A save with no .map staged next to it gives no ids at all; then the
        # scan keeps its default bound instead of the other save's (possibly
        # smaller) one.
        province_map = (province_map | enemy_map
                        if province_map and enemy_map else set())
    elif player_cfg.get('_province_limit'):
        province_map = {player_cfg['_province_limit']}
    trn_parse.set_map_provinces(province_map, source_limits=limits)
    source_nation = own_nation = int(player_cfg["nation"])
    trn_path, trn_raw, h2_raw = turn_picks.read_side(player_cfg, save_dir)
    src_raw = trn_raw

    picks = player_cfg['picks']
    (player_report_entries, enemy_report_entries,
     player_report_provs) = battle_reports.split_report_entries(picks, source_nation)
    province_copy = [p for p in provinces if p not in player_report_provs]

    # The .trn is the authoritative view of the player's army.  Copy exactly
    # the records standing in the requested provinces.
    # Only the provinces listed in the config are looked at, one by one: a
    # listed province with no unit of ours (an enemy-held province with
    # nothing besieged inside) contributes nothing and is skipped.
    player_manual = {p['province']: p for p in picks or [] if p.get('selection') is not None}
    manual_uids = set()
    own_origins = {}
    player_god_origin = None
    for pick in picks or []:
        if pick.get('kind') == 'own':
            own_origins.update(army_sources.own_origins(src_raw, pick))
    src_units: list[dict] = []
    for prov in province_copy:
        got = army_sources.province_records(src_raw, [prov], source_nation)
        choice = player_manual.get(prov)
        if choice and choice['kind'] == 'own':
            chosen = army_sources.own_selection(src_raw, choice)
            got = [r for r in got if r['uid'] in chosen
                   or struct.unpack_from('<i', src_raw, r['pos'] + 85)[0] in chosen]
            manual_uids.update(r['uid'] for r in got)
        elif any(p.get('kind') == 'scout' and p['province'] == prov for p in picks or []):
            got = []
        print(f'  province {prov}: {len(got)} unit(s) of nation '
              f'{source_nation}' + ('' if got else ' -- skipped'))
        src_units.extend(got)
    units_raw = src_raw
    print(f'  unit source: {trn_path.name} '
          f'({len(src_units)} unit(s) of nation {source_nation} '
          f'in {province_copy})')
    # Debug mod units are never copied: a copied capital would otherwise
    # bring the pregame grant (46/9001/9002 and their mounts) along.
    n_before = len(src_units)
    src_units = army_sources.without_debug(units_raw, src_units)
    if len(src_units) < n_before:
        print(f'  excluded {n_before - len(src_units)} debug mod unit(s) '
              f'from the copied army')
    # A mount points at its rider's source uid (record +85).  If the rider is
    # not part of the copied set -- it fell this turn, it is another nation's
    # unit, or it is the pretender record handled separately -- the engine
    # aborts with "getfather: bad <uid>".  Drop only those orphan mounts; the
    # province's real units are still copied as-is.
    uids = {r['uid'] for r in src_units}
    kept = []
    for r in src_units:
        master = struct.unpack_from('<i', units_raw, r['pos'] + 85)[0]
        if master > 0 and master not in uids:
            continue
        kept.append(r)
    if len(kept) < len(src_units):
        print(f'  dropped {len(src_units) - len(kept)} orphan mount(s) '
              f'whose rider is not in the copied army')
    src_units = kept
    # Build write-specs from the source file so we preserve commander chains
    # (master=-2 for commanders, rider bit, mount→rider uid links).  Plain
    # ints lose this information — every rider would flatten to a soldier.
    src_specs = army_sources.army_unitspecs(units_raw, src_units)
    for spec in src_specs:
        if spec['src_uid'] in own_origins:
            spec['origin'] = own_origins[spec['src_uid']]
        if spec['src_uid'] in manual_uids:
            spec['manual'] = True
    src_rec = god_records.design_for(src_raw, source_nation)
    src_name = src_rec['god']
    print(f'  pretender "{src_name}", {len(src_specs)} current units '
          f'before adding report units (.trn {trn_path.name})')
    player_extra_start = len(src_specs)
    # Scout picks: a province this column does not own contributes the
    # units sighted there.  The province owns no record of our nation (that
    # is what made it a scout pick), so the scout report / visible garrison
    # is copied with the same machinery the enemy column uses.
    player_scout_cmdrs: list[dict] = []
    selected_scout_god = None
    manual_scout_god = False
    scout_raw = player_cfg.get('_scout_raw', trn_raw)
    scout_provs = [int(p['province'])
                   for p in player_cfg.get('picks') or []
                   if str(p.get('kind') or p.get('copy')).lower()
                   == 'scout']
    for prov in dict.fromkeys(scout_provs):
        if prov not in province_copy:
            continue
        choice = player_manual.get(prov)
        scout_origins = {}
        source_pick = next(p for p in player_cfg['picks'] if p['province'] == prov)
        army, cmdrs, scout_god = army_sources.enemy_army(
            scout_raw,
            {'provinces': [prov], 'picks': [source_pick]},
            enemy_nation=source_nation, origins=scout_origins)
        if scout_god is not None:
            selected_scout_god = scout_god['id']
            player_god_origin = scout_god.get('origin')
            manual_scout_god = choice is not None
        if army:
            base_off = len(src_specs)
            # Plain ints are valid for write_nation_army but the rest of
            # the player path expects spec dicts (src_uid filtering).
            src_specs.extend(
                {'type': spec} if isinstance(spec, int) else spec
                for spec in army)
            for i, ref in scout_origins.items():
                src_specs[base_off + i]['origin'] = ref
            if choice:
                for spec in src_specs[base_off:]:
                    spec['manual'] = True
            for cmdr in cmdrs:
                cmdr['base'] = base_off
            player_scout_cmdrs.extend(cmdrs)
            print(f'  player scout province {prov}: {len(army)} '
                  f'spec(s), {len(cmdrs)} commander(s)')
    # The player-side battle-report entries were split out above (a province in
    # both lists keeps its current garrison, so it is not listed here).  Their
    # units are appended to src_specs later, once the pretender chassis is
    # known, so the pretender itself is not duplicated as a soldier.

    player_nat = gamedata.nations()[own_nation]
    era = int(arena.get('era') or player_nat.era)
    enemy_nation = gamedata.nations()[int(enemy_cfg["nation"])]
    _, enemy_raw, enemy_h2_raw = turn_picks.read_side(enemy_cfg, enemy_dir)

    enemy_report_records: list[dict] = []
    enemy_extra_start_at: list[int] = []
    enemy_manual_indices = set()
    enemy_origins = {}
    enemy_comp, enemy_report_cmdrs, enemy_scout_god = army_sources.enemy_army(
        enemy_raw, enemy_cfg, enemy_report_records,
        enemy_extra_start_at, enemy_nation.id, enemy_manual_indices, enemy_h2_raw, enemy_origins)
    enemy_extra_start = (enemy_extra_start_at[0]
                         if enemy_extra_start_at else len(enemy_comp))
    print(f'enemy army: {len(enemy_comp)} units')

    # ---- create the arena -----------------------------------------------
    # Independents own units and land, but cannot occupy a human player
    # slot. With --conqall a single player wins on the setup turn. Keep a
    # second land nation at its capital, away from both armies. The battle
    # province, the source records and the reported side remain nation 0.
    slot_nation = enemy_nation
    battlefield = arena.get('battlefield')
    if enemy_nation.id == 0:
        reserve = enemy_cfg.get('reserve_province')
        if not battlefield or not reserve or reserve in (
                player_cfg['target_province'], enemy_cfg['target_province']):
            raise ValueError("独立势力测试需要单独的场外省份")
        slot_nation = gamedata.nations()[50 if own_nation != 50 else 60]
        battlefield = dict(battlefield, owners={**battlefield['owners'], reserve: slot_nation.id})
        print(f'  independents: nation {slot_nation.id} stays in reserve province {reserve}')
    map_setup.ensure_arena(game, era, player_nat, slot_nation, mods,
                  map_name=map_name,
                  player_start=int(player_cfg.get('start_province') or 1),
                  enemy_start=int(enemy_cfg.get('start_province') or 5),
                  indepstr=indepstr, battlefield=battlefield)

    save = config.save_dir(game)
    ft = save / 'ftherlnd'
    raw = bytearray(ft.read_bytes())

    # ---- transplant the player's pretender; give the enemy its bless -----
    enemy_rec = god_records.design_for_or_none(enemy_raw, enemy_nation.id) if enemy_nation.id else None
    if enemy_rec and not all(v < god_records.BLESS_COUNT for v in enemy_rec['vals']):
        # Some saves store an extra array before the pretender name, which the
        # record walk cannot tell apart from the bless array; such a record
        # parses to impossible bless ids (see parse_design), so its bless must
        # not be copied into the arena design.
        print(f'  enemy design for nation {enemy_nation.id} did not parse '
              f'cleanly (vals {enemy_rec["vals"]})')
        enemy_rec = None
    if enemy_rec and enemy_rec['god']:
        print(f'  enemy bless from source save '
              f'(nation {enemy_nation.id} "{enemy_rec["god"]}"): '
              f'{blesses.describe(enemy_rec["vals"])}'
              + (f', magnitude entries {enemy_rec["extras"]}'
                 if enemy_rec['extras'] else ''))
        unknown = sorted({v for v in enemy_rec['vals'] if v >= blesses.ID_LIMIT})
        if unknown:
            print(f'  warning: source bless ids {unknown} are not real bless '
                  'effects (empty slots of the exe table)')
    else:
        # The source save's design entry for that nation is the Pretenders of
        # the World row the player sees: empty means the bless is not known
        # ("---" in that screen).  An unknown bless is never invented -- the
        # arena enemy keeps the arena's own design and gets no bless at all.
        print(f'  enemy bless for nation {enemy_nation.id} is not known in '
              'the source save -> no bless set')

    designs = Designs(god_records.uid_nation_map(bytes(raw)))
    designs.copy(own_nation, src_raw, src_rec)
    if enemy_rec and (enemy_rec["extras"] or enemy_rec["vals"]):
        designs.blesses[enemy_nation.id] = enemy_raw[enemy_rec["pos"]:enemy_rec["end"]]
    raw = designs.apply(raw)

    player_prov = int(player_cfg["target_province"])
    enemy_prov = int(enemy_cfg["target_province"])
    for nation, province in ((own_nation, player_prov), (enemy_nation.id, enemy_prov)):
        if province not in map_setup.nation_provinces(game, nation):
            raise ValueError(f"测试省份 {province} 不属于国家 {nation}")

    # ---- write both armies ----------------------------------------------
    table = layout.find_unit_table(bytes(raw))
    if table is None:
        raise ValueError("无法读取测试存档的单位表")
    base, stride, count = table
    mount_pairs = army_writer.mount_pairs(bytes(raw), base, stride, count)
    god_type: int | None = None
    src_god_uid: int | None = None
    # The pretender may stand outside the copied provinces (Bananas:
    # Qinglong in 199, the garrison in 214).  Its own record is the god
    # record, so it replaces the chassis there instead of being counted
    # as an extra unit of the garrison.
    #
    # Prefer the battle report over the current turn because it also
    # remembers a god that died in the battle: its chassis stands in the
    # report's start-of-battle list and its VCR com record still carries
    # equipment, carried gems, magic paths and the battle script, while the
    # .trn has no record for a dead unit at all.
    own_chassis = gamedata.pretenders().get(own_nation, set())
    manual_report_indices = set()
    player_report_origins = {}
    player_report_units, player_report_detail = battle_reports.report_details(
        trn_raw, player_report_entries, 'own', manual_report_indices, player_report_origins)
    save_god_type = ((trn_parse.pretender_type(h2_raw, src_name,
                                               chassis=own_chassis)
                      if h2_raw else None)
                     or trn_parse.pretender_type(src_raw, src_name,
                                                 chassis=own_chassis))
    player_report_god = next((d for d in player_report_detail
                              if d and d['type'] in own_chassis), None)
    src_god_type = (player_report_god['type']
                    if player_report_god is not None else selected_scout_god or save_god_type)
    god_type = src_god_type
    player_god_com: dict | None = None
    if player_report_god is not None:
        player_god_com = player_report_god.get('com')
        _unit = gamedata.units().get(src_god_type)
        print(f'  player pretender from battle report: {src_god_type} '
              f'({_unit.name if _unit else "?"}) '
              f'uid {player_report_god["uid"]}'
              + ('' if player_god_com else ' -- no com record in the report,'
                 ' equipment and gems unavailable'))
    elif save_god_type is not None:
        _unit = gamedata.units().get(save_god_type)
        print(f'  player pretender chassis from source save: {save_god_type} '
              f'({_unit.name if _unit else "?"})')

    src_god_rec: dict | None = None
    if src_god_type is not None:
        if player_report_god is not None:
            # The god fought in a province whose army comes from a battle
            # report.  Its uid and, when it survived, its record come from
            # the report's start-of-battle snapshot; a god that died has no
            # .trn record at all, so there is nothing to transplant (the
            # report's com record still supplies its equipment and gems).
            src_god_uid = player_report_god.get('uid')
            if player_report_god.get('pos') is not None:
                src_god_rec = player_report_god
        else:
            # Which record is the pretender, though?  A same-type unit may
            # stand in the copied province while the god itself stands
            # elsewhere (Abysia's Slayer Sanguine garrison and a Slayer
            # Sanguine pretender share type 1967).  The pretender's com/name
            # record carries its own unit id, so only that record becomes the
            # arena god record; every other record stays a real unit.
            src_god_uid = army_sources.current_god(units_raw, source_nation)
        drop = (next((r for r in src_units if r['uid'] == src_god_uid),
                     None)
                if src_god_uid is not None else None)
        if drop is not None:
            src_god_rec = drop
            src_specs = [s for s in src_specs if s.get('src_uid') != drop['uid']]
            player_god_origin = own_origins.get(drop['uid'])
            src_units.remove(drop)
            player_extra_start -= 1
            # Scout-report commanders were appended after the extras and
            # index into the same list, so they shift with the god too.
            for cmdr in player_scout_cmdrs:
                cmdr['base'] -= 1

    enemy_god_paths: tuple[int, ...] | None = None
    enemy_pretender_id: int | None = None
    # Prefer a battle snapshot with loadout over a scout sighting or a named design.
    enemy_report_god = None if enemy_nation.id == 0 else next(
        (d for d in enemy_report_records
         if d and d.get('pretender', d['type'] in gamedata.pretender_chassis())), None)
    enemy_god_com: dict | None = None
    reported_god = None            # scout report sighting
    # Cross-save: the enemy's own .trn/.2h knows its pretender chassis, so a
    # god standing outside the copied provinces is still found by name.
    enemy_save_god: int | None = None
    if enemy_rec and enemy_rec['god']:
        enemy_chassis = gamedata.pretenders().get(enemy_nation.id, set())
        enemy_save_god = (
            (trn_parse.pretender_type(enemy_h2_raw, enemy_rec['god'],
                                      chassis=enemy_chassis)
             if enemy_h2_raw else None)
            or trn_parse.pretender_type(enemy_raw, enemy_rec['god'],
                                        chassis=enemy_chassis))
    if enemy_report_god is not None:
        enemy_pretender_id = enemy_report_god['type']
        enemy_god_com = enemy_report_god.get('com')
    elif enemy_nation.id and enemy_scout_god:
        reported_god = int(enemy_scout_god['id'])
        enemy_pretender_id = reported_god
    elif enemy_save_god is not None:
        enemy_pretender_id = enemy_save_god
        _god_unit = gamedata.units().get(enemy_save_god)
        print(f'  enemy pretender chassis from its own save: '
              f'{enemy_save_god} ({_god_unit.name if _god_unit else "?"})')
    if enemy_pretender_id:
        enemy_god_type = int(enemy_pretender_id)
        unit = gamedata.units().get(enemy_god_type)
        label = (f'{enemy_god_type} ({unit.name})' if unit
                 else str(enemy_god_type))
        if enemy_god_type not in gamedata.pretender_chassis():
            raise ValueError(
                f'enemy.pretender {label} is not a pretender chassis; '
                'the engine removes non-god-class units swapped into the '
                'god slot')
        if enemy_god_com is not None:
            # The report's com record dictates how the god actually spent
            # its paths and what it carried, so the tail is copied whole
            # instead of the chassis defaults.
            enemy_god_paths = tuple(
                enemy_god_com['tail'][commander_io.T_PATHS:commander_io.T_PATHS + 10])
            print(f'  enemy pretender from source: {label} '
                  f'uid {enemy_report_god["uid"]}; equipment, gems, magic '
                  f'paths {army_sources.path_text(enemy_god_paths)} and script copied')
        elif reported_god is not None:
            # A sighting shows the chassis, never how its god spent the
            # paths, so the chassis' own defaults from units.csv are used.
            enemy_god_paths = unit.paths
            print(f'  enemy pretender from scout report '
                  f'({enemy_scout_god["where"]}): {label}; '
                  f'magic paths default to {army_sources.path_text(enemy_god_paths)}')
            if enemy_scout_god.get('name'):
                print(f'  NOTE: the report names that god '
                      f'"{enemy_scout_god["name"]}"; the arena keeps its own '
                      f'pretender name')
        if enemy_rec:
            designs.copy(enemy_nation.id, enemy_raw, enemy_rec)
            print(f'  enemy.pretender chassis {label}; '
                  f'swapping full design from source save '
                  f'(native paths + bless + scales + name)')
        else:
            print(f'  enemy pretender chassis: {label}')
    else:
        enemy_god_type = None
        print(f'  enemy pretender: not set (arena default kept)')

    enemy_god_index: int | None = None
    enemy_comp = list(enemy_comp)
    enemy_specs: list[dict] = [spec if isinstance(spec, dict) else {'type': spec}
                               for spec in enemy_comp]
    enemy_god_origin = (enemy_scout_god or {}).get('origin')
    for idx, ref in enemy_origins.items():
        enemy_specs[idx]['origin'] = ref
    for idx in enemy_manual_indices:
        enemy_specs[idx]['manual'] = True
    if enemy_report_god is not None or (enemy_god_type is not None and enemy_god_type in enemy_comp):
        # Both current and report units occupy a slot in the source army.
        # Remove only the slot reserved for this pretender.
        enemy_god_index = (enemy_report_god['comp_index']
                           if enemy_report_god is not None
                           else enemy_comp.index(enemy_god_type))
        enemy_comp.pop(enemy_god_index)
        enemy_god_origin = enemy_specs.pop(enemy_god_index).get('origin')

    # Battle-report units must carry their own current hp: the record they
    # land on is borrowed from the arena's old garrison and keeps that
    # garrison unit's hp, and the host recycles (deletes) a unit whose hp
    # happens to be the poison value -- 88 of 127 copied Sage-Priests vanished
    # that way.  ``comp_index`` points into the pre-removal army, so shift it
    # when the god was taken out in front of the entry.
    enemy_report_specs = {}
    for rec in enemy_report_records:
        idx = rec['comp_index']
        if enemy_god_index is not None:
            if idx == enemy_god_index:
                continue
            if idx > enemy_god_index:
                idx -= 1
        if 0 <= idx < len(enemy_specs):
            enemy_report_specs[rec['uid']] = enemy_specs[idx]
            if 'veteran' in rec:
                enemy_specs[idx]['veteran'] = rec['veteran']
            if rec.get('hp'):
                enemy_specs[idx]['hp'] = rec['hp']
    battle_reports.copy_report_mounts(enemy_raw,
                        battle_reports.battle_picks(enemy_cfg.get('picks')),
                        enemy_specs, enemy_report_specs)

    player_extra_cmdrs = player_scout_cmdrs
    enemy_extra_cmdrs = enemy_report_cmdrs
    if enemy_god_index is not None and enemy_god_index < enemy_extra_start:
        enemy_extra_start -= 1

    # The debug mod hands every capital free commanders at game creation:
    # 9001 Debug Sensei, 9002 mounted tester and 46 Mounted Commander.
    # Both players' grants are arena setup, not part of either copied army,
    # so they stay untouched in their capitals; their mounts follow
    # automatically.  Restrict the keep set to the two players because type
    # 46 can also occur in independent garrisons.
    keep_offs = {o for o in army_writer.keep_offsets(bytes(raw), base, stride, count,
                                          layout.DEBUG_TYPES)
                 if struct.unpack_from('<H', raw, o + 64)[0]
                 in (own_nation, slot_nation.id)}
    if keep_offs:
        kept = sorted({struct.unpack_from('<H', raw, o + 32)[0]
                       for o in keep_offs})
        print(f'  keeping {len(keep_offs)} unit record(s) untouched '
              f'(types {kept})')

    # Append the player's own-side battle-report units now that the pretender
    # chassis is known.  Only the pretender itself is skipped (it becomes the
    # arena god, with its .trn record transplanted) -- every other chassis
    # type is kept as a soldier, exactly like the enemy side.  The list is
    # the report's start-of-battle composition, so units that died in the
    # battle are part of it too.
    player_report_records: list[dict] = []
    player_report_count = 0
    # Report units are appended as one block; the commander/squad mapping
    # below addresses them as ``player_report_start + report_index``.  Mounts
    # are appended after the block, so the start index is kept instead of
    # recomputed from the list length.
    player_report_start = len(src_specs)
    for i, (unit_type, detail) in enumerate(zip(player_report_units, player_report_detail)):
        if detail is not None and detail is player_report_god:
            player_god_origin = player_report_origins.get(i)
            continue
        local_index = player_report_count
        src_specs.append({'type': unit_type,
                          'manual': i in manual_report_indices,
                          'origin': player_report_origins.get(i),
                          'veteran': (detail or {}).get('veteran'),
                          'hp': (detail or {}).get('hp'),
                          'src_uid': (detail or {}).get('uid')})
        player_report_count += 1
        if detail is not None:
            player_report_records.append({**detail, 'report_index': local_index})
        elif gamedata.unit_type_role(unit_type) == 'cmdr':
            # No VCR com record left for this commander: keep it as a
            # commander with default paths instead of a loose unit.  The
            # extra-commander loop gives it a blank com slot below.
            info = gamedata.units().get(unit_type)
            player_extra_cmdrs.append({
                'id': unit_type,
                'name': info.name if info else str(unit_type),
                'paths': list(info.paths) if info else None,
                'label': 'report',
                'cmdr_override': True,
                'base': 0,
                'index': player_report_start + local_index,
            })
            print(f'  NOTE: player battle-report commander '
                  f'{info.name if info else unit_type} had no source com '
                  f'record; kept as a commander with default paths')

    player_report_specs = {
        r['uid']: src_specs[player_report_start + r['report_index']]
        for r in player_report_records
    }
    battle_reports.copy_report_mounts(trn_raw, player_report_entries, src_specs,
                        player_report_specs)
    player_report_expected_cmdrs = sum(
        1 for r in player_report_records
        if r.get('com') is not None
        or commander_io.checked_trn_com(r.get('_report_raw', trn_raw), r['uid']) is not None)
    if player_report_count:
        counts: dict[int, int] = {}
        for t in player_report_units:
            if t == god_type:
                continue
            counts[t] = counts.get(t, 0) + 1
        print(f'  player battle report: {player_report_count} unit(s) '
              f'{sorted(counts.items())}')

    # The unit table must hold both full armies, both god records and the
    # kept debug grant.  Its creation size (the random independent
    # garrisons) can be too small, so the table is grown instead of forcing
    # a recreation -- more records can simply be inserted before its
    # 0xFFFFFFFF sentinel (see grow_unit_table).
    required = len(src_specs) + 1 + len(enemy_specs) + 1 + len(keep_offs)
    if count < required:
        count = army_writer.grow_unit_table(raw, base, stride, count, required - count)
        print(f'  unit table grown to {count} records (armies need '
              f'{required})')

    # The smaller army goes first: it keeps only the records it needs, and
    # the surplus records it owns are handed over to the other nation (the
    # table's total capacity is fixed).
    #
    # IMPORTANT: leftover records MUST NOT be left with province (0,0), or
    # the host treats them as "in enemy territory" (lnr 0) and kills them.
    # Instead they get the province of whichever nation ends up owning them,
    # so the engine never flags them.
    if len(enemy_specs) <= len(src_specs):
        e_god, e_used, e_left = army_writer.write_nation_army(
            raw, base, stride, count, slot_nation.id, enemy_specs,
            enemy_prov, god_type=enemy_god_type, protected=[own_nation],
            skip=keep_offs)
        e_slots = e_used[1:]
        army_writer.apply_master_chain(raw, e_slots, enemy_specs)
        for off in e_left:
            struct.pack_into('<H', raw, off + 64, 0)
            struct.pack_into('<H', raw, off + 32, 0)
            struct.pack_into('<HH', raw, off + 36, player_prov, player_prov)
        p_god, p_used, p_left = army_writer.write_nation_army(
            raw, base, stride, count, own_nation, src_specs,
            player_prov, god_type=god_type, protected=[slot_nation.id],
            skip=keep_offs)
        p_slots = p_used[1:]
        army_writer.apply_master_chain(raw, p_slots, src_specs)
        for off in p_left:
            struct.pack_into('<H', raw, off + 64, 0)
            struct.pack_into('<H', raw, off + 32, 0)
            struct.pack_into('<HH', raw, off + 36, player_prov, player_prov)
    else:
        p_god, p_used, p_left = army_writer.write_nation_army(
            raw, base, stride, count, own_nation, src_specs,
            player_prov, god_type=god_type, protected=[slot_nation.id],
            skip=keep_offs)
        p_slots = p_used[1:]
        army_writer.apply_master_chain(raw, p_slots, src_specs)
        for off in p_left:
            struct.pack_into('<H', raw, off + 64, 0)
            struct.pack_into('<H', raw, off + 32, 0)
            struct.pack_into('<HH', raw, off + 36, enemy_prov, enemy_prov)
        e_god, e_used, e_left = army_writer.write_nation_army(
            raw, base, stride, count, slot_nation.id, enemy_specs,
            enemy_prov, god_type=enemy_god_type, protected=[own_nation],
            skip=keep_offs)
        e_slots = e_used[1:]
        army_writer.apply_master_chain(raw, e_slots, enemy_specs)
        for off in e_left:
            struct.pack_into('<H', raw, off + 64, 0)
            struct.pack_into('<H', raw, off + 32, 0)
            struct.pack_into('<HH', raw, off + 36, enemy_prov, enemy_prov)

    # No player.pretender spec in the config means the pretender is the source
    # save's own god, so its record is copied too (experience, hit points and
    # everything else the chassis carries).  Only the identity and links the
    # arena needs stay local.
    if src_god_rec is not None:
        army_writer.copy_god_record(raw, p_god, src_god_rec.get('_report_raw', units_raw), src_god_rec,
                         player_prov, own_nation)
        print(f'  player pretender record copied from source save '
              f'(uid {src_god_rec["uid"]})')

    if enemy_report_god and enemy_report_god.get('current'):
        army_writer.copy_god_record(raw, e_god, enemy_raw, enemy_report_god, enemy_prov, slot_nation.id)

    # Every independent garrison the game created is removed, not just those
    # in the two battle provinces: the arena must always have independent
    # strength 0 (the creation-time --indepstr is only a table size lever).
    neutral = army_writer.clear_independents(raw, base, stride, count,
                                  {own_nation, slot_nation.id})
    if neutral:
        print(f'  cleared {len(neutral)} independent unit(s); '
              f'independent strength stays 0')

    # Records we rewrote must not stay claimed by a commander record: the
    # host aborts with 'unit2com inconsistency' otherwise.  The gods' own
    # com records (their unit ids) are the only ones worth keeping.
    def _ids(offsets: list[int]) -> set[int]:
        return {(off - base) // stride + 1 for off in offsets}

    # e_slots / p_slots are the combat unit slots (excluding god) — these we
    # INTEND to be commanders with their master chains intact.  Only the
    # leftover records (type=0, province set to the owning nation's home)
    # should be fully cleared from their old command structure.  The neutral
    # clears are also full wipes.
    touched = _ids(e_used + e_left + p_used + p_left + neutral)
    # A surplus record handed to the other nation is written AGAIN by that
    # nation's write_nation_army (the caller moves it before the second
    # write).  It must not be wiped here afterwards: clearing it would drop
    # the mount chain (master -> -1, rider/mount bits -> 0) that the second
    # write just set, leaving those cavalry units unmounted in a state the
    # engine never produces itself.
    written = set(e_used) | set(p_used)
    clear_all = [off for off in e_left + p_left + neutral
                 if off not in written]

    for off in clear_all:
        if off in (e_god, p_god):
            continue
        struct.pack_into('<H', raw, off + 62, 0xFFFF)
        struct.pack_into('<I', raw, off + 81, 0xFFFFFFFF)
        raw[off + 25] &= 0x7F
        raw[off + 26] &= 0xFE

    # For the player/enemy combat slots we WROTE (and apply_master_chain
    # already patched), ONLY clear the com/squad reference at +62 — leave
    # master/rider alone because that's what we just set intentionally.
    for off in e_slots + p_slots:
        struct.pack_into('<H', raw, off + 62, 0xFFFF)
    orphaned = army_writer.repair_mount_pairs(raw, base, stride, count, mount_pairs,
                                   touched)
    if orphaned:
        print(f'  detached {orphaned} orphaned mount/rider pair(s)')
    keep = {(e_god - base) // stride + 1, (p_god - base) // stride + 1}
    # Commander identity = has a com record (NOT master field — master==-2
    # means "rider", i.e. a unit that rides a mount, not a commander).
    # The orders file is the proof of which commanders are alive: it carries
    # a com record for every live commander (even marching ones — what it can
    # lack is their *unit* record).  The .trn additionally holds stale text
    # records — dead mercenary companies ("Rozul's Red Raptors"), province
    # names ("Emerald Lake") — whose bytes false-positive the com record
    # match; transplanted, those abort the host ("bad gems"/"twin
    # commanders").  Only a save without any orders file falls back to .trn.
    expected_cmdrs = 0
    for r in src_units:
        if r['uid'] == src_god_uid:
            continue
        if commander_io.source_com(h2_raw, src_raw, r['uid']) is not None:
            expected_cmdrs += 1
    enemy_expected_cmdrs = sum(
        1 for r in enemy_report_records
        if r['comp_index'] != enemy_god_index
        and (r.get('com') is not None
             or commander_io.checked_trn_com(r.get('_report_raw', enemy_raw), r['uid']) is not None))
    scrubbed = army_writer.scrub_commanders(
        raw, base, stride, count, touched, keep,
        limit=god_records.design_array(bytes(raw))[0],
        required=(expected_cmdrs + enemy_expected_cmdrs
                  + len(player_extra_cmdrs) + len(enemy_extra_cmdrs)
                  + player_report_expected_cmdrs))
    if scrubbed:
        print(f'  prepared {len(scrubbed)} commander record slot(s)')

    # Which types actually led units: the orders file list when present,
    # else the .trn one.
    cmdr_counts = (trn_parse.commander_type_counts(h2_raw, set(province_copy))
                   if h2_raw else {})
    if not cmdr_counts:
        cmdr_counts = trn_parse.commander_type_counts(src_raw,
                                                      set(province_copy))

    transfer = CommanderTransfer(
        raw, save, base, stride, count, scrubbed, cmdr_counts,
        player=Side(player_nat, player_prov, src_raw, h2_raw, p_used, src_specs,
                    player_report_records, player_report_expected_cmdrs, player_extra_cmdrs,
                    player_extra_start, player_god_com),
        enemy=Side(slot_nation, enemy_prov, enemy_raw, enemy_h2_raw, e_used, enemy_specs,
                   enemy_report_records, enemy_expected_cmdrs, enemy_extra_cmdrs,
                   enemy_extra_start, enemy_god_com),
        enemy_god_index=enemy_god_index,
    )
    transfer.player_orders(src_units, src_god_rec, src_god_uid, src_name, expected_cmdrs,
                           player_report_god, p_god)
    transfer.enemy_reports(enemy_cfg)
    transfer.enemy_orders()
    transfer.scouts()
    transfer.enemy_pretender(enemy_god_paths)
    transfer.player_reports(player_report_start, player_report_entries)
    transfer.player_pretender(src_god_uid, src_name)
    transfer.commit()

    # The writer allocates slots and commander links using the two real
    # nations. Only after clearing generated garrisons can we restore the
    # selected army to independent ownership. Keep its exact IDs for replay
    # validation, since nation 0 does not get its own turn file.
    independents = {}
    if enemy_nation.id == 0:
        for off in e_slots:
            struct.pack_into('<H', raw, off + 64, 0)
            uid = (off - base) // stride + 1
            independents[uid] = struct.unpack_from('<H', raw, off + 32)[0]
        struct.pack_into('<HH', raw, e_god + 36, reserve, reserve)

    # Track chosen units by their final arena IDs. Other provinces on the same
    # side continue to use the automatic deployment rule, including on retries.
    p_real = src_god_rec is not None or player_report_god is not None or selected_scout_god is not None
    e_real = enemy_god_index is not None or reported_god is not None
    p_selected = manual_scout_god or (src_god_rec or {}).get('uid') in manual_uids or any(
        player_report_detail[i] is player_report_god and player_report_god is not None
        for i in manual_report_indices)
    e_selected = enemy_god_index in enemy_manual_indices or bool(
        reported_god and enemy_scout_god.get('manual'))
    manual_units = {}
    for nation_id, used, specs, selected_god in (
            (own_nation, p_used, src_specs, p_selected),
            (enemy_nation.id, e_used, enemy_specs, e_selected)):
        manual_units[nation_id] = _ids([off for off, spec in zip(used[1:], specs)
                                        if spec.get('manual')])
        if selected_god:
            manual_units[nation_id].update(_ids(used[:1]))

    # Host the administrative turn with healthy slots, including copied gods.
    # Disease or very low HP must not kill an individual before restoration.
    for section, used, present in ((player_cfg, p_used, p_real), (enemy_cfg, e_used, e_real)):
        if 'inherit' not in section:
            continue
        for off in (used if present else used[1:]):
            kind, = struct.unpack_from('<H', raw, off + 32)
            unit = gamedata.units().get(kind)
            if unit and 0 < unit.hp <= 65535:
                struct.pack_into('<H', raw, off + 34, unit.hp)
            struct.pack_into('<Q', raw, off + 4, 0)
            struct.pack_into('<H', raw, off + 40, 0)
            raw[off + 75] = 0

    ft.write_bytes(bytes(raw))

    # The host regenerates national turns, losing some blesses and spell orders.
    patch = TurnPatch.snapshot(save, designs, {own_nation: god_type, slot_nation.id: enemy_god_type}, raw)
    patch.apply()

    # Defer applying injuries until the setup turn has finished. An additional
    # month of disease, healing or experience would change the chosen army.
    personal = {}
    for side, section, used, specs, god, source in (
            ('player', player_cfg, p_used, src_specs, player_report_god or src_god_rec, units_raw),
            ('enemy', enemy_cfg, e_used, enemy_specs, enemy_report_god, enemy_raw)):
        if 'inherit' not in section:
            continue
        switches = veterans.options(section['inherit'])
        god_state = (god or {}).get('veteran')
        if god and 'veteran' not in god and god.get('pos') is not None:
            god_state = veterans.read(god.get('_report_raw', source), god['pos'] + 4)
        for off, spec in zip(used, [{'veteran': god_state}, *specs], strict=True):
            if off == used[0] and not god:
                continue
            uid = (off - base) // stride + 1
            squad, = struct.unpack_from('<I', raw, off + 28)
            com = army_writer.find_com(raw, base, stride, count, uid) if squad == 0xFFFFFFFF else None
            hero = veterans.ability(com[5]) if com else (0, 0)
            state = veterans.prepare(spec.get('veteran'), switches, hero)
            personal[uid] = (side, struct.unpack_from('<H', raw, off + 32)[0], state, bool(com))
    # Preserve the exact slot assigned by this build, including retries and
    # pretenders. No inference from a generated name or the order of the VCR.
    tracked = {'player': {}, 'enemy': {}}
    for side, used, specs, god_ref in (
            ('player', p_used, src_specs, player_god_origin if p_real else None),
            ('enemy', e_used, enemy_specs, enemy_god_origin if e_real else None)):
        for off, spec in zip(used, [{'origin': god_ref}, *specs]):
            if ref := spec.get('origin'):
                uid = (off - base) // stride + 1
                tracked[side][ref] = uid

    return {
        'standby_nation': slot_nation.id if enemy_nation.id == 0 else None,
        'independents': independents,
        'tracked': tracked,
        'personal': personal,
        'game': game,
        'mods': mods,
        'item_names': item_names,
        'player_nation': own_nation,
        'enemy_nation': enemy_nation.id,
        'player_province': player_prov,
        'enemy_province': enemy_prov,
        'manual_units': manual_units,
        'present_gods': {
            own_nation: (p_god - base) // stride + 1 if p_real else None,
            enemy_nation.id: (e_god - base) // stride + 1 if e_real else None,
        },
        'placeholder_gods': {
            own_nation: (p_god - base) // stride + 1 if not p_real else None,
            enemy_nation.id: (e_god - base) // stride + 1 if enemy_nation.id and not e_real else None,
        },
        'patch': patch,
    }


def prepare(cfg: dict, attempts: int = 30, *, progress=None) -> dict:
    """Build and host the arena, recreating it on a retryable failure.

    Two failure modes are fixed by recreation: the engine's game creation
    is not fully deterministic, so the same config sometimes yields a
    ftherlnd the host cannot read back ("getarray: bad fsize", hostack 2),
    and the unit table size varies with the random independent garrisons,
    which can leave too few records for both armies (ArenaCapacityError).

    The unit table is sized at creation and most of it is the independent
    garrisons, so a table too small for the armies cannot be fixed by mere
    recreation when the armies are large.  Each capacity failure raises the
    creation-time ``--indepstr`` by one step, which adds records until both
    armies fit.  That value is a pure size lever: every independent garrison
    is deleted afterwards, so the arena's independent strength is always 0.
    """
    # The builder sources its primary pretender from a national turn.
    # Normalize the two columns internally, preserving user-facing sides.
    swapped = int(cfg['player']['nation']) == 0
    if swapped:
        cfg = dict(cfg, player=cfg['enemy'], enemy=cfg['player'])
    profiles = cfg.get("research_levels", {})
    if swapped:
        profiles = {('enemy' if k == 'player' else 'player'): v for k, v in profiles.items()}
    if int(cfg['enemy']['nation']) == 0 and 'enemy' in profiles:
        raise ValueError("独立势力没有国家科研，请清空自定义科研")
    turn_picks.apply_side_picks(cfg)
    tries = attempts
    indepstr = 0
    last_count = -1
    for attempt in range(1, tries + 1):
        if progress:
            progress("正在创建测试局" if attempt == 1 else f"正在重建测试局 · 第 {attempt}/{tries} 次")
        try:
            result = build(cfg, indepstr=indepstr)
        except layout.ArenaCapacityError as exc:
            if attempt >= tries:
                raise
            if exc.count <= last_count:
                raise layout.ArenaCapacityError(
                    f'{exc}; the unit table stopped growing at {exc.count} '
                    f'records — copy fewer units or use a larger arena map',
                    exc.count, exc.required) from None
            last_count = exc.count
            nxt = layout.next_indepstr(indepstr, exc.count, exc.required)
            if nxt <= indepstr:
                raise layout.ArenaCapacityError(
                    f'{exc}; the arena map cannot hold this army even at '
                    f'indepstr {layout.MAX_INDEPSTR} — copy fewer provinces or '
                    f'fewer units', exc.count, exc.required) from None
            print(f'  {exc}')
            if progress:
                progress(f"单位表不足 · 需要 {exc.required} 格，已有 {exc.count} 格")
            indepstr = nxt
            print(f'  recreating the arena and retrying '
                  f'(attempt {attempt}/{tries}, indepstr {indepstr})')
            continue
        save = config.save_dir(result['game'])
        if profiles:
            # Host the preparation turn with the intended levels. It refreshes
            # the spell list before the arena's first battle, and the existing
            # post-host patch below restores the original spell orders.
            expected_research = research.set_levels(
                save, {result[f'{side}_nation']: levels for side, levels in profiles.items()})
        if progress:
            progress("正在结算准备回合")
        log, over = runner.host_turn(result['game'], timeout=180.0,
                                      mods=result['mods'])
        print('game_over:', over)
        for line in log.splitlines():
            s = line.strip()
            if any(k in s for k in ('has god', 'hostack', 'put turn data', 'Game Victory:',
                                    'Error', 'error', 'Något gick fel',
                                    'unit2com inconsistency')):
                print(' ', s[:160])
        if not log.strip():
            raise RuntimeError(
                f'{result["game"]}: the host produced no log; close other '
                'Dominions 6 instances and check that the engine can start; '
                'not retrying')
        if 'bad equip' in log.lower():
            # Recreating the arena just reproduces the same rejection, so
            # fail loudly instead of spinning through the retry loop.
            raise RuntimeError(
                f'{result["game"]}: the host rejected the arena with '
                f'"bad equip" — a transplanted commander carries an item its '
                f'slot cannot use; not retrying (copy one side, fewer '
                f'provinces or a smaller battle)')
        if 'unit2com inconsistency' in log.lower():
            raise RuntimeError(
                f'{result["game"]}: the host rejected inconsistent '
                'commander/unit links ("unit2com inconsistency"); check the '
                'configured nations and copied reports; not retrying')
        if over or 'Game Victory:' in log or 'hostack 3' in log:
            victory = next((s.strip() for s in log.splitlines() if 'Game Victory:' in s),
                           'hostack 3' if 'hostack 3' in log else 'Game Over!')
            raise RuntimeError(f'准备回合已提前结束，战斗尚未开始（{victory[:160]}），请检查参战国家和起始省份')
        if 'hostack 1' in log:
            # The host rebuilt the designs from its own state and dropped part
            # of a copied bless; write the source design back into ftherlnd and
            # the turn files before the client opens the save.
            result.pop('patch').apply()
            if profiles:
                actual_research = research.read_levels(save)
                if any(actual_research[nation] != levels
                       for nation, levels in expected_research.items()):
                    raise RuntimeError('the preparation turn changed the requested research levels')
            if swapped:
                for suffix in ('nation', 'province'):
                    a, b = 'player_' + suffix, 'enemy_' + suffix
                    result[a], result[b] = result[b], result[a]
                tracked = result['tracked']
                result['tracked'] = {'player': tracked['enemy'], 'enemy': tracked['player']}
                result['personal'] = {
                    uid: ('enemy' if side == 'player' else 'player', *data)
                    for uid, (side, *data) in result['personal'].items()}
            return result
        status = next((s.strip() for s in log.splitlines() if 'hostack ' in s), '无 hostack')
        if attempt < tries:
            if progress:
                progress(f"准备回合未推进 · {status[:90]}")
            print(f'  host did not advance (attempt {attempt}/{tries}); '
                  f'recreating the arena and retrying')
    raise RuntimeError(f'准备回合在 {tries} 次建局后仍未推进（{status[:90]}）')
