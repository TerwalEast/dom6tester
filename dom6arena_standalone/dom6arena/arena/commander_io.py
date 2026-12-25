"""Commander records, equipment and orders."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import struct

from .. import config, savecrc, trn_parse
from . import arena_mods, god_records, layout


# --------------------------------------------------------------------------
# commander records: name, squad slots and battle orders ("scripts")
#
# A com record follows the unit table and has the same layout in ftherlnd
# and in a .trn:
#     [u32 comid][xor-encoded name][0x4f][u32 unit id]
#     [5 x u32 squad id (ff ff ff ff = empty slot)]
#     [181 byte tail: items, magic paths, battle orders]
# Tail fields that reference the world and therefore need remapping:
#     +92  i32 order argument (destination for movement, e.g. item id for forging)
#     +112 5 x u16 personal spell script (verified by engine spell validation)
#     +126 u32 unit id of one of the commander's own units
#     +140 u8  the commander's order/status code, dropped on transplant
#     +141 9 x u8 carried gems and blood slaves (F,A,W,E,S,D,N,G,B)
#     +152 29 bytes of squad layouts/orders
# --------------------------------------------------------------------------
COM_BODY = 205          # unit id (4) + squad slots (20) + tail (181)
COM_TAIL = 181
T_PROV = 92             # order argument, not the unit record’s current location
T_SPELL_SCRIPTS = 112   # five i16 actions: -1 empty, 0 cast, -6..-2 special, positive spell id
T_SPELL_SCRIPTS_END = T_SPELL_SCRIPTS + 10
T_UIDREF = 126
T_PATHS = 130           # ten bytes: F,A,W,E,S,D,N,G,B,H
T_ORDER = 140           # one byte
T_GEMS = 141
T_SQUAD_LAYOUT = 152    # 29 bytes: squad layouts and squad battle orders
T_STANCE = T_SQUAD_LAYOUT + 22  # commander stance follows squad arrays and personal x/y
PATH_LETTERS = 'FAWESDNGBH'


def personal_name_like(text: str) -> bool:
    """True when ``text`` looks like a commander's personal name.

    Names are capitalized words, but Dom6 also stores apostrophes and hyphens
    inside them (R'lyeh's "N'goo" / "Y'halu", "O'Brien"-style names), so the
    second character may be ``'`` or ``-`` followed by a lowercase letter.
    The shape check is what stops the walk-back at the comid: the four comid
    bytes are arbitrary and may decode to printable garbage.
    """
    if len(text) < 2 or not text.isprintable() or not text[0].isupper():
        return False
    if text[1].islower():
        return True
    return (len(text) > 2 and text[1] in "'-" and text[2].islower()
            and all(ch.isalpha() or ch in "'-" for ch in text))


def _com_name_start(raw: bytes, pos: int) -> int | None:
    """Start of the XOR name that ends at the ``0x4f`` at ``pos``.

    The four bytes in front of the name are the comid, which can decode to
    printable garbage ("UNOO", "jl"), and a .2h header is mostly zero bytes
    that decode to 'O'.  A plain printable walk-back therefore runs far past
    the real name.  Commander names are stored as UTF-8 (accented Nidavangr
    names included), so a candidate must decode as UTF-8 — the stray bytes
    in front of a record (0xb0, 0xff, ...) are not valid UTF-8 and reject
    themselves — and must start like a word (see
    :func:`personal_name_like`), with a plausible comid in front of it.
    """
    low = max(4, pos - 64)
    for p in range(pos - 1, low - 1, -1):
        try:
            decoded = bytes(b ^ layout.XOR for b in raw[p:pos]).decode('utf-8')
        except UnicodeDecodeError:
            continue
        if (personal_name_like(decoded)
                and struct.unpack_from('<I', raw, p - 4)[0] < 100_000):
            return p
    return None


def commander_offsets(raw, units, stop):
    """Index the commander vector following a complete unit vector by UID.

    A promoted soldier may have any chassis, a custom name and no squads.
    Only trust a complete sequence of name + fixed-size body records.
    """
    if units is None:
        return None
    pos = units.stop + 4
    offsets = {}
    while pos + 4 <= stop:
        if raw.startswith(b'\xff' * 4, pos):
            return offsets
        end = raw.find(b'\x4f', pos + 4, min(pos + 132, stop))
        if end < 0 or end + 1 + COM_BODY > stop:
            return None
        uid, = struct.unpack_from('<I', raw, end + 1)
        if uid:
            if uid in offsets or uid >= 10_000_000:
                return None
            offsets[uid] = (pos + 4, end)
        pos = end + 1 + COM_BODY
    return None


@lru_cache(maxsize=4)
def _national_commanders(raw: bytes):
    units = trn_parse.national_unit_offsets(raw)
    return commander_offsets(raw, units, len(raw))


def commander_at(raw, name_start, name_end):
    # Latin-1 keeps each original byte for god_records.enc when copying a
    # name into the arena. The table boundaries also support one-letter,
    # lowercase and user-supplied names.
    name = bytes(b ^ layout.XOR for b in raw[name_start:name_end]).decode('latin1')
    uid, *slots = struct.unpack_from('<6I', raw, name_end + 1)
    end = name_end + 1 + COM_BODY
    return dict(comid=struct.unpack_from('<I', raw, name_start - 4)[0],
                name=name, uid=uid, slots=slots, squads=[v for v in slots if v != 0xffffffff],
                tail=bytes(raw[end - COM_TAIL:end]), start=name_start - 4, end=end)


def trn_commander(raw: bytes, uid: int, *, god_name: str = '') -> dict | None:
    """The com record of unit ``uid`` in a .trn, or None if it has none.

    Only commanders (and pretenders) carry such a record; an accidental
    ``0x4f + uid`` elsewhere in the file is rejected by the name check
    (printable, second letter lowercase) and the squad-slot check.
    """
    if not 0 < uid < 10_000_000:
        return None
    offsets = _national_commanders(bytes(raw))
    if offsets is not None:
        return commander_at(raw, *offsets[uid]) if uid in offsets else None
    # Partial turns and individual commander records have no vector marker.
    pat = b'\x4f' + struct.pack('<I', uid)
    # User-named pretenders may be all caps, a single letter, etc. When
    # both the design name and unit ID are known we can match them exactly
    # without relaxing the heuristics for soldiers or stale text records.
    encoded = god_records.enc(god_name) if god_name else b''
    pos = raw.find(pat)
    while pos >= 0:
        start = pos - len(encoded)
        if (encoded and start >= 4 and raw[start:pos] == encoded
                and struct.unpack_from('<I', raw, start - 4)[0] < 100_000):
            name_start = start
        else:
            name_start = _com_name_start(raw, pos)
        if name_start is not None and pos + 1 + COM_BODY <= len(raw):
            return commander_at(raw, name_start, pos)
        pos = raw.find(pat, pos + 1)
    return None


def restore_spell_scripts(buf: bytearray, scripts: dict[int, bytes]) -> int:
    """Restore the five personal spell slots by arena unit id.

    The first host can reject and clear a legal scripted spell while the new
    game's spell state is being initialized.  The orders file retains the
    copied script, but the client reads the regenerated .trn, where those five
    slots have become zero.  Copy only these ten bytes back after hosting;
    squad layouts, squad orders, equipment and every other field stay as the
    engine wrote them.
    """
    restored = 0
    for uid, script in scripts.items():
        if len(script) != T_SPELL_SCRIPTS_END - T_SPELL_SCRIPTS:
            continue
        com = trn_commander(buf, uid)
        if com is None:
            continue
        pos = com['end'] - COM_TAIL + T_SPELL_SCRIPTS
        if buf[pos:pos + len(script)] != script:
            buf[pos:pos + len(script)] = script
            restored += 1
    return restored


def checked_trn_com(trn_raw: bytes, uid: int, *, god_name: str = '') -> dict | None:
    """``trn_commander`` with the stale-text guard.

    A .trn also holds stale text/index blocks whose bytes pass the loose
    ``0x4f + uid`` test (engine log: "Dagan, the Renegade Sage" at .trn offset
    658507, whose 181-byte body is text, not a com).  Transplanting one made
    the host abort the whole ftherlnd with "bad equip" (26812 in an item slot)
    or "bad spellist" (text bytes in the five spell slots, e.g. "Fritjof's
    Archers" / spell 31487), and the same garbage in the units section is what
    the host reports as "gc2" (gettrndta: bad unr).  Every lookup therefore
    runs through :func:`com_tail_ok`, which rejects such a body.
    """
    com = trn_commander(trn_raw, uid, god_name=god_name)
    if com is None:
        return None
    if not com_tail_ok(com.get('tail') or b''):
        print(f'  NOTE: .trn com candidate for uid {uid} is a stale text '
              f'block, not a commander record; name and equipment not copied')
        return None
    return com


def source_com(h2_raw: bytes | None, trn_raw: bytes, uid: int, *,
               god_name: str = '') -> dict | None:
    """A source commander's com record, orders file first.

    ``.2h`` holds the player's current state (items, carried gems, magic
    paths, squads, battle script); the ``.trn`` is the turn-start snapshot and
    one turn older -- the source pretender carries five 1321 items in the .2h
    and none at all in the .trn.  Every copied com record therefore comes from
    the orders file whenever it has one.  A commander the .2h does not list
    falls back to its own .trn record by uid; that is the same unit (the
    lookup is uid-keyed), not one of the stale-name false positives above.
    """
    com = trn_commander(h2_raw, uid, god_name=god_name) if h2_raw else None
    if com is not None and com_tail_ok(com.get('tail') or b''):
        # Only a current .2h can establish this turn's strategic order.
        return dict(com, from_orders=True)
    # The orders file can be stale or omit a commander (e.g. a garrison
    # locked in a besieged castle).  trn_commander is uid-keyed, so a
    # .trn hit for this very uid is the same unit, not a false positive:
    # without it the commander is copied with no name/equipment at all
    # (that is how "Meliath the Fortune Teller" went missing).
    return checked_trn_com(trn_raw, uid, god_name=god_name)


VANILLA_ITEM_MAX = 529   # data/item.trs in a stock Dominions 6 install
ITEM_MAX_ID = 699        # raised from the loaded mods (#selectitem/#newitem)


def set_item_limit(mods, installed=None):
    """Set the record limit in the dedicated preview or trial subprocess."""
    global ITEM_MAX_ID
    ITEM_MAX_ID = _item_max_from_mods(mods, installed)
# The item slots are u16 LE at the very start of the com tail: 23 slots,
# slot k at tail + 2k (0..44).  Verified against the engine: injecting id 12
# at +24 reproduces "bad equip", while tail +46/152/162 are not item slots.
# tail + 141..149 holds the nine carried gem and blood slave counts.
T_ITEMS = 0
T_ITEMS_END = 46


def _item_max_from_mods(mods, installed=None) -> int:
    """Largest item id defined by the loaded mods (vanilla floor 529).

    A mod named ``dir/file.dm`` is not necessarily shipped in
    ``resources/mods``: workshop mods (e.g. ``3082462648/Sombre_Warhammer...``)
    live under the Steam workshop folder, where the engine loads them from.
    Looking only in the bundled folder left ``ITEM_MAX_ID`` at the vanilla
    value, and ``com_tail_ok`` then discarded every com record that carried a
    mod item -- the commander was copied as a plain soldier.  ``installed_mods``
    already indexes both locations.
    """
    root = config.RESOURCES_DIR / 'mods'
    if installed is None:
        installed = arena_mods.installed_mods()
    from .. import game_snapshot
    best = max(VANILLA_ITEM_MAX, game_snapshot.manifest().get("item_max", 0))
    for mod in mods:
        name = Path(str(mod)).name
        paths = list(installed.get(name, []))
        paths += [root / str(mod), root / (str(mod) + '.dm')]
        seen: set[Path] = set()
        for p in paths:
            if p in seen or not p.is_file():
                continue
            seen.add(p)
            try:
                with open(p, encoding='utf-8', errors='ignore') as fh:
                    for line in fh:
                        s = line.strip()
                        if s.startswith('#newitem ') or s.startswith('#selectitem '):
                            try:
                                best = max(best, int(s.split()[1]))
                            except (IndexError, ValueError):
                                pass
            except OSError:
                pass
    return best


def items_of(tail: bytes) -> list[int]:
    """Item ids held in the com tail's 23 equipment slots (u16 LE)."""
    if len(tail) < T_ITEMS_END:
        return []
    return [struct.unpack_from('<H', tail, o)[0]
            for o in range(T_ITEMS, T_ITEMS_END, 2)]


T_SPELL_SLOT_MAX = 0x4000   # real spell ids sit far below this


def com_tail_ok(tail: bytes) -> bool:
    """True when ``tail`` is a real 181-byte com tail, not a stale text block.

    A .trn/.2h text block (squad names such as "Fritjof's Archers", province
    name lists) passes the loose ``0x4f + uid`` match, and its bytes at the
    magic path positions 130..139 are usually all zero, so the path check
    alone lets it through -- the host then aborts the whole ftherlnd with
    "bad spellist" (the text lands on the script slots) or "bad equip" (on
    the item slots).  Two more fields disqualify it: the 23 equipment slots
    must hold defined item ids (``0xffff`` is the empty placeholder), and the
    five battle-script slots must hold a real spell id, action or empty marker.
    """
    if len(tail) != COM_TAIL:
        return False
    if any(tail[130 + i] > 15 for i in range(10)):
        return False
    if any(v and v != 0xFFFF and v > ITEM_MAX_ID for v in items_of(tail)):
        return False
    for k in range(5):
        v = struct.unpack_from('<H', tail, T_SPELL_SCRIPTS + 2 * k)[0]
        if v < T_SPELL_SLOT_MAX or v >= 0xFFFA:
            continue
        return False
    return True


def sanitize_items(tail: bytearray, who: str) -> bytearray:
    """Zero equipment ids the arena's item table does not define.

    A stale .trn/.2h slot can hold an id past the last real item (the host
    aborts the whole ftherlnd with "bad equip" if one survives).  Ids above
    ITEM_MAX_ID -- or the 0xFFFF placeholder -- are cleared; legal items,
    paths, gems and scripts are untouched.
    """
    if len(tail) < T_ITEMS_END:
        return tail
    cleared = []
    for off in range(T_ITEMS, T_ITEMS_END, 2):
        iid = struct.unpack_from('<H', tail, off)[0]
        if iid and (iid > ITEM_MAX_ID or iid == 0xFFFF):
            struct.pack_into('<H', tail, off, 0)
            cleared.append(iid)
    if cleared:
        print(f'  dropped invalid item id(s) {cleared} on {who} '
              f'(arena item table ends at {ITEM_MAX_ID})')
    return tail


def squad_slots(groups: list[tuple[int, list[int], int | None]],
                 source_slots: list[int]) -> list[int]:
    """Lay out new squad ids in the source commander's original five slots.

    ``groups`` holds ``(new squad id, members, source squad id)``.  A new id
    replaces its source id in exactly the same slot; empty source slots stay
    empty unless leadership rebalancing created an additional squad.  The
    29-byte squad layout/order block is indexed by these slots, so sorting
    squads by size or inserting a leading empty slot attaches squad orders to
    the wrong squads.

    Slot 0 is the bodyguard slot.  It keeps a source squad that already used
    it, but an additional squad only goes there when all five slots are
    needed; in that case the smallest squad is used to avoid the host's
    bodyguard-size cap.  Other additional squads fill free slots 1..4 in
    their original order.
    """
    empty = 0xFFFFFFFF
    slots = [empty] * 5
    pending: list[tuple[int, int]] = []
    entries = [(sid, len(members), source_sq)
               for sid, members, source_sq in groups if members]
    if len(entries) > 5:
        raise ValueError(f'a commander has {len(entries)} squads (maximum 5)')
    for sid, size, source_sq in entries:
        try:
            index = source_slots.index(source_sq) if source_sq is not None else -1
        except ValueError:
            index = -1
        if index >= 0 and slots[index] == empty:
            slots[index] = sid
        else:
            pending.append((sid, size))
    if len(entries) == 5 and slots[0] == empty:
        bodyguard = min(entries, key=lambda entry: entry[1])[0]
        if bodyguard in slots:
            slots[slots.index(bodyguard)] = empty
        else:
            pending = [entry for entry in pending if entry[0] != bodyguard]
        slots[0] = bodyguard
    free = [i for i in range(1, 5) if slots[i] == empty]
    if len(pending) > len(free):
        raise ValueError('could not preserve commander squad slots')
    for index, (sid, _) in zip(free, pending):
        slots[index] = sid
    return slots


def restore_god_squads(raw, base, stride, com, stamped, target_ids, taken, last_id):
    """Map only the selected troops led by this god to their original slots."""
    groups = []
    for source_id in com['squads']:
        members = [target_ids[u] for u in stamped.get(source_id, ())
                   if u in target_ids and target_ids[u] not in taken]
        if not members:
            continue
        last_id += 1
        for uid in members:
            struct.pack_into('<I', raw, base + (uid - 1) * stride + 28, last_id)
        taken.update(members)
        groups.append((last_id, members, source_id))
    return squad_slots(groups, com['slots']) if groups else []


def com_record(comid: int, name: str, uid: int, squads: list[int],
                tail: bytes, keep_layout: bool = False) -> bytes:
    """A whole com record: comid, name, unit id, 5 squad slots, tail.

    The order byte at ``tail + 140`` is written as 0.  It is a leftover of
    the copied commander's map order (0 = default, 1 = move, 2 = hide or
    sneak, 3 = patrol).  The arena is
    a fresh map, so the order points at a province that means nothing there
    and the host rejects the whole ftherlnd with "kdv: bad f" (hostack 2) as
    soon as one commander carries it.  Dropping it only reverts that
    commander to the default (defend) order.

    Only that ONE byte is cleared: ``tail + 141`` is the start of the
    commander's carried gem counts (nine bytes, F,A,W,E,S,D,N,G,B), and an
    earlier u32 clear at +140 silently wiped the fire/air/water gems.
    Items, magic paths, gems and battle scripts are kept as copied.

    ``keep_layout=False`` clears the 29-byte per-squad block at ``tail + 152``.
    Live copied commanders must use ``keep_layout=True`` in both ftherlnd and
    the orders file: the host reads this block when regenerating the .trn, and
    clearing it loses their squad layouts/orders.  Their new squad ids are written
    into the original slot positions by ``squad_slots``, so the layout still
    describes the same formation and cannot reapply a bodyguard layout to a
    different squad.  Dead commander records are still scrubbed separately.
    """
    slots = (list(squads) + [0xFFFFFFFF] * 5)[:5]
    body = bytearray(tail)
    if len(body) > T_ORDER:
        body[T_ORDER] = 0
    if not keep_layout and squads and len(body) >= COM_TAIL:
        body[T_SQUAD_LAYOUT:COM_TAIL] = bytes(COM_TAIL - T_SQUAD_LAYOUT)
    sanitize_items(body, f'com {comid} ({name})')
    return (struct.pack('<I', comid) + god_records.enc(name) + b'\x4f'
            + struct.pack('<I', uid) + struct.pack('<5I', *slots) + bytes(body))


def claim_com(reserved: set[int], auid: int, who) -> None:
    """Reserve one arena unit id for exactly one com record.

    The host identifies a commander by the unit id stored in its com record,
    never by its name (two commanders may share a name), and aborts the whole
    save with "bc: twin commanders" when two com records point at one unit.
    Checking the id turns that into a clear build error.
    """
    if auid in reserved:
        raise RuntimeError(
            f'commander {who} would get a second com record on arena unit '
            f'{auid}; the host rejects that with "bc: twin commanders"')
    reserved.add(auid)


def write_arena_h2(path: Path, god_name: str, god_uid: int, god_tail: bytes,
                    commanders: list[tuple[int, str, int, list[int], bytes]]
                    ) -> None:
    """Populate the arena's orders file with the transplanted com records.

    The client draws squad attachment and battle scripts from the .2h, not
    from ftherlnd; the freshly created arena .2h holds only the forged
    god's (empty) com record, so the GUI shows default orders.  Replace it
    with the source god's record plus one record per transplanted
    commander, reusing the comids and squad ids assigned in ftherlnd.
    """
    if not path.exists():
        return
    raw = path.read_bytes()
    god_com = trn_commander(raw, god_uid) if god_uid else None
    if god_com is None:
        for uid in range(1, 64):
            god_com = trn_commander(raw, uid)
            if god_com:
                break
    if god_com is None:
        print(f'  WARNING: no god com record in {path.name}, orders not written')
        return
    recs = [com_record(god_com['comid'], god_name, god_uid, [], god_tail,
                        keep_layout=True)]
    recs += [com_record(comid, name, auid, squads, tail, keep_layout=True)
             for comid, name, auid, squads, tail in commanders]
    raw = raw[:god_com['start']] + b''.join(recs) + raw[god_com['end']:]
    path.write_bytes(savecrc.fix(raw))
    print(f'  orders file {path.name}: god + {len(commanders)} '
          f'commander record(s)')


def h2_add_commanders(
        path: Path,
        commanders: list[tuple[int, str, int, list[int], bytes]],
        god_unit: int | None = None,
        god_tail: bytes | None = None,
        god_slots: list[int] | None = None) -> None:
    """Append extra commander records behind a side's own god record.

    ``write_arena_h2`` rewrites the whole record of a *transplanted* god.
    A side that keeps its forged arena god does not need that, but the host
    still only lists commanders that have a record in the orders file, so
    the extra com records must be spliced in after the existing god record.
    ``god_unit`` is the god's unit id in this arena; the forged god is not
    always one of the first 63 records (the unit table layout varies with the
    creation's indepstr), so look it up by id first.

    ``god_tail`` replaces the forged god's own tail (equipment, carried gems,
    magic paths and battle script) when the god came from a battle report.
    The record is then rewritten in place, with the scripts kept
    (``keep_layout=True``); the commanders follow it.
    """
    if not commanders and god_tail is None and not god_slots:
        return
    if not path.exists():
        print(f'  WARNING: {path.name} missing, extra commander orders '
              f'not written')
        return
    raw = path.read_bytes()
    god_com = trn_commander(raw, god_unit) if god_unit else None
    if god_com is None:
        for uid in range(1, 64):
            god_com = trn_commander(raw, uid)
            if god_com:
                break
    if god_com is None:
        print(f'  WARNING: no god com record in {path.name}, extra '
              f'commander orders not written')
        return
    recs = [com_record(comid, name, auid, squads, tail, keep_layout=True)
            for comid, name, auid, squads, tail in commanders]
    if god_slots or god_tail is not None or (god_unit and god_com['uid'] != god_unit):
        # The god record keeps the arena's own uid: the client looks the god
        # up by the unit id ftherlnd uses.  A freshly created arena's orders
        # file can name the god by its creation-time id (6, ...), which no
        # longer matches once the copied armies have filled the table, so the
        # record is rewritten with the current id even when the tail is
        # unchanged.
        god_rec = com_record(
            god_com['comid'], god_com['name'], god_unit or god_com['uid'], god_slots or [],
            god_com['tail'] if god_tail is None else god_tail,
            keep_layout=True)
        raw = (raw[:god_com['start']] + god_rec
               + b''.join(recs) + raw[god_com['end']:])
    else:
        raw = raw[:god_com['end']] + b''.join(recs) + raw[god_com['end']:]
    path.write_bytes(savecrc.fix(raw))
    print(f'  orders file {path.name}: god'
          f'{" tail" if god_tail is not None else ""} +{len(recs)} '
          f'commander record(s)')


def h2_set_god_paths(path: Path, paths: tuple[int, ...],
                      god_unit: int | None = None) -> None:
    """Rewrite the forged god's magic paths in a side's orders file."""
    if not path.exists():
        return
    raw = path.read_bytes()
    god_com = trn_commander(raw, god_unit) if god_unit else None
    if god_com is None:
        for uid in range(1, 64):
            god_com = trn_commander(raw, uid)
            if god_com:
                break
    if god_com is None:
        print(f'  WARNING: no god com record in {path.name}, pretender '
              f'paths not written')
        return
    tail = bytearray(god_com['tail'])
    tail[T_PATHS:T_PATHS + 10] = bytes(paths)
    rec = com_record(god_com['comid'], god_com['name'],
                      god_unit or god_com['uid'], [], bytes(tail),
                      keep_layout=True)
    raw = raw[:god_com['start']] + rec + raw[god_com['end']:]
    path.write_bytes(savecrc.fix(raw))
