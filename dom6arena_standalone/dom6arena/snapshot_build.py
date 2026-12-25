"""One explicit, all-or-nothing import of vanilla data and artwork used by the tester."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
from tempfile import TemporaryDirectory
import zlib

from . import (armory, game_snapshot, gamedata, inspector, inspector_game, inspector_icons,
               map_art, map_landmarks, recruitment_cost, snapshot_catalogue)
from .platform_paths import default_engine, engine_file
from .platforms import current

SCHEMA = """
CREATE TABLE assets(name TEXT PRIMARY KEY, content BLOB NOT NULL);
CREATE TABLE source(path TEXT PRIMARY KEY, content BLOB NOT NULL);
CREATE TABLE catalogue(id INTEGER PRIMARY KEY, content TEXT NOT NULL);
CREATE TABLE book(kind TEXT, number INTEGER, detail TEXT NOT NULL, PRIMARY KEY(kind,number));
CREATE TABLE sprites(sprite INTEGER PRIMARY KEY, w INTEGER, h INTEGER, pixels BLOB NOT NULL);
CREATE TABLE poses(number INTEGER, frame TEXT, sprite INTEGER REFERENCES sprites(sprite),
                   divisor INTEGER, PRIMARY KEY(number,frame)) WITHOUT ROWID;
"""

# These legacy references lie outside their original sprite group. Never
# follow them into the next group (which contains unrelated artwork).
OLD_SPRITES = {334:("Golden Naga",1258), 623:("King of the World",594),
               1001:("Asmeg",1892), 1002:("Asmeg Jarl",1894),
               1413:("Trident Lord",2768), 1414:("Trident Lord",2770)}


def asset(db, name, content):
    db.execute("INSERT INTO assets VALUES (?,?)", (name, content))


def document(db, name, data):
    content = json.dumps(data, ensure_ascii=False, separators=(",",":")).encode()
    asset(db, name, zlib.compress(content))


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read_file(path, mb):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= mb*1024**2:
        raise ValueError(f"缺少素材或文件大小异常 · {path.name}")
    return path.read_bytes()


def store_sprites(db, base, pack, units):
    groups, _ = inspector_game.sprite_groups(pack)
    check(pack[6:8] == b"\0\3" and all(a<b for a,b in zip(groups,groups[1:])), "兵模图组异常")
    frames, stored, fallback = {}, set(), []
    for row in units:
        n, sprite = row["id"], row["sprite"]
        if not n or row["name"] == "...":
            continue
        poses = frames[n] = []
        attrs = dict(row["attrs"])
        scale = attrs.get(371, 0)
        check(-100 < scale < 1000, f"单位 #{n} 绘制比例异常")
        if not sprite:
            check(n==1080 and row["name"].startswith("XXX"), f"单位 #{n} 缺少立绘编号")
            continue
        group, slot = divmod(sprite,1000)
        if (OLD_SPRITES.get(n) == (row["name"],sprite) and
                (group >= len(groups)-1 or groups[group]+slot >= groups[group+1])):
            for frame in ("1","2"):
                path = f"images/sprites/{n:04}_{frame}.png"
                png = base.execute("SELECT content FROM source WHERE path=?", (path,)).fetchone()
                if png:
                    db.execute("INSERT INTO source VALUES (?,?)", (path,png[0]))
                    poses.append(frame)
            if poses:
                fallback.append(n)
            continue
        for first, prefix in ((sprite, ""), (attrs.get(1017), "rider_")):
            if not first:
                continue
            for j in (0,1):
                ref, label = first+j, prefix+str(j+1)
                if ref not in stored:
                    try:
                        w,h,rgba = inspector_game.sprite_rgba(pack, ref, crop=False)
                    except (IndexError, ValueError, struct.error) as exc:
                        raise ValueError(f"单位 #{n} 的姿态 {label} 图帧 #{ref} 无效") from exc
                    db.execute("INSERT INTO sprites VALUES (?,?,?,?)", (ref,w,h,zlib.compress(rgba)))
                    stored.add(ref)
                db.execute("INSERT INTO poses VALUES (?,?,?,?)", (n,label,ref,10000//(100+scale)))
                poses.append(label)
    return frames, fallback


def item_png(pack, directory, sprite):
    # Unlike monster.trs, item.trs stores an uncompressed RGB565 rectangle.
    groups, start = directory
    group, slot = divmod(sprite, 1000)
    check(0 <= group < len(groups)-1 and groups[group]+slot < groups[group+1],
          f"物品图帧 #{sprite} 超出图组")
    i = groups[group]+slot
    w,h,at = struct.unpack_from(">BB2xI", pack, 12+i*12)
    end = len(pack) if i+1==groups[-1] else struct.unpack_from(">I",pack,28+i*12)[0]
    check(0 < w <= 128 and 0 < h <= 128 and start <= at and at+2*w*h == end <= len(pack),
          f"物品图帧 #{sprite} 长度异常")
    pixels = bytearray(4*w*h)
    for j,(c,) in enumerate(struct.iter_unpack(">H",pack[at:end])):
        if c:
            pixels[4*j:4*j+4] = (b"\0\0\0\x5f" if c == 0xf81f else
                                  bytes(((c>>11)*255//31, (c>>5&63)*255//63, (c&31)*255//31, 255)))
    return inspector_game.rgba_png(w,h,pixels,crop=True)


def store_icons(db, game, folder, tables, misc, res, report):
    pack = read_file(folder/"item.trs", 16)
    directory = inspector_game.sprite_groups(pack)
    check(pack[6:8] == b"\0\3", "物品图组格式已变化")
    for r in tables["items"][1:]:
        png = item_png(pack, directory, r["sprite"])
        db.execute("INSERT INTO source VALUES (?,?)", (f"images/items/item{r['id']}.png",png))
    # Path and gem icons are shared across all spells, including rituals.
    for kind, first, paths in (("Path",98,inspector.PATHS), ("Gem",85,inspector.PATHS[:-1])):
        for i,p in enumerate(paths):
            frame = inspector_icons.frame(misc,first+i)
            check(frame == inspector_icons.frame(res,(401 if kind=="Path" else 414)+i),
                  f"{p} 道系或宝石图标与状态面板不一致")
            png = inspector_game.rgba_png(*frame, crop=True)
            db.execute("INSERT INTO source VALUES (?,?)", (f"images/magicicons/{kind}_{p}.png",png))

    if game[:8] == bytes.fromhex("cffaedfe0c000001"):
        icons = inspector_icons.extract(game)
        help_text = inspector_icons.trait_help(game,icons["unit"])
        native_help = True
    else:
        # Panel label extraction is arm64-only. The actual sprite frames,
        # leadership tiers and stats still come from this installation.
        report("此平台沿用随附的特质标签和帮助文字，重新生成图标与统率等级")
        def bundled(path):
            raw = path.read_text(encoding="utf-8").split(" = ",1)[1]
            return json.loads(raw.strip().removesuffix(";"))
        icons = bundled(inspector_icons.MAPPING)
        icons.pop("leadership",None)
        help_text = bundled(inspector_icons.HELP)
        native_help = False
    asset(db, "codex-icons.png", inspector_icons.atlas(res,icons))
    asset(db, "codex-costs.png", inspector_icons.cost_atlas(misc))
    icons["leadership"] = inspector_icons.leadership_ranks(game,len(tables["units"]))
    document(db,"codex-icons.js",icons)
    document(db,"codex-help.js",help_text)
    return native_help


def validate_texture(data, name):
    """Check TGA packets before publishing instead of leaving holes on the map."""
    w,h,depth,flags = struct.unpack_from("<HHBB", data, 12)
    size = w*h
    check(0 < size <= 2048**2 and data[1]==0 and data[2] in (2,10)
          and depth in (24,32) and flags & 192 == 0, f"纹理格式异常 · {name}")
    pos = 18+data[0]
    if data[2]==2:
        pos += size * (depth//8)
    else:
        while size and pos<len(data):
            code = data[pos]
            length = 1+(code&127)
            size -= length
            pos += 1+(1 if code&128 else length)*(depth//8)
            if size<0:
                break
        check(size==0, f"纹理包不完整 · {name}")
    check(pos<=len(data), f"纹理长度不足 · {name}")


def site_atlas(misc2, res, pictures):
    """One map request, with lossless 64px tiles. Tile 0 holds the 32px frame
    at its original size, tile 1 True Sight, and tile 2 the legend example."""
    frames = [inspector_icons.frame(misc2, 59), inspector_icons.frame(res, 351), *pictures]
    cols = min(16, len(frames))
    width, height = cols * 64, ((len(frames) + cols - 1) // cols) * 64
    rgba = bytearray(width * height * 4)
    for i, (w, h, pixels) in enumerate(frames):
        size = 32 if i == 0 else 64
        check(w == h == size and any(pixels[3::4]), f"地图地点图块 #{i} 尺寸或内容异常")
        row, col = divmod(i, cols)
        for y in range(h):
            start = ((row * 64 + y) * width + col * 64) * 4
            rgba[start:start + w*4] = pixels[y*w*4:(y+1)*w*4]
    return inspector_game.rgba_png(width, height, rgba)


def store_sites(db, game, pack, misc2, res):
    sites = map_landmarks.site_book(game)
    check(len(sites) >= 1253 and set(range(1332, 1406)).issubset(sites), "无法核对魔法地点表")
    check(sum(bool(row["nations"]) for row in sites.values()) >= 100, "开局地点关联不完整")
    groups, _ = inspector_game.sprite_groups(pack)
    check(len(groups) == len(map_landmarks.SITE_PATHS) + 2 and groups[1] == 0, "地点图组不匹配")
    pictures = {}
    for group in range(1, len(groups) - 1):
        for frame in range(groups[group + 1] - groups[group]):
            key = 1000 * group + frame
            pictures[key] = inspector_game.sprite_rgba(pack, key, crop=False)
            asset(db, f"site/{key}", inspector_game.rgba_png(*pictures[key]))
    check(all(map_landmarks.site_sprite(r) in pictures for r in sites.values()), "魔法地点图像编号越界")
    # Use the same portrait as the map key even if a new release reorders sites.trs.
    example = map_landmarks.site_sprite(sites[13])
    order = [example, *(key for key in pictures if key != example)]
    tiles = {key: i for i, key in enumerate(order, 2)}
    for row in sites.values():
        row["map_tile"] = tiles[map_landmarks.site_sprite(row)]
    asset(db, "map-sites.png", site_atlas(misc2, res, (pictures[k] for k in order)))
    document(db, "sites", sites)
    return dict(sites=len(sites), site_images=len(pictures), site_markers=2)


def store_map(db, source, game, misc):
    folder, files = source
    missing = sorted(set(map_art.FILES)-{r[0] for r in files})
    check(not missing, "缺少地图素材 · " + "、".join(missing))
    packet = map_art.bundle(folder,files)
    offset = 4 + struct.unpack_from("<I",packet)[0]
    header = json.loads(packet[4:offset])
    check([n for n,_ in header["textures"]] == map_art.TEXTURES, "地形纹理不完整")
    for name,size in header["textures"]:
        validate_texture(packet[offset:offset+size], name)
        offset += size
    decorations = inspector_game.sprite_groups(read_file(folder/"mapstuff.trs",8))[0][-1]
    check(len(header["sprites"]) == decorations >= 98, "地图装饰不完整")
    check([r[0] for r in header.get("forts",())] == map_art.FORT_FRAMES, "城堡素材不完整")
    asset(db, "terrain", packet)
    layers, flags = map_art.flag_layers(game, read_file(folder/"flag.trs",64))
    check(len(flags)>=103, "国家旗帜或配色不完整")
    document(db,"flags",[layers,flags])
    thrones = map_landmarks.throne_table(game)
    check(set(range(1332,1406)).issubset(thrones), "无法核对王座表")
    document(db,"thrones",thrones)
    asset(db, "map-thrones.png", inspector_icons.icon_strip(misc,(300,301),64))
    return dict(textures=len(header["textures"]),decorations=decorations,forts=len(header["forts"]),
                flags=len(flags),thrones=len(thrones)), hashlib.sha256(packet).hexdigest()[:24]


def build(db, base, exe, report):
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    folder = current().assets(exe)
    source = map_art.manifest(exe)
    check(source is not None and source[0] == folder, "未找到游戏 data 目录")
    inputs = [exe, *(folder/f for f in (*map_art.FILES, "monster.trs","res.trs","item.trs",
                                        "flag.trs","sites.trs","misc2.trs"))]
    def states():
        return [(s.st_size,s.st_mtime_ns) for s in (path.stat() for path in inputs)]
    initial = states()
    game = read_file(exe,256)
    report("读取单位、魔法、物品、武器与护甲表")
    tables = snapshot_catalogue.read_tables(game)
    rolls = snapshot_catalogue.magic(game, tables["units"])
    heroes = inspector_game.hero_labels(game)
    check(heroes, "英雄能力表校验失败")
    # Retain all numeric attributes, including any not yet mapped to a known
    # Inspector label. Never copy the program, saves or machine-specific paths.
    document(db, "records", tables)
    document(db, "magic", rolls)
    report("生成地形、城堡、旗帜与王座快照")
    misc = read_file(folder/"misc.trs",8)
    counts, revision = store_map(db, source, game, misc)
    report("读取魔法地点、效果、地点原画、地图底框和真视之眼")
    res = read_file(folder/"res.trs", 8)
    counts.update(store_sites(db, game, read_file(folder/"sites.trs", 8), read_file(folder/"misc2.trs", 8), res))
    report("生成装备、魔法道、宝石与特质图标")
    native_help = store_icons(db, game, folder, tables, misc, res, report)
    report("读取单位待机、攻击和骑手姿态")
    frames, fallback = store_sprites(db, base, read_file(folder/"monster.trs",64), tables["units"])
    report("重建图鉴、召唤关联及招募数据")
    updates = snapshot_catalogue.catalogue(db, base, game, tables, rolls, frames, stamp)
    document(db, "additions", dict(snapshot=True, heroes=heroes, unit=updates))
    counts.update(units=len(frames), spells=len(tables["spells"]), items=len(tables["items"])-1,
                  weapons=len(tables["weapons"])-1, armors=len(tables["armors"])-1,
                  sprites=db.execute("SELECT COUNT(*) FROM sprites").fetchone()[0],
                  paths=len(inspector.PATHS), gems=len(inspector.PATHS)-1)
    check(initial == states(), "游戏文件在读取期间发生变化，请等待游戏更新结束")
    meta = dict(revision=revision, created=stamp, counts=counts, native_help=native_help,
                item_max=len(tables["items"])-1, source=hashlib.sha256(game).hexdigest()[:16],
                fallback_units=fallback, missing_units=[n for n, poses in frames.items() if not poses])
    asset(db, "manifest", json.dumps(meta).encode())
    return meta


def validate(path, meta):
    with game_snapshot.connect(path) as db:
        check(db.execute("PRAGMA integrity_check").fetchone()==("ok",), "SQLite 快照完整性校验失败")
        check(db.execute("PRAGMA foreign_key_check").fetchone() is None, "图像编号校验失败")
        check(json.loads(db.execute("SELECT content FROM assets WHERE name='manifest'").fetchone()[0])
              == meta, "快照信息不匹配")
        counts = meta["counts"]
        # Older format-1 snapshots predate the magic site section.
        if "sites" in counts or "site_images" in counts:
            record = db.execute("SELECT content FROM assets WHERE name='sites'").fetchone()
            check(record, "地点数据缺失")
            sites = json.loads(zlib.decompress(record[0]))
            images = {int(name.split("/")[1]) for name, in db.execute(
                "SELECT name FROM assets WHERE name LIKE 'site/%' AND substr(content,1,8)=x'89504E470D0A1A0A'")}
            check(len(sites) == counts.get("sites") and len(images) == counts.get("site_images") and
                  all(map_landmarks.site_sprite(r) in images for r in sites.values()), "地点数据或图像缺失")
            if "site_markers" in counts:
                atlas = db.execute("SELECT content FROM assets WHERE name='map-sites.png'").fetchone()
                check(atlas and atlas[0].startswith(b"\x89PNG\r\n\x1a\n") and len(atlas[0]) >= 24,
                      "地图地点图集缺失")
                count = len(images) + 2
                check(counts["site_markers"] == 2 and struct.unpack_from(">II", atlas[0], 16) ==
                      (min(count, 16) * 64, (count + 15) // 16 * 64), "地图地点图集尺寸异常")
                check(sites["13"]["map_tile"] == 2 and
                      all(2 <= row["map_tile"] < count for row in sites.values()), "地点地图图块越界")
        gear = armory.Armory(db)
        check(len(gear.items)==counts["items"]>=529 and len(gear.weapons)==counts["weapons"]
              and len(gear.armors)==counts["armors"], "装备图鉴不完整")
        for num in gear.items:
            gear.item(num)
        for name, exp in (("items",counts["items"]), ("magicicons",counts["paths"]+counts["gems"])):
            found, = db.execute("SELECT count(*) FROM source WHERE path LIKE ?", ("images/"+name+"/%",)).fetchone()
            check(found==exp, f"{name} 图像不完整")
        catalogue = json.loads(db.execute("SELECT content FROM catalogue").fetchone()[0])
        for kind, minimum in (("unit",4092), ("spell",1475)):
            count, = db.execute("SELECT count(*) FROM book WHERE kind=?", (kind,)).fetchone()
            check(count == len(catalogue[kind]) == counts[kind+"s"] >= minimum, "图鉴条目数量异常")
        check(counts["sprites"]>=7708 and len(meta["missing_units"])<=3, "单位图像不完整")
        for n in (1,3,2790):
            for f in ("1","2"):
                game_snapshot.portrait(db,n,f)


def clear_caches():
    for fn in (game_snapshot.manifest, game_snapshot.terrain, map_art.bundle,
               map_art._flag_library, map_landmarks.thrones, map_landmarks.sites,
               gamedata.units, recruitment_cost._catalog,
               inspector.additions, inspector.armory, inspector.unit_traits, inspector.lookup,
               inspector.legacy_site_pictures,
               inspector.items, inspector.item_descriptions):
        fn.cache_clear()


def refresh(engine=None, *, target=None, report=print):
    """The sole write path. Build beside the destination, verify, close, then replace."""
    chosen = engine or default_engine()
    if not chosen:
        raise ValueError("未找到 Dominions 6，请用 --engine 指定游戏程序或安装目录")
    exe = engine_file(chosen)
    target = Path(target or game_snapshot.FILE).absolute()
    check(not target.is_symlink() and target.resolve() != exe.resolve(), "不能把游戏文件或符号链接当作快照")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".game-data-",dir=target.parent) as work:
        staged = Path(work)/target.name
        try:
            with game_snapshot.connect(inspector.DATABASE) as base:
                db = sqlite3.connect(staged)
                try:
                    db.execute("PRAGMA page_size=1024")
                    db.execute("PRAGMA foreign_keys=ON")
                    db.executescript(SCHEMA)
                    with db:
                        meta = build(db,base,exe,report)
                        db.execute(f"PRAGMA user_version={game_snapshot.FORMAT}")
                finally:
                    db.close()
            report("校验快照完整性与图鉴索引")
            validate(staged,meta)
            staged.replace(target)
        finally:
            map_art.bundle.cache_clear()
    if target.resolve() == game_snapshot.FILE.resolve():
        clear_caches()
    return meta
