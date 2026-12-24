"""Match replay snapshots to the selected battle and phase."""
from __future__ import annotations

import struct

from .. import gamedata, roster, trn_parse, veterans
from . import commander_io, layout


# ``picks`` may also carry the GUI's non-battle choices
# (``copy`` = "own"/"scout").  Only these values describe a battle report;
# every consumer of the list that expects attacker/defender/seq filters with
# :func:`battle_picks` first.
BATTLE_COPIES = {'attacker', 'defender', 'both'}


def battle_picks(picks) -> list[dict]:
    """The battle-report entries of a mixed pick list."""
    return [p for p in (picks or [])
            if str(p.get('copy', '')).strip().lower() in BATTLE_COPIES]


def _vcr_unit_type(raw: bytes, uid: int, lo: int, hi: int,
                   nations: tuple[int, ...] | None = None) -> int | None:
    """Unit type of a battle participant, read from its VCR snapshot record.

    A commander of the copied side usually has no record in the player's .trn
    unit table (only the player's own units and visible enemies are listed).
    The VCR carries its own 173-byte snapshot: uid at ``q``, squad at
    ``q + 28`` (``-1`` for a commander), type at ``q + 32``, province at
    ``q + 36`` and nation at ``q + 64``.  These are four bytes earlier than
    the .trn record layout -- reading ``q + 36`` as the type silently matched
    province ids and returned None for every commander, which dropped all of
    them into the "unknown type" spare pool and handed each one a random
    other commander's com record.

    This type is what aligns a VCR com record (name, magic paths, equipment)
    with the right unit slot.
    """
    pat = struct.pack('<I', uid)
    q = raw.find(pat, lo, hi)
    while q >= 0:
        if q + 68 > len(raw):
            return None
        typ = struct.unpack_from('<H', raw, q + 32)[0]
        prov = struct.unpack_from('<H', raw, q + 36)[0]
        nat = struct.unpack_from('<H', raw, q + 64)[0]
        if (typ in gamedata.units()
                and 1 <= prov <= trn_parse.province_max()
                and (nations is None or nat in nations)
                and raw[q + 28:q + 32] == b'\xff\xff\xff\xff'):
            return typ
        q = raw.find(pat, q + 1, hi)
    return None


def battle_com_candidates(raw: bytes, rep: dict) -> list[dict]:
    """Commander records carried in a report's VCR block.

    A battle casualty has no 173-byte unit record, but the VCR still carries
    its complete com record (name, squads, orders and equipment) next to the
    surviving commanders.  The whole ``[vcr, bcd)`` segment is searched: on a
    big battle the block is far larger than the 8 KiB window that used to be
    scanned before the BCD head (province 61: 201 records spread over ~45 KiB),
    and a narrow window left most commanders without a com record -- the host
    then treated them as plain soldiers.

    A strict pass accepts only names that look like a word (upper case then
    lower case).  A few records in a real save carry a placeholder name in
    lower case ("redmage") or with a space ("sss lock"); a second, relaxed
    pass fills in the uids still missing, guarded by a valid comid and a
    well-formed tail (see :func:`com_tail_ok`) so unrelated text cannot
    qualify.
    """
    start = rep['vcr'] + 7
    end = rep['bcd']
    nations = (rep['attacker'], rep['defender'])

    def scan(relaxed: bool) -> dict[int, dict]:
        found: dict[int, dict] = {}
        i = raw.find(b'\x4f', start, end - 4)
        while i >= 0:
            uidpos = i + 1
            uid = struct.unpack_from('<I', raw, uidpos)[0]
            slots = struct.unpack_from('<5I', raw, uidpos + 4)
            if (1 <= uid < 1_000_000
                    and all(s == 0xFFFFFFFF or s < 10_000_000
                            for s in slots)
                    and uidpos + commander_io.COM_BODY <= end):
                # Find the nearest plausible start of the XOR-encoded name.
                # In particular, do not call trn_commander(uid): that
                # returns the last record for the uid elsewhere in the .trn
                # and misses this VCR-local record (which is the one carrying
                # battle-time equipment).
                name_start = None
                name = ''
                for p in range(i - 1, max(start, i - 64), -1):
                    if p < 4:
                        continue
                    decoded = bytes(b ^ layout.XOR for b in raw[p:i]).decode('latin1')
                    comid = struct.unpack_from('<I', raw, p - 4)[0]
                    if not (len(decoded) >= 2 and decoded.isprintable()
                            and comid < 100_000):
                        continue
                    if relaxed:
                        # Reject zero padding (0x00 decodes to "O") and the
                        # 0xFF padding of an unrelated block (0xFF decodes to
                        # "°"): a real placeholder name is plain ASCII and
                        # sits behind a non-zero comid.
                        if (raw[p] == 0 or comid == 0
                                or not all(32 <= ord(ch) < 127
                                           for ch in decoded)):
                            continue
                    elif not commander_io.personal_name_like(decoded):
                        continue
                    name_start = p
                    name = decoded
                    break
                if name_start is not None and name_start - 4 >= start:
                    record_start = name_start - 4
                    tail = raw[uidpos + 24:uidpos + 24 + commander_io.COM_TAIL]
                    if commander_io.com_tail_ok(tail):
                        found[uid] = {
                            'start': record_start,
                            'end': uidpos + commander_io.COM_BODY,
                            'comid': struct.unpack_from(
                                '<I', raw, record_start)[0],
                            'name': name,
                            'uid': uid,
                            'slots': list(slots),
                            'squads': [s for s in slots
                                       if s != 0xFFFFFFFF],
                            'tail': tail,
                            'type': _vcr_unit_type(raw, uid, rep['vcr'],
                                                   end, nations),
                        }
            i = raw.find(b'\x4f', i + 1, end - 4)
        return found

    found = scan(False)
    for uid, candidate in scan(True).items():
        found.setdefault(uid, candidate)
    return sorted(found.values(), key=lambda c: c['start'])


def _orphan_com_candidates(raw: bytes, rep: dict) -> list[dict]:
    """Personal-name com records whose unit uid field is 0.

    A few battle reports carry a commander whose com block entry has no unit
    id (uid 0), while the BCD still lists the unit.  The name and the whole
    equipment/script tail are present; only the link is missing, so the
    type-based spare lookup never sees it and the commander used to fall
    through as an ordinary unit.  The god title record also has uid 0, hence
    the single-token personal-name filter.  The caller pairs these by squad,
    which is still recorded in the slots.
    """
    start, end = rep['vcr'] + 7, rep['bcd']
    found: list[dict] = []
    seen: set[int] = set()
    i = raw.find(b'\x4f', start, end - 4)
    while i >= 0:
        uidpos = i + 1
        if uidpos + 4 + 20 + commander_io.COM_TAIL <= end and \
                struct.unpack_from('<I', raw, uidpos)[0] == 0:
            name = None
            name_start = 0
            for p in range(i - 1, max(start, i - 64), -1):
                decoded = bytes(b ^ 0x4F for b in raw[p:i]).decode('latin1')
                if not 3 <= len(decoded) <= 24:
                    continue
                if not all(32 <= ord(ch) < 127 for ch in decoded):
                    continue
                if not decoded[0].isupper() or any(c in ' ,' for c in decoded):
                    continue
                if struct.unpack_from('<I', raw, p - 4)[0] >= 100000:
                    continue
                name = decoded
                name_start = p
                break
            if name is not None and name_start not in seen:
                slots = list(struct.unpack_from('<5I', raw, uidpos + 4))
                tail = raw[uidpos + 24:uidpos + 24 + commander_io.COM_TAIL]
                if commander_io.com_tail_ok(tail) and any(s != 0xFFFFFFFF for s in slots):
                    seen.add(name_start)
                    found.append({
                        'start': name_start - 4,
                        'end': uidpos + commander_io.COM_BODY,
                        'comid': struct.unpack_from('<I', raw,
                                                    name_start - 4)[0],
                        'name': name, 'uid': 0,
                        'slots': slots,
                        'squads': [s for s in slots if s != 0xFFFFFFFF],
                        'tail': tail, 'type': None,
                    })
        i = raw.find(b'\x4f', i + 1, end - 4)
    return found


_NEUTRAL_ALIASES = frozenset({
    'neutral', 'neutrals', 'indie', 'indies', 'independent', 'independents',
    '中立', '中立方', '中立国',
})


def _side_nation(value, field: str, province: int) -> int:
    """Resolve a battle_report ``attacker``/``defender`` value to a nation id.

    The .trn stores the numeric nation id (independents/neutral provinces are
    nation 0), but writing ``0`` in the config is not self-explanatory, so the
    symbolic aliases above are also accepted, as is a unique nation name from
    nations.csv (e.g. ``"Independents"``).  Everything else is a hard error.
    """
    if isinstance(value, bool):
        raise ValueError(
            f'battle report at province {province}: "{field}" {value!r} is '
            f'not a nation id')
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError:
            pass
        if text.lower() in _NEUTRAL_ALIASES:
            return 0
        matches = [n.id for n in gamedata.nations().values()
                   if n.name.lower() == text.lower()]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(
                f'battle report at province {province}: "{field}" {value!r} '
                f'matches several nations {matches}; use the nation id')
    raise ValueError(
        f'battle report at province {province}: "{field}" must be a nation '
        f'id, a unique nation name, or a neutral alias '
        f'{sorted(_NEUTRAL_ALIASES)}; got {value!r}')


def nation_text(nation: int) -> str:
    """``id (name)`` for an error/log label; neutral shows as Independents."""
    nat = gamedata.nations().get(nation)
    return f'{nation} ({nat.name})' if nat else str(nation)


def _report_label(i: int, rep: dict) -> str:
    return (f'seq {i}: defender {nation_text(rep["defender"])} vs '
            f'attacker {nation_text(rep["attacker"])} '
            f'(cstlmode {rep["cstlmode"]}, seed {rep["seed"]})')


def selected_report(raw: bytes, br: dict) -> tuple[int, dict]:
    """Keep the original province-wide report index when matching nations."""
    prov = int(br['province'])
    reports = trn_parse.battle_reports(raw, prov)
    if not reports:
        raise ValueError(f'no battle report at province {prov}')
    cand = list(enumerate(reports))
    want_attacker = (_side_nation(br['attacker'], 'attacker', prov)
                     if 'attacker' in br else None)
    want_defender = (_side_nation(br['defender'], 'defender', prov)
                     if 'defender' in br else None)
    if want_attacker is not None or want_defender is not None:
        cand = [(i, r) for i, r in cand
                if (want_attacker is None or r['attacker'] == want_attacker)
                and (want_defender is None or r['defender'] == want_defender)]
        if not cand:
            raise ValueError(
                f'no battle report at province {prov} with attacker '
                f'{want_attacker if want_attacker is not None else "any"} '
                f'/ defender '
                f'{want_defender if want_defender is not None else "any"}; '
                f'in file: '
                + '; '.join(_report_label(i, r) for i, r in enumerate(reports)))
    if 'seq' in br:
        seq = int(br['seq'])
        picked = [(i, r) for i, r in cand if i == seq]
        if not picked:
            raise ValueError(
                f'no battle report seq {seq} at province {prov} '
                f'({len(reports)} in file): '
                + '; '.join(_report_label(i, r) for i, r in enumerate(reports)))
        cand = picked
    if len(cand) > 1:
        raise ValueError(
            f'{len(cand)} battle reports at province {prov} match; '
            'add "attacker"/"defender" (or "seq") to pick one: '
            + '; '.join(_report_label(i, r) for i, r in enumerate(reports)))
    return cand[0]


def selected_snapshots(raw: bytes, entry: dict) -> dict[int, dict]:
    """Read mounts and squad IDs from the same report as the copied army."""
    raw = entry.get('_report_raw', raw)
    _, rep = selected_report(raw, entry)
    return scan_vcr_snapshots(raw, rep['vcr'], rep['bcd'], rep[entry['copy']])


def report_details(raw: bytes, entries, side: str, manual_indices=None, origins=None) -> tuple[list[int], list[dict | None]]:
    """Units taken from ``battle_report`` entries, plus visible unit records.

    The BCD block is the only source for a wiped-out side.  When the copied
    side is still present in the province, however, its 173-byte unit records
    carry the uids needed to transplant commander names, squads and equipment;
    some reports (for example a defender that held the province) omit that
    side from the BCD block entirely, so visible records are also the fallback
    for an empty BCD side.

    ``timing`` picks which BCD list is copied: ``'before'`` (default) is the
    army at battle start, ``'after'`` only the units left when the battle
    ended.  A side whose whole army died has an empty ``'after'`` list, and
    that is copied as-is -- falling back to the visible records would bring
    the dead units back.
    """
    if isinstance(entries, dict):  # legacy single-object form
        entries = [entries]

    units: list[int] = []
    all_details: list[dict | None] = []
    default_raw = raw
    for br in entries:
        raw = br.get('_report_raw', default_raw)
        # Match commanders and squads within this report only.
        detailed: list[dict | None] = []
        prov = int(br['province'])
        seq, rep = selected_report(raw, br)
        copy = br.get('copy')
        if copy not in ('attacker', 'defender'):
            raise ValueError(
                f'battle report at province {prov}: "copy" must be '
                f'"attacker" or "defender", got {copy!r} '
                f'({_report_label(seq, rep)})')
        side_nat = rep[copy]
        phase = br.get('timing', 'before')
        if isinstance(phase, dict):        # per nation, from the selected report
            phase = phase.get(side_nat, phase.get(str(side_nat), 'before'))
        if phase not in ('before', 'after'):
            raise ValueError(
                f'battle report at province {prov}: "timing" must be '
                f'"before" or "after", got {phase!r}')
        army = rep['end' if phase == 'after' else 'start'][side_nat]
        # Distinguishes "the BCD block lists no such side at all" (fall back to
        # the visible records) from "every unit of that side died" (copy
        # nothing when the survivors are wanted).
        has_bcd = bool(rep['start'][side_nat] or rep['end'][side_nat])
        # Some reports store the defender's start list as one sentinel type
        # (aju p75: 258 x type 1, a Logrian Slinger, while the VCR holds 340
        # Utgard units of 20+ types).  The VCR snapshot block is authoritative
        # for who fought; when the BCD type is absent from it, rebuild the
        # before-battle army from the snapshots instead of copying a bogus
        # single-type stack.  "after" is never rebuilt: snapshots are the
        # battle start, not the survivors.
        snaps_for_side = scan_vcr_snapshots(raw, rep['vcr'], rep['bcd'],
                                             side_nat)
        if army and phase == 'before' and len(army) == 1 and snaps_for_side:
            only = next(iter(army))
            if not any(s.get('type') == only
                       for s in snaps_for_side.values()):
                rebuilt: dict[int, int] = {}
                for snap in snaps_for_side.values():
                    unit_type = snap.get('type')
                    if unit_type:
                        rebuilt[unit_type] = rebuilt.get(unit_type, 0) + 1
                if rebuilt:
                    print(f'  NOTE: battle report {prov} [{_report_label(seq, rep)}]: '
                          f'BCD start list for {nation_text(side_nat)} is a '
                          f'single type {only} that is absent from the VCR '
                          f'snapshots; rebuilding {sum(rebuilt.values())} '
                          f'unit(s) from the snapshots')
                    army = rebuilt
        side_records = [r for r in trn_parse.unit_records(raw)
                        if r['province'] == prov and r['nation'] == side_nat]
        cmdr_table = rep['end_commanders' if phase == 'after'
                          else 'start_commanders']
        if army:
            picked_units = []
            by_type: dict[int, list[dict]] = {}
            for record in side_records:
                by_type.setdefault(record['type'], []).append(record)

            # Select the com records by the SIDE each belongs to, read from the
            # VCR snapshot (uid -> nation), never by a positional slice.  The
            # candidate list is ordered by byte position, which is
            # attacker-first in this save, so the old "defender-first" offset
            # grabbed the other side's commanders -- that is exactly why
            # Meliath (the attacker's commander) got no com at all.
            side_uids = set(snaps_for_side)
            candidates = [c for c in battle_com_candidates(raw, rep)
                          if c['uid'] in side_uids]
            if not candidates:
                # No usable snapshot block: keep the old positional split so
                # behaviour is unchanged for older reports.
                def_cmdrs = sum(
                    cmdr_table[rep['defender']].values())
                side_cmdrs = sum(
                    cmdr_table[side_nat].values())
                first = 0 if side_nat == rep['defender'] else def_cmdrs
                candidates = battle_com_candidates(
                    raw, rep)[first:first + side_cmdrs]

            # A com record is aligned to a unit slot by unit TYPE, read from
            # the VCR snapshot of that uid.  "No unit record in this province"
            # does NOT mean "dead": the player's .trn only lists the player's
            # own units plus enemies it can see, so every commander of the
            # copied side is normally absent here even when it survived the
            # battle (province 253: Nergash and Fritjof both lived).  Never
            # hand a com record to a commander of another type: it carries
            # that commander's name, magic paths and equipment.
            used_uids = {r['uid'] for recs in by_type.values() for r in recs}
            spare_by_type: dict[int | None, list[dict]] = {}
            for c in candidates:
                if c['uid'] not in used_uids:
                    spare_by_type.setdefault(c.get('type'), []).append(c)
            commander_types = cmdr_table[side_nat]
            orphan_coms = _orphan_com_candidates(raw, rep)
            orphan_uid = -1

            segment = raw[rep['vcr']:rep['bcd']]
            # VCR snapshot block: uid → {type, squad, province} for EVERY
            # unit of side_nat that fought this battle, including ones the
            # player cannot see (no .trn record).  We use it to fill the
            # missing slots of invisible troops that would otherwise land
            # as bare None entries and lose their unit identity AND their
            # squad attachment when the formation is assembled below.
            vcr_snaps = snaps_for_side
            vcr_by_type: dict[int, list[int]] = {}
            for uid, info in vcr_snaps.items():
                vcr_by_type.setdefault(info['type'], []).append(uid)
            vcr_used: set[int] = set()
            for t, count in army.items():
                picked_units += [t] * count
                candidates_for_type = by_type.get(t, [])
                if t in vcr_by_type:
                    # On either side a visible unit of the same type may have
                    # fought in a different battle. Its ID can also occur as
                    # unrelated bytes in this report. Reserve missing slots
                    # for the actual participants recorded in the snapshot.
                    visible = [r for r in candidates_for_type
                               if r['uid'] in vcr_snaps
                               and vcr_snaps[r['uid']]['type'] == t]
                else:
                    mentioned = [r for r in candidates_for_type
                                 if struct.pack('<I', r['uid']) in segment]
                    visible = mentioned or candidates_for_type
                picked = visible[:count]
                detailed += picked
                for r in picked:
                    vcr_used.add(r['uid'])
                missing = count - len(picked)
                for _ in range(missing):
                    # Troops, and own-side commanders, are filled from the VCR
                    # snapshot block first: the snapshot carries the exact uid
                    # that fought, so a commander keeps its own com record
                    # (name, equipment, script) instead of a same-type one.
                    # A common commander type (e.g. Fortune Teller) has many
                    # instances, and type-only pairing attached "Meliath"'s com
                    # to a different slot once the province's own records were
                    # no longer copied.  Enemy commanders keep the spare-com
                    # path: they are not visible in the .trn, so the VCR com
                    # block is their only source.
                    pool = [u for u in vcr_by_type.get(t, [])
                            if u not in vcr_used]
                    if pool and (t not in commander_types or side == 'own'):
                        uid = pool.pop(0)
                        vcr_used.add(uid)
                        # The same commander must not also be taken from the
                        # spare com pool below: it would produce two com
                        # records pointing at one unit, which the host
                        # rejects with "bc: twin commanders" (Dryops, MA
                        # Phlegra's 6th Oppressor, was copied twice).
                        for bucket in spare_by_type.values():
                            bucket[:] = [c for c in bucket
                                         if c['uid'] != uid]
                        detailed.append({
                            'uid': uid, 'type': t, 'province': prov,
                            'nation': side_nat, 'pos': None,
                            'hp': vcr_snaps[uid]['hp']})
                        continue
                    if t in commander_types:
                        com = _take_spare_commander(spare_by_type, t)
                        if com is None and orphan_coms:
                            # The uid-less com's squad is still readable, so
                            # it can be assigned to this side when any of its
                            # squads fought here.  It carries the missing
                            # commander's name, equipment and script.
                            side_squads = {s['squad']
                                           for s in snaps_for_side.values()}
                            for k, orphan in enumerate(orphan_coms):
                                if any(sq in side_squads
                                       for sq in orphan['squads']):
                                    com = orphan_coms.pop(k)
                                    unit = gamedata.units().get(t)
                                    print(f'  NOTE: {_report_label(seq, rep)}: '
                                          f'paired uid-less com '
                                          f'"{com["name"]}" with the '
                                          f'unmatched {unit.name if unit else t}')
                                    break
                        if com is None:
                            print(f'  NOTE: {_report_label(seq, rep)}: no com record '
                                  f'of type {t} '
                                  f'({gamedata.units()[t].name}) left to align '
                                  f'with this commander; its name and '
                                  f'equipment are not copied')
                            detailed.append(None)
                            continue
                        record_uid = int(com['uid'])
                        if record_uid == 0:
                            record_uid = orphan_uid
                            orphan_uid -= 1
                        detailed.append({
                            'uid': record_uid, 'type': t, 'province': prov,
                            'nation': side_nat, 'pos': None, 'com': com})
                        vcr_used.add(record_uid)
                    else:
                        detailed.append(None)
        elif phase == 'after' and has_bcd:
            # The side fought but has no survivors: copying the visible
            # records here would reintroduce units the battle killed.
            picked_units = []
            print(f'  {side} battle report {prov} [{_report_label(seq, rep)}]: '
                  f'no {copy} {nation_text(side_nat)} unit survived the '
                  f'battle, nothing copied')
        else:
            picked_units = [r['type'] for r in side_records]
            detailed += side_records
            print(f'  battle report block has no {copy} entries; using '
                  f'{len(side_records)} visible .trn record(s)')
        local_com = {c['uid']: c for c in battle_com_candidates(raw, rep)}
        for i, record in enumerate(detailed):
            if record and phase == 'before' and record['uid'] in snaps_for_side:
                # A visible unit may have changed squads after this battle.
                record = {**record, 'report_squad': snaps_for_side[record['uid']]['squad']}
            if record and record['uid'] in local_com:
                record = {**record, 'com': local_com[record['uid']]}
            detailed[i] = record
        if army and phase == 'before':
            # Formation completeness.  The BCD start list can omit a squad
            # leader (its count byte is 0 there even though its squad fought),
            # so the copied troops keep a squad id that no copied commander
            # claims -- the host then leaves them outside any formation.  The
            # VCR com records still name the leader of every squad, so add the
            # leaders of copied squads that the start list does not contain.
            need = set()
            for r in detailed:
                if not r:
                    continue
                sq = r.get('report_squad')
                if sq is None and r['pos'] is not None:
                    sq = struct.unpack_from('<I', raw, r['pos'] + 32)[0]
                elif sq is None and r['uid'] in vcr_snaps:
                    sq = vcr_snaps[r['uid']]['squad']
                if sq is not None and sq != 0xFFFFFFFF:
                    need.add(sq)
            led = set()
            for r in detailed:
                if r and r.get('com'):
                    led.update(r['com']['squads'])
            copied_uids = {r['uid'] for r in detailed if r}
            added = []
            for c in candidates:
                if not need - led:
                    break
                if (c['type'] is None or c['uid'] in copied_uids
                        or not (set(c['squads']) & need)):
                    continue
                picked_units.append(c['type'])
                detailed.append({'uid': c['uid'], 'type': c['type'],
                                 'province': prov, 'nation': side_nat,
                                 'pos': None, 'com': c,
                                 'hp': vcr_snaps.get(c['uid'], {}).get('hp')})
                copied_uids.add(c['uid'])
                led.update(c['squads'])
                added.append(f'{c["name"]} ({gamedata.units()[c["type"]].name})')
            if added:
                print(f'  NOTE: {len(added)} squad leader(s) missing from the '
                      f'battle start list but named by the VCR were added so '
                      f'their squads keep their formation: '
                      f'{"; ".join(added)}')
        # An ID can occur in multiple replays and in the current turn. Never
        # substitute the start snapshot for an unobserved survivor's state.
        survivors = {r['uid']: r for r in trn_parse.current_unit_records(raw)
                     if r['nation'] == side_nat} if phase == 'after' else {}
        for i, (kind, record) in enumerate(zip(picked_units, detailed, strict=True)):
            if not record:
                continue
            uid = record['uid']
            state = None
            if phase == 'before':
                snap = snaps_for_side.get(uid)
                if snap and snap['type'] == kind:
                    state = snap['veteran']
            elif uid in survivors and survivors[uid]['type'] == kind:
                state = veterans.read(raw, survivors[uid]['pos'] + 4)
                if record.get('com') and (com := commander_io.checked_trn_com(raw, uid)):
                    # Retain the replay's formation, items and orders, updating
                    # only a heroic ability gained or strengthened since then.
                    tail = bytearray(record['com']['tail'])
                    start = veterans.HERO_OFFSET
                    tail[start:start+4] = com['tail'][start:start+4]
                    record = dict(record, com=dict(record['com'], tail=bytes(tail)))
            detailed[i] = dict(record, veteran=state, hp=state['hp'] if state else None)
        # Filter last: the VCR can restore omitted leaders during reconstruction.
        manual = br.get('selection') is not None
        if manual or (br.get('_track') and origins is not None):
            identities = [(kind, (r or {}).get('uid'))
                          for kind, r in zip(picked_units, detailed, strict=True)]
            chosen = roster.selected(br, identities)
            if origins is not None and (refs := roster.tracking_refs(br, identities)):
                origins.update({j: refs[i] for j, i in enumerate(chosen, len(units)) if i in refs})
            picked_units = [picked_units[i] for i in chosen]
            detailed = [detailed[i] for i in chosen]
            if manual and manual_indices is not None:
                manual_indices.update(range(len(units), len(units) + len(chosen)))
        print(f'  {side} battle report {prov} [{_report_label(seq, rep)}], copying '
              f'{copy} {nation_text(side_nat)} '
              f'({"before" if phase == "before" else "after"} battle): '
              f'{len(picked_units)} units '
              f'({sorted(set(picked_units))})')
        units += picked_units
        if raw is not default_raw:
            detailed = [dict(r, _report_raw=raw) if r else None for r in detailed]
        all_details.extend(detailed)
    return units, all_details


def scan_vcr_snapshots(raw: bytes, vcr_start: int, bcd_start: int,
                        nation: int) -> dict[int, dict]:
    """Scan VCR snapshot records inside a battle report block.

    A VCR snapshot is a 173-byte ftherlnd-like unit record written before
    the BCD block.  Field offsets (verified against real saves):
        +0  u32 unit id
        +28 u32 squad id (0xFFFFFFFF = commander)
        +32 u16 unit type
        +36 u16 province
        +64 u16 owning nation

    The player's own .trn carries only its own units plus enemies it can
    see, so the VCR is the *only* source for squad ids and uid/type pairs
    of unseen enemy units.

    Returns ``{uid: {'type': int, 'squad': int, 'province': int, 'hp': int,
    'master': int, 'rider': int}}`` for every snapshot matching ``nation``.
    ``master`` is the 4-byte link at ``+81`` (positive = this record is a
    mount pointing at its rider's uid, ``-2`` = a rider) and ``rider`` is the
    ``0x80`` bit of ``+25``; both are needed to rebuild a mounted pair.
    """
    out: dict[int, dict] = {}
    seg = raw[vcr_start:bcd_start]
    offsets = trn_parse.replay_unit_offsets(seg, 0, len(seg))
    if offsets is None:
        # Older or partial reports can lack the packed-vector marker.
        offsets = range(len(seg) - trn_parse.TRN_STRIDE + 1)
    for pos in offsets:
        uid = struct.unpack_from('<I', seg, pos)[0]
        if not (1 <= uid < 10_000_000):
            continue
        sq = struct.unpack_from('<I', seg, pos + 28)[0]
        typ = struct.unpack_from('<H', seg, pos + 32)[0]
        prov = struct.unpack_from('<H', seg, pos + 36)[0]
        nat = struct.unpack_from('<H', seg, pos + 64)[0]
        if (typ in gamedata.units()
                and 1 <= prov <= 5000
                and nat == nation):
            out[uid] = {'type': typ, 'squad': sq, 'province': prov,
                        'veteran': veterans.read(seg, pos),
                        'hp': struct.unpack_from('<H', seg, pos + 34)[0],
                        'master': struct.unpack_from('<i', seg, pos + 81)[0],
                        'rider': 1 if (seg[pos + 25] & 0x80) else 0}
    return out


def _take_spare_commander(pool: dict[int | None, list[dict]],
                          unit_type: int) -> dict | None:
    """The com record of the unit slot of ``unit_type``, matched by type.

    A commander of the copied side normally has no unit record in the player's
    .trn (only the player's own units and visible enemies are listed), so its
    .trn record cannot be used to pair the com record -- the unit is simply not
    visible here, not necessarily dead.  The VCR snapshot of the uid carries
    the type (see :func:`_vcr_unit_type`); matching on it keeps a commander's
    com record -- name, magic paths and equipment -- from landing on a
    commander of a different type.  Province 253 (battle report, attacker 9)
    is the reference case: the Necromancer and the Captain were swapped.

    A candidate whose snapshot record could not be found has type ``None`` and
    is the only fallback.
    """
    for key in (unit_type, None):
        bucket = pool.get(key)
        if bucket:
            return bucket.pop(0)
    return None


def copy_report_mounts(raw: bytes, entries: list[dict], specs: list[dict],
                        copied: dict[int, dict]) -> None:
    """Restore mounts for copied riders without shifting existing army slots.

    The battle roster normally counts riders alone. The replay also contains
    their mounts, linked by source unit ID. apply_master_chain translates
    those links to the new arena IDs after the engine allocates slots.
    """
    linked = set()
    for entry in entries:
        snapshots = selected_snapshots(raw, entry)
        for uid, info in snapshots.items():
            master = info['master']
            if master <= 0 or master not in copied or uid in linked:
                continue
            rider = copied[master]
            mount = copied.get(uid)
            if mount is None:
                timing = entry.get('timing', 'before')
                before = (timing == 'before' if isinstance(timing, str)
                          else 'after' not in timing.values())
                mount = {'type': info['type'], 'hp': info['hp'] if before else None,
                         'veteran': info['veteran'] if before else None}
                specs.append(mount)
            rider.update(src_uid=master, master=-2, rider=1)
            mount.update(src_uid=uid, master=master, rider=0)
            linked.add(uid)
    if linked:
        print(f'  linked {len(linked)} battle report mount(s)')


def split_report_entries(picks: list[dict], own_nation: int
                          ) -> tuple[list[dict], list[dict], set[int]]:
    """Split picks into ``(player_entries, enemy_entries, skipped_provinces)``.

    The rule is per read side, not per province list.  A commander must never
    be copied into both armies (the engine rejects that with "twin
    commanders"):

    * a read side whose nation is the own nation goes to the player army, and
      that province is skipped from the player's current-garrison copy;
    * a read side whose nation is not the own nation goes to the enemy army,
      and that province is skipped from the enemy scout copy (the enemy side
      derives its skip set from the returned enemy entries' provinces).

    ``'both'`` reads the own side and the other side, so it applies both
    rules.  A province in both lists whose pick reads only one side keeps the
    other side's current copy (an enemy-occupied province with our troops in
    the castle: read the enemy -> only the scout is suppressed, the own
    garrison stays).
    """
    player_entries: list[dict] = []
    enemy_entries: list[dict] = []
    skipped: set[int] = set()
    for pick in battle_picks(picks):
        prov = int(pick['province'])
        sides = ([pick['own_side'], pick['other_side']]
                 if pick['copy'] == 'both' else [pick['copy']])
        for side in sides:
            nation = pick['attacker'] if side == 'attacker' else pick['defender']
            entry = {**pick, 'copy': side,
                     'timing': pick.get('timing', {}).get(nation, 'before')}
            if nation == own_nation:
                player_entries.append(entry)
                skipped.add(prov)
            else:
                enemy_entries.append(entry)
    return player_entries, enemy_entries, skipped
