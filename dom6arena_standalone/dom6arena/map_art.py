"""Build terrain/flag assets offline and serve visible formations from a snapshot."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import sqlite3
import struct

from . import desktop_map, gamedata, game_snapshot, inspector_game, inspector_icons
from .platform_paths import default_engine, engine_file
from .platforms import current


TEXTURES = (
    "plain forest farm swamp waste desert highland ash winter winterwood winterfarm "
    "water deepsea shallowsea kelpforest frozen lava unknown cave cavefloor caveforest "
    "dripcave frozendrip floodcave floodcrys floodedplain floodedswamp floodedwaste"
).split()
FILES = (*(f"bg_{name}.tga" for name in TEXTURES), "mapstuff.trs", "misc.trs")
FORT_FRAMES = sorted({frame for frame, _ in desktop_map.FORTS.values()})


def manifest(engine=None):
    """Do not accept an asset name or filesystem path from the browser."""
    try:
        folder = current().assets(engine_file(engine or default_engine()))
    except (OSError, ValueError):
        return None
    files = []
    for name in FILES:
        path = folder / name
        try:
            stat = path.stat()
            if 0 < stat.st_size <= 8 * 1024**2 and path.is_file() and not path.is_symlink():
                files.append((name, stat.st_size, stat.st_mtime_ns))
        except OSError:
            continue
    return (folder, tuple(files)) if files else None


def revision(source):
    # A change of game directory or an updated file invalidates the worker's
    # decoded textures. There is no need to send local paths to the client.
    return hashlib.sha256(repr(source).encode()).hexdigest()[:24] if source else None


def _visible(info, index):
    if not 0 <= index < len(info["planes"]):
        raise ValueError("无效的位面")
    plane = info["planes"][index]
    for num, province in info["provinces"].items():
        if plane["first"] <= int(num) <= plane["last"] and not province.get("hidden"):
            yield province


def _packet(entries, parts):
    header = json.dumps(entries, separators=(",", ":")).encode()
    return b"".join((struct.pack("<I", len(header)), header, *parts))


def army_bundle(info, index):
    """Only the two main types of visible formations on the requested plane."""
    kinds = {kind for p in _visible(info, index) for kind, _ in p.get("army", {}).get("types", ())}
    parts, entries = [], []
    modified = info.get("modified_units", {})
    remaining = 32 * 1024**2
    try:
        for kind, w, h, divisor, rgba in game_snapshot.standing(kinds):
            # A mod may reuse a number for an entirely different unit.
            replacement = modified.get(str(kind)) or modified.get(kind)
            if replacement and (kind not in gamedata.units() or
                                replacement["name"] != gamedata.units()[kind].name):
                continue
            if len(rgba) > remaining or not any(rgba[3::4]):
                continue
            entries.append((kind, w, h, divisor))
            parts.append(rgba)
            remaining -= len(rgba)
    except (OSError, sqlite3.Error, ValueError):
        pass
    return _packet(entries, parts)


def _flag_layer(data, start, frame):
    # This v3 pack stores raw RGB565 at +4 in each directory entry.
    w, h, at = struct.unpack_from(">BB2xI", data, 12 + frame*12)
    if (w, h) != (128, 128) or not start <= at <= len(data) - w*h*2:
        raise ValueError("旗帜图层范围异常")
    pixels = struct.unpack_from(">16384H", data, at)
    return [(i*4, c) for i, c in enumerate(pixels) if c]


def flag_layers(game, data):
    """Extract the reusable layers once, retaining support for mod colours."""
    groups, start = inspector_game.sprite_groups(data)
    if data[6:8] != b"\0\3" or groups[:-1] != [0, 501, 504] or groups[-1] > 1024:
        raise ValueError("未识别的旗帜素材")
    layers = tuple(_flag_layer(data, start, i) for i in (501, 502, 503))
    if not all(layers):
        raise ValueError("缺少旗杆或旗面")
    nations = gamedata.nations()
    # The flag colours start at byte 148, the file name at byte 79.
    flags = {}
    for n, row in inspector_game.nation_records(game):
        nation = nations.get(n)
        if not (5 <= n < groups[-1]-500 and nation and nation.era):
            continue
        if row[79:143].split(b"\0", 1)[0] != nation.file_name_base.encode():
            continue
        colors = struct.unpack_from("<6f", row, 148)
        if not all(0 <= c <= 1 for c in colors):
            continue
        try:
            crest = _flag_layer(data, start, 500+n)
        except (ValueError, struct.error):
            continue
        if crest:
            flags[n] = (tuple(int(c*255) for c in colors), crest)
    return layers, flags


@lru_cache(maxsize=1)
def _flag_library():
    data = game_snapshot.document("flags")
    if not data:
        return (), {}
    layers, flags = data
    return layers, {int(n): flag for n, flag in flags.items()}


def _flag_rgba(layers, crest, palette, overrides):
    # Pole, dyed cloth, dyed border, then the nation-specific finial.
    white = (255, 255, 255)
    colors = (white, overrides.get("color", palette[:3]),
              overrides.get("secondarycolor", palette[3:]), white)
    rgba = bytearray(128*128*4)
    for pixels, (r, g, b) in zip((*layers, crest), colors):
        for i, c in pixels:
            if c == 0xf81f:  # A shadow darkens whatever is already underneath.
                for j in range(i, i+3):
                    rgba[j] = rgba[j]*127//255
            else:
                rgba[i] = (c >> 8 & 248)*r//255
                rgba[i+1] = (c >> 3 & 252)*g//255
                rgba[i+2] = (c << 3 & 248)*b//255
            rgba[i+3] = 255
    return rgba


def flag_bundle(info, index):
    """Send both known owners during a siege, even if neither is the observer."""
    owners = {n for p in _visible(info, index)
              for n in (p.get("owner"), (p.get("fort") or {}).get("owner")) if n and n >= 5}
    if not owners:
        return _packet([], [])
    try:
        layers, flags = _flag_library()
    except (OSError, ValueError, TypeError):
        return _packet([], [])
    colors = info.get("flag_colors", {})
    entries, parts = [], []
    for n in sorted(owners & flags.keys()):
        palette, crest = flags[n]
        overrides = colors.get(str(n)) or colors.get(n, {})
        parts.append(_flag_rgba(layers, crest, palette, overrides))
        entries.append((n, 128, 128))
    return _packet(entries, parts)


def _sprites(data, entries, parts):
    groups, _ = inspector_game.sprite_groups(data)
    if (groups[-1] > 512 or len(groups) > 32
            or any(a >= b for a, b in zip(groups, groups[1:]))):
        raise ValueError("地图装饰图组异常")
    for group, (start, stop) in enumerate(zip(groups, groups[1:])):
        for index in range(stop - start):
            frame = group * 1000 + index
            try:
                width, height, rgba = inspector_game.sprite_rgba(data, frame, crop=False)
            except (ValueError, IndexError, struct.error):
                continue
            entries.append((frame, width, height))
            parts.append(rgba)


def _forts(data, entries, parts):
    # misc.trs is a v4 pack. Expose only the four strategic-map frames.
    for frame in FORT_FRAMES:
        try:
            width, height, rgba = inspector_icons.frame(data, frame, max_size=128)
        except (ValueError, IndexError, struct.error):
            continue
        if not any(rgba[3::4]):
            continue
        entries.append((frame, width, height))
        parts.append(rgba)


@lru_cache(maxsize=1)
def bundle(folder: Path, files: tuple):
    """Length-prefixed JSON directory, TGA packets, then transparent RGBA sprites.

    Keep the single current pack in memory only. The render worker handles
    true-colour TGA decompression once, independently of the number of planes.
    """
    textures, sprites, parts = [], [], []
    forts, fort_parts = [], []
    remaining = 64 * 1024**2
    for name, size, _ in files:
        if size > remaining:
            continue
        try:
            with (folder / name).open("rb") as f:
                data = f.read(size + 1)
            if len(data) != size:
                continue
            remaining -= size
            if name == "mapstuff.trs":
                _sprites(data, sprites, parts)
            elif name == "misc.trs":
                _forts(data, forts, fort_parts)
            else:
                textures.append((name[3:-4], size))
                parts.append(data)
        except (OSError, ValueError, struct.error):
            # A damaged or missing texture should not block province selection.
            continue
    directory = {"textures": textures, "sprites": sprites}
    if forts:
        directory["forts"] = forts
    return _packet(directory, [*parts, *fort_parts])
