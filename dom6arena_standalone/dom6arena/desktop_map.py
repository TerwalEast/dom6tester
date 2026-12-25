"""Dominions 6 map recipes and the current player's view of each plane."""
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
UNKNOWN = 1 << 32
CAVE_WALL = 1 << 36
TERRAIN = {
    "unknown": (UNKNOWN, "未探索", "#180f15"),
    "wall": (CAVE_WALL, "岩壁", "#302f31"),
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

# Fort type -> (map frame in misc.trs, display name). Dom6's fort table
# uses a separate illustration for the detail screen. The four map frames
# are not upgrade levels, e.g. Wooden Fort and Palisades share frame 14.
FORTS = {
    1: (14, "木栅堡"), 2: (15, "堡垒"), 3: (16, "城堡"), 4: (17, "城塞"),
    5: (14, "岩墙堡"), 6: (15, "海底堡垒"), 7: (16, "海底城堡"),
    8: (17, "青铜与水晶城堡"), 9: (16, "海藻与珊瑚堡"), 10: (15, "荆棘堡"),
    11: (14, "木栅城"), 12: (15, "城墙都市"), 13: (16, "设防都市"),
    14: (17, "巨型城墙都市"), 15: (14, "巨人木栅堡"), 16: (15, "巨人堡垒"),
    17: (16, "巨人城堡"), 18: (17, "巨人城塞"), 19: (17, "大城塞"),
    20: (14, "冰墙堡"), 21: (15, "冰雪堡垒"), 22: (16, "冰雪城堡"),
    23: (17, "冰雪城塞"), 24: (16, "巫师塔"), 25: (17, "力量城塞"),
    26: (14, "半融冰堡"), 27: (14, "设防村落"), 28: (14, "木堡"),
    29: (16, "水晶城塞"), 30: (16, "海藻堡"), 31: (16, "黄铜之城"),
}


def terrain_types(mask):
    if mask & CAVE_WALL:
        return ["wall"]
    if mask & UNKNOWN:
        return ["unknown"]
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
    return None if mask & (CAVE_WALL | UNKNOWN) else "+".join(terrain_types(mask))


def battle_mask(key):
    if not isinstance(key, str):
        raise ValueError("战场地形无效")
    mask = 0
    for kind in key.split("+"):
        if kind not in TERRAIN or kind in ("wall", "unknown"):
            raise ValueError("战场地形无效")
        mask |= TERRAIN[kind][0]
    if terrain_key(mask) != key:
        raise ValueError("战场地形组合无效")
    return mask


@dataclass(frozen=True)
class TerrainAnchor:
    coordinates: bytes
    mask: int
    population: int | None = None


def _overrides(text):
    return {int(i): int(value) for i, value in re.findall(
        r"^\s*#terrain[ \t]+(\d+)[ \t]+(\d+)\b", text, re.M)}


def _populations(text):
    """Explicit opening populations, keyed by the map plane's local numbers."""
    populations = {}
    current = None
    for cmd, value in re.findall(
            r"^[ \t]*#(setland|land|population)[ \t]+(\d{1,9})\b", text, re.I | re.M):
        if cmd.lower() != "population":
            current = int(value)
        elif current and int(value) <= 327670:
            populations[current] = int(value) // 10 * 10
    return populations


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
    text = Path(map_path).read_text(encoding="latin1")
    overrides, populations = _overrides(text), _populations(text)
    return {first + i - 1: TerrainAnchor(struct.pack("<HH", x, y), overrides.get(i, lo | hi << 32),
                                         populations.get(i))
            for i, (x, y, lo, hi) in enumerate(ANCHOR.iter_unpack(records), 1)}


def rgb(hex_color):
    return tuple(bytes.fromhex(hex_color.lstrip("#")))


def _province_view(base, province):
    """Resolve map defaults and the current turn identically in both renderers."""
    mask = int(province["terrain_bits"], 16) if province.get("terrain_bits") else base
    if (base | mask) & CAVE_WALL:
        return ["wall"], CAVE_WALL, 0
    if province.get("hidden") or mask & UNKNOWN:
        return ["unknown"], UNKNOWN, 0
    current = province.get("terrain")
    types = current.split("+") if current else terrain_types(mask)
    return types, mask, (province.get("field") or {}).get("cold", 0)


@dataclass
class Plane:
    width: int
    height: int
    anchors: list
    pixels: array
    first: int
    heights: array
    wrap: tuple[bool, bool]
    connections: list
    min_distance: float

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
        if struct.unpack_from("<I", raw, len(raw) - 4)[0] != 1155:
            raise ValueError(f"{path}: 地图尾部标记损坏")
        stride = width * 2
        source = memoryview(raw)
        heights = array("h")
        pixels = array("H")
        # Both raster layers start at the bottom. Keep the raw signed height
        # (sixteenths of a unit) and the local province ID aligned on the web.
        for layer, start in ((heights, offset), (pixels, offset + size * 2)):
            for end in range(start + size * 2, start, -stride):
                layer.frombytes(source[end - stride:end])
            if sys.byteorder != "little":
                layer.byteswap()
        if max(pixels) > count:
            raise ValueError(f"{path}: 地图含有越界的省份编号")
        text = Path(map_path).read_text(encoding="latin1") if map_path is not None else ""
        overrides = _overrides(text)
        wrapping = set(re.findall(r"^\s*#([hv]?wraparound)\b", text, re.M))
        wrap = tuple("wraparound" in wrapping or axis + "wraparound" in wrapping for axis in "hv")
        connections = [(int(a), int(b), int(spec)) for a, b, spec in re.findall(
            r"^\s*#neighbourspec\s+(\d+)\s+(\d+)\s+(\d+)\b", text, re.M)]
        anchors = []
        present = None
        records = ANCHOR.iter_unpack(source[HEADER.size:offset])
        for local, (x, file_y, lo, hi) in enumerate(records, 1):
            y = height - 1 - file_y
            terrain = overrides.get(local, lo | hi << 32)
            anchors.append((x, y, terrain))
            if x >= width or y < 0 or pixels[y * width + x] != local:
                # A generated cave wall can shrink to zero area. Its slot
                # still counts towards every subsequent global province ID.
                if terrain & CAVE_WALL:
                    if present is None:
                        present = set(pixels)
                    if local not in present:
                        continue
                raise ValueError(f"{path}: 省份 {local} 的锚点与 ID 图层不一致")
        fraction, whole = struct.unpack_from("<Hi", raw, 24)
        return cls(width, height, anchors, pixels, first, heights, wrap, connections,
                   whole + fraction / 65536)

    def at(self, x, y, provinces=None):
        if 0 <= x < self.width and 0 <= y < self.height:
            local = self.pixels[y * self.width + x]
            if 1 <= local <= len(self.anchors):
                num = self.first + local - 1
                province = (provinces or {}).get(str(num), {})
                _, mask, _ = _province_view(self.anchors[local - 1][2], province)
                if not mask & (CAVE_WALL | UNKNOWN):
                    return num
        return None

    def paint(self, width, height, origin, scale, provinces, selection):
        """Render the visible viewport as PPM for both Tk 8.5 and newer Tk."""
        background = rgb("#222b33")
        palette = [background]
        cave = any(mask & CAVE_WALL for _, _, mask in self.anchors)
        concealed = set()
        for local, (_, _, mask) in enumerate(self.anchors):
            province = self.first + local
            record = provinces.get(str(province), {})
            types, mask, _ = _province_view(mask, record)
            if mask & (CAVE_WALL | UNKNOWN):
                concealed.add(local + 1)
                palette.append(rgb(TERRAIN["wall" if cave else "unknown"][2]))
                continue
            color = rgb(TERRAIN[types[0]][2])
            owner = record.get("owner")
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
                if local and local not in concealed and (
                        (left and left != local) or (previous and previous[i] not in (0, local))):
                    color = border
                else:
                    color = palette[local] if local < len(palette) else outside
                row.append(color)
                left = local
            rows.append(b"".join(row))
            previous = pixels
        return b"".join(rows)


def plane_payload(info, index, art=None, *, relief=False):
    """Length-prefixed JSON followed by aligned little-endian u16 IDs and i16 heights."""
    if not 0 <= index < len(info["planes"]):
        raise ValueError("无效的位面")
    entry = info["planes"][index]
    plane = Plane.read(entry["image"], entry["first"], entry["map"])
    if entry["last"] != plane.first + len(plane.anchors) - 1:
        raise ValueError("地图省份数与回合记录不一致")
    anchors = []
    visible = set()
    for num, (x, y, base) in enumerate(plane.anchors, plane.first):
        province = info["provinces"].get(str(num), {})
        types, mask, cold = _province_view(base, province)
        # A second, optional raster supplies the terrain behind the veil.
        # Keep known, dynamic terrain intact and never turn rock into land.
        if relief and mask & UNKNOWN:
            types, mask, cold = _province_view(base, {})
        if not mask & (CAVE_WALL | UNKNOWN):
            visible.add(num - plane.first + 1)
        # A double cannot safely represent these masks. Flags above bit 32
        # distinguish caves, flooded terrain and several surface variants.
        anchors.append((x, y, types, hex(mask), cold))
    header = json.dumps({"width": plane.width, "height": plane.height, "first": plane.first,
                         "heights": True, "wrap": plane.wrap, "art": art,
                         "minDistance": plane.min_distance,
                         "connections": [(a, b, t) for a, b, t in plane.connections
                                         if a in visible and b in visible],
                         "terrain": {kind: (label, color)
                                     for kind, (_, label, color) in TERRAIN.items()},
                         "anchors": anchors}, separators=(",", ":")).encode()
    if sys.byteorder != "little":
        plane.pixels.byteswap()
        plane.heights.byteswap()
    return b"".join((struct.pack("<I", len(header)), header, plane.pixels, plane.heights))
