"""Read research from national turns and replays, or set it in generated arenas.

Use Debug6_normal_research.dm. Set levels before the arena's preparation
turn, then allow that turn to regenerate the spell list before the battle.
The engine checks spell orders against the stored spell list before it
regenerates the list.
"""

from __future__ import annotations

import argparse
import os
import re
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from shutil import copymode

from . import savecrc, trn_parse

SCHOOLS = (
    "conjuration", "alteration", "evocation", "construction",
    "enchantment", "thaumaturgy", "blood",
)
ALIASES = dict(zip(("conj", "alt", "evo", "cons", "enc", "thau", "blood"), SCHOOLS))
QUEUE = struct.Struct("<20h")
QUEUE_OFFSET = 48  # Eight u16 levels and eight i32 progress counters.
TURN_MAGIC = trn_parse.TURN_MAGIC
SPELL_LIST_END = b"\xff\xff"
VECTOR_END = b"\xff\xff\xff\xff"
REPLAY_TABLE_START = VECTOR_END + struct.pack("<I", 0)
# Format 641 indexes this table by completed level plus difficulty (0..4).
COSTS = (20, 25, 50, 100, 200, 400, 700, 1300, 2400, 4400, 8100, 14900, 14900)


def settings_offset(raw):
    """The two strings after the campaign name have variable length."""
    end = raw.find(b"O", 38, 166)
    if end <= 38:
        return None
    # Fixed settings header in the supported build. Unknown layouts are
    # intentionally left for the difficulty selector in the comparison view.
    start = raw.find(b"\x00\x02\x31\x00\x00\x02\x01\x00", end+1, end+128)
    if start < 0 or start+13 >= len(raw) or raw[start+12] > 4:
        return None
    return start


def difficulty(raw):
    start = settings_offset(raw)
    return raw[start+12] if start is not None else None


@dataclass(frozen=True)
class ResearchRecord:
    start: int
    levels_start: int
    end: int
    levels: tuple[int, ...]
    spells: tuple[int, ...]
    points: tuple[int, ...]
    queue: tuple[str, ...] | None


def _read_queue(raw, offset, levels):
    """Format 641 uses one school ID per level. Slots after -1 are unused."""
    targets = list(levels)
    schools = tuple(ALIASES)
    queue = []
    for school in QUEUE.unpack_from(raw, offset):
        if school == -1:
            break
        if not 0 <= school < len(schools) or targets[school] >= 9:
            return None
        targets[school] += 1
        queue.append(schools[school])
    return tuple(queue)


def _orders_queue(source, raw, record):
    """Read only an unambiguous copy of this turn's national research vector."""
    from .turn_sources import paired_orders

    try:
        orders, _ = paired_orders(source, raw)
    except OSError:
        return None
    if not orders or orders[18:22] != bytes(4):
        return None
    start = record.levels_start + QUEUE_OFFSET
    prefix = raw[record.start + 4:start]
    suffix = raw[start + QUEUE.size:record.end] + VECTOR_END
    pos = orders.find(prefix)
    if pos < 0 or orders.find(prefix, pos + 1) >= 0:
        return None
    offset = pos + len(prefix)
    if not orders.startswith(suffix, offset + QUEUE.size):
        return None
    return _read_queue(orders, offset, record.levels)


def _turn_profile(source, data, record):
    queue = _orders_queue(source, data, record)
    profile = {"source": "turn", "file": source.name,
               "spells": list(record.spells),
               "points": dict(zip(ALIASES, record.points)),
               "levels": dict(zip(ALIASES, record.levels)),
               "queue": record.queue, "queue_source": "turn"}
    if queue is not None:
        profile.update(queue=queue, queue_source="orders")
        if queue != record.queue and record.queue is not None:
            profile["turn_queue"] = record.queue
    return profile


def normalize_levels(values: dict[str, int]) -> dict[str, int]:
    """Validate web settings and archived aliases without serializing CLI text."""
    if not isinstance(values, dict):
        raise ValueError("科研设置格式无效")
    result = {}
    for key, value in values.items():
        school = ALIASES.get(key, key)
        if school not in SCHOOLS or school in result or type(value) is not int or not 0 <= value <= 9:
            raise ValueError(f"科研设置无效或重复 {key}={value}")
        result[school] = value
    return result


def parse_levels(assignments: str) -> dict[str, int]:
    levels: dict[str, int] = {}
    for assignment in assignments.split(","):
        school, sep, level_text = assignment.strip().lower().partition("=")
        school = ALIASES.get(school.strip(), school.strip())
        if not sep or school not in SCHOOLS:
            raise ValueError(f"unknown research setting {assignment!r}")
        if school in levels:
            raise ValueError(f"duplicate research school {school!r}")
        if not re.fullmatch(r"[0-9]", level_text.strip()):
            raise ValueError(f"{school}: expected an integer from 0 to 9")
        levels[school] = int(level_text)
    return levels


def file_nation(raw: bytes) -> int:
    if len(raw) < 40 or raw[:6] != TURN_MAGIC or struct.unpack_from("<I", raw, 18)[0] != 1:
        raise ValueError("expected a Dominions 6 turn snapshot")
    version, = struct.unpack_from("<I", raw, 10)
    if version != 641:
        raise ValueError(f"unverified turn format version {version}; expected 641")
    return struct.unpack_from("<i", raw, 26)[0]


def _read_record(raw: bytes, start: int, limit: int) -> ResearchRecord | None:
    """Decode one nation, stopping before the next ID or the table terminator."""
    cursor = start + 4
    spells = []
    for _ in range(2000):
        if cursor + 2 > limit:
            return None
        spell, = struct.unpack_from("<H", raw, cursor)
        cursor += 2
        if spell == 0xFFFF:
            break
        if not 0 < spell < 10000:
            return None
        spells.append(spell)
    else:
        return None

    if cursor + 94 > limit or raw[cursor + 88] != 2:
        return None
    levels = struct.unpack_from("<8H", raw, cursor)
    if max(levels) > 9 or levels[-1] != 0:
        return None
    count, = struct.unpack_from("<b", raw, cursor + 89)
    tail = cursor + 90
    if count < 0:
        count, = struct.unpack_from("<H", raw, tail)
        tail += 2
    end = tail + count * 2
    if count > 1000 or end + 4 > limit:
        return None
    points = struct.unpack_from("<7i", raw, cursor + 16)
    queue = _read_queue(raw, cursor + QUEUE_OFFSET, levels[:7])
    return ResearchRecord(start, cursor, end, levels[:7], tuple(spells), points, queue)


def find_turn_research(raw: bytes) -> ResearchRecord:
    """Read the player's private research vector in a national .trn."""
    nation = file_nation(raw)
    if not 5 <= nation < 500 or savecrc.fix(raw) != raw:
        raise ValueError("expected a valid national .trn with a matching checksum")

    candidates = []
    marker = struct.pack("<I", nation)
    # Only the private record preceding the replays may be used by set_levels.
    replay_start = raw.find(trn_parse.VCR_MAGIC)
    limit = len(raw) if replay_start < 0 else replay_start
    for match in re.compile(re.escape(marker)).finditer(raw, 0, limit):
        record = _read_record(raw, match.start(), limit)
        if record and raw[record.end:record.end + 4] == VECTOR_END:
            candidates.append(record)
    if len(candidates) != 1:
        raise ValueError(f"nation {nation}: expected one research record, found {len(candidates)}")
    return candidates[0]


def _replay_table(raw: bytes, pos: int, limit: int):
    """A v4 replay carries a single ordered table, including special nations 0–4."""
    levels = {}
    previous = -1
    while pos + 4 <= limit:
        nation, = struct.unpack_from("<i", raw, pos)
        if nation == -1:
            return levels
        if not previous < nation < 500 or (previous < 4 and nation != previous + 1):
            break
        record = _read_record(raw, pos, limit)
        if record is None:
            break
        if nation >= 5:
            levels[nation] = (record.levels, record.points, record.queue)
        pos, previous = record.end, nation
    return {}


def _replay_snapshots(raw: bytes, owner: int):
    """Only inspect complete, unambiguous tables within a validated .trn."""
    for start, end in trn_parse.vcr_ranges(raw):
        header = start + len(trn_parse.VCR_MAGIC)
        if header + 4 > end or struct.unpack_from("<I", raw, header)[0] != 4:
            continue
        if raw.find(trn_parse.VCR_MAGIC, header, end) >= 0:
            continue
        table = None
        pos = raw.find(REPLAY_TABLE_START, header, end)
        while pos >= 0:
            candidate = _replay_table(raw, pos + 4, end)
            if owner in candidate:
                if table is not None:
                    table = None
                    break
                table = candidate
            pos = raw.find(REPLAY_TABLE_START, pos + 1, end)
        if table:
            yield table


def matching_turns(turn: Path, raw: bytes):
    """Primary view first, then sibling views from this exact game and turn."""
    name_end = raw.find(b"\x4f", 38, 166)
    if name_end <= 38:
        return
    turn_key = raw[14:26]
    game_name = raw[38:name_end + 1]
    sources = [turn, *(candidate for candidate in sorted(turn.parent.glob("*.trn")) if candidate != turn)]
    for source in sources:
        if source != turn and source.is_symlink():
            continue
        try:
            data = raw if source == turn else source.read_bytes()
            if data[14:26] != turn_key or data[38:name_end + 1] != game_name:
                continue
            nation = file_nation(data)
            if source != turn and savecrc.fix(data) != data:
                continue
        except (OSError, ValueError):
            continue
        yield source, data, nation


def turn_profiles(turn: Path, raw: bytes) -> tuple[dict[int, dict], set[int]]:
    """Read verified profiles and distinguish conflicting replays from missing data."""
    profiles = {}
    snapshots = {}
    for source, data, nation in matching_turns(turn, raw):
        try:
            record = find_turn_research(data)
        except (OSError, ValueError):
            continue
        if nation not in profiles:
            profiles[nation] = _turn_profile(source, data, record)
        for table in _replay_snapshots(data, nation):
            for other, values in table.items():
                snapshots.setdefault(other, {}).setdefault(values, source.name)

    conflicts = set()
    for nation, variants in snapshots.items():
        if nation in profiles:
            continue
        if len({v[0] for v in variants}) == 1:
            (levels, points, queue), filename = next(iter(variants.items()))
            certain = {key: points[i] for i, key in enumerate(ALIASES)
                       if all(pts[i] == points[i] for _, pts, _ in variants)}
            disputed = any(q != queue for _, _, q in variants)
            profiles[nation] = {"source": "replay", "file": filename,
                                "queue": None if disputed else queue,
                                "queue_source": "replay", "queue_conflict": disputed,
                                "points": certain,
                                "levels": dict(zip(ALIASES, levels))}
        else:
            conflicts.add(nation)
    return profiles, conflicts


def available_turn_levels(turn: Path, raw: bytes) -> dict[int, dict]:
    """Prefer same-turn private records, then consistent replay snapshots."""
    return turn_profiles(turn, raw)[0]


def read_levels(save: Path) -> dict[int, dict[str, int]]:
    levels = {}
    for turn in sorted(save.glob("*.trn")):
        raw = turn.read_bytes()
        nation = file_nation(raw)
        record = find_turn_research(raw)
        if nation in levels:
            raise ValueError(f"multiple turn files for nation {nation}")
        levels[nation] = dict(zip(SCHOOLS, record.levels))
    if not levels:
        raise ValueError(f"no national turn files in {save}")
    return levels


def _patch_record(buffer: bytearray, position: int, levels: dict[str, int]) -> None:
    for school, level in levels.items():
        index = SCHOOLS.index(school)
        struct.pack_into("<H", buffer, position + index * 2, level)
        # Completed levels are stored separately from progress toward the next one.
        struct.pack_into("<I", buffer, position + 16 + index * 4, 0)


def set_levels(save: Path, nations: dict[int, dict[str, int]]) -> dict[int, dict[str, int]]:
    """Set specified schools in the authoritative world and matching turn files."""
    if not nations:
        raise ValueError("specify research for at least one nation")
    for nation, levels in nations.items():
        if not 5 <= nation < 500 or not levels:
            raise ValueError(f"invalid nation or empty research profile: {nation}")
        for school, level in levels.items():
            if school not in SCHOOLS or type(level) is not int or not 0 <= level <= 9:
                raise ValueError(f"nation {nation}: invalid research setting {school}={level!r}")
    world_path = save / "ftherlnd"
    original = world_path.read_bytes()
    if file_nation(original) != -1:
        raise ValueError("ftherlnd is not an authoritative arena snapshot")
    zero_research_mod = bytes(byte ^ 0x4F for byte in b"Debug6.dm") + b"\x4f"
    if zero_research_mod in original:
        raise ValueError("generate this arena with Debug6_normal_research.dm first")
    world = bytearray(original)
    updated: dict[Path, bytes] = {}
    originals = {world_path: original}
    result: dict[int, dict[str, int]] = {}
    for turn in sorted(save.glob("*.trn")):
        raw = turn.read_bytes()
        nation = file_nation(raw)
        if nation not in nations:
            continue
        if nation in result:
            raise ValueError(f"multiple turn files for nation {nation}")
        if raw[14:18] != original[14:18]:
            raise ValueError(f"{turn.name} and ftherlnd are from different turns")
        record = find_turn_research(raw)
        block = raw[record.start:record.end]
        match = original.find(block)
        if match < 0 or original.find(block, match + 1) >= 0:
            raise ValueError(f"{turn.name}: research record does not match one world record")
        _patch_record(world, match + record.levels_start - record.start, nations[nation])
        patched = bytearray(raw)
        _patch_record(patched, record.levels_start, nations[nation])
        originals[turn] = raw
        updated[turn] = savecrc.fix(bytes(patched))
        result[nation] = dict(zip(SCHOOLS, record.levels)) | nations[nation]
    if missing := nations.keys() - result.keys():
        raise ValueError(f"no national turn for {sorted(missing)}")

    updated[world_path] = bytes(world)
    with tempfile.TemporaryDirectory(prefix=".research-", dir=save) as temporary:
        stage = Path(temporary)
        for path, original_data in originals.items():
            replacement = stage / path.name
            backup = stage / (path.name + ".original")
            replacement.write_bytes(updated[path])
            backup.write_bytes(original_data)
            copymode(path, replacement)
            copymode(path, backup)
        if any(path.read_bytes() != data for path, data in originals.items()):
            raise ValueError("the arena changed during editing; close it before retrying")
        committed = []
        try:
            for path in updated:
                os.replace(stage / path.name, path)
                committed.append(path)
        except OSError:
            for path in reversed(committed):
                os.replace(stage / (path.name + ".original"), path)
            raise
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path, help="generated arena folder containing ftherlnd")
    parser.add_argument("--nation", nargs=2, action="append", default=[],
                        metavar=("ID", "SCHOOLS"), help="e.g. --nation 88 conj=5,alt=3")
    opts = parser.parse_args()
    try:
        profiles = {}
        for raw_id, settings in opts.nation:
            nation = int(raw_id)
            if nation in profiles:
                raise ValueError(f"duplicate nation {nation}")
            profiles[nation] = parse_levels(settings)
        if profiles:
            set_levels(opts.save, profiles)
        for nation, schools in read_levels(opts.save).items():
            print(f"{nation} " + ", ".join(f"{school}={level}" for school, level in schools.items()))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
