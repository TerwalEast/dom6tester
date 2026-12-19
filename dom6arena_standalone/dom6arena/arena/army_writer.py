"""Allocate units, commanders, mounts and links in the test world."""
from __future__ import annotations

import struct

from .. import gamedata
from . import commander_io, layout


def _valid_com_name(name: bytes) -> bool:
    """Allow two random-name marker bytes as well as printable UTF-8 names."""
    letters = sum(32 <= c < 127 for c in name)
    if letters and len(name) - letters <= 2:
        return True
    # Counting multibyte letters as control bytes truncates the commander
    # chain, allowing later commander ids to be allocated a second time.
    return any(name[skip:].decode("utf-8", "surrogateescape").isprintable()
               for skip in range(min(3, len(name))))


def find_com(data: bytes, base: int, stride: int, count: int, uid: int,
              verbose: bool = False
              ) -> tuple[int, int, int, str, list[int], bytes] | None:
    """The com record of unit ``uid`` in the ftherlnd com chain.

    Walks the same chain as ``scrub_commanders``; returns
    (comid, record offset, unitid field offset, name, squads, tail).

    Unlike ``scrub_commanders`` (which runs BEFORE any records are scrubbed),
    this walker runs AFTER scrubbing.  Scrubbed records and extended dead
    Reserve slots carry ``unitid == 0xFFFFFFFF``.  Those must be skipped, not
    treated as chain terminators, because live records from other nations
    can legitimately appear behind them in the chain.
    """
    pos = base + count * stride
    limit = len(data) - 8
    found_ids = []
    skipped = 0
    while pos + 8 <= limit:
        term = data.find(b'\x4f', pos + 4, pos + 4 + 66)
        if term < 0:
            if verbose:
                print(f'  find_com: no terminator at pos {pos}')
            return None
        uidpos = term + 1
        rec_end = uidpos + commander_io.COM_BODY
        if rec_end > limit:
            if verbose:
                print(f'  find_com: rec_end {rec_end} > limit {limit}')
            return None
        unitid = struct.unpack_from('<I', data, uidpos)[0]
        if unitid == 0xFFFFFFFF:
            # Dead scrubbed record or extended Reserve slot — skip it.
            skipped += 1
            pos = rec_end
            continue
        slots = struct.unpack_from('<5I', data, uidpos + 4)
        if not 0 <= unitid <= count:
            if verbose:
                print(f'  find_com: bad unitid {unitid} '
                      f'(uid={uid}, skipped={skipped})')
            return None
        if not all(s == 0xFFFFFFFF or s < 10_000_000 for s in slots):
            if verbose:
                print(f'  find_com: bad slots at com pos {pos}')
            return None
        name = bytes(b ^ layout.XOR for b in data[pos + 4:term])
        if not name or len(name) > 64:
            if verbose:
                print(f'  find_com: bad name at pos {pos}')
            return None
        if not _valid_com_name(name):
            if verbose:
                print(f'  find_com: non-printable name {name!r} at pos {pos}')
            return None
        comid = struct.unpack_from('<I', data, pos)[0]
        found_ids.append((comid, unitid, name.decode('latin1'), pos))
        if unitid == uid:
            return (comid, pos, uidpos, name.decode('latin1'),
                    list(slots), data[uidpos + 24:rec_end])
        pos = rec_end
    if verbose:
        print(f'  find_com: chain ended, scanned {len(found_ids)} live, '
              f'skipped {skipped} dead (looking for uid={uid})')
        for comid, u, n, p in found_ids:
            mark = ' ***' if u == uid else ''
            print(f'    com {comid:3d} uid {u:3d} {n!r} @ {p}{mark}')
    return None


def scrub_commanders(raw: bytearray, base: int, stride: int, count: int,
                      touched: set[int], keep: set[int],
                      limit: int | None = None,
                      required: int = 0) -> list[tuple[int, int, int]]:
    """Null com records whose commander unit record we rewrote.

    The com table follows the unit table as one back-to-back chain of fixed
    layout (verified byte-for-byte on a fresh two-nation save: comids 1..38
    plus a dead comid -1 slot in front):
        [u32 comid][xor-encoded name][0x4f][u32 unitid]
        [5 x u32 squad slots][181 byte tail]   (205 bytes after the name)
    The chain is parsed FORWARD record by record; names may carry up to two
    non-printing prefix bytes (random-name markers such as 8c d9 seen on
    debug-mod heroes like Ivaldi).  The old search walked comid 0,1,2,... in
    file order and broke at the first comid it could not find, which stopped
    the chain right before those prefixed records (only 5 of ~21 slots were
    scrubbed, so 14 source commanders landed without a com record and lost
    name and equipment).

    A com whose unit was zeroed or turned into a plain troop makes the host
    abort with 'unit2com inconsistency'; the engine marks a dead com with
    unitid -1.  ``keep`` holds the unit ids of the two gods, whose com
    records must survive.

    ``limit`` ends before the nation design array: its u32s (nation ids,
    bless values) must never be overwritten.

    Returns the (comid, record offset, unitid field offset) triples that were
    scrubbed; those slots are re-armed for our own commanders or replaced
    wholesale by transplanted source commander records.
    """
    targets = touched - keep
    scrubbed: list[tuple[int, int, int]] = []
    data = bytes(raw)
    pos = base + count * stride
    limit = len(data) - 8 if limit is None else min(limit, len(data) - 8)
    seen = 0
    max_comid = 0
    while pos + 8 <= limit:
        term = data.find(b'\x4f', pos + 4, pos + 4 + 66)
        if term < 0:
            break
        uidpos = term + 1
        rec_end = uidpos + commander_io.COM_BODY
        if rec_end > limit:
            break
        unitid = struct.unpack_from('<I', data, uidpos)[0]
        slots = struct.unpack_from('<5I', data, uidpos + 4)
        if not 0 <= unitid <= count:
            break
        if not all(s == 0xFFFFFFFF or s < 10_000_000 for s in slots):
            break
        name = bytes(b ^ layout.XOR for b in data[pos + 4:term])
        if not name or len(name) > 64:
            break
        if not _valid_com_name(name):
            break
        comid = struct.unpack_from('<I', data, pos)[0]
        if comid < 0x80000000:
            max_comid = max(max_comid, comid)
        if unitid in targets:
            struct.pack_into('<i', raw, uidpos, -1)
            # The dead slot keeps the old commander's tail, including item
            # slots that may hold stale ids past the item table -- the host
            # validates every record in the chain and aborts with
            # "bad equip" even for this dead one.
            _dead = bytearray(raw[uidpos + 24:rec_end])
            commander_io.sanitize_items(_dead, f'scrubbed com {comid}')
            # The 29-byte squad-layout block at tail+152 still describes the
            # source province's squads and may reference unit ids that have
            # since been reused for ordinary troops (e.g. a Shadow Steed
            # mount whose slot now holds a Dai Bakemono).  The host applies
            # the layout on init even for dead com records and removes the
            # mismatched unit.  Blank it just like com_record(keep_layout
            # =False) does for transplanted commanders.
            _dead[commander_io.T_SQUAD_LAYOUT:] = bytes(commander_io.COM_TAIL - commander_io.T_SQUAD_LAYOUT)
            raw[uidpos + 24:rec_end] = _dead
            # A dead slot (comid -1) stays dead: handing its comid out to a
            # transplanted commander makes the host abort (observed: Afe
            # received comid 4294967295 and hosting failed).  Only live
            # comids are re-armed; shortfall is covered by the extension
            # below.
            if comid < 0x80000000:
                scrubbed.append((comid, pos, uidpos))
        elif unitid <= 0:
            # An already-dead com record (unitid 0 or -1) was never rewired
            # by the build, but its squad-layout block can still carry stale
            # unit references from the fresh arena (e.g. Zarkomand's record
            # pointing at uid 6).  Clear the layout so the host does not
            # recycle or delete a unit it no longer owns.
            _dead = bytearray(raw[uidpos + 24:rec_end])
            _dead[commander_io.T_SQUAD_LAYOUT:] = bytes(commander_io.COM_TAIL - commander_io.T_SQUAD_LAYOUT)
            raw[uidpos + 24:rec_end] = _dead
        pos = rec_end
        seen += 1
    if pos < limit:
        # The design array is preceded by a short non-com section preamble,
        # so a non-empty tail is normal.  What must NOT remain is a
        # well-formed record of a rewritten unit (the old bug: the chain
        # silently stopped at the first prefixed name and such records were
        # left armed, stripping name and equipment from those commanders).
        region_start = base + count * stride
        for uid in targets:
            pat = b'\x4f' + struct.pack('<I', uid)
            q = pos
            while True:
                i = data.find(pat, q, limit)
                if i < 0:
                    break
                q = i + 1
                end = i + 5 + commander_io.COM_BODY
                if end > limit or i - 4 < region_start:
                    continue
                slots = struct.unpack_from('<5I', data, i + 5)
                if not all(s == 0xFFFFFFFF or s < 10_000_000 for s in slots):
                    continue
                run = 0
                j = i - 1
                while j >= region_start and 32 <= (data[j] ^ layout.XOR) < 127:
                    run += 1
                    j -= 1
                if 1 <= run <= 64:
                    raise ValueError(
                        f'commander record of rewritten unit {uid} at {i} '
                        f'was not reached by the com chain ({seen} records '
                        f'parsed); refusing to build with missing commanders')
    missing = max(0, required - len(scrubbed))
    if missing:
        # Append dead records before the non-com preamble; every one is
        # replaced by a live source commander below.  The trailing commander
        # name record stores the highest comid and the host refuses to load
        # records above it, so advance that last occurrence as well.
        previous_max = max_comid
        for i in range(missing):
            max_comid += 1
            record = commander_io.com_record(max_comid, 'Reserve', 0xFFFFFFFF, [],
                                 bytes(commander_io.COM_TAIL))
            uidpos = pos + 4 + len('Reserve') + 1
            raw[pos:pos] = record
            scrubbed.append((max_comid, pos, uidpos))
            pos += len(record)
        lastcom = raw.rfind(struct.pack('<I', previous_max))
        if lastcom < limit:
            raise ValueError('trailing last-commander id not found')
        struct.pack_into('<I', raw, lastcom, max_comid)
        print(f'  extended commander chain with {missing} slot(s); '
              f'last comid {max_comid}')
    return scrubbed


def clear_independents(raw: bytearray, base: int, stride: int, count: int,
                        keep_nations: set[int]) -> list[int]:
    """Remove every unit not owned by one of the two arena nations.

    The arena must always have independent strength 0, so the garrisons the
    game created in neutral provinces are all deleted (not just those in the
    two battle provinces).  ``--indepstr`` is only a unit-table size lever
    here, never a gameplay setting: whatever it had to be to make the table
    hold both armies, no independent survives.

    Returns the offsets that were cleared; their type is set to 0, which
    makes the host delete the record and keep the slot available.
    """
    cleared: list[int] = []
    for k in range(count):
        off = base + k * stride
        if struct.unpack_from('<H', raw, off + 64)[0] in keep_nations:
            continue
        p1, _ = struct.unpack_from('<HH', raw, off + 36)
        if p1 == 0xFFFF:                     # already a free slot
            continue
        if struct.unpack_from('<H', raw, off + 32)[0] == 0:
            continue
        cleared.append(off)
    for off in cleared:
        struct.pack_into('<H', raw, off + 32, 0)
        struct.pack_into('<HH', raw, off + 36, 0, 0)
    return cleared


def grow_unit_table(raw: bytearray, base: int, stride: int, count: int,
                     extra: int) -> int:
    """Append ``extra`` empty records to the fixed unit table.

    The table is a flat array of complete 173 byte records closed by an
    0xFFFFFFFF sentinel.  It is sized when the game is created, from the
    random independent garrisons, so a big copied army overflows it and a
    short table used to force a full arena recreation.

    Inserting records before the sentinel grows it.  Measured on a 3146
    record arena: 300 inserted records survived two hosts and reached the
    .trn.  The records must be complete -- a minimal record (uid, type, hp,
    province, nation only) stays in ftherlnd but never joins the province,
    while a copy of a live record is accepted -- so one live ordinary record
    is used as the template and only its identity fields are reset.

    Returns the new record count.
    """
    if extra <= 0:
        return count
    template = None
    for k in range(count):
        off = base + k * stride
        if (struct.unpack_from('<H', raw, off + 64)[0]
                and struct.unpack_from('<H', raw, off + 42)[0] != 636
                and raw[off + 21] != 4):
            template = bytes(raw[off:off + stride])
            break
    if template is None:
        template = bytes(stride)
    rows = bytearray()
    for i in range(extra):
        rec = bytearray(template)
        struct.pack_into('<I', rec, 0, count + 1 + i)     # uid
        struct.pack_into('<I', rec, 28, 0xFFFFFFFF)       # no squad
        struct.pack_into('<H', rec, 32, 0)                # type
        struct.pack_into('<H', rec, 34, 0)                # hp
        struct.pack_into('<HH', rec, 36, 0, 0)            # province
        rec[21] = 0                                       # not a com type
        rec[25] = 0                                       # rider flag
        rec[26] = 0                                       # mount flag
        struct.pack_into('<H', rec, 42, 0)                # no god marker
        struct.pack_into('<H', rec, 64, 0)                # nation
        struct.pack_into('<i', rec, 66, -1)               # alive marker
        struct.pack_into('<i', rec, 81, -1)               # no master
        rows += rec
    end = base + count * stride
    raw[end:end] = rows
    return count + extra


def write_nation_army(raw: bytearray, base: int, stride: int, count: int,
                       nation: int, composition: list[int | dict],
                       province: int,
                       god_type: int | None = None,
                       protected: list[int] | None = None,
                       skip: set[int] | None = None
                       ) -> tuple[int, list[int], list[int]]:
    """Rewrite ``nation``'s unit records to hold ``composition`` in ``province``.

    ``composition`` may be plain ints (unit types) or dicts with keys ``type``,
    ``master``, ``rider``, ``src_uid``.  Ints are written as plain units;
    dicts preserve commander chains from the source .trn.  Only ``type``,
    province and the rider flag at +25 are written here — the master chain
    at +81 must be patched separately by :func:`apply_master_chain`, which
    handles uid remapping for mounts that reference their rider by source
    uid.

    Returns ``(god_offset, used_offsets, leftover_offsets)``.
    """
    protected = set(protected or [])
    protected.add(nation)
    skip = skip or set()

    specs = [({'type': it, 'master': -1, 'rider': 0}
              if isinstance(it, int) else it)
             for it in composition]
    needed = len(specs) + 1  # +1 for the pretender record

    records: list[int] = []
    spare: list[int] = []
    for k in range(count):
        off = base + k * stride
        if off in skip:
            continue
        nat = struct.unpack_from('<H', raw, off + 64)[0]
        if nat == nation:
            records.append(off)
        elif nat not in protected:
            spare.append(off)
    if not records:
        raise ValueError(f'no unit records for nation {nation}')

    def _is_god_record(off: int) -> bool:
        """True when the engine currently treats this record as a king.

        The king markers are the com type (``+21 == 4``) and the 0x027C god
        flag (``+42 == 636``) -- in every save checked, the only records that
        carry them are the nations' gods.  The unit type cannot answer this:
        a god record is not necessarily a chassis ``pretenders.csv`` knows
        (the debug mod's god is type 8997, and saves also hold nation-specific
        gods such as 441 Consort or 1967 Slayer Sanguine), and a slot's type
        is exactly what gets rewritten.  Type data says what a slot *should*
        be, the markers say what the engine *thinks* it is; "king is no god"
        is the mismatch between the two.
        """
        return (raw[off + 21] == 4
                and struct.unpack_from('<H', raw, off + 42)[0] == 636)

    # The debug mod's capital god (nation 97/98, neither player) is not
    # protected, so it can end up in the spare pool.  Borrowing it would take
    # that nation's king away, so spare god records are left where they are.
    spare = [off for off in spare if not _is_god_record(off)]
    own_records = list(records)   # before borrowing, so the god stays native
    while len(records) < needed and spare:
        off = spare.pop(0)
        struct.pack_into('<H', raw, off + 64, nation)
        records.append(off)
    if len(records) < needed:
        raise ValueError(
            f'not enough unit records for nation {nation}: '
            f'have {len(records)}, need {needed}')

    # Locate the pretender record by signature (borrowed slots may sit before
    # it).  The markers say which records the engine thinks are kings; a
    # king's type must also be a chassis of this nation (Dom6 Inspector's
    # pretender list), so a chassis-typed marked record wins over one whose
    # type was already zeroed/rewritten.
    chassis = gamedata.pretenders().get(nation, set())
    marked = [off for off in own_records if _is_god_record(off)]
    god_off = next(
        (off for off in marked
         if struct.unpack_from('<H', raw, off + 32)[0] in chassis),
        marked[0] if marked else records[0])
    slots = [off for off in records if off != god_off][:needed - 1]
    used = {god_off, *slots}

    # Exactly one record per nation may be its king, and that king must still
    # be a god.  Every slot below receives an ordinary unit type (a commander
    # or a troop -- never a chassis, ``unit_role`` keeps those out of the
    # composition), so it must not stay marked as a king: a borrowed or
    # surplus record that keeps com type 4 / flag 636 while its type is, say,
    # 1095 Keeper of the Tombs aborts the host with
    # "bc: king is no god (p113, ...)".  The same applies to the surplus
    # records handed to the other nation (the caller clears their type).
    for off in records:
        if off == god_off:
            continue
        raw[off + 21] = 0
        struct.pack_into('<H', raw, off + 42, 0)

    if god_type is not None:
        # The king record must really hold a god type: the host aborts with
        # "bc: king is no god (p113, ...)" when the nation's king is an
        # ordinary unit.  The type is written by id alone -- the copied army
        # carries no nation, and the arena enemy nation is random, so a
        # chassis is never filtered through this nation's pretender list.
        struct.pack_into('<H', raw, god_off + 32, god_type)
        # ftherlnd +85 mirrors the pretender's own chassis: in every real save
        # the nation's god has this dword equal to its unit type (+32).  The
        # forged arena god instead keeps the placeholder chassis (Cyclops) the
        # engine derived from the .2h submission, which leaves the god's
        # identity out of sync with its transplanted design (and its incarnate
        # blesses).  Write the real chassis here as well.
        struct.pack_into('<I', raw, god_off + 85, god_type)

    # Write types and provinces.
    for off, spec in zip(slots, specs):
        struct.pack_into('<H', raw, off + 32, spec['type'])

    # Current hit points (+34).  A slot is usually borrowed from the arena's
    # old garrison, which leaves its own hp behind: 178 of the copied records
    # carried hp 14 and the host recycled every one of them at init ("removed
    # ... hp 0"), silently dropping 88 Sage-Priests, 22 troops and a dozen
    # commanders.  Write the hp read from the unit's source record instead.
    for off, spec in zip(slots, specs):
        hp = spec.get('hp')
        if hp is None:
            unit = gamedata.units().get(spec['type'])
            hp = unit.hp if unit else 0
        if hp:
            struct.pack_into('<H', raw, off + 34, hp)
    for off in [god_off] + slots:
        struct.pack_into('<HH', raw, off + 36, province, province)

    # Squad attachment (+28).  A slot is usually borrowed from the arena's old
    # garrison and keeps that garrison's squad id: the squad belongs to another
    # nation and is removed as empty at init, so every unit still pointing at
    # it is dropped ("***** removed ... dead squads") and never reaches the
    # .trn -- observed with 836 copied units of which only 43 survived.  Start
    # every copied unit unassigned and let the commander transplant stamp the
    # new squad ids afterwards.
    for off in slots:
        struct.pack_into('<I', raw, off + 28, 0xFFFFFFFF)

    # Creation leaves surplus records empty (nat/prov 0xffff) with the i32
    # alive marker at +66 set to 0; every live record has -1 there (verified
    # on the full table).  Reusing an empty slot without restoring the
    # marker makes the host delete the unit on the first turn (observed:
    # five commanders and two dozen troops vanished right after hosting).
    for off in [god_off] + slots:
        struct.pack_into('<i', raw, off + 66, -1)

    # Rider flag (bit 0x80 of +25) — written here, not in apply_master_chain,
    # because it only depends on whether this unit IS a rider.  The mount
    # flag (bit 0x01 of +26) is likewise decided by the spec: only a unit that
    # points at its rider (master > 0) is a mount.  Inherited arena records
    # can be mounts themselves, and leaving that bit on a plain troop makes
    # the host abort with "bc: mount with master -1".
    for off, spec in zip(slots, specs):
        flags = raw[off + 25]
        if spec.get('rider', 0):
            raw[off + 25] = flags | 0x80
        else:
            raw[off + 25] = flags & ~0x80
        if spec.get('master', -1) > 0:
            raw[off + 26] |= 0x01
        else:
            raw[off + 26] &= 0xFE

    # Leave master (+81) and the comtype flag untouched — call
    # apply_master_chain after writing to patch the master chain with proper
    # uid remapping (mounts reference their rider by source uid).
    #
    # The surplus is everything not used above.  It must be computed from
    # ``used`` and not sliced by count: the god record sits past the borrowed
    # slots, so ``records[needed:]`` also contains the king.  The caller
    # reassigns surplus records to the other nation and zeroes their type,
    # which would strip this nation of its king (the borrowed, zeroed king
    # record was then picked as the *other* nation's king -- "king is no
    # god").
    return god_off, [god_off] + slots, [off for off in records
                                       if off not in used]


def apply_master_chain(raw: bytearray, slots: list[int],
                        specs: list[dict]) -> None:
    """Patch the master chain (unit record +81) for the units in ``slots``.

    Riders whose source records had ``master == -2`` keep ``master = -2`` —
    the engine recognises them as commanders.  Mounts whose source records
    had ``master > 0`` (pointing at their rider's source uid) are rewritten
    to point at the rider's **new** target uid.  Specs without a ``src_uid``
    (int-only composition or enemy extra units) are written as plain units.
    """
    # source uid → target uid map.
    src_to_tgt_uid: dict[int, int] = {}
    for off, spec in zip(slots, specs):
        src_uid = spec.get('src_uid')
        if src_uid is not None:
            tgt_uid = struct.unpack_from('<I', raw, off)[0]
            src_to_tgt_uid[src_uid] = tgt_uid

    for off, spec in zip(slots, specs):
        m = spec.get('master', -1)
        if m == -2 or m == -1:
            struct.pack_into('<i', raw, off + 81, m)
        elif m > 0 and m in src_to_tgt_uid:
            struct.pack_into('<i', raw, off + 81, src_to_tgt_uid[m])
        else:
            struct.pack_into('<i', raw, off + 81, -1)


def copy_god_record(raw: bytearray, off: int, src_raw: bytes, rec: dict,
                     province: int, nation: int) -> None:
    """Copy a source pretender's unit record fields verbatim into ``raw``.

    A .trn stores the same 173 byte record with a 4 byte prefix, so the source
    values for experience, hit points and the other pretender-owned fields sit
    at ``rec['pos'] + 4``.  Only the 169 bytes that both layouts share are
    taken; the arena's own identity and links are patched back afterwards:
    unit id, com type / flags, squad marker, chassis type, god flag, com link,
    nation, the leader chain and the final 4 bytes.

    The alive field (+66) is always set to -1: the replay must start with the
    pretender on the map, otherwise the battle differs from the one being
    replayed for a reason unrelated to the incarnate setting.
    """
    pos = rec['pos']
    body = src_raw[pos + 4:pos + 173]
    keep = ((0, 4), (21, 1), (25, 2), (28, 4), (32, 2), (42, 2), (62, 2),
            (64, 2), (66, 2), (80, 8), (169, 4))
    saved = [raw[off + a:off + a + n] for a, n in keep]
    raw[off:off + len(body)] = body
    for (a, _n), old in zip(keep, saved):
        raw[off + a:off + a + len(old)] = old
    struct.pack_into('<HH', raw, off + 36, province, province)
    struct.pack_into('<H', raw, off + 64, nation)
    # ftherlnd +85 mirrors the unit's own chassis (real saves keep it equal to
    # the type at +32).  The copied body carries it, but the keep list above
    # deliberately preserves the arena's own +80..87, so set it explicitly from
    # the final type -- otherwise the god keeps the placeholder Cyclops chassis
    # and its design/incarnate state no longer lines up.
    struct.pack_into('<I', raw, off + 85,
                     struct.unpack_from('<H', raw, off + 32)[0])
    # Incarnate blesses switch off while the pretender is dead (engine:
    # "+66 = -1 alive, a positive value when it has died").  The replay must
    # start with the god on the map whatever the incarnate setting is.
    struct.pack_into('<h', raw, off + 66, -1)


def keep_offsets(raw: bytes, base: int, stride: int, count: int,
                  keep_types: set[int]) -> set[int]:
    """Offsets of unit records that must survive the army rewrite untouched.

    ``keep_types`` names unit types (e.g. the debug mod's commanders, which
    the engine places in the capitals at game creation).  A kept rider
    (+81 = -2) drags its mount (+81 = rider uid) into the set and vice versa,
    so mounted commanders are never split apart.
    """
    keep: set[int] = set()
    uid_at: dict[int, int] = {}
    for k in range(count):
        off = base + k * stride
        uid_at[struct.unpack_from('<I', raw, off)[0]] = off
        if struct.unpack_from('<H', raw, off + 32)[0] in keep_types:
            keep.add(off)
    changed = True
    while changed:
        changed = False
        for k in range(count):
            off = base + k * stride
            master = struct.unpack_from('<i', raw, off + 81)[0]
            if master > 0:
                owner = uid_at.get(master)
                if off in keep:
                    if owner is not None and owner not in keep:
                        keep.add(owner)
                        changed = True
                elif owner in keep:
                    keep.add(off)
                    changed = True
    return keep


def mount_pairs(raw: bytes, base: int, stride: int, count: int
                 ) -> list[tuple[int, int]]:
    """``(rider uid, mount uid)`` pairs of the unit table in ``raw``.

    A mount record stores its rider's unit id at +81 (see
    :func:`repair_mount_pairs`).  The table is always read before the army
    rewrite, so the pairs describe the pairs the arena was created with.
    """
    pairs: list[tuple[int, int]] = []
    for k in range(count):
        off = base + k * stride
        rider = struct.unpack_from('<i', raw, off + 81)[0]
        if rider > 0:
            pairs.append((rider, struct.unpack_from('<I', raw, off)[0]))
    return pairs


def repair_mount_pairs(raw: bytearray, base: int, stride: int, count: int,
                        pairs: list[tuple[int, int]], touched: set[int]) -> int:
    """Fix mount/rider pairs that the army rewrite split apart.

    A mount record (+81 = its rider's unit id) is only valid while its rider
    carries +81 = -2 (the engine's "this unit is ridden" marker).  When the
    rewrite uses one half of a pair and leaves the other alone, the survivor
    dangles and the host aborts in getfatherland with "Mount ...'s master ...
    is not -2".  The rewritten half is already a plain unit, so turn the
    surviving rider into a plain unit too and delete the surviving mount.
    """
    fixed = 0
    for rider, mount in pairs:
        if rider in touched and mount in touched:
            continue
        if rider not in touched and mount not in touched:
            continue
        if rider in touched:
            off = base + (mount - 1) * stride
            struct.pack_into('<H', raw, off + 32, 0)
            struct.pack_into('<HH', raw, off + 36, 0, 0)
            struct.pack_into('<H', raw, off + 62, 0xFFFF)
            struct.pack_into('<i', raw, off + 81, -1)
            raw[off + 25] &= 0x7F
            raw[off + 26] &= 0xFE
        else:
            off = base + (rider - 1) * stride
            struct.pack_into('<i', raw, off + 81, -1)
            raw[off + 25] &= 0x7F
        fixed += 1
    return fixed
