"""Create the two-player test game from staged pretender files."""
from __future__ import annotations

from pathlib import Path
import re
import shutil
import struct
import subprocess

from . import config, gamedata, platforms, runner, savecrc

CRC_LINE = re.compile(r"checkcrc done\. len \d+ crc (\d+) readcrc (\d+)")
# Chassis of the shipped ``resources/pretender_placeholder.2h`` ("Spirit of
# Bones").  It comes from a pretender mod, so the engine rejects the god as
# an unknown monster ("king has bad mnr") unless that mod is enabled.
PLACEHOLDER_CHASSIS = 8997


class NewGameError(RuntimeError):
    """Raised when the game or its map could not be created."""


def _run(args: list[str], timeout: float) -> str:
    try:
        return runner.run_engine(args, timeout)
    except subprocess.TimeoutExpired:
        raise NewGameError("生成地图或创建测试局超时") from None


def _excerpt(text: str, limit: int = 700) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return "\n".join(lines[-limit // 60:])


def _strip_god_password(data: bytes) -> bytes:
    """Replace the encoded password right after the game name with an empty one.

    God files saved in the GUI carry the password the player set, and a game
    created from them inherits it.  The field is a running-XOR string (key
    starts at 0x78, updated by adding each plaintext byte), followed by the
    encoded NUL and a literal 0x78 terminator; an empty password is just
    ``78 78``.  Removing bytes shifts the rest of the file, which the parser
    tolerates because strings are terminator-scanned.
    """
    pos = 38
    while pos < len(data):
        if data[pos] == 0x4F:
            pos += 1
            break
        pos += 1
    else:
        return data
    key = 0x78
    end = pos
    while end < len(data):
        plain = data[end] ^ key
        end += 1
        if plain == 0:
            break
        if not 32 <= plain < 127:
            return data
        key = (key + plain) & 0xFF
    else:
        return data
    if end >= len(data) or data[end] != 0x78:
        return data
    end += 1
    if end - pos <= 2:
        return data
    return data[:pos] + b"\x78\x78" + data[end:]


_COM_XOR = 0x4F
_COM_PATHS_OFFSET_IN_TAIL = 130   # 10-byte magic-path vector (F,A,W,E,S,D,N,G,B,H)


def _zero_com_magic_paths(data: bytearray) -> None:
    """Zero every commander record's 10-byte magic-path tail field.

    A pretender file carries the chosen magic paths inside each com record's
    181-byte tail.  The engine validates that those paths are legal for the
    nation that owns the god file — Asphodel's placeholder has e.g. Astral 7,
    which no other nation can pick.  Zeroing them is safe because the arena's
    real design is transplanted later (see arena.builder).
    """
    pos = 0
    while pos < len(data) - 6:
        idx = data.find(b"\x4f", pos)
        if idx < 0:
            break
        if idx + 5 > len(data):
            break
        uid = struct.unpack_from("<I", data, idx + 1)[0]
        if not (0 < uid < 10_000_000):
            pos = idx + 1
            continue
        # Walk back to find a printable XOR-encoded name (2+ chars).
        name_end = idx
        name_start = name_end
        while name_start > 0:
            c = data[name_start - 1] ^ _COM_XOR
            if 32 <= c < 127:
                name_start -= 1
            else:
                break
        if name_end - name_start < 2:
            pos = idx + 1
            continue
        # Locate and zero the 10-byte path vector inside the 181-byte tail.
        paths_pos = idx + 5 + 24 + _COM_PATHS_OFFSET_IN_TAIL
        if paths_pos + 10 > len(data):
            pos = idx + 1
            continue
        data[paths_pos:paths_pos + 10] = b"\x00" * 10
        pos = idx + 1


def forge_god_file(source: Path, nation: int, out: Path) -> None:
    """Relabel a stored god file as ``nation`` and strip its password.

    The nation id sits at ``+26`` and again right before an ``ff ff ff ff``
    marker in the mid-file record.  Every com record's magic-path vector is
    also zeroed so the engine does not reject the design as nation-illegal
    (the arena's real paths are written later).  The trailing checksum is
    recomputed last (:mod:`savecrc`), so the engine accepts the edited file --
    6.38 stopped logging the correct value, so it has to be computed here.
    """
    data = bytearray(_strip_god_password(source.read_bytes()))
    # Zero magic paths BEFORE editing: _strip_god_password may have shifted
    # bytes, so do it once here before any further mutation.
    _zero_com_magic_paths(data)
    old = struct.pack("<H", struct.unpack_from("<H", data, 26)[0])
    struct.pack_into("<H", data, 26, nation)
    pos = 0
    while True:
        pos = data.find(old + b"\xff\xff\xff\xff", pos)
        if pos < 0:
            break
        struct.pack_into("<H", data, pos, nation)
        pos += 2

    # The placeholder's chassis is mod-only: without that mod the engine sees
    # a god whose monster number it does not know and aborts game creation
    # with "king has bad mnr".  Retarget every chassis reference to a
    # pretender the target nation may legally take from the base data; the
    # real design replaces this placeholder after creation anyway.
    legal = sorted(gamedata.pretenders().get(nation, set()) & set(gamedata.units()))
    if legal:
        needle = struct.pack("<H", PLACEHOLDER_CHASSIS)
        pos = data.find(needle)
        while pos >= 0:
            struct.pack_into("<H", data, pos, legal[0])
            pos = data.find(needle, pos + 2)

    out.write_bytes(savecrc.fix(bytes(data)))


def _repair_god_crc(log: str, sources: dict[str, Path]) -> bool:
    """Fix the trailing checksum of ``.2h`` files the engine rejected.

    The last two bytes of a pretender file are a checksum over everything
    before them, so any edit of the design (e.g. patching the nation id)
    invalidates it and the engine reports the god file as corrupted.  The
    engine logs the value it computed, so we take it from there and rewrite
    the file it was copied from (the save copy is recreated on the retry).
    """
    lines = log.splitlines()
    repaired = False
    for index, line in enumerate(lines):
        match = CRC_LINE.search(line)
        if not match or match.group(1) == match.group(2):
            continue
        name = None
        for back in range(index - 1, max(-1, index - 5), -1):
            if lines[back].strip().startswith("checkcrc:"):
                name = Path(lines[back].split(":", 1)[1].strip()).name
                break
        if name is None:
            continue
        source = sources.get(name)
        if source is None or not source.exists():
            continue
        data = bytearray(source.read_bytes())
        struct.pack_into("<H", data, len(data) - 2, int(match.group(1)))
        source.write_bytes(bytes(data))
        repaired = True
    return repaired


def _fix_god_crc(sources: dict[str, Path]) -> bool:
    """Recompute every source's trailing checksum; True when one changed.

    The engine validates the same table checksum that :func:`savecrc.calc`
    reproduces (verified on god files the game saved itself), so a file the
    engine calls corrupted can be repaired without any help from the log.
    """
    changed = False
    for source in sources.values():
        if not source.exists():
            continue
        data = source.read_bytes()
        fixed = savecrc.fix(data)
        if fixed != data:
            source.write_bytes(fixed)
            changed = True
    return changed


def create(game: str, era: int, sides: list[tuple[gamedata.Nation, Path]],
           timeout: float = 300.0, extra_flags: list[str] | None = None,
           mods: list[str] | None = None, indepstr: int = 0) -> str:
    """Use only the two supplied placeholders, both inside the worker directory."""
    sources = {f"{nation.file_name_base}.2h": source for nation, source in sides}
    if len(sources) != 2 or any(not source.is_file() or source.parent != config.active().output
                                for source in sources.values()):
        raise NewGameError("建局需要两份独立的占位神文件")
    for source in sources.values():
        source.write_bytes(_strip_god_password(source.read_bytes()))

    # Try up to one attempt per god file + 2 extra rounds.  Each engine
    # run reports at most one corrupted .2h (it aborts on the first bad
    # file it finds), so a 2-nation game needs up to 2 repair cycles.
    max_attempts = max(len(sources) + 1, 3)
    for attempt in range(max_attempts):
        save = config.save_dir(game)
        if save.exists():
            shutil.rmtree(save)
        save.mkdir(parents=True)
        for name, source in sources.items():
            (save / name).write_bytes(source.read_bytes())

        args = [
            str(config.executable()), "--newgame", game, "--mapfile", f"{game}.map",
            "--era", str(era), "--startprov", "1", "--indepstr", str(indepstr),
            "--magicsites", "0", "--conqall", *platforms.current().headless_flags(), "--nocrashbox",
            "--norandres", "--nolvl9rest", "-d",
            *config.mod_flags(mods), *(extra_flags or []), "-d",
        ]
        log = _run(args, timeout)
        if (save / "ftherlnd").exists():
            return log
        # A patched god file fails its checksum.  Older engines logged the
        # correct value (repaired below); 6.38 does not log it any more,
        # so the checksum is recomputed locally with the same algorithm
        # the engine uses (see :mod:`savecrc`).  Keep looping until no
        # more corrupt file is reported — the engine only ever reports
        # one per run.
        if _repair_god_crc(log, sources):
            print(f"  repaired .2h checksum, retrying (attempt {attempt + 2})")
            continue
        if "is corrupted" in log and _fix_god_crc(sources):
            print(f"  recomputed .2h checksum, retrying (attempt {attempt + 2})")
            continue
        break
    if not log.strip():
        raise NewGameError(
            f"建局失败，{config.executable().name} 未生成 ftherlnd 或游戏日志。请核对「路径设置」中的游戏程序。"
        )
    raise NewGameError("建局失败，未生成 ftherlnd。\n" + _excerpt(log))
