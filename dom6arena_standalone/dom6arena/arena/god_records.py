"""Pretender designs, blesses and live god records."""
from __future__ import annotations

import struct

from .. import gamedata, trn_parse
from . import layout


def enc(text: str) -> bytes:
    return bytes(ord(c) ^ layout.XOR for c in text)


def _dec(buf: bytes, pos: int) -> tuple[str, int]:
    out = []
    while pos < len(buf):
        c = buf[pos] ^ layout.XOR
        pos += 1
        if c == 0:
            break
        out.append(chr(c))
    return ''.join(out), pos


# --------------------------------------------------------------------------
# nation design records: ac 0b <u32 nation> 02 31 <6 scales> <title> ...
# --------------------------------------------------------------------------
def _bless_before_name(raw: bytes, lo: int, end: int,
                       n_hint: int) -> tuple[str, int, int] | None:
    """Pretender name, bless count and bless offset.

    The bless ids always sit immediately before the pretender name, which is
    what the record closes with: the name's terminator plus up to two empty
    hero/prophet names.  Reading from the end therefore finds both, and the
    count is the dword of the ``<count> 0`` pair in front of the array.  A
    design with extra bless entries (ids 1000+, see ``parse_design``) has more
    dwords before the array, but none of those is a valid bless id, so only the
    real array matches.

    ``n_hint`` is the count read from the fixed layout; it is the fallback for
    a record whose count is not repeated in front of the array.
    """
    tail = end
    while tail > lo and raw[tail - 1] == layout.XOR:
        tail -= 1
    for start in range(tail - 1, lo, -1):
        name = raw[start:tail]
        if not name or any(b == layout.XOR or not 32 <= (b ^ layout.XOR) < 127 for b in name):
            continue
        decoded = bytes(b ^ layout.XOR for b in name).decode('latin1')
        if not any(c.isalnum() for c in decoded):
            continue
        for n in range(1, 17):
            vals_pos = start - 4 * n
            if vals_pos < lo + 8:
                continue
            if not all(v < BLESS_COUNT
                       for v in struct.unpack_from(f'<{n}I', raw, vals_pos)):
                continue
            if struct.unpack_from('<I', raw, vals_pos - 8)[0] == n and \
                    struct.unpack_from('<I', raw, vals_pos - 4)[0] == 0:
                return decoded, n, vals_pos
        if n_hint:
            vals_pos = start - 4 * n_hint
            if vals_pos >= lo and all(
                    v < BLESS_COUNT
                    for v in struct.unpack_from(f'<{n_hint}I', raw, vals_pos)):
                return decoded, n_hint, vals_pos
    return None


def parse_design(raw: bytes, pos: int, end: int | None = None) -> dict:
    assert raw[pos:pos + 2] == b'\xac\x0b', pos
    nation = struct.unpack_from('<I', raw, pos + 2)[0]
    assert raw[pos + 6:pos + 8] == b'\x02\x31', (pos, raw[pos:pos + 12].hex())
    title, p = _dec(raw, pos + 14)
    # After the title: two flag dwords, then a list of ``<id> <value> <0>``
    # entries for bless effects that carry a magnitude (ids 1000+ -- nation 98
    # in ``mortal`` has ``Poison resistance 10`` and ``Animal Awe 1`` there), a
    # 0 terminator, then the bless count, a u32 and that many bless ids.
    q = p + 8
    extras: list[tuple[int, int]] = []
    while q + 12 <= len(raw) and struct.unpack_from('<I', raw, q)[0] >= 1000:
        extras.append((struct.unpack_from('<I', raw, q)[0],
                       struct.unpack_from('<I', raw, q + 4)[0]))
        q += 12
    q += 4                                     # 0 terminator
    n = struct.unpack_from('<I', raw, q)[0]
    vals_pos, count_pos = q + 8, q
    god, _ = _dec(raw, vals_pos + 4 * n)
    if end is not None:
        found = _bless_before_name(raw, q, end, n)
        if found is not None:
            god, n, vals_pos = found
            count_pos = vals_pos - 8
    vals = list(struct.unpack_from(f'<{n}I', raw, vals_pos))
    # Two more XOR names follow the pretender name (hero / prophet names;
    # empty strings for a nation that is not in the game).  They must be
    # consumed to find where this record ends, otherwise the array walk stops
    # right after the first nation that actually has a pretender.
    _, tail = _dec(raw, vals_pos + 4 * n)
    for _ in range(2):
        _, tail = _dec(raw, tail)
    return {'pos': pos, 'end': tail if end is None else end, 'nation': nation,
            'scales': struct.unpack_from('<6b', raw, pos + 8),
            'title': title, 'extras': extras, 'vals': vals, 'god': god,
            'title_end': p, 'count_pos': count_pos, 'vals_pos': vals_pos,
            'god_pos': vals_pos + 4 * n}


#: The two dwords right after the title: the pretender's live state (0 awake,
#: -1 dead, 1 dormant, 2 imprisoned -- the values of the engine's ``#prison``
#: design command) and a reserved word.  They are runtime state, not part of
#: the design the player chose.
STATUS_WORDS = 8


def keep_status(record: bytes, original: bytes) -> bytes:
    """Give ``record`` the pretender state words of ``original``.

    A design copied out of a source save also carries that game's pretender
    state.  When the source pretender is dead there the words are ``-1``, and
    the client then treats the incarnate-only blesses (Fear, Awe, ...) as
    inactive even though the arena's own pretender was forged awake.  The
    arena record describes the arena pretender, so its state is kept.
    """
    here = parse_design(record, 0, len(record))
    there = parse_design(original, 0, len(original))
    return (record[:here['title_end']]
            + original[there['title_end']:there['title_end'] + STATUS_WORDS]
            + record[here['title_end'] + STATUS_WORDS:])


def with_design(record: bytes, source: bytes) -> bytes:
    """Copy a source design's bless onto an arena record.

    Everything from after the title up to the pretender name is replaced: the
    extra ``<id> <value> <0>`` bless entries, the count and the bless ids.  The
    arena record keeps its header, scales, title, pretender state and pretender
    name, so the enemy still has its own chassis while its bless is exactly the
    source nation's -- copying only the id array would drop the magnitude
    entries (Morale +2, Poison resistance +10, Animal Awe +1, ...).

    Incarnate-only blesses are kept verbatim in the design.  The arena forge
    creates the pretender awake (the engine logs ``prison 0``), so the engine
    applies incarnate blesses at runtime just like a normal awake god.  We do
    NOT rewrite them into the magnitude (extras) section: that section stores
    the path-derived effect magnitude (e.g. Unbearable Splendour appears as
    ``1011=1`` or ``1011=2`` depending on the god's air), not the purchase
    count, so writing ``<id+1000> <count>`` there would weaken or corrupt the
    bless.
    """
    here = parse_design(record, 0, len(record))
    there = parse_design(source, 0, len(source))
    return (record[:here['title_end']]
            + record[here['title_end']:here['title_end'] + STATUS_WORDS]
            + source[there['title_end'] + STATUS_WORDS:there['god_pos']]
            + record[here['god_pos']:])


def _design_header_at(raw: bytes, pos: int) -> bool:
    if pos + 8 > len(raw) or raw[pos:pos + 2] != b'\xac\x0b':
        return False
    if raw[pos + 6:pos + 8] != b'\x02\x31':
        return False
    nation = struct.unpack_from('<I', raw, pos + 2)[0]
    return 1 <= nation <= 2000


def _next_design_header(raw: bytes, pos: int, limit: int) -> int | None:
    """Offset of the next design record header at or after ``pos``."""
    while True:
        i = raw.find(b'\xac\x0b', pos, limit)
        if i < 0:
            return None
        if _design_header_at(raw, i):
            return i
        pos = i + 1


def design_array(raw: bytes) -> tuple[int, int, list[dict]]:
    start = raw.find(b'\xac\x0b\x01\x00\x00\x00\x02\x31')
    if start < 0:
        raise ValueError('design record array not found')
    pos, records = start, []
    while _design_header_at(raw, pos):
        # A record can carry extra bless entries between its flags and the
        # bless array (see parse_design); the next real header is the
        # authoritative end either way.
        nxt = _next_design_header(raw, pos + 8, min(len(raw), pos + 1024))
        rec = parse_design(raw, pos, nxt)
        if nxt is not None and nxt != rec['end']:
            rec['end'] = nxt
        records.append(rec)
        pos = rec['end']
    return start, pos, records


def design_for(raw: bytes, nation: int) -> dict:
    for rec in design_array(raw)[2]:
        if rec['nation'] == nation:
            return rec
    raise ValueError(f'no design record for nation {nation}')


def design_for_or_none(raw: bytes, nation: int) -> dict | None:
    try:
        return design_for(raw, nation)
    except ValueError:
        return None


# Size of the bless table (Dominions6.exe).  Bless vals are 0-based indices
# into it, so anything at or above this is not a bless id at all.
BLESS_COUNT = 99


# --------------------------------------------------------------------------
# pretender name: the same string lives in three places
#   blurb        [20 x ff][name][0x4f][params..][f4 01 00 00]
#   name record  [u32][name][0x4f][u32 instance id][20 x ff]
#   design rec   ...<u32 n><vals>[name][0x4f][4f 4f]
# --------------------------------------------------------------------------
def _blurb_owner_distance(buf: bytes, pos: int, nation: int,
                          window: int) -> int | None:
    """Distance of the nearest u32 equal to ``nation`` around a blurb.

    A god blurb sits inside a repeated per-player block whose nearest nation
    tag (verified on a two-human hotseat save: a u32 nation id 618 bytes in
    front of the blurb) names the block's owner.  The other player's tag is a
    whole block away, so within half a block the nearest tag is unambiguous.
    """
    needle = struct.pack('<I', nation)
    best: int | None = None
    lo, hi = max(0, pos - window), min(len(buf) - 4, pos + window)
    p = lo
    while p <= hi:
        j = buf.find(needle, p, hi + 4)
        if j < 0:
            break
        d = abs(j - pos)
        if best is None or d < best:
            best = d
        p = j + 1
    return best


def god_slots(buf: bytes, name: str, nation: int | None = None,
               uid_nation: dict[int, int] | None = None) -> dict[str, int]:
    """Offsets of the three encodings of the pretender name.

    blurb        preceded by 20 x ff   (name, design block, ... menu blurb)
    name_record  followed by u32 id then 20 x ff   (the commander record)
    design       inside the nation design array; a design record ends with two
                 more XOR names (hero / prophet, usually empty), so the
                 ``4f 4f`` tail only marks a record whose extra names are
                 both blank and is kept as a fallback

    A freshly forged hotseat arena gives BOTH gods the same placeholder name,
    so plain "first occurrence" matching attaches the player's transplanted
    god to the enemy's slot (and vice versa).  When ``nation`` is given the
    name record is chosen by the nation of the unit id behind it
    (``uid_nation``: unit id -> nation) and the blurb by the nearest nation
    tag inside its per-player block.  Without the hints the old first-match
    behaviour applies (source saves carry a single copy of each god name).
    """
    try:
        arr_start, arr_end, _ = design_array(buf)
    except ValueError:
        arr_start = arr_end = -1
    pat = enc(name) + b'\x4f'
    blurbs: list[int] = []
    name_records: list[tuple[int, int]] = []      # (offset, unit id)
    found_design: int | None = None
    pos = buf.find(pat)
    while pos >= 0:
        after = buf[pos + len(pat):pos + len(pat) + 24]
        if arr_start <= pos < arr_end:
            if found_design is None:
                found_design = pos
        elif after[:2] == b'\x4f\x4f':
            if found_design is None:
                found_design = pos
        elif buf[pos - 20:pos] == b'\xff' * 20:
            blurbs.append(pos)
        elif after[4:24] == b'\xff' * 20:
            uid = struct.unpack_from('<I', after)[0]
            name_records.append((pos, uid))
        pos = buf.find(pat, pos + 1)

    found: dict[str, int] = {}
    if found_design is not None:
        found['design'] = found_design
    if blurbs:
        choice = blurbs[0]
        if nation is not None and len(blurbs) > 1:
            gaps = [b - a for a, b in zip(blurbs, blurbs[1:]) if b > a]
            window = min(gaps) // 2 if gaps else 1900
            ranked = [(d, b) for b in blurbs
                      if (d := _blurb_owner_distance(buf, b, nation,
                                                     window)) is not None]
            if ranked:
                choice = min(ranked)[1]
        found['blurb'] = choice
    if name_records:
        choice = name_records[0][0]
        if nation is not None and uid_nation:
            owned = [o for o, uid in name_records
                     if uid_nation.get(uid) == nation]
            if owned:
                choice = owned[0]
        found['name_record'] = choice
    return found


def ftherlnd_unit_table(buf: bytes) -> tuple[int, int, int] | None:
    """The packed unit table, but only when the buffer really is ftherlnd.

    The header cannot tell the kinds apart: the u32 at offset 14 is the
    TURN NUMBER (14 in a mid-game save, 1 in a turn-0 arena), present in
    ftherlnd and .trn alike.  ``find_unit_table`` alone false-matches a
    short sequential run inside a .trn, so the candidate table is
    validated record by record: the packed id sequence plus sane type,
    province and nation fields.  A real table passes ~93% of records
    (deleted type-0 records and modded types make the rest), a .trn
    candidate fails nearly all of them.
    """
    table = layout.find_unit_table(buf)
    if table is None:
        return None
    base, stride, count = table
    nations = set(gamedata.nations())
    good = 0
    for k in range(count):
        o = base + k * stride
        uid = struct.unpack_from('<I', buf, o)[0]
        typ = struct.unpack_from('<H', buf, o + 32)[0]
        p1, p2 = struct.unpack_from('<HH', buf, o + 36)
        nat = struct.unpack_from('<H', buf, o + 64)[0]
        if uid != k + 1:
            continue
        # A cleared record (deleted independent garrison) is still part of a
        # real table: small arenas can have most of their slots cleared,
        # which used to fail the 85% check even though the file was valid.
        # Mod units (9001, ...) exceed the vanilla id range and arena units
        # use province sentinels such as 0xFFFE, so only the packed id
        # sequence, a non-0xFFFF type and a known nation are checked.
        if typ == 0:
            good += 1
        elif typ != 0xFFFF and (nat == 0 or nat in nations):
            good += 1
    if good / count < 0.85:
        return None
    return table


def uid_nation_map(buf: bytes) -> dict[int, int]:
    """Unit id -> owning nation.

    ftherlnd holds the packed 1..n unit table (nation at record +64); the
    turn/orders files store their 173 byte records with a 4 byte prefix
    (nation at +68) and their ids are NOT packed, so they go through the
    .trn record scan.  NOTE: a turn-0 (pretender submission) .trn stamps
    those records unreliably or omits the gods entirely; callers handling
    such files should pass the ftherlnd-derived map of the same game
    instead (world unit ids are stable across every file of a game).
    """
    table = ftherlnd_unit_table(buf)
    if table is not None:
        base, stride, count = table
        return {k + 1: struct.unpack_from('<H', buf, base + k * stride + 64)[0]
                for k in range(count)}
    return {r['uid']: r['nation'] for r in trn_parse.unit_records(buf)}


def pretender_uid(raw: bytes, name: str, uids: set[int]) -> int | None:
    """Unit id of the pretender's live commander record.

    A .trn holds the pretender name several times: the menu blurb, the nation
    design record and the commander record ``[u32 comid][name][0x4f][u32 uid]``.
    Only the last one names the unit standing on the map, and the name record
    near the top of the file can carry a different (world state) id, so every
    candidate is filtered against the unit ids actually present in the copied
    provinces.
    """
    pat = enc(name) + b'\x4f'
    pos = 0
    while True:
        idx = raw.find(pat, pos)
        if idx < 0:
            return None
        pos = idx + 1
        end = idx + len(pat)
        if end + 4 <= len(raw):
            uid = struct.unpack_from('<I', raw, end)[0]
            if uid in uids:
                return uid


def path_vector(buf: bytes, name: str) -> bytes:
    """The 9 byte magic-path vector stored right after a pretender's blurb.

    A save can hold several occurrences of the name behind a run of ff, e.g. a
    placeholder whose bytes are all zero; only the real blurb carries the
    path vector, so prefer the first candidate that is not all zero.
    """
    if not name:
        return b''
    pat = enc(name) + b'\x4f'
    fallback = b''
    pos = buf.find(pat)
    while pos >= 0:
        if buf[pos - 20:pos] == b'\xff' * 20:
            vec = buf[pos + len(pat):pos + len(pat) + 9]
            if len(vec) == 9 and any(vec):
                return vec
            if not fallback:
                fallback = vec
        pos = buf.find(pat, pos + 1)
    return fallback


def copy_pretender(raw: bytearray, src: bytes, old: str, new: str,
                    nation: int | None = None,
                    uid_nation: dict[int, int] | None = None) -> bytearray:
    """Replace ONE nation's arena pretender (``old``) with the source one.

    Both hotseat gods start life under the same placeholder name, so every
    slot is attributed to ``nation`` first: the blurb via its per-player
    block's nation tag, the commander name record via the nation of the unit
    id behind it.  Without that attribution the source name would be pasted
    onto the enemy god (observed: host "has god Bebel" on nation 12).
    """
    old_bytes = bytes(raw)
    old_slots = god_slots(old_bytes, old, nation=nation,
                           uid_nation=uid_nation)
    new_slots = god_slots(src, new)
    for slot in ('blurb', 'name_record'):
        if slot not in old_slots or slot not in new_slots:
            raise ValueError(f'pretender {slot} not found (old={old}, new={new})')
    if ('design' in old_slots) != ('design' in new_slots):
        raise ValueError('design slot mismatch between saves')
    old_design = old_bytes[old_slots['blurb'] + len(old) + 1:][:8]
    new_design = src[new_slots['blurb'] + len(new) + 1:][:8]
    if len(old_design) != 8 or len(new_design) != 8:
        raise ValueError('pretender blurb too short')

    # 1. blurb: variable name length -> whole chunk replacement
    o, n = old_slots['blurb'], new_slots['blurb']
    oend = o + len(old) + layout.CHUNK_TAIL
    nend = n + len(new) + layout.CHUNK_TAIL
    if old_bytes[oend:oend + 4] != b'\xf4\x01\x00\x00' or src[nend:nend + 4] != b'\xf4\x01\x00\x00':
        raise ValueError('pretender blurb layout unexpected')
    raw = bytearray(old_bytes[:o] + src[n:nend] + old_bytes[oend:])

    # 2. name record (the host prints this name in "has god ..."): the
    #    enemy placeholder of the same name must stay untouched, so the
    #    record is re-located by its unit id's nation, not by first match.
    o = god_slots(bytes(raw), old, nation=nation,
                   uid_nation=uid_nation)['name_record']
    raw = bytearray(bytes(raw)[:o] + enc(new) + b'\x4f'
                    + bytes(raw)[o + len(old) + 1:])

    # 3. the live design block inside that same record: the game reads this
    #    one, and it sits behind a run of 10 x ff + 7 x 00 + one marker byte.
    #    Some saves (.trn-only hotseat) don't carry this pattern — step 1+2
    #    (blurb + name record) still give the client its visible name, and
    #    the design-array swap (in _transplant) provides paths/bless/scales.
    rec = god_slots(bytes(raw), new, nation=nation,
                     uid_nation=uid_nation)['name_record']
    try:
        s_start, s_end = _live_block(src, new_slots['name_record'], new_design)
        d_start, d_end = _live_block(bytes(raw), rec, old_design)
    except ValueError:
        print('    (no live design block in source — design array swap '
              'handles paths/bless/scales)')
        return raw
    span = s_end - s_start
    raw[d_start:d_start + span] = src[s_start:s_end]
    if d_end > d_start + span:
        raw[d_start + span:d_end] = b'\x00' * (d_end - d_start - span)
    return raw


def rename_god_in_place(buf: bytearray, nation: int, old: str, new: str,
                         uid_nation: dict[int, int]) -> bytearray:
    """Rename one nation's arena pretender from ``old`` to ``new`` in place.

    Fallback for when the source save does not expose this god's blurb /
    commander record (an enemy god seen only through its own turn file
    carries no blurb in the player's view, so ``copy_pretender`` has nothing
    to copy).  The design array swap already gives the pretender the source
    name, but the engine links a design to its god by the commander name
    record -- if that still holds the forged placeholder name the design
    (and its incarnate bless) is never applied.  Only the name bytes are
    rewritten; the blurb design bytes and the name record's unit id stay
    intact, so no source buffer is needed.
    """
    if not old or old == new:
        return buf
    data = bytes(buf)
    old_slots = god_slots(data, old, nation=nation, uid_nation=uid_nation)
    if 'name_record' not in old_slots:
        return buf
    # 1. commander name record (the engine links the design by this name)
    o = old_slots['name_record']
    buf = bytearray(data[:o] + enc(new) + b'\x4f' + data[o + len(old) + 1:])
    # 2. blurb (menu text) -- keep it consistent when the arena has one
    data = bytes(buf)
    b_slots = god_slots(data, old, nation=nation, uid_nation=uid_nation)
    if 'blurb' in b_slots:
        o = b_slots['blurb']
        buf = bytearray(data[:o] + enc(new) + data[o + len(old):])
    return buf


def _live_block(buf: bytes, rec_pos: int, design: bytes) -> tuple[int, int]:
    """(start, end) of a design block copy stored in the pretender record.

    Layout: 10 x ff, 7 x 00, marker byte, 8 design bytes, up to 4 trailing
    nonzero bytes.  The 20 x ff field right after the name must not be
    mistaken for the anchor, hence the "not inside a longer ff run" test.
    """
    anchor = buf.find(b'\xff' * 10, rec_pos)
    while anchor >= 0:
        if (buf[anchor - 1:anchor] != b'\xff'
                and buf[anchor + 10:anchor + 17] == b'\x00' * 7
                and buf[anchor + 18:anchor + 26] == design):
            break
        anchor = buf.find(b'\xff' * 10, anchor + 1)
    if anchor < 0:
        raise ValueError(f'design block {design.hex(" ")} anchor not found')

    start, end = anchor + 10, anchor + 26
    while end < len(buf) and buf[end] and end < anchor + 30:
        end += 1
    return start, end


def retag_trn_god(buf: bytearray, god_name: str, god_type: int,
                   nation: int) -> int:
    """Set the pretender's unit type inside a .trn.

    The client draws the pretender from its unit record in the turn file, and
    a turn written when the arena was created still holds the chassis of the
    forged god file (a placeholder), even though ftherlnd was given the
    source chassis.  The god's unit id sits behind its name record; every
    copy of that record is retagged.

    The unit id alone does not identify the record: a province intel block in
    the file header can alias a unit record (its dword happens to equal the
    god's unit id and the following bytes look like valid type/hp/province
    fields), and retagging it to the god chassis makes the client abort with
    ``getland: bad owner``.  Only the real unit record also carries the god's
    own nation, so hits are filtered on the nation field as well.

    Returns the number of records changed.
    """
    if not god_name or not god_type:
        return 0
    slot = god_slots(bytes(buf), god_name).get('name_record')
    if slot is None:
        return 0
    uid_pos = slot + len(enc(god_name)) + 1
    if uid_pos + 4 > len(buf):
        return 0
    uid = struct.unpack_from('<I', buf, uid_pos)[0]
    if not 1 <= uid < 10_000_000:
        return 0
    data = bytes(buf)
    hits = [pos for pos in range(len(data))
            if trn_parse._looks_like_record(data, pos)
            and struct.unpack_from('<I', data, pos + 4)[0] == uid
            and struct.unpack_from('<H', data, pos + 68)[0] == nation]
    for pos in hits:
        struct.pack_into('<H', buf, pos + 36, god_type)
        # .trn +89 == ftherlnd +85: the god's own chassis.  Keep it in step
        # with the type so the client sees a god whose chassis matches its
        # design (the forged .2h submission left the placeholder here).
        struct.pack_into('<I', buf, pos + 89, god_type)
    return len(hits)


def force_pretender_alive(buf: bytearray, nation: int, god_name: str,
                           trn: bool) -> int:
    """Mark this nation's pretender alive so incarnate blesses stay active.

    Incarnate-only blesses are inactive "while the pretender is dead" (the
    engine stores the alive state at +66: ``-1`` alive, a positive value once
    it has died).  A replay of a battle in which the god died would otherwise
    lose Awe/Fear.  This rewrites that field to ``-1`` so the pretender counts
    as present on the map again.  ``trn`` selects the per-turn layout (fields
    sit 4 bytes after the record start, exactly like ``retag_trn_god``).

    Returns the number of records changed.
    """
    data = bytes(buf)
    changed = 0
    if trn:
        slot = god_slots(data, god_name).get('name_record')
        if slot is None:
            return 0
        uid_pos = slot + len(enc(god_name)) + 1
        if uid_pos + 4 > len(data):
            return 0
        uid = struct.unpack_from('<I', data, uid_pos)[0]
        if not 1 <= uid < 10_000_000:
            return 0
        for pos in range(len(data)):
            if (trn_parse._looks_like_record(data, pos)
                    and struct.unpack_from('<I', data, pos + 4)[0] == uid
                    and struct.unpack_from('<H', data, pos + 68)[0] == nation
                    and struct.unpack_from('<h', data, pos + 70)[0] != -1):
                struct.pack_into('<h', buf, pos + 70, -1)
                changed += 1
    else:
        base, stride, count = ftherlnd_unit_table(data)
        for k in range(count):
            o = base + k * stride
            if (struct.unpack_from('<H', data, o + 42)[0] == 0x27c
                    and struct.unpack_from('<H', data, o + 64)[0] == nation
                    and struct.unpack_from('<h', data, o + 66)[0] != -1):
                struct.pack_into('<h', buf, o + 66, -1)
                changed += 1
    return changed
