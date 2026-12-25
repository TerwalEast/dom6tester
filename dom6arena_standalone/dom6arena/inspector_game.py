"""Compare the supplied Dom6 game data to Inspector without launching the game.

    python3 -B -m dom6arena.inspector_game ../../Dominions6/dom6_mac
    python3 -B -m dom6arena.inspector_game ../../Dominions6/dom6_mac --write

The optional overlay is deliberately limited to validated layouts and fields.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
import tempfile
import zlib

from .inspector import DATABASE

UNIT_SIZE, SPELL_SIZE = 888, 280
FIELDS = "ap mapmove size hp prot str enc prec att def mr mor".split()
PATHS = "FAWESDNGBH"
# Unit ability ids in the game's key/value table. Inspector omits the
# innate masters of Phlegra even when it includes their slaves.
CIRCLE_ABILITIES = {0x451: "comslave", 0x452: "commaster",
                    0x453: "sabbathslave", 0x454: "sabbathmaster",
                    0x455: "chorusslave", 0x456: "chorusmaster"}

# The 641 Mac build stores 28 label/description pairs between these anchors.
# The other builds deduplicate and reorder the strings. Do not infer an ID
# from their relative byte addresses. Keep the name checks for those builds.
HERO_LABELS = (
    "Enormous Strength", "Heroic Battle Prowess", "Lightning Reflexes", "Iron Will",
    "Heroic Toughness", "Tough Skin", "Valor", "Heroic Quickness",
    "Heroic Precision", "Heroic Endurance", "Awesome Presence", "Battle Bellow",
    "Legendary Command of the Undead", "Adept Research Ability", "Unequaled Obesity",
    "Third Eye", "Legendary Daftness", "Legendary Cruelty", "Soul Butcher",
    "Extraordinary Agility", "Troll Blood", "Giant Blood", "Jinn Blood",
    "Caveman Blood", "Ichtyid Blood", "Legendary Berserker", "Unsurpassed Luck",
    "Fast Casting Ability",
)


def hero_labels(data):
    first = data.find(b"Enormous Strength\0")
    last = data.find(b"Unknown Ability %d\0", first)
    if first < 0 or last < 0:
        return {}
    parts = data[first:last].split(b"\0") if last-first < 16384 else []
    if len(parts) == 2 * len(HERO_LABELS) + 1:
        labels = tuple(s.decode("ascii", "replace") for s in parts[:-1:2])
        if labels != HERO_LABELS:
            return {}
    elif not all(b"\0" + name.encode() + b"\0" in data for name in HERO_LABELS):
        return {}
    return {str(n): label for n, label in enumerate(HERO_LABELS, 1)}


def locate(buf, size, anchors):
    """At least three independent names must imply the same unique table."""
    hits = None
    for n, name in anchors.items():
        key = name.encode() + b"\0"
        pos, found = 0, set()
        while (pos := buf.find(key, pos)) >= 0:
            if pos >= n*size:
                found.add(pos-n*size)
            pos += len(key)
        hits = found if hits is None else hits & found
    if not hits or len(hits) != 1:
        raise ValueError("无法唯一确认本机游戏数据表")
    return hits.pop()


def name_at(buf, pos):
    return buf[pos:pos+36].split(b"\0")[0].decode("utf-8")


def nation_records(game):
    """Rows shared by flag colours and national starting sites."""
    from . import gamedata

    # Anchor on the unique savefile names, not repeated country names.
    stride = 3000
    anchors = {n: gamedata.nations()[n].file_name_base for n in (5, 6, 61, 88)}
    base = locate(game, stride, anchors) - 79
    for n in range(1, min(1024, (len(game) - base) // stride)):
        pos = base + stride * n
        if game[pos:pos+4] == b"end\0":
            return
        if game[pos]:
            yield n, game[pos:pos+stride]
    raise ValueError("未找到国家数据表的结尾")


def description(buf, name):
    key = b"\0:" + name.encode() + b"\0"
    offset = buf.find(key)
    if offset < 0:
        return ""
    start = offset+len(key)
    end = buf.find(b"\0", start, start+16384)
    # On macOS these are contiguous. Other builds store strings separately.
    if end > start and buf[start:start+1] != b":":
        return buf[start:end].decode("utf-8")
    subject = name.removeprefix("Summon ").encode()
    candidates = set()
    pos = 0
    while (pos := buf.find(subject, pos)) >= 0:
        left = buf.rfind(b"\0", max(0,pos-4096),pos)+1
        right = buf.find(b"\0", pos, pos+4096)
        paragraph = buf[left:right] if right>left else b""
        if (paragraph.startswith(b"The ") and paragraph.endswith(b".")
                and subject+b" " in paragraph and len(paragraph)>60):
            candidates.add(paragraph)
        pos += len(subject)
    return candidates.pop().decode("utf-8") if len(candidates)==1 else ""


def png_chunk(tag, body):
    return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))


def sprite_groups(data):
    """Frame boundaries in a TCSF file, plus the end of its directory."""
    if data[:4] != b"TCSF":
        raise ValueError("非预期的精灵图格式")
    count, = struct.unpack_from(">H", data, 4)
    pos = 12 + count*12
    groups = [0]
    while pos+4 <= len(data):
        start, = struct.unpack_from(">I", data, pos)
        pos += 4
        if start == 0xffffffff:
            break
        if start >= count or len(groups) > 1000:
            raise ValueError("图组索引异常")
        groups.append(start)
        pos = data.index(0, pos, pos+128)+1
    groups.append(count)
    return groups, pos


def sprite_rgba(data, sprite_id, *, crop=True):
    """Decode a local RGB565 sprite, including transparent skips and shadows."""
    groups, pos = sprite_groups(data)
    count = groups[-1]
    group, index = divmod(sprite_id, 1000)
    if not 0 <= group < len(groups)-1 or groups[group]+index >= groups[group+1]:
        raise ValueError("图组内没有这个编号")
    idx = groups[group]+index
    header = 12+12*idx
    width, height, start = struct.unpack_from(">BB6xI", data, header)
    stop = struct.unpack_from(">I", data, header+20)[0] if idx+1<count else len(data)
    if not pos <= start < stop <= len(data):
        raise ValueError("精灵图范围异常")
    frame = memoryview(data)[start:stop]
    last_run, = struct.unpack_from(">H", frame)
    at, offset, pixels = 2, 0, {}
    for _ in range(last_run+1):
        skip, last = struct.unpack_from(">HH", frame, at)
        at += 4
        # Transparent skips use a fixed 800-pixel pitch. FFFF is an empty run.
        offset += skip
        for _ in range((last+1) & 65535):
            x, y = (offset//2)%800, offset//1600
            if x >= width or y >= height:
                raise ValueError("精灵图坐标异常")
            color, = struct.unpack_from(">H", frame, at)
            at += 2
            offset += 2
            pixels[x, y] = (bytes((0, 0, 0, 95)) if color == 0xf81f else
                            bytes(((color>>11)*255//31, ((color>>5)&63)*255//63, (color&31)*255//31, 255)))
    if not pixels or at != len(frame):
        raise ValueError("精灵图记录不完整")
    if crop:
        xs, ys = zip(*pixels)
        left, top = min(xs), min(ys)
        w, h = max(xs)-left+1, max(ys)-top+1
    else:
        # Map decorations use the original bottom-centre pivot and padding.
        left = top = 0
        w, h = width, height
    rgba = bytearray(h*w*4)
    for (x,y), color in pixels.items():
        p = ((y-top)*w+x-left)*4
        rgba[p:p+4] = color
    return w, h, bytes(rgba)


def sprite_png(data, sprite_id):
    """Encode a sprite from the player's installed monster.trs."""
    return rgba_png(*sprite_rgba(data, sprite_id))


def rgba_png(w, h, rgba, *, crop=False):
    if crop:
        alpha = rgba[3::4]
        rows = [y for y in range(h) if any(alpha[y*w:(y+1)*w])]
        cols = [x for x in range(w) if any(alpha[x::w])]
        if not rows or not cols:
            raise ValueError("图像为空")
        rgba = b"".join(rgba[4*(y*w+cols[0]):4*(y*w+cols[-1]+1)]
                        for y in range(rows[0], rows[-1]+1))
        w, h = cols[-1]-cols[0]+1, rows[-1]-rows[0]+1
    rows = b"".join(b"\0" + rgba[i:i+w*4] for i in range(0, len(rgba), w*4))
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", w,h,8,6,0,0,0)) +
            png_chunk(b"IDAT", zlib.compress(rows)) + png_chunk(b"IEND", b""))


def tables(data):
    spells = locate(data, SPELL_SIZE, {661:"Rain", 1000:"Summon Water Elemental", 1264:"Communion Slave"})
    units = locate(data, UNIT_SIZE, {1:"Logrian Slinger", 873:"Great Seer of the Deeps", 2790:"Myrmecoleon"})
    return spells, units


def scan(executable):
    """List new/renamed records, including unknown future entries. Never write."""
    data = executable.read_bytes()
    spells, units = tables(data)
    with closing(sqlite3.connect(DATABASE.as_uri()+"?mode=ro", uri=True)) as db:
        index = json.loads(db.execute("SELECT content FROM catalogue").fetchone()[0])
    changes = []
    for kind, start, stride in (("spell",spells,SPELL_SIZE), ("unit",units,UNIT_SIZE)):
        old = {r["id"]:r["name"] for r in index[kind]}
        for n in range(min(old), max(old)+1025):
            pos = start+n*stride
            name = name_at(data, pos)
            if name == "end" and n >= max(old):
                break
            if not name or name == old.get(n) or (n not in old and n<max(old) and name in ("xxx","...")):
                continue
            if not name.isprintable():
                raise ValueError("无法确认条目边界")
            if kind == "spell":
                fields = dict(zip(("school","level","path1","path2","skill1","skill2","cost"),
                                  struct.unpack_from("<6bH", data, pos+36)))
            else:
                fields = dict(zip(FIELDS,struct.unpack_from("<12h",data,pos+40)))
            changes.append(dict(kind=kind,id=n,previous=old.get(n),name=name,values=fields))
        else:
            raise ValueError("未找到数据表结束标记")
    return changes


def extract(executable, sprites=None):
    data = executable.read_bytes()
    spells, units = tables(data)
    with closing(sqlite3.connect(DATABASE.as_uri()+"?mode=ro", uri=True)) as db:
        index = json.loads(db.execute("SELECT content FROM catalogue").fetchone()[0])
        old = {(k,n):json.loads(record) for k,n,record in db.execute("SELECT kind,number,detail FROM book")}
        raw = db.execute("SELECT content FROM source WHERE path='gamedata/weapons.csv'").fetchone()[0]
        gear = {line.split("\t")[0]:line.split("\t")[1] for line in zlib.decompress(raw).decode().splitlines()
                if "\t" in line}
    out = dict(base=index["revision"], sha256=hashlib.sha256(data).hexdigest(), unit={}, spell={}, images={})
    out["heroes"] = hero_labels(data)
    # An insertion displaced the last two debug units. Never associate the new bull
    # with their descriptions, cached sprites, properties or automatic price.
    remap = {4135:4136, 4136:4137}
    for kind, base, stride in (("spell",spells,SPELL_SIZE),("unit",units,UNIT_SIZE)):
        for item in index[kind]:
            previous = item["id"]
            n = remap.get(previous, previous) if kind == "unit" else previous
            offset = base+n*stride
            if name_at(data, offset) != item["name"]:
                raise ValueError(f"{kind} #{n} 名称不一致，请复核版本")
            detail = old[kind,previous]
            r = detail["raw"]
            if kind == "unit":
                stats = dict(zip(FIELDS, struct.unpack_from("<12h", data, offset+40)))
                changes = {k:str(v) for k,v in stats.items() if str(v)!=r.get(k,"0")}
                for ability, value in struct.iter_unpack("<QQ", data[offset+64:offset+832]):
                    field = CIRCLE_ABILITIES.get(ability)
                    if field and value == 1 and r.get(field) != "1":
                        changes[field] = "1"
            else:
                values = struct.unpack_from("<6bH", data, offset+36)
                fields = ("school","researchlevel","path1","path2","pathlevel1","pathlevel2")
                if any(int(r[k]) != v for k,v in zip(fields, values)):
                    raise ValueError(f"法术 #{n} 学派或魔法道发生变化，请复核")
                changes = {}
                cost = values[-1]
                if cost != int(r["gemcost"])*100+int(r["fatiguecost"]):
                    changes.update(gemcost=str(cost//100), fatiguecost=str(cost%100))
                for key, at in (("effects_count",64),("precision",50)):
                    v, = struct.unpack_from("<h", data, offset+at)
                    if int(r[key]) != v:
                        changes[key] = str(v)
            if changes or n != previous:
                r.update(changes, id=str(n))
                detail.update(id=n, local=True)
                if kind == "unit":
                    detail.update(size=stats["size"],hp=stats["hp"])
                    if previous != n:
                        detail["sprite_from"] = previous
                out[kind][str(n)] = detail

    sp = spells + 1474*SPELL_SIZE
    pos = units + 4135*UNIT_SIZE
    spell, bull = name_at(data, sp), name_at(data, pos)
    if (spell, bull, name_at(data, sp+SPELL_SIZE), name_at(data, pos+3*UNIT_SIZE)) != (
            "Summon Brine Bulls", "Brine Bull", "end", "end"):
        raise ValueError("此版本的新增条目不同，请复核法术和单位表尾")
    school, level, path, second, skill, _, cost = struct.unpack_from("<6bH", data, sp+36)
    effect, = struct.unpack_from("<H", data, sp+46)
    target, amount = struct.unpack_from("<qH", data, sp+56)
    if effect != 10001 or target != 4135 or second != -1 or not 0 <= path < len(PATHS) or cost%100:
        raise ValueError("新增召唤仪式的字段不匹配")
    raw = dict(id="1474",name=spell,school=str(school),researchlevel=str(level),ritual="1",
               effect_number="1",path1=str(path),pathlevel1=str(skill),gemcost=str(cost//100),
               effects_count=str(amount),raw_argument=str(target))
    out["spell"]["1474"] = dict(id=1474,name=spell,school=school,level=level,ritual=True,
        paths={PATHS[path]:skill},nations=[],local=True,raw=raw,description=description(data,spell),
        effect="水下仪式 · 召唤单位",summons=[target])
    stats = dict(zip(FIELDS,struct.unpack_from("<12h", data,pos+40)))
    frames = []
    if sprites:
        pack = sprites.read_bytes()
        first, = struct.unpack_from("<I", data, pos+36)
        for frame in ("1","2"):
            png = sprite_png(pack,first+int(frame)-1)
            out["images"][str(target)+"_"+frame] = base64.b64encode(png).decode()
            frames.append(frame)
    slots = {f"wpn{i}": str(k) for i, k in enumerate(struct.unpack_from("<7H",data,pos+832), 1) if k}
    equipment = [gear[k] for k in slots.values() if k in gear]
    out["unit"]["4135"] = dict(id=target,name=bull,size=stats["size"],hp=stats["hp"],paths={},
        local=True,frames=frames,sprite=bool(frames),nations=[],god=False,sacred=False,leader=False,
        summoned=True,summonedBy=[1474],prices={},gear=equipment,description=description(data,bull),
        raw={**{k:str(v) for k,v in stats.items()}, **slots})
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--sprites", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--write", action="store_true")
    action.add_argument("--scan", action="store_true", help="只读列出新增及改名条目")
    opt = parser.parse_args()
    if opt.scan:
        print(json.dumps(scan(opt.executable), ensure_ascii=False, indent=2))
        return
    sprites = opt.sprites or opt.executable.parent/"data"/"monster.trs"
    patch = extract(opt.executable, sprites if sprites.is_file() else None)
    print("英雄能力", len(patch["heroes"]))
    for kind in ("unit", "spell"):
        for n,item in patch[kind].items():
            print(kind,n,item["name"])
    if opt.write:
        if not patch["images"]:
            parser.error("请用 --sprites 指定 monster.trs")
        with tempfile.TemporaryDirectory(dir=DATABASE.parent) as work:
            tmp = Path(work)/"game.json"
            tmp.write_text(json.dumps(patch, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
            tmp.replace(DATABASE.parent/tmp.name)


if __name__ == "__main__":
    main()
