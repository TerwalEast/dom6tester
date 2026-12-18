"""Read a local Dominions map's province IDs and draw a simple selectable map."""
from __future__ import annotations

from array import array
from dataclasses import dataclass
from pathlib import Path
import json
import re
import struct
import sys

HEADER = struct.Struct("<4I14xI")
ANCHOR = struct.Struct("<2H2I")
CAVE_WALL = 1 << 36
TERRAIN = {
    "wall": (CAVE_WALL, "岩壁", "#3b424b"),
    "deep": (4 | 2048, "深海", "#31597c"),
    "sea": (4, "海洋", "#568fb4"),
    "forest": (128, "森林", "#548261"),
    "swamp": (32, "沼泽", "#879251"),
    "waste": (64, "荒地", "#c78b62"),
    "highland": (16, "高地", "#a184ab"),
    "farm": (256, "农田", "#d7bc66"),
    "mountains": (8388608, "山地", "#959a9f"),
    "cave": (4096, "洞穴", "#8b725e"),
    "plains": (0, "平原", "#c5cfac"),
    "freshwater": (8, "淡水", None),
}
OWNERS = ("#37a5a1", "#c77b59", "#8067b1", "#ac8c39", "#637dc5", "#bf678e")


def terrain_types(mask):
    types = [kind for kind, (flags, _, color) in TERRAIN.items()
             if flags and color is not None and mask & flags == flags]
    if "deep" in types:
        types.remove("sea")
    if not types:
        types.append("plains")
    if mask & TERRAIN["freshwater"][0]:
        types.append("freshwater")
    return types


def terrain_name(mask):
    return "、".join(TERRAIN[i][1] for i in terrain_types(mask))


def terrain_key(mask):
    """Keep compound terrain, excluding province size, start and other flags."""
    return "+".join(terrain_types(mask)) if not mask & CAVE_WALL else None


def battle_mask(key):
    if not isinstance(key, str):
        raise ValueError("战场地形无效")
    mask = 0
    for kind in key.split("+"):
        if kind not in TERRAIN or kind == "wall":
            raise ValueError("战场地形无效")
        mask |= TERRAIN[kind][0]
    if terrain_key(mask) != key:
        raise ValueError("战场地形组合无效")
    return mask


@dataclass(frozen=True)
class TerrainAnchor:
    coordinates: bytes
    mask: int


def terrain_anchors(image, map_path, first):
    """Index raw map coordinates without loading the full province pixel grid."""
    with Path(image).open("rb") as f:
        header = f.read(HEADER.size)
        if len(header) != HEADER.size:
            return {}
        magic, version, _, _, count = HEADER.unpack(header)
        if (magic, version) != (0xDB775, 3) or not 0 < count <= 65535:
            return {}
        records = f.read(count * ANCHOR.size)
    if len(records) != count * ANCHOR.size:
        return {}
    # Arena copies share .d6m geometry but change #terrain in the text map.
    overrides = {int(i): int(value) for i, value in re.findall(
        r"^\s*#terrain[ \t]+(\d+)[ \t]+(\d+)\b", Path(map_path).read_text(encoding="latin1"), re.M)}
    return {first + i - 1: TerrainAnchor(struct.pack("<HH", x, y), overrides.get(i, mask))
            for i, (x, y, mask, _) in enumerate(ANCHOR.iter_unpack(records), 1)}


def rgb(hex_color):
    return tuple(bytes.fromhex(hex_color.lstrip("#")))


@dataclass
class Plane:
    width: int
    height: int
    anchors: list
    pixels: array
    first: int

    @classmethod
    def read(cls, path, first, map_path=None):
        raw = Path(path).read_bytes()
        if len(raw) < HEADER.size:
            raise ValueError(f"{path}: 地图文件不完整")
        magic, version, width, height, count = HEADER.unpack_from(raw)
        offset = HEADER.size + count * ANCHOR.size
        size = width * height
        if (magic, version) != (0xDB775, 3) or not width or not height or not count:
            raise ValueError(f"{path}: 不支持的 .d6m 格式")
        if len(raw) != offset + size * 4 + 4 or count > 65535:
            raise ValueError(f"{path}: 地图尺寸与文件长度不一致")
        source = memoryview(raw)[offset + size * 2:offset + size * 4]
        stride = width * 2
        pixels = array("H")
        # The file starts at the bottom edge. Store rows and anchors top-down.
        for end in range(len(source), 0, -stride):
            pixels.frombytes(source[end - stride:end])
        if sys.byteorder != "little":
            pixels.byteswap()
        wall_ids = set()
        if map_path is not None:
            map_text = Path(map_path).read_text(encoding="latin1")
            wall_ids = {int(local) for local, mask in
                        re.findall(r"^\s*#terrain[ \t]+(\d+)[ \t]+(\d+)\b", map_text, re.MULTILINE)
                        if int(mask) & CAVE_WALL}
        anchors = []
        records = ANCHOR.iter_unpack(memoryview(raw)[HEADER.size:offset])
        for local, (x, file_y, terrain, _) in enumerate(records, 1):
            y = height - 1 - file_y
            if local in wall_ids:
                terrain |= CAVE_WALL
            anchors.append((x, y, terrain))
        for local, (x, y, _) in enumerate(anchors, 1):
            if x >= width or y < 0 or pixels[y * width + x] != local:
                raise ValueError(f"{path}: 省份 {local} 的锚点与 ID 图层不一致")
        return cls(width, height, anchors, pixels, first)

    def at(self, x, y):
        if 0 <= x < self.width and 0 <= y < self.height:
            local = self.pixels[y * self.width + x]
            if 1 <= local <= len(self.anchors):
                return self.first + local - 1
        return None

    def paint(self, width, height, origin, scale, provinces, selection):
        """Render the visible viewport as PPM for both Tk 8.5 and newer Tk."""
        background = rgb("#222b33")
        palette = [background]
        for local, (_, _, mask) in enumerate(self.anchors):
            province = self.first + local
            color = rgb(TERRAIN[terrain_types(mask)[0]][2])
            owner = provinces.get(str(province), {}).get("owner")
            if owner:
                tint = rgb(OWNERS[int(owner) % len(OWNERS)])
                color = tuple(round(base * .65 + shade * .35) for base, shade in zip(color, tint))
            if province in selection:
                color = rgb(selection[province])
            palette.append(color)
        palette = [bytes(c) for c in palette]
        border = bytes(rgb("#45505a"))
        outside = palette[0]
        ox, oy = origin
        xs = [int((x - ox) // scale) for x in range(width)]
        ys = [int((y - oy) // scale) for y in range(height)]
        previous = None
        rows = [f"P6\n{width} {height}\n255\n".encode()]
        for y in ys:
            if not 0 <= y < self.height:
                rows.append(outside * width)
                previous = None
                continue
            base = y * self.width
            pixels = [self.pixels[base + x] if 0 <= x < self.width else 0 for x in xs]
            row = []
            left = 0
            for i, local in enumerate(pixels):
                if local and ((left and left != local) or (previous and previous[i] not in (0, local))):
                    color = border
                else:
                    color = palette[local] if local < len(palette) else outside
                row.append(color)
                left = local
            rows.append(b"".join(row))
            previous = pixels
        return b"".join(rows)


def plane_payload(info, index):
    """Little-endian province IDs after a size-prefixed JSON header."""
    if not 0 <= index < len(info["planes"]):
        raise ValueError("无效的位面")
    entry = info["planes"][index]
    plane = Plane.read(entry["image"], entry["first"], entry["map"])
    pixels = array("H", plane.pixels)
    if sys.byteorder != "little":
        pixels.byteswap()
    # Counts and offsets come from Plane.read, which validates every anchor.
    anchors = []
    for num, (x, y, mask) in enumerate(plane.anchors, plane.first):
        current = info["provinces"].get(str(num), {}).get("terrain")
        types = current.split("+") if current and not mask & CAVE_WALL else terrain_types(mask)
        anchors.append((x, y, types))
    header = json.dumps({"width": plane.width, "height": plane.height, "first": plane.first,
                         "terrain": {kind: (label, color)
                                     for kind, (_, label, color) in TERRAIN.items()},
                         "anchors": anchors}).encode()
    return struct.pack("<I", len(header)) + header + pixels.tobytes()
