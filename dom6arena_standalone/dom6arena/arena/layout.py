"""World record constants and capacity checks."""
from __future__ import annotations

import struct


XOR = 0x4F
STRIDE = 173
CHUNK_TAIL = 175          # name length + 175 == offset of the f4 01 00 00 marker
# Unit types the debug mod grants every capital at game creation.  The
# arena's own grant stays (see keep_offsets); a copied army never brings
# one along (see without_debug).
DEBUG_TYPES = {46, 9001, 9002}


class ArenaCapacityError(Exception):
    """The created arena's unit table cannot hold both armies plus the
    kept debug grant.  Independent garrison sizes vary per creation, so
    recreating the arena rolls a new table size."""

    def __init__(self, message: str, count: int = 0, required: int = 0):
        super().__init__(message)
        self.count = count
        self.required = required


# The creation-time --indepstr is only a unit table size lever: every
# independent garrison is deleted afterwards (clear_independents), so the
# arena's independent strength is always 0.  Records keep growing past the
# game's normal 0..9 range — measured on ww21duel (10 provinces):
#   0 -> 153 records, 9 -> 979, 12 -> 1940, 25 -> 2570.
# 2570 is the practical ceiling of a fixed small map, so an army that needs
# more than that cannot be placed at all and gets a clear error.
MAX_INDEPSTR = 25


def next_indepstr(current: int, count: int, required: int) -> int:
    """A creation-time --indepstr that should allocate enough records.

    Every recreation costs a full arena build (tens of seconds), so a large
    shortfall is jumped over instead of walking up one step at a time: the
    table grows by roughly 60+ records per indepstr step on the arena map.
    Clamped to MAX_INDEPSTR; returning ``current`` means it is already maxed
    out and the army cannot fit.
    """
    if count <= 0 or required <= count:
        return min(MAX_INDEPSTR, current + 1)
    step = -(-(required - count) // 60)           # ceil division
    return min(MAX_INDEPSTR, current + step)


# A freshly created game stores one record per unit, packed at a fixed stride:
#   +0  u32 unit id (1, 2, 3, ... in creation order)
#   +28 ff ff ff ff
#   +32 u16 unit type
#   +34 u16 current hit points (NOT a count; the host recomputes it)
#   +36 u16 province, +38 u16 province
#   +60 u16 per-unit value, +62 u16 nation id
# Army "squads" inside a province record use the same prefix followed by
#   [type u16] [hit points u16] [province u16] [province u16]
# so a fresh save has no squad member-id list at all; the unit records are the
# authority for which units exist.


def find_unit_table(raw: bytes) -> tuple[int, int, int] | None:
    """Locate the packed unit record table: (base offset, stride, count).

    The records are found by their u32 ids: 1, 2, 3, ... at exactly the record
    stride, which no other packed array in the save reproduces.  (The bytes
    between the id and the type are not a reliable marker: they hold per-unit
    flags such as 0x80 at +25 for a rider, and a stray 0x08 at +12.)
    """
    limit = len(raw) - STRIDE * 10
    for base in range(0, max(0, limit)):
        if struct.unpack_from("<I", raw, base)[0] != 1:
            continue
        count = 0
        pos = base
        while pos + STRIDE <= len(raw):
            if struct.unpack_from("<I", raw, pos)[0] != 1 + count:
                break
            count += 1
            pos += STRIDE
        if count >= 10:
            return base, STRIDE, count
    return None
