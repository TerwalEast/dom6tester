"""Export local status emblems and their in-game help for the codex."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import struct
import zlib

from .inspector_game import name_at, png_chunk, tables, UNIT_SIZE

TARGET = Path(__file__).with_name("desktop_web") / "codex-icons.png"
MAPPING = TARGET.with_suffix(".js")
COSTS = TARGET.with_name("codex-costs.png")
HELP = TARGET.with_name("codex-help.js")
COLS, ROWS, CELL = 20, 24, 64


def frame(data, index, *, max_size=CELL):
    # TCSF v4 uses pixel offsets within a frame, unlike v3 monster sprites.
    signature, count, version = struct.unpack_from(">4sHH", data)
    if (signature, version) != (b"TCSF", 4) or not 0 <= index < count:
        raise ValueError("未知的状态图标格式或编号")
    header = 12 + 12*index
    w, h, start = struct.unpack_from(">BB6xI", data, header)
    if not (0 < w <= max_size and 0 < h <= max_size):
        raise ValueError(f"状态图标 #{index} 尺寸已变化")
    end = struct.unpack_from(">I", data, header+20)[0] if index+1<count else len(data)
    if not 12 + count*12 <= start <= end-4 or end > len(data):
        raise ValueError(f"图标 #{index} 数据范围异常")
    alpha, runs = struct.unpack_from(">HH", data, start)
    if alpha not in (0, 1):
        raise ValueError(f"图标 #{index} 透明度格式异常")
    pos = start+4

    def value():
        nonlocal pos
        n = data[pos]
        pos += 1
        if n == 255:
            n = int.from_bytes(data[pos:pos+3], "big")
            pos += 3
        return n

    offset = 0
    pixels = bytearray(w*h*4)
    for _ in range(runs):
        offset += value()
        length = value()
        if offset+length > w*h or pos+length*(2+alpha) > end:
            raise ValueError(f"图标 #{index} 超出图像范围")
        for _ in range(length):
            c, = struct.unpack_from(">H", data, pos)
            opacity = data[pos+2] if alpha else 255
            pos += 2+alpha
            color = ((c >> 11)*255//31, ((c >> 5) & 63)*255//63, (c & 31)*255//31, opacity)
            pixels[4*offset:4*offset+4] = bytes((0, 0, 0, 95) if c == 0xf81f else color)
            offset += 1
    if pos != end:
        raise ValueError(f"图标 #{index} 记录长度不一致")
    return w, h, pixels


def sections(data):
    """Only the arm64 Mach-O layout with image-relative file offsets is supported."""
    if data[:8] != bytes.fromhex("cffaedfe0c000001"):
        raise ValueError("需要 arm64 版 dom6_mac")
    result = {}
    pos = 32
    for _ in range(struct.unpack_from("<I", data, 16)[0]):
        cmd, size = struct.unpack_from("<II", data, pos)
        if cmd == 0x19:  # LC_SEGMENT_64
            for i in range(struct.unpack_from("<I", data, pos+64)[0]):
                name, segment, address, length, start = struct.unpack_from("<16s16sQQI", data, pos+72+80*i)
                if address == 2**32 + start and start + length <= len(data):
                    result[segment.rstrip(b"\0"), name.rstrip(b"\0")] = (start, start+length)
        pos += size
    return (result[b"__TEXT", b"__text"], result[b"__TEXT", b"__cstring"],
            result[b"__DATA_CONST", b"__const"])


def label(data, strings, ptr):
    if strings[0] <= ptr < strings[1]:
        end = data.find(b"\0", ptr, min(strings[1], ptr+120))
        if end > ptr:
            return data[ptr:end].decode("ascii", "replace")
    return ""


def literal_address(data, p, reg):
    # ADRP Xn, page followed by ADD Xn, Xn, offset.
    a, b = struct.unpack_from("<II", data, p)
    if a & 0x9f00001f != 0x90000000 | reg or b & 0xffc003ff != 0x91000000 | reg*33:
        return -1
    pages = ((a >> 29) & 3) | ((a >> 3) & 0x1ffffc)
    return (p & ~4095) + pages*4096 + ((b >> 10) & 4095)


def item_icons(data, strings, const):
    # 72-byte descriptors: title, value format, signed frame, attribute id, ...
    def record(p):
        address, _, icon, attr = struct.unpack_from("<QQii", data, p)
        return label(data, strings, address-2**32), icon, attr

    anchors = ("Hit Points", "Magic Resistance", "Morale", "Strength", "Attack Skill", "Defence Skill")
    hits = [p for p in range(const[0], const[1]-72*len(anchors), 8)
            if all(record(p+72*i)[0] == name for i, name in enumerate(anchors))]
    if len(hits) != 1:
        raise ValueError("无法唯一确认物品属性表")
    p = hits[0]
    while p >= const[0] and record(p)[0] != "nothing":
        p -= 72
    if p < const[0]:
        raise ValueError("物品属性表缺少起始标志")
    icons = {}
    for p in range(p+72, const[1]-23, 72):
        name, icon, attr = record(p)
        if name == "end" and attr == -999:
            return icons
        if name == "Forge Bonus" and attr == 118:
            name += " %"
        if not name or (name in icons and icons[name] != icon):
            raise ValueError(f"物品属性记录不一致 {name}")
        # Keep -1 as explicit "no icon". Never borrow the unit frame by name.
        icons[name] = icon if 0 <= icon < COLS*ROWS else -1
    raise ValueError("物品属性表缺少结束标志")


def panel_icons(data, text, strings):
    """Recognize the two UI call patterns in the supplied Mac version, without executing it."""
    def read(p):
        return struct.unpack_from("<I", data, p)[0]

    def literal(p, reg):
        return label(data, strings, literal_address(data, p, reg))

    def branch(p):
        w = read(p)
        if w & 0x7c000000 == 0x14000000:
            return p + 4 * (((w & 0x3ffffff) ^ 0x2000000) - 0x2000000)

    def group(groups, names):
        hits = [rows for rows in groups.values() if names <= {name for name, _ in rows}]
        if len(hits) != 1:
            raise ValueError(f"无法确认游戏面板 {sorted(names)}")
        return hits[0]

    traits, stats, leadership = defaultdict(list), defaultdict(list), {}
    for p in range(text[0], text[1]-160, 4):
        w = read(p)
        if w & 0xffe0001f == 0x52800000:  # MOV W0, frame after the tooltip in X2
            name = literal(p-8, 2)
            if not name:
                continue
            q = p+4
            # Several entries share an epilogue. Group by the actual draw call.
            for _ in range(14):
                target = branch(q)
                if target is None:
                    q += 4
                elif read(q) >> 31 or abs(target-q) > 0x10000:
                    traits[target].append((name, (w >> 5) & 65535))
                    break
                elif text[0] <= target < text[1]:
                    q = target
                else:
                    break
        elif w & 0xffc003ff == 0x11000262 and literal(p+72, 1) == "Leadership":
            # ADD W2, W19, base. The game clamps W19 to ranks 1 through 5.
            base = (w >> 10) & 4095
            leadership.update({f"Leadership {i}":base+i for i in range(1,6)})
        elif w & 0xffe0001f == 0x52800002 and read(p+4) == 0x52800083:
            # MOV W2, frame; MOV W3, 4; BL draw; ... X1 = stat name; BL label.
            draw = branch(p+8)
            if draw is not None:
                for q in range(p+12, p+156, 4):
                    name = literal(q, 1)
                    if name and branch(q+8) is not None:
                        stats[draw].append((name, (w >> 5) & 65535))
                        break

    unit, wounds = {}, {}
    for title, icon in group(traits, {"Amphibian", "Sacred", "Heroic Ability", "Magic Being"}):
        if icon == 0 or title == "Diseased":
            wounds[title] = icon
            continue
        name = title.split(" (")[0]
        if name == "Frost Weapons":
            name = title
        if name == "Sacred" and "costs" in title:
            name += " 2" if "costs 2" in title else " 3+"
        if name == "Forge Bonus" and "%%" in title:
            name += " %"
        if name in ("Patrol Bonus", "Forge Bonus %") and name in unit:
            name += " negative"  # positive and negative branches, in that order
        if name in unit:
            # Keep distinct variants instead of overwriting the basic trait.
            name = title
        if name in unit and unit[name] != icon:
            raise ValueError(f"单位特质记录不一致 {name}")
        unit[name] = icon

    fields = {"Hit points", "Strength", "Map Move", "Size", "Attack Skill", "Encumbrance",
              "Protection", "Defence Skill", "Fatigue", "Magic Resistance", "Precision",
              "Age", "Morale", "Combat Speed", "XP", "Magic Ldr", "Undead Ldr"}
    labels = group(stats, fields)
    if not {("Gold", 160), ("Resources", 161)} <= set(labels):
        raise ValueError("请核对招募消耗图标")
    panel = {k:v for k,v in labels if k in fields}
    panel.update(leadership)
    return unit, panel, wounds


def extract(data):
    text, strings, const = sections(data)
    item = item_icons(data, strings, const)
    unit, stats, wounds = panel_icons(data, text, strings)
    if len(unit) < 350 or len(item) < 240 or len(stats) != 22 or any(
            stats[k] != item[k] for k in ("Attack Skill", "Defence Skill", "Strength", "Precision", "Morale")):
        raise ValueError("图标表未通过交叉核对")
    return dict(unit=unit, stats=stats, item=item, wounds=wounds)


def trait_help(data, unit):
    """Pair the game's help captions and text. Many unrelated traits share an icon."""
    text, strings, _ = sections(data)
    refs = []
    for p in range(text[0], text[1]-8, 4):
        ptr = literal_address(data, p, 1)
        if not strings[0] <= ptr < strings[1]:
            continue
        end = data.find(b"\0", ptr, min(strings[1], ptr+2048))
        if end <= ptr:
            continue
        value = data[ptr:end].decode("utf8", "replace")
        if not refs and value != "Fire Resistant (%d)":
            continue
        if value.startswith("SBS:"):
            continue
        refs.append((p, ptr, value))
        if len(refs) >= 2 and refs[-2][2] == "Fast Casting (%d)":
            break
    if not 800 <= len(refs) <= 1000 or refs[-2][2] != "Fast Casting (%d)":
        raise ValueError("无法定位游戏特质说明面板")

    # Caption variants in the detailed panel and the short icon labels.
    names = {k.casefold(): k for k in unit}
    aliases = {
        "Causes Fear": "Fear", "Causes Dread": "Dread", "Horror Mark": "Horror Marked",
        "Decay": "Decaying", "Flaming Missiles": "Fire Missiles", "Cold Weapons": "Frost Weapons (%d dmg)",
        "Draining Weapons": "Drain Weapons", "Slowing Weapons": "Slow Weapons",
        "Spiked Barbs": "Spike Barbs", "Reality Aura": "Disbelieve Aura", "Rebirth Enchantment": "Rebirth",
    }
    for animal in ("Bear", "Horse", "Wolf", "Boar", "Snake"):
        aliases[animal+" Tattoo"] = "Magic "+animal+" Tattoo"
    for effect in ("Poison", "Fire", "Disease", "Paralyzing"):
        aliases[effect+" Explosion of Death"] = effect+" Explosion on Death"

    texts = {ptr: val for _, ptr, val in refs}
    early_end, = (ptr for ptr, val in texts.items() if val == "Sacred")
    pairs = {}
    for (p, ptr, title), (q, _, desc) in zip(refs, refs[1:]):
        base = title.split(" (")[0]
        name = aliases.get(base, names.get(title.casefold(), names.get(base.casefold())))
        if not name or name not in unit:
            continue
        if title == "Forge Bonus (%d%%)":
            name = "Forge Bonus %"
        # The early cases branch to shared drawing code. Both strings must be
        # referenced from this panel and adjacent in its literal pool.
        adjacent = texts.get(ptr+len(title.encode())+1, "")
        if refs[0][1] <= ptr < early_end or (name.startswith("Spread ") and q-p == 12):
            desc = adjacent
        elif name in ("Geas", "Confused"):
            # These two panels stage the string in X8 instead of X1.
            addr = ptr+len(title.encode())+1
            if not any(literal_address(data, pc, 8) == addr for pc in range(p, q, 4)):
                continue
            desc = data[addr:data.index(b"\0", addr, strings[1])].decode()
        elif not 70 <= q-p <= 200:
            continue
        if len(desc) < 28 or len(desc.split()) < 5 or not desc[0].isupper():
            continue
        if name in ("Patrol Bonus", "Forge Bonus %") and "inefficient" in desc:
            name += " negative"
        if name in pairs and pairs[name] != desc:
            raise ValueError(f"特质存在多条不同说明 {name}")
        pairs[name] = desc

    # Immortality has alternative headings. Communion has extra variants with
    # the current slave count. Only the static version applies to a template.
    for name, start in (("Immortality", "If an immortal being dies"),
                        ("Dominion Immortality", "If a being with Dominion Immortality dies"),
                        ("Twiceborn", "If he dies this commander will return as a wight"),
                        ("Communion Master", "A communion master can boost"),
                        ("Sabbath Master", "A sabbath master can boost"),
                        ("Chorus Master", "A chorus master can boost")):
        matches = {v for v in texts.values() if v.startswith(start) and "Magic boost:" not in v}
        if len(matches) != 1:
            raise ValueError(f"无法确认特质说明 {name}")
        pairs[name] = matches.pop()
    for variant in ("Sacred 2", "Sacred 3+"):
        pairs[variant] = pairs["Sacred"]
    for key in unit:
        if key.endswith(" (Awakened)") and key.split(" (")[0] in pairs:
            pairs[key] = pairs[key.split(" (")[0]]
    if (len(pairs) < 370 or not pairs.get("Stun Immunity", "").startswith("This unit will ignore")
            or not pairs.get("Swallow on Trample", "").startswith("Trampled victims")):
        raise ValueError("游戏特质说明未通过交叉核对")
    # The three leadership badges use the game's army setup tips.
    for name, category in (("Leadership", "living units"), ("Magic Ldr", "magic beings"),
                           ("Undead Ldr", "undead units")):
        template = "%s can lead up to %d " + category
        if data.count(b"\0" + template.encode() + b"\0", *strings) == 1:
            pairs[name] = template
    prefix = b"(This item is cursed,"
    if data.count(prefix, *strings) == 1:
        ptr = data.index(prefix, *strings)
        pairs["Item cannot be removed"] = label(data, strings, ptr).strip("()")
    return pairs


def leadership_ranks(data, count=None):
    # The five banner variants follow the leadership flags, not current capacity.
    _, start = tables(data)
    if count is None:
        count = next((n for n in range(4138, 65536)
                      if name_at(data, start+n*UNIT_SIZE) == "end"), 0)
    if not count or name_at(data, start+count*UNIT_SIZE) != "end":
        raise ValueError("请核对单位表和统率标志")
    ranks = []
    for n in range(count):
        flags = data[start+n*UNIT_SIZE+0x373]
        rank = (1 if flags & 3 else 2) + bool(flags & 4) + 2*bool(flags & 8) + 3*bool(flags & 16)
        ranks.append(str(min(rank, 5)))
    return "".join(ranks)


def icon_strip(data, indices, size):
    """Encode a compact, lossless strip of original square misc.trs frames."""
    frames = [frame(data, i) for i in indices]
    if not frames or any((w,h) != (size,size) or not any(rgba[3::4]) for w,h,rgba in frames):
        raise ValueError("地图或招募图标尺寸异常")
    row = 4 * size
    image = b"".join(b"\0" + b"".join(rgba[j:j+row] for _,_,rgba in frames)
                     for j in range(0,row*size,row))
    return (b"\x89PNG\r\n\x1a\n" +
            png_chunk(b"IHDR", struct.pack(">IIBBBBB", len(frames)*size, size, 8, 6, 0, 0, 0)) +
            png_chunk(b"IDAT", zlib.compress(image, 9)) + png_chunk(b"IEND", b""))


def cost_atlas(data):
    """The two recruitment icons use misc.trs, distinct from res.trs."""
    return icon_strip(data, (160,161), 32)


def atlas(data, icons):
    w, h = CELL*COLS, CELL*ROWS
    stride = 1+4*w
    image = bytearray(stride*h)
    indices = {n for group in icons.values() for n in group.values() if n != -1}
    for i in indices:
        width, height, pixels = frame(data, i)
        if not any(pixels[3::4]) or not 0 <= i < COLS*ROWS:
            raise ValueError(f"状态图标 #{i} 不可用")
        y, x = divmod(i, COLS)
        scale = CELL // max(width, height)
        left, top = (CELL-width*scale)//2, (CELL-height*scale)//2
        for j in range(height):
            row = pixels[j*width*4:(j+1)*width*4]
            if scale > 1:
                row = b"".join(row[k:k+4]*scale for k in range(0, len(row), 4))
            for dy in range(scale):
                pos = (y*CELL + top + j*scale + dy)*stride + (x*CELL+left)*4+1
                image[pos:pos+len(row)] = row
    return (b"\x89PNG\r\n\x1a\n" +
            png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) +
            png_chunk(b"IDAT", zlib.compress(image, 9)) + png_chunk(b"IEND", b""))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=Path)
    parser.add_argument("--pack", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    data = args.game.read_bytes()
    icons = extract(data)
    help_text = trait_help(data, icons["unit"])
    print("trait descriptions", len(help_text))
    ranks = leadership_ranks(data)
    pack = args.pack or args.game.parent/"data"/"res.trs"
    png = atlas(pack.read_bytes(), icons)
    costs = cost_atlas(pack.with_name("misc.trs").read_bytes())
    for section, values in icons.items():
        print(section, len(values), "with frame", sum(n >= 0 for n in values.values()))
    if args.write:
        icons["leadership"] = ranks
        TARGET.write_bytes(png)
        COSTS.write_bytes(costs)
        HELP.write_text("// Generated by dom6arena.inspector_icons\nconst CodexHelp = " +
                        json.dumps(help_text, sort_keys=True, indent=2) + ";\n", encoding="utf-8")
        MAPPING.write_text("// Generated by dom6arena.inspector_icons\nconst CodexIcons = " +
                           json.dumps(icons, sort_keys=True, indent=2) + ";\n", encoding="utf-8")
