"""Identify, order and validate the staged mods."""
from __future__ import annotations

from pathlib import Path

from .. import config
from ..portable_paths import filename
from . import layout


def _enabled_mods(text: str | None = None) -> list[str]:
    """The ``.dm`` files of the engine's most recent run, in load order.

    ``log.txt`` accumulates every launch, so only the last contiguous block of
    ``Enabledmod`` lines (the engine prints one per mod it loaded) counts.
    ``text`` is the log of the run that matters (``newgame.create`` returns
    it); reading the file again could pick up a launch that happened in
    between -- e.g. a game the user opened while the arena was being created
    writes a modless block and makes a correct run look like a mismatch.
    """
    if text is None:
        path = config.log_path()
        if not path.exists():
            return []
        text = path.read_text(encoding='utf-8', errors='replace')
    enabled: list[str] = []
    current: list[str] = []
    for line in text.splitlines():
        parts = line.split()
        if parts[:1] == ['Enabledmod'] and len(parts) > 1:
            current.append(parts[1])
        elif current:
            enabled, current = current, []
    if current:
        enabled = current
    return enabled


def check_mods(mods: list[str], log: str | None = None) -> None:
    """Fail when the created game did not load exactly the configured mods.

    ``mods`` is the config's list (``dir/file.dm`` entries); the engine reads
    the same entries through ``-M`` and echoes each one it actually enabled.
    A wrong name or a broken folder makes the engine skip that mod silently,
    which would build the arena with units and nations the config does not
    name, so the two lists are compared verbatim.  ``log`` is that launch's
    log; without it the file is read again (see :func:`_enabled_mods`).
    """
    expected = [Path(mod).name for mod in mods]
    enabled = _enabled_mods(log)
    if enabled != expected:
        raise ValueError(
            f'the game enabled mods {enabled}, config asks for {expected}; '
            f'check the "mods" entries in the config')


_DM_TAIL = bytes(ord(c) ^ layout.XOR for c in '.dm')
_DEBUG_MOD_PREFIX = 'debug6'
_ONE_AGE_PREFIX = 'oneage'


def installed_mods() -> dict[str, list[Path]]:
    """Only staged resources participate. Steam discovery happens before staging."""
    index = {}
    root = config.mods_dir()
    for pattern in ("*/*.dm", "*.dm"):
        for path in sorted(root.glob(pattern)):
            index.setdefault(path.name, []).append(path)
    return index


def save_mod_names(raw: bytes,
                    index: dict[str, list[Path]]) -> tuple[list[str], list[str]]:
    """Mod file names recorded in a .trn, in load order, plus unknown text.

    The save stores the name NUL-terminated inside the same XOR-0x4F encoding
    as unit names.  Zero padding around it decodes to ``O`` and a real leading
    ``O`` is stored as a zero byte, so a decoded string is only a candidate:
    the mod is the installed .dm file that string ends with.
    """
    installed = sorted(index, key=len, reverse=True)
    names: list[str] = []
    unknown: list[str] = []
    pos = raw.find(_DM_TAIL)
    while pos >= 0:
        end = pos + len(_DM_TAIL)
        if end < len(raw) and raw[end] == layout.XOR:
            start, steps = pos, 0
            while start > 0 and steps < 90:
                if not 32 <= (raw[start - 1] ^ layout.XOR) < 127:
                    break
                start -= 1
                steps += 1
            text = bytes(b ^ layout.XOR for b in raw[start:end]).decode('latin1')
            if len(text) > 4:
                name = next((n for n in installed if text.endswith(n)), None)
                if name is None:
                    if text not in unknown:
                        unknown.append(text)
                elif name not in names:
                    names.append(name)
        pos = raw.find(_DM_TAIL, pos + 1)
    return names, unknown


def save_mod_folder(raw: bytes, name: str) -> str:
    """The string following each .dm identifies its exact local or Workshop directory."""
    encoded = bytes(b ^ layout.XOR for b in name.encode("utf-8") + b"\0")
    offset = raw.find(encoded)
    start = offset + len(encoded)
    end = raw.find(bytes([layout.XOR]), start, start + 256)
    if offset < 0 or end < 0:
        raise ValueError(f"缺少 Mod 目录记录 {name}")
    folder = bytes(b ^ layout.XOR for b in raw[start:end]).decode("utf-8")
    return "" if folder in ("", ".") else filename(folder)


def arena_managed_mod(entry: str) -> bool:
    """A mod the arena decides itself: debug variants and every one-age mod."""
    name = Path(entry).name.lower()
    return name.startswith(_DEBUG_MOD_PREFIX) or _ONE_AGE_PREFIX in name


def resolve_mods(entries: list[str]) -> list[str]:
    """Use the same managed mods when running a plan and when creating one."""
    kept = [name for name in entries if not arena_managed_mod(name)]
    return [*kept, "OneAge_EAMALA/OneAge_EAMALA.dm", "Debug6_normal_research.dm"]
