"""Reconstruct armies from orders, scouting and battle reports."""
from __future__ import annotations

import struct

from .. import gamedata, roster, trn_parse, veterans
from . import battle_reports, commander_io, god_records, independent, layout


def province_records(raw: bytes, provinces: list[int],
                      nation: int) -> list[dict]:
    """Our nation's unit records currently standing in ``provinces``.

    Works on a .trn and on a .2h alike: both store 173 byte records whose
    province, origin and nation fields sit at the same offsets.  Filtered by
    **current province** (+40), not origin (+42): a unit that marched out of
    the province is no longer part of the army the user sees there.
    """
    wanted = set(provinces)
    return [r for r in trn_parse.current_unit_records(raw)
            if r['nation'] == nation and r['province'] in wanted]


def army_unitspecs(raw: bytes, records: list[dict]) -> list[dict]:
    """Turn source .trn records into write-specs for :func:`write_nation_army`.

    Each spec carries the keys:
    - ``type`` — unit chassis (written at +32).
    - ``src_uid`` — source .trn uid; used by :func:`apply_master_chain` to
      remap mount chains (a mount's master points at its rider's source uid,
      which must become the rider's *new* target uid).
    - ``master`` — ``-2`` = primary rider, ``-1`` = unmounted unit, positive
      int = mount or passenger linked to that rider's source uid. This
      field is independent of commander status.
    - ``rider`` — 1 when the rider bit (+25:7) must be set in ftherlnd.
    """
    specs: list[dict] = []
    for r in records:
        pos = r['pos']
        master = struct.unpack_from('<i', raw, pos + 85)[0]
        # Same 4 byte prefix as the master chain: the rider bit (ftherlnd +25)
        # sits at pos + 29 in a .trn.  Reading pos + 25 reads the com type byte
        # instead and reports "not a rider" for every unit.
        flags = raw[pos + 29]
        rider = 1 if (flags & 0x80) else 0
        specs.append({
            'type': r['type'],
            'src_uid': r['uid'],
            'veteran': veterans.read(raw, pos + 4),
            'master': master,
            'rider': rider,
            'hp': r['hp'],
        })
    return specs


def without_debug(raw: bytes, records: list[dict]) -> list[dict]:
    """Source records minus the debug mod's pregame grant.

    A copied capital would otherwise bring the debug mod's free commanders
    (46 Mounted Commander, 9001 Debug Sensei, 9002 mounted tester) into the
    arena.  A dropped rider (+81 = -2) drags its mount (+81 = rider uid)
    with it, so mounted commanders are never split apart.
    """
    # A .trn record carries a 4 byte prefix versus the ftherlnd unit table
    # (uid at +4 instead of +0), so the master chain sits at +85, not +81.
    # A regular recruit or a hired captain can share type 46 with the
    # debug grant. Only filter it alongside the mod's distinctive units.
    grants = {(r['nation'], r['province']) for r in records
              if r['type'] in (9001, 9002) and r['origin'] != trn_parse.MERCENARY_ORIGIN}
    if not grants:
        return records
    drop = {r['uid'] for r in records if r['type'] in layout.DEBUG_TYPES
            and (r['nation'], r['province']) in grants
            and r['origin'] != trn_parse.MERCENARY_ORIGIN}
    changed = True
    while changed:
        changed = False
        for r in records:
            master = struct.unpack_from('<i', raw, r['pos'] + 85)[0]
            if r['uid'] not in drop and master in drop:
                drop.add(r['uid'])
                changed = True
    return [r for r in records if r['uid'] not in drop]


def _has_commander_stats(unit) -> bool:
    """True when units.csv gives the unit commander-only attributes.

    This is the Inspector's own fallback for the types it cannot classify by
    nation list (MUnit.prepareData_PostSiteData): a unit that is in none of
    its nation's lists becomes a ``Commander`` only when it has magic paths,
    and a plain ``Unit`` otherwise.  That is what separates summons -- a
    summoned mage is a commander, a summoned troop is not.  The leadership
    columns are useless here: ``leader`` repeats the same default 50 for every
    troop, and magic/undead leadership is carried by summoned troops too
    (Kithaironic Lion and Watcher read magic leadership 10 and are ordinary
    army units).  A fixed name or the unique flag marks heroes, which the
    nation's hero list already covers (``gamedata.unit_type_role``), so those
    do not need to decide anything here.
    """
    return bool(any(unit.paths) or unit.startdom or unit.pathcost or unit.magic)


def unit_role(unit_id: int) -> str:
    """Estimate the usual role of an unidentified scout sighting.

    Use the Inspector's recruitment lists, then magic attributes for
    unlisted types. A known individual can have any role regardless of
    type, including a promoted soldier or a mercenary captain.
    """
    role = gamedata.unit_type_role(unit_id)
    if role is not None:
        return role
    unit = gamedata.units()[unit_id]
    return 'cmdr' if _has_commander_stats(unit) else 'unit'


def path_text(paths: tuple[int, ...]) -> str:
    used = [f'{letter}{level}' for letter, level in zip(commander_io.PATH_LETTERS, paths)
            if level]
    return ' '.join(used) if used else 'none'


# --------------------------------------------------------------------------
# arena side
# --------------------------------------------------------------------------


def _estimate_scout_counts(entries: list[list], total: int | None) -> None:
    """Fill a scout report's unknown counts in place.

    ``entries`` is ``[[unit_type, count], ...]`` in report order, with
    ``None`` where the .trn stores no count.  The report's first line prints
    the garrison size ("The province contains about N enemy units"), so the
    missing counts are spread over those types towards it, decaying by 0.8
    per position because the report lists types by descending count.

    Every estimate is capped by the count before it: the printed size is an
    approximation and legitimate reports contradict a strict descending list
    (province 294: 71 + 33 exact, three more types, "about 240"), so a share
    that would outgrow the previous type is left at that type's count and the
    army simply ends up smaller than the headline.  Without a stored total
    the estimate just follows the preceding count.
    """
    unknown = [entry for entry in entries if entry[1] is None]
    if not unknown:
        return
    first = next(i for i, entry in enumerate(entries) if entry is unknown[0])
    prev = next((entry[1] for entry in reversed(entries[:first])
                 if entry[1] is not None), 30)
    remaining = None
    if total is not None:
        remaining = total - sum(entry[1] for entry in entries
                                if entry[1] is not None)
    if remaining is None:
        for entry in unknown:
            entry[1] = max(1, round(prev * 0.8))
            prev = entry[1]
        return
    weights = [0.8 ** i for i in range(len(unknown))]
    budget = remaining
    for i, entry in enumerate(unknown):
        share = round(budget * weights[i] / sum(weights[i:]))
        entry[1] = max(1, min(prev, share))
        budget -= entry[1]


def estimated_scout_units(report: trn_parse.ScoutReport) -> list[list]:
    """Estimate just the named types, preserving the report's original counts."""
    entries = [list(pair) for pair in report.units]
    _estimate_scout_counts(entries, report.total)
    return entries


def _visible_enemy_units(raw: bytes, province: int,
                         nation: int | None) -> tuple[list[dict], int]:
    """Enemy units standing in ``province``, read from our own .trn.

    The .trn unit table is the exact composition the province screen shows
    (mounts included), so it wins over a scout report whenever it lists the
    enemy nation's units here -- typically a province where we hold the fort
    but the enemy holds the land.  An army only scouted from afar has no
    records in the table, and the report is used then.

    Returns ``(specs, orphan mounts)`` in the shape :func:`write_nation_army`
    takes, so the rider/mount pair survives the copy:

    - a mount or passenger has a positive ``master``. The rider flag
      distinguishes passengers from the mount. :func:`apply_master_chain`
      rewrites the link to the primary rider's new ftherlnd uid.
    - a rider is any unit a kept mount points at, or one already flagged
      ``+25:7``; ``master = -2`` and ``+25:7`` are exactly what the engine
      writes for its own mounted pairs, so a mounted *troop* goes in as ``-2``
      too.  ``-2`` does not mean "commander" -- 9001 Debug Sensei is a
      commander with ``master = -1``; commander identity is the com record.
    - everything else is a plain unit (``master = -1``).

    A .trn record is the same 173 byte record as in ``ftherlnd`` behind a 4
    byte prefix, so ftherlnd offset ``N`` is ``pos + 4 + N`` (master +81 ->
    +85, rider bit +25 -> +29, mount bit +26 -> +30).

    Mounts whose rider is not in the province (dead rider) are counted and
    dropped -- they cannot be chained.
    """
    if not nation:
        return [], 0
    units = gamedata.units()
    picked: list[dict] = []
    for record in trn_parse.current_unit_records(raw):
        if record['province'] != province or record['nation'] != nation:
            continue
        if record['type'] not in units:
            continue
        pos = record['pos'] + 4
        picked.append({
            'type': record['type'],
            'src_uid': record['uid'],
            'master': struct.unpack_from('<i', raw, pos + 81)[0],
            'rider': 1 if (raw[pos + 25] & 0x80) else 0,
        })
    uids = {spec['src_uid'] for spec in picked}
    specs = [spec for spec in picked
             if spec['master'] <= 0 or spec['master'] in uids]
    orphans = len(picked) - len(specs)
    mounted = {spec['master'] for spec in specs if spec['master'] > 0}
    for spec in specs:
        if spec['master'] <= 0:
            if spec['src_uid'] in mounted:
                spec['rider'] = 1
            spec['master'] = -2 if spec['rider'] else -1
    return specs, orphans


def current_god(raw, nation):
    """Identify the current god by flag or commander identity, not chassis alone."""
    rows = [r for r in trn_parse.current_unit_records(raw) if r['nation'] == nation]
    for row in rows:
        if struct.unpack_from('<H', raw, row['pos'] + 46)[0] == 636:
            return row['uid']
    design = god_records.design_for_or_none(raw, nation)
    if design and design['god']:
        chassis = gamedata.pretenders().get(nation, set())
        return god_records.pretender_uid(raw, design['god'], {r['uid'] for r in rows if r['type'] in chassis})
    return None


def order_squads(orders):
    return {r['uid']: struct.unpack_from('<I', orders, r['pos'] + 32)[0]
            for r in trn_parse.current_unit_records(orders)} if orders else {}


def own_candidates(raw, province, nation):
    records = without_debug(raw, province_records(raw, [province], nation))
    return [r for r in records if struct.unpack_from('<i', raw, r['pos'] + 85)[0] <= 0]


def own_origins(raw, pick):
    if not pick.get('_track'):
        return {}
    rows = own_candidates(raw, pick['province'], pick['nation'])
    refs = roster.tracking_refs(pick, [(r['type'], r['uid']) for r in rows])
    return {rows[i]['uid']: ref for i, ref in refs.items()}


def own_selection(raw, pick):
    rows = own_candidates(raw, pick['province'], pick['nation'])
    indices = roster.selected(pick, [(r['type'], r['uid']) for r in rows])
    return {rows[i]['uid'] for i in indices}


def _visible_leaders(raw, visible, report):
    """Match a visible commander by UID before assigning any unlinked sighting."""
    names = dict(report.commanders)
    leaders = {}
    for spec in visible:
        if spec['master'] <= 0 and (com := commander_io.checked_trn_com(raw, spec['src_uid'])):
            leaders[spec['src_uid']] = com['name']
            names.pop(spec['type'], None)
    for spec in visible:
        if spec['master'] <= 0 and spec['type'] in names:
            leaders[spec['src_uid']] = names.pop(spec['type'])
    return leaders


def scout_candidates(raw, province, nation, *, leaders=None):
    """Match the writer's ordering. A named scout sighting is one leader."""
    report = trn_parse.scout_report(raw, province)
    visible, _ = _visible_enemy_units(raw, province, nation)
    if visible and (report.total is None or len(visible) >= report.total * 0.9):
        rows = [(s['type'], s['src_uid']) for s in visible if s['master'] <= 0]
        if leaders is not None:
            known = _visible_leaders(raw, visible, report)
            leaders.update((i, known[uid]) for i, (_, uid) in enumerate(rows) if uid in known)
        return rows
    entries = estimated_scout_units(report)
    rows = [(kind, None) for kind, count in entries for _ in range(count)]
    if leaders is not None:
        names = dict(report.commanders)
        for i, (kind, _) in enumerate(rows):
            if kind in names:
                leaders[i] = names.pop(kind)
    return rows


def enemy_army(raw: bytes, enemy_cfg: dict,
                report_records: list[dict] | None = None,
                extra_start: list[int] | None = None,
                enemy_nation: int | None = None, manual_indices=None, orders=None, origins=None
                ) -> tuple[list[int], list[dict], dict | None]:
    """Reconstruct scouted units and observed battle formations.

    The scout report names every garrison type (the decrypted report text is
    matched against the Inspector names in data/units.csv, singular or
    plural) but stores exact counts only for the top two.  The remaining
    types take their count from the report's own garrison size.

    A province with no scout report at all falls back to the .trn unit table
    (``_visible_enemy_units``): that is what a province looks like when we
    hold the fort but the enemy holds the land -- the game shows the besieging
    army directly, without writing an intel record.  ``enemy_nation`` is what
    those records are filtered by.

    A named leader in a scout report can be a promoted soldier. Use
    Inspector roles only for unidentified sightings. For private turns and
    battle reports the individual commander records determine the roles.
    Returns (army, commanders, god), with indices into the expanded army.
    """
    army: list[int] = []
    cmdrs: list[dict] = []
    god: dict | None = None
    # Synthetic source uids for mounts a scout report only implies.  A report
    # names the rider type, never its mount; ``mountmnr`` in units.csv is the
    # mount type.  The pair needs a link at +81, and apply_master_chain only
    # rewrites links written as a positive source uid, so each synthesized
    # rider gets an id no real .trn uid can collide with.
    synthetic_uid = 9_000_000

    def scout_specs(unit_type: int) -> list[int | dict]:
        """Rider (and its mount) for a unit known only by type.

        Visible .trn records carry their own mount chain and never come here.
        A mounted type is written as a rider spec plus a mount spec, exactly
        like the battle-report path appends VCR mounts: without the extra
        record the host keeps the rider bare (Bird Knights lost their War
        Birds, Heavy Cavalry their Destriers).
        """
        nonlocal synthetic_uid
        unit = gamedata.units()[unit_type]
        if not unit.mount:
            return [unit_type]
        synthetic_uid += 1
        src = synthetic_uid
        return [{'type': unit_type, 'master': -2, 'rider': 1,
                 'src_uid': src},
                {'type': unit.mount, 'master': src, 'rider': 0}]

    def add(unit_type: int, count: int, where: str,
            spec: dict | None = None, leader: str | None = None) -> None:
        nonlocal god
        unit = gamedata.units()[unit_type]
        role = unit_role(unit_type)
        if role == 'pretender':
            if god is not None:
                # A nation has one god.  Extra sighted chassis are not copied
                # as troops either: an immobile chassis would sit in the
                # province forever as a statue-soldier and distort the battle.
                print(f'  NOTE: {where}: {unit_type} ({unit.name}) is a god '
                      f'chassis, but the enemy god is already decided; '
                      f'skipped (a nation has one god)')
                return
            god = {'id': unit_type, 'where': where, 'name': None}
            print(f'  {where}: {unit_type} ({unit.name}) is a god chassis '
                  f'-- taken as the enemy pretender')
            if count > 1:
                print(f'  NOTE: {where}: {count} x {unit_type} ({unit.name}) '
                      f'sighted; one is taken as the god, the other '
                      f'{count - 1} skipped')
            return
        for i in range(count):
            named = leader if i == 0 else None
            if role == 'cmdr' or named is not None:
                cmdrs.append({'id': unit_type, 'index': len(army),
                              'label': f'{where}: {unit.name}',
                              'name': named or unit.name.encode('utf-8').decode('latin1'),
                              'paths': unit.paths, 'cmdr_override': True, 'base': 0})
            if spec is not None:
                army.append(spec)
            else:
                army.extend(scout_specs(unit_type))

    provs = enemy_cfg.get('provinces') or []
    if isinstance(provs, int):
        provs = [provs]
    battle_pick_provs = {int(p['province'])
                         for p in battle_reports.battle_picks(
                             enemy_cfg['picks'])}
    current = {p['province']: p for p in enemy_cfg['picks'] or []
               if p.get('kind') == 'own'}
    if current:
        god_uid = current_god(raw, enemy_nation)
        design = god_records.design_for_or_none(raw, enemy_nation) if god_uid else None
        squads = order_squads(orders)
    manual_picks = {p['province']: p for p in enemy_cfg['picks'] or []
                    if p.get('selection') is not None}
    tracked_scouts = {p['province']: p for p in enemy_cfg['picks'] or []
                      if p.get('kind') == 'scout' and p.get('_track')}
    formations = {p['province']: p for p in enemy_cfg['picks'] or [] if 'formation' in p}

    def add_formation(choice):
        units = independent.members(choice)
        chosen = independent.selected(choice, units)
        refs = roster.tracking_refs(choice, [u.identity() for u in units])
        leaders = {}
        for i in chosen:
            member = units[i]
            index = len(army)
            if member.leader is None:
                spec = dict(id=member.kind, index=index, base=0, label=where,
                            name=member.name.encode('utf-8').decode('latin1'),
                            paths=gamedata.units()[member.kind].paths,
                            squads={}, gear=member.gear)
                leaders[i] = spec
                cmdrs.append(spec)
            elif member.leader in leaders:
                squads = leaders[member.leader]['squads']
                squads.setdefault(member.slot, []).append(index)
            if i in refs and origins is not None:
                origins[index] = refs[i]
            # Roles are explicit in the book. The same type can occur as
            # both a commander and an ordinary soldier in a single group.
            army.extend(scout_specs(member.kind))
            # A confirmed formation is an explicit selection, including
            # mages without squads when the independents are attacking.
            if manual_indices is not None:
                manual_indices.update(range(index, len(army)))
        plan = choice['formation']
        print(f"  independent formation province {choice['province']}: "
              f"{plan['base']} + {plan['extra']}, {len(chosen)} units, {len(leaders)} commanders")

    def mark_scout(prov, start):
        if prov not in tracked_scouts or origins is None:
            return
        pick = tracked_scouts[prov]
        candidates = scout_candidates(scout_raw, prov, enemy_nation)
        refs = roster.tracking_refs(pick, candidates)
        # The scout writer expands mounted units and reserves a separate god slot.
        slots = iter((j, s.get('type') if isinstance(s, dict) else s)
                     for j, s in enumerate(army[start:], start)
                     if not isinstance(s, dict) or s.get('master', 0) <= 0)
        for i in roster.selected(pick, candidates):
            kind = candidates[i][0]
            if unit_role(kind) == 'pretender':
                if god and god['where'] == where and 'origin' not in god:
                    god['origin'] = refs.get(i)
                continue
            j, written = next(slots, (None, None))
            if kind != written:
                raise ValueError(f'省 {prov} 侦察名单已变化，请重新选择关键单位')
            if i in refs:
                origins[j] = refs[i]

    for prov in provs:
        prov = int(prov)
        if prov in battle_pick_provs:
            print(f'  province {prov}: battle report picked; the scout '
                  f'report is not copied')
            continue
        where = f'scout report province {prov}'
        pick = manual_picks.get(prov)
        if prov in current:
            # A private turn has exact identities. Reuse the detailed commander
            # and squad writer, bypassing scout estimates and type heuristics.
            selected = own_selection(raw, current[prov])
            marked = own_origins(raw, current[prov])
            rows = without_debug(raw, province_records(raw, [prov], enemy_nation))
            for row, spec in zip(rows, army_unitspecs(raw, rows)):
                uid = row['uid']
                if (spec['master'] if spec['master'] > 0 else uid) not in selected:
                    continue
                if uid in marked and origins is not None:
                    origins[len(army)] = marked[uid]
                if pick and manual_indices is not None:
                    manual_indices.add(len(army))
                if report_records is not None:
                    report_records.append(dict(row, comp_index=len(army), current=True,
                                               pretender=uid == god_uid, report_squad=squads.get(uid),
                                               com=commander_io.source_com(
                                                   orders, raw, uid,
                                                   god_name=design['god'] if design and uid == god_uid else '')))
                army.append(spec)
            continue
        scout_raw = enemy_cfg.get('_scout_raw', raw)
        if prov in formations:
            add_formation(formations[prov])
            continue
        if pick:
            before = len(army)
            leaders = {}
            candidates = scout_candidates(scout_raw, prov, enemy_nation, leaders=leaders)
            chosen = roster.selected(pick, candidates)
            uids = {candidates[i][1]: leaders.get(i) for i in chosen if candidates[i][1] is not None}
            if uids:
                visible, _ = _visible_enemy_units(scout_raw, prov, enemy_nation)
                for spec in roster.with_mounts(visible, uids):
                    if spec['master'] > 0:
                        army.append(spec)
                    else:
                        add(spec['type'], 1, where, spec, uids[spec['src_uid']])
            for i in chosen:
                kind, uid = candidates[i]
                if uid is None:
                    add(kind, 1, where, leader=leaders.get(i))
            if manual_indices is not None:
                manual_indices.update(range(before, len(army)))
            mark_scout(prov, before)
            if god and god['where'] == where:
                god['manual'] = True
                god['name'] = dict(trn_parse.scout_report(scout_raw, prov).commanders).get(god['id'])
            continue
        report = trn_parse.scout_report(scout_raw, prov)
        entries = [[unit_type, count] for unit_type, count in report.units]
        # The .trn unit table wins whenever it lists the enemy nation's units
        # in this province: it is the exact composition the province screen
        # shows, mounts included, while a report only knows the top two types
        # and rounds them ("about N").  The usual reason both exist is that we
        # hold the fort while the enemy holds the land.  An army scouted from
        # afar has no unit table rows, so the report is used then.
        visible, orphans = _visible_enemy_units(scout_raw, prov, enemy_nation)
        # The unit table only wins when it plausibly IS the whole garrison.
        # A report that knows far more units means the few .trn rows are just
        # a sighting (a battle report or adjacent scouting), not the province
        # screen: province 80 had 2 visible rows against a report of about
        # 1150 units, and using them dropped the entire army.
        if visible and (report.total is None
                        or len(visible) >= report.total * 0.9):
            before = len(army)
            known = _visible_leaders(scout_raw, visible, report)
            mounts = 0
            for spec in visible:
                if spec['master'] > 0:
                    # A mount is not a unit of its own: keep its master
                    # chain so apply_master_chain can point it at the
                    # rider's new uid.
                    army.append(spec)
                    mounts += 1
                    continue
                add(spec['type'], 1, where, spec, known.get(spec['src_uid']))
            mark_scout(prov, before)
            units = [s['type'] if isinstance(s, dict) else s
                     for s in army[before:]]
            print(f'  province {prov}: {len(units) - mounts} unit(s) + '
                  f'{mounts} mount(s) from the .trn unit table '
                  f'({sorted(set(units))})')
            if report.total is not None:
                print(f'  NOTE: scout report province {prov} says about '
                      f'{report.total} unit(s); the .trn unit table wins '
                      f'(exact counts, mounts included)')
            if orphans:
                print(f'  NOTE: {orphans} mount(s) in that province have '
                      f'no rider there (the rider is dead or has left); '
                      f'skipped')
            continue
        if not entries:
            if report.total is not None or report.unmatched:
                print(f'  NOTE: {where}: the report names no unit that can be '
                      f'placed; nothing copied for it')
            else:
                print(f'  NOTE: province {prov}: no scout report and no enemy '
                      f'unit of nation {enemy_nation} in the .trn unit table; '
                      f'nothing copied for it')
            continue
        if report.unmatched:
            print(f'  NOTE: scout report province {prov}: no unit in '
                  f'data/units.csv is named {", ".join(report.unmatched)}; '
                  f'skipped')
        guessed = [entry for entry in entries if entry[1] is None]
        _estimate_scout_counts(entries, report.total)
        before = len(army)
        leaders = dict(report.commanders)
        for unit_type, count in entries:
            add(unit_type, count, where, leader=leaders.pop(unit_type, None))
        mark_scout(prov, before)
        if god is not None and god['where'] == where and god['name'] is None:
            god['name'] = dict(report.commanders).get(god['id'])
        units = [s['type'] if isinstance(s, dict) else s
                 for s in army[before:]]
        note = (f'  scout report province {prov}: {len(units)} units '
                f'({sorted(set(units))})')
        if report.total is not None:
            note += f', report says about {report.total}'
        if guessed:
            note += f', counts estimated: {guessed}'
        print(note)
    if extra_start is not None:
        extra_start.append(len(army))
    selected_reports = set()
    report_origins = {}
    report_units, detailed = battle_reports.report_details(
        raw, battle_reports.battle_picks(enemy_cfg['picks']), 'enemy', selected_reports, report_origins)
    if origins is not None:
        origins.update({len(army) + i: ref for i, ref in report_origins.items()})
    if manual_indices is not None:
        manual_indices.update(len(army) + i for i in selected_reports)
    if report_records is not None:
        for i, record in enumerate(detailed):
            if record is not None:
                report_records.append({**record, 'comp_index': len(army) + i})
    # Report records already contain the role for each individual.
    army += report_units
    return army, cmdrs, god
