"""Match replay snapshots to the selected battle and phase."""
from __future__ import annotations

import struct
from itertools import chain, count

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

    Match the replay's own unit and commander vectors by UID. This also
    recovers casualties, renamed leaders and commanders with no squads.
    For incomplete vectors, search the replay for plausible names and
    validate each candidate's equipment and orders.
    """
    start = rep['vcr'] + 7
    end = rep['bcd']
    nations = (rep['attacker'], rep['defender'])
    units = trn_parse.replay_unit_offsets(raw, start, end)
    offsets = commander_io.commander_offsets(raw, units, end)
    if offsets is not None:
        types = {struct.unpack_from('<I', raw, p)[0]: struct.unpack_from('<H', raw, p + 32)[0]
                 for p in units}
        records = []
        for uid, bounds in offsets.items():
            com = commander_io.commander_at(raw, *bounds)
            if commander_io.com_tail_ok(com['tail']):
                records.append(dict(com, type=types.get(uid)))
        return records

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


def _default_commander(kind, uid):
    """Preserve a reported leader even if there is no usable personal record."""
    unit = gamedata.units()[kind]
    tail = bytearray(commander_io.COM_TAIL)
    tail[commander_io.T_PATHS:commander_io.T_PATHS + 10] = bytes(unit.paths)
    struct.pack_into('<5h', tail, commander_io.T_SPELL_SCRIPTS, *([-1] * 5))
    return dict(uid=uid, name=unit.name.encode('utf-8').decode('latin1'),
                slots=[0xffffffff] * 5, squads=[], tail=bytes(tail), estimated=True)


def roster_identity(kind, record):
    """Only real UIDs belong in the preview and the saved roster key."""
    uid = (record or {}).get('uid')
    return kind, uid if uid and uid > 0 else None


def _phase_records(raw, rep, phase, nation, army, snapshots, current, commanders, anonymous):
    """Match a battle's commander and soldier counts separately within each type.

    An ordinary soldier can be a commander in this battle. The replay identifies
    the individual, while the BCD gives separate totals for each role at each
    phase. Taking the first N matching units can resurrect a dead captain or
    leave a surviving one behind. Preserve source order among the selected IDs.
    """
    province = rep['province']
    quotas = rep['start_commanders' if phase == 'before' else 'end_commanders'][nation]
    local = {c['uid']: c for c in commanders}
    # Prefer current IDs (especially for survivors), then recover combatants
    # missing from the national table from this replay alone.
    groups = {}
    for uid, record in current.items():
        snap = snapshots.get(uid)
        if snapshots:
            if not snap or snap['type'] != record['type'] or snap['master'] > 0:
                continue
        elif record['province'] != province:
            continue
        groups.setdefault(record['type'], {})[uid] = record
    for uid, snap in snapshots.items():
        if snap['master'] <= 0:
            groups.setdefault(snap['type'], {}).setdefault(uid, dict(
                uid=uid, type=snap['type'], province=province, nation=nation, pos=None))
    for com in commanders:
        kind, uid = com['type'], com['uid']
        if kind and uid not in snapshots:
            groups.setdefault(kind, {}).setdefault(uid, dict(
                uid=uid, type=kind, province=province, nation=nation, pos=None))

    details = []
    orphans = None
    for kind, count in army.items():
        group = groups.get(kind, {})
        leaders = {uid: local[uid] for uid in group if uid in local}
        required = quotas.get(kind, 0)
        if phase == 'before':
            required = min(count, max(required, len(leaders)))
        if len(leaders) < required:
            # Fall back to the same individual's national record only for
            # missing commander slots. A later promotion cannot change a
            # soldier's role in an earlier battle.
            for uid in group:
                if uid not in leaders and uid in current:
                    com = commander_io.checked_trn_com(raw, uid)
                    if com:
                        leaders[uid] = dict(com, from_turn=True)
                        if len(leaders) == required:
                            break
        if len(leaders) < required:
            # Some partial reports have a commander with UID zero. A squad
            # link establishes its side even when the unit ID is missing.
            if orphans is None:
                squads = {s['squad'] for s in snapshots.values()}
                orphans = [c for c in _orphan_com_candidates(raw, rep)
                           if squads.intersection(c['squads'])]
            unassigned = [uid for uid in group if uid not in leaders
                          and snapshots.get(uid, {}).get('squad') == 0xffffffff]
            available = chain(unassigned, anonymous)
            while len(leaders) < required:
                uid = next(available)
                group.setdefault(uid, dict(uid=uid, type=kind, province=province,
                                           nation=nation, pos=None))
                leaders[uid] = orphans.pop(0) if orphans else _default_commander(kind, uid)
        troops = count - required
        for uid, record in group.items():
            if uid in leaders:
                if not required:
                    continue
                record = dict(record, com=leaders[uid])
                required -= 1
            elif troops:
                troops -= 1
            else:
                continue
            if uid in snapshots:
                record = dict(record, report_squad=snapshots[uid]['squad'])
            details.append(record)
        details.extend([None] * troops)
    return details


def report_details(raw: bytes, entries, side: str, manual_indices=None, origins=None) -> tuple[list[int], list[dict | None]]:
    """Units taken from ``battle_report`` entries, plus visible unit records.

    The BCD gives counts per role. The selected replay identifies the actual
    participants, including casualties. Current province records alone are
    a last resort for partial reports missing both sources.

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
    # A single build can combine several partial reports. Keep temporary
    # transfer keys distinct even when a manual selection skips earlier rows.
    anonymous = count(-1, -1)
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
        snaps_for_side = scan_vcr_snapshots(raw, rep['vcr'], rep['bcd'], side_nat)
        has_vector = bool(snaps_for_side) or trn_parse.replay_unit_offsets(
            raw, rep['vcr'] + 7, rep['bcd']) is not None
        current = {r['uid']: r for r in trn_parse.current_unit_records(raw)
                   if r['nation'] == side_nat}
        candidates = battle_com_candidates(raw, rep)
        if has_vector:
            candidates = [c for c in candidates if c['uid'] in snaps_for_side]
            if not snaps_for_side:
                current = {}
        else:
            # Partial replays lack the vector that identifies the side of
            # each commander. Retain the legacy section order in this case.
            totals = rep['start_commanders']
            first = 0 if side_nat == rep['defender'] else sum(totals[rep['defender']].values())
            candidates = candidates[first:first + sum(totals[side_nat].values())]

        # A missing or placeholder BCD list can be recovered from this
        # battle's opening vector, never from another fight at the same site.
        # The vector does not tell us who survived.
        if phase == 'before' and snaps_for_side and (
                not army or (len(army) == 1 and not any(s['type'] in army
                                                       for s in snaps_for_side.values()))):
            army = {}
            for snap in snaps_for_side.values():
                if snap['master'] <= 0:
                    kind = snap['type']
                    army[kind] = army.get(kind, 0) + 1
        if army:
            picked_units = [kind for kind, count in army.items() for _ in range(count)]
            detailed = _phase_records(raw, rep, phase, side_nat, army, snaps_for_side,
                                      current, candidates, anonymous)
        elif has_bcd or has_vector:
            picked_units = []
        else:
            # Only partial files without either source need a province fallback.
            detailed = [dict(r, com=commander_io.checked_trn_com(raw, r['uid']))
                        for r in current.values() if r['province'] == prov
                        and struct.unpack_from('<i', raw, r['pos'] + 85)[0] <= 0]
            picked_units = [r['type'] for r in detailed]
        if army and phase == 'before':
            # A truncated start list can omit the leader of a copied squad.
            need = set()
            for r in detailed:
                if not r:
                    continue
                sq = r.get('report_squad')
                if sq is None and r['pos'] is not None:
                    sq = struct.unpack_from('<I', raw, r['pos'] + 32)[0]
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
                                 'hp': snaps_for_side.get(c['uid'], {}).get('hp')})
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
        survivors = current if phase == 'after' else {}
        for i, (kind, record) in enumerate(zip(picked_units, detailed, strict=True)):
            if not record:
                continue
            uid = record['uid']
            snap = snaps_for_side.get(uid)
            if snap:
                record = dict(record, pretender=snap['pretender'])
            elif record['pos'] is not None:
                record = dict(record, pretender=struct.unpack_from(
                    '<H', raw, record['pos'] + 46)[0] == 636)
            else:
                # Only an anonymous commander with no unit record needs a
                # type-based estimate. A known soldier keeps its own role.
                record = dict(record, pretender=bool(record.get('com'))
                              and kind in gamedata.pretender_chassis())
            state = None
            if phase == 'before':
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
            identities = [roster_identity(kind, r)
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
                        nation: int, *, validate_province: int | None = None) -> dict[int, dict]:
    """Scan VCR snapshot records inside a battle report block.

    A VCR snapshot is a 173-byte ftherlnd-like unit record written before
    the BCD block.  Field offsets (verified against real saves):
        +0  u32 unit id
        +28 u32 squad id (0xFFFFFFFF = no squad)
        +32 u16 unit type
        +36 u16 province
        +42 u16 pretender flag (636)
        +64 u16 owning nation

    The player's own .trn carries only its own units plus enemies it can
    see, so the VCR is the *only* source for squad ids and uid/type pairs
    of unseen enemy units.

    Returns ``{uid: {'type': int, 'squad': int, 'province': int, 'hp': int,
    'master': int, 'rider': int}}`` for every snapshot matching ``nation``.
    ``master`` is the 4-byte link at ``+81`` (positive = this record is a
    mount pointing at its rider's uid, ``-2`` = a rider) and ``rider`` is the
    ``0x80`` bit of ``+25``; both are needed to rebuild a mounted pair.

    Arena validation checks both sides of the packed vector for live type
    zero units before filtering by nation or known unit type.
    """
    out: dict[int, dict] = {}
    seg = raw[vcr_start:bcd_start]
    offsets = trn_parse.replay_unit_offsets(seg, 0, len(seg))
    if offsets is None:
        # Older or partial reports can lack the packed-vector marker.
        validate_province = None  # Unaligned bytes cannot prove a unit exists.
        offsets = range(len(seg) - trn_parse.TRN_STRIDE + 1)
    for pos in offsets:
        uid = struct.unpack_from('<I', seg, pos)[0]
        if not (1 <= uid < 10_000_000):
            continue
        sq = struct.unpack_from('<I', seg, pos + 28)[0]
        typ = struct.unpack_from('<H', seg, pos + 32)[0]
        prov = struct.unpack_from('<H', seg, pos + 36)[0]
        nat = struct.unpack_from('<H', seg, pos + 64)[0]
        if (typ == 0 and prov == validate_province
                and struct.unpack_from('<i', seg, pos + 66)[0] == -1):
            raise ValueError(f'省份 {prov} 的回放中有 no one 占位单位参战（单位 ID {uid}）')
        if (typ in gamedata.units()
                and 1 <= prov <= 5000
                and nat == nation):
            out[uid] = {'type': typ, 'squad': sq, 'province': prov,
                        'pretender': struct.unpack_from('<H', seg, pos + 42)[0] == 636,
                        'veteran': veterans.read(seg, pos),
                        'hp': struct.unpack_from('<H', seg, pos + 34)[0],
                        'master': struct.unpack_from('<i', seg, pos + 81)[0],
                        'rider': 1 if (seg[pos + 25] & 0x80) else 0}
    return out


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
            # A linked record can be another rider on the same mount.
            mount.update(src_uid=uid, master=master, rider=info['rider'])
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
