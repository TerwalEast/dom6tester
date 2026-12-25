"""Read the unmodified Dom6 6.40 macOS executable and export reference tables.

python3 -B -m dom6arena.game_tables --output build/dom6_640
No engine launch. The Inspector reference is used only after extraction.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import struct
import zipfile
import zlib

from . import inspector_game as layout
from .inspector import DATABASE
from .platform_paths import default_engine, engine_file

BUILD = "7e3dc21f0abab850f6be43f30d6afdc2b8c88bcd5bd56d15f740e1b89354cb69"
PATHS = layout.PATHS
SPECS = {
    "units": (888, 4138, {1:"Logrian Slinger", 873:"Great Seer of the Deeps", 2790:"Myrmecoleon"}),
    "items": (528, 530, {1:"Fire Sword", 123:"The Sharpest Tooth", 272:"Abominable Arms"}),
    "spells": (280, 1475, {661:"Rain", 1000:"Summon Water Elemental", 1264:"Communion Slave"}),
    "weapons": (152, 886, {1:"Spear", 24:"Long Bow", 224:"Poison Spit"}),
    "armors": (104, 297, {1:"Buckler", 24:"Coral Cap", 123:"Hoplite Helmet"}),
}
# Offset, little-endian format, column names. Numeric IDs are table indices.
FIELDS = {
    "units": [(36, "I", "sprite"), (40, "12h", " ".join(layout.FIELDS)),
              (832, "7H", "wpn1 wpn2 wpn3 wpn4 wpn5 wpn6 wpn7"),
              (852, "4H", "armor1 armor2 armor3 armor4"),
              (862, "hh", "basecost rcost"), (868, "i", "rpcost")],
    "items": [(36, "6b3H", "construction_code path1 path2 pathlevel1 pathlevel2 slot sprite weapon armor")],
    "spells": [(36, "6bHHHHh", "school researchlevel path1 path2 pathlevel1 pathlevel2 cost_raw area_raw effect_raw range_raw precision"),
               (56, "qh", "raw_argument effects_count"), (80, "QQ", "mask_raw mask2_raw"), (96, "H", "next_spell")],
    "weapons": [(40, "qhhHhhhh", "raw_argument att def effect_number len range_raw nratt ammo"),
                (64, "Q", "mask_raw"), (80, "h", "secondary_raw"), (90, "H", "area_raw"), (94, "h", "rcost")],
    "armors": [(62, "hhhH", "def enc type rcost")],
}
# Key start, value start, spacing, capacity, type.
ATTRS = {"units":(64,72,16,48,"q"), "items":(120,128,16,24,"q"),
         "spells":(100,160,4,15,"q"), "weapons":(96,100,8,7,"i"), "armors":(72,88,4,4,"i")}
FLAGS = {"units":(872,16), "items":(504,24)}
LABELS = {"units":"单位", "items":"魔法物品", "spells":"法术", "weapons":"武器", "armors":"护甲"}
SLOTS = {1:"单手武器",2:"双手武器",3:"远程武器",4:"盾",5:"身体",6:"头部",7:"脚部",8:"杂项",9:"坐骑甲"}
SCHOOLS = dict(enumerate(["Conjuration","Alteration","Evocation","Construction","Enchantment",
                          "Thaumaturgy","Blood Magic","Divine"]))
SCHOOLS[-1] = "—"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_text(buf, pos):
    return buf[pos:pos+36].split(b"\0",1)[0].decode("utf-8")


def status(i, name):
    if not i:
        return "zero"
    if name.lower() in ("...", "xxx", "unused"):
        return "placeholder"
    return "debug" if name.startswith("Debug ") else "named"


def paths(r):
    parts = []
    for n in (1, 2):
        index = r[f"path{n}"]
        if 0 <= index < len(PATHS):
            parts.append(PATHS[index] + str(r[f"pathlevel{n}"]))
    return " ".join(parts)


def attributes(buf, kind, i, pos):
    key, val, step, count, fmt = ATTRS[kind]
    for slot in range(count):
        k = struct.unpack_from("<q" if kind in FLAGS else "<i", buf, pos+key+step*slot)[0]
        if k == 0:
            continue
        v = struct.unpack_from("<"+fmt, buf, pos+val+(8 if kind == "spells" else step)*slot)[0]
        yield dict(kind=kind, id=i, slot=slot+1, attribute=k, value=v)


def read_record(buf, kind, i, pos, tables):
    name = read_text(buf, pos)
    require(name and name.isprintable() and name != "end", f"{kind} #{i} 名称或边界异常")
    r = dict(id=i, name=name, status=status(i,name), file_offset=pos)
    for offset, fmt, keys in FIELDS[kind]:
        r.update(zip(keys.split(), struct.unpack_from("<"+fmt, buf, pos+offset), strict=True))
    attrs = list(attributes(buf,kind,i,pos))
    tables["attributes"].extend(attrs)
    r["attribute_count"] = len(attrs)
    if kind in FLAGS:
        at, size = FLAGS[kind]
        r["flags_hex"] = "0x" + buf[pos+at:pos+at+size][::-1].hex()
    if kind == "units":
        r.update(fixed_paths="", random_codes="")
    if kind == "items":
        r.update(slot_name=SLOTS.get(r["slot"], ""), requirements=paths(r) if i else "",
                 construction_level=2*r["construction_code"]+1 if i else None,
                 itemspell=read_text(buf,pos+48), battle_spell=read_text(buf,pos+84))
        if r["battle_spell"]:
            r["battle_trigger"] = "auto" if any(a["attribute"]==133 for a in attrs) else "start"
        else:
            r["battle_trigger"] = ""
    if kind == "armors":
        r.update({f"zone{z}":None for z in range(1,7)})
        for j,(zone,protection) in enumerate(struct.iter_unpack("<hh",buf[pos+36:pos+60])):
            if zone:
                require(1<=zone<=6 and r[f"zone{zone}"] is None, "护甲部位异常")
                tables["armor_zones"].append(dict(armor_id=i, slot=j+1, zone=zone, protection=protection))
                r[f"zone{zone}"] = protection
    if kind == "spells":
        cost, effect, area = r["cost_raw"], r["effect_raw"], r["area_raw"]
        percent = {666:100, 663:50, 664:10}.get(area)
        r.update(school_name=SCHOOLS.get(r["school"],""), requirements=paths(r),
                 gemcost=cost//100, fatiguecost=cost%100, ritual=int(effect>=10000),
                 effect_number=effect%10000, area_base=0 if percent else area%1000,
                 area_per_level=0 if percent else area//1000, area_battlefield_pct=percent)
    if kind == "weapons":
        code = r["secondary_raw"]
        r.update(secondaryeffect=max(code,0), secondaryeffectalways=max(-code,0),
                 range_strength_divisor=max(-r["range_raw"],0))
    if kind in ("spells","weapons"):
        reach = max(0,r["range_raw"])
        r.update(range_base=reach%1000, range_per_level=reach//1000)
        for k in ("mask_raw", "mask2_raw"):
            if k in r:
                r[k] = f"0x{r[k]:016x}"
    return r


def read_magic(data, units):
    signature = struct.pack("<12i",41,9,3, 41,4,3, 41,1,2, 41,2,1)
    start = data.find(signature)
    require(start>=12 and data.find(signature,start+1)<0 and
            struct.unpack_from("<iii", data, start-12)==(0,-1,-1), "魔法道表头不唯一")
    magic = []
    for idx in range(20000):
        pos = start + idx*12
        uid, key, v = struct.unpack_from("<iii",data,pos)
        if (uid,key,v)==(65535,-1,65535):
            break
        require(0<uid<len(units) and key>=0, "魔法道记录越界")
        if key<len(PATHS):
            mode, letters = "fixed", PATHS[key]
            token = f"{letters}{v}"
        elif key >=128 and key%128==0 and key < 128<<len(PATHS):
            mode = "mask"
            letters = "".join(t for n,t in enumerate(PATHS) if key & (128<<n))
            token = f"{letters}:{v}"
        else:
            mode, letters, token = "special", "", f"#{key}:{v}"
        col = "fixed_paths" if mode=="fixed" else "random_codes"
        units[uid][col] = (units[uid][col]+" "+token).strip()
        magic.append(dict(row_id=idx, unit_id=uid, code=key, value=v, mode=mode, paths=letters, file_offset=pos))
    else:
        raise ValueError("缺少魔法道表尾")
    return start, magic


def extract(data):
    digest = hashlib.sha256(data).hexdigest()
    require(digest==BUILD, "只支持已验证的 Mac 6.40 文件。其他版本需要重新核验布局。")
    t = {k:[] for k in (*SPECS,"attributes","armor_zones")}
    info = {}
    for kind,(stride,expected,anchors) in SPECS.items():
        start = layout.locate(data, stride, anchors)
        require(read_text(data,start+expected*stride)=="end", f"{kind} 表尾未通过校验")
        info[kind] = dict(offset=start, stride=stride, count=expected, end=start+expected*stride)
        for i in range(expected):
            t[kind].append(read_record(data,kind,i,start+i*stride,t))
    start, t["unit_magic"] = read_magic(data,t["units"])
    info["unit_magic"] = dict(offset=start, stride=12, count=len(t["unit_magic"]),
                              end=start+12*len(t["unit_magic"]))
    return t,dict(build="Dominions 6 · macOS arm64 · 6.40",sha256=digest,byte_length=len(data),layout=info)



def reference():
    """Read the packaged 6.37 sources for comparison and labels, not row values."""
    with closing(sqlite3.connect(DATABASE.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        def load(name):
            packed, = db.execute("SELECT content FROM source WHERE path=?",("gamedata/"+name+".csv",)).fetchone()
            return list(csv.DictReader(io.StringIO(zlib.decompress(packed).decode("utf-8-sig")), delimiter="\t"))
        old = {}
        for kind, name in zip(SPECS, ("BaseU","BaseI","spells","weapons","armors"),strict=True):
            old[kind] = {int(x["id"]):x for x in load(name)}
        for kind in ("weapons","spells"):
            effects = {int(x["record_id"]):x for x in load("effects_"+kind)}
            for r in old[kind].values():
                r.update(effects[int(r["effect_record_id"])])
        tags = {int(r["number"]):r["name"] for r in load("attribute_keys") if not r["name"].startswith("<Unknown")}
        effects = {int(r["number"]):r["name"] for r in load("effects_info")}
        zones = Counter((int(x["armor_number"]),int(x["zone_number"]),int(x["protection"]))
                        for x in load("protections_by_armor"))
    return old, tags, effects, zones


def compare(t, meta, old, zones):
    """Keep a field-level log of discrepancies. Never replace new values."""
    diff = []
    checks = {}
    fields = {
        "units": layout.FIELDS + "wpn1 wpn2 wpn3 wpn4 wpn5 wpn6 wpn7 armor1 armor2 armor3 armor4 basecost rcost rpcost".split(),
        "items": "weapon armor".split(),
        "spells": "school researchlevel path1 path2 pathlevel1 pathlevel2 precision next_spell effects_count effect_number ritual raw_argument".split(),
        "weapons": "att def len nratt ammo secondaryeffect secondaryeffectalways rcost effect_number".split(),
        "armors": "type def enc rcost".split(),
    }
    for kind in SPECS:
        matched = cells = 0
        for src_id, ref in old[kind].items():
            i = src_id+1 if kind=="units" and src_id in (4135,4136) else src_id
            row = t[kind][i]
            require(row["name"]==ref["name"],f"{kind} #{i} 参照名称不匹配")
            matched += 1
            values = {k:int(ref[k] or 0) for k in fields[kind]}
            if kind=="items":
                values.update(construction_level=int(ref["constlevel"]), path1=PATHS.index(ref["mainpath"]),
                              path2=PATHS.index(ref["secondarypath"]) if ref["secondarypath"] else -1,
                              pathlevel1=int(ref["mainlevel"]),pathlevel2=int(ref["secondarylevel"] or 0),
                              itemspell=ref["itemspell"], battle_spell=ref["autocombatspell"] or ref["startbattlespell"],
                              battle_trigger="auto" if ref["autocombatspell"] else "start" if ref["startbattlespell"] else "")
            if kind in ("spells","weapons"):
                values.update(mask_raw=f"0x{int(ref['modifiers_mask'] or 0):016x}",
                              range_raw=-int(ref["range_strength_divisor"] or 0) or
                              int(ref["range_base"] or 0)+1000*int(ref["range_per_level"] or 0))
            if kind=="spells":
                values.update(cost_raw=100*int(ref["gemcost"])+int(ref["fatiguecost"]),
                              area_base=int(ref["area_base"] or 0),area_per_level=int(ref["area_per_level"] or 0),
                              area_battlefield_pct=int(ref["area_battlefield_pct"] or 0) or None)
            for key, value in values.items():
                cells += 1
                if row[key]!=value:
                    diff.append(dict(kind=kind,id=i,name=row["name"],field=key,game=str(row[key]),reference=str(value)))
        checks[kind] = dict(names=matched,cells=cells,disagreements=sum(x["kind"]==kind for x in diff))
    actual = Counter((r["armor_id"],r["zone"],r["protection"]) for r in t["armor_zones"])
    require(actual==zones, "护甲分区表校验不匹配")
    fixed = Counter((r["unit_id"],r["code"],r["value"]) for r in t["unit_magic"] if r["mode"]=="fixed")
    expected = Counter((i+int(i>=4135),j,int(q[path])) for i,q in old["units"].items()
                       for j,path in enumerate(PATHS) if q.get(path) and int(q[path]))
    require(fixed==expected,"固定道系校验不匹配")
    t["differences"]=diff
    meta.update(verification=checks, fixed_magic=sum(fixed.values()), armor_zones=sum(zones.values()))
    return checks


def labels(t, old, tags, effects):
    """Suggest unique field names by exact ID->value equality (at least 3 IDs)."""
    rollup = defaultdict(dict)
    for r in t["attributes"]:
        rollup[r["kind"],"attr",r["attribute"]][r["id"]] = r["value"]
    candidates = {}
    for kind in FLAGS:
        found = defaultdict(list)
        for r in t[kind]:
            flags = int(r["flags_hex"],16)
            for bit in range(flags.bit_length()):
                if flags & (1<<bit):
                    rollup[kind,"bit",bit][r["id"]]=1
        columns = defaultdict(dict)
        for i,ref in old[kind].items():
            idx = i+1 if kind=="units" and i>=4135 else i
            for k,v in ref.items():
                if v and v!="0" and v.lstrip("-").isdigit():
                    columns[k][idx]=int(v)
        for col,vals in columns.items():
            if len(vals)>=3:
                found[tuple(sorted(vals.items()))].append(col)
        candidates[kind]=found
    glossary = []
    for (kind,source,code),values in sorted(rollup.items()):
        label, evidence = "", "unknown"
        if kind in FLAGS:
            support = tuple(sorted((i,v) for i,v in values.items() if v and i and
                                   t[kind][i]["status"]!="placeholder" and (kind!="units" or i!=4135)))
            hit = candidates[kind].get(support,[])
            if len(hit)==1:
                label,evidence=hit[0],"match_637"
        if not label and source=="attr" and code in tags and kind not in FLAGS:
            label,evidence=tags[code],"key_637"
        glossary.append(dict(kind=kind,source=source,code=code,reference_label=label,
                             evidence=evidence,records=len(values)))
    t["dictionary"]=glossary
    t["effect_names"]=[dict(effect_number=k,reference_label=effects.get(k,"")) for k in
                       sorted({r["effect_number"] for kind in ("spells","weapons") for r in t[kind]})]


def validate_links(t):
    cross = {"units": {"weapons":[f"wpn{i}" for i in range(1,8)],"armors":[f"armor{i}" for i in range(1,5)]},
             "items":{"weapons":["weapon"],"armors":["armor"]},
             "weapons":{"weapons":["secondaryeffect","secondaryeffectalways"]},
             "spells":{"spells":["next_spell"]}}
    t["unresolved_links"] = [dict(kind=kind,id=r["id"],name=r["name"],field=f,target=target,raw_id=r[f])
                             for kind, targets in cross.items() for target, fields in targets.items()
                             for r in t[kind] for f in fields if r[f] and not 0<r[f]<len(t[target])]


def build_tables(executable):
    t,meta = extract(executable.read_bytes())
    old, tags, effects, zones = reference()
    compare(t,meta,old,zones)
    labels(t,old,tags,effects)
    validate_links(t)
    meta["reference"]=json.loads((DATABASE.parent/"source.json").read_text(encoding="utf-8"))
    meta["sizes"]={k:len(v) for k,v in t.items()}
    meta["status"]={k:dict(Counter(r["status"] for r in t[k])) for k in SPECS}
    return t,meta



GUIDE = [
    ("全部主表", "id / file_offset", "0", "ID 由槽位序号得到。file_offset 是相对可执行文件开头的字节数，非进程地址。"),
    ("全部主表", "name / status", "0–35", "名称按首个零字节截断。zero 是 0 号，placeholder 按 ...、XXX、unused 等名称标记，debug 按 Debug 前缀标记，其余为 named。分类不代表可招募或能施放。"),
    ("单位", "sprite", "36", "32 位图帧编号，图像另存于 data/monster.trs。"),
    ("单位", "ap mapmove size hp prot str enc prec att def mr mor", "40–63", "12 个小端有符号 16 位整数。依次为行动点、地图移动、体型、生命、天生防护、力量、负重、精准、攻击、防御、魔抗、士气。未合并装备加成。"),
    ("单位", "attributes", "64–831", "48 组 64 位属性码与 64 位值。重复键保留原顺序，slot 从 1 开始。"),
    ("单位", "wpn1…7 / armor1…4", "832 / 852", "默认武器和护甲的 16 位编号。0 为空。槽位可重复，保留顺序。"),
    ("单位", "basecost / rcost / rpcost", "862 / 864 / 868", "基础价格码、资源修正、招募点原始参数。前两项为 16 位，最后一项为 32 位。这些数值不能直接当作面板价格。"),
    ("单位", "flags_hex", "872–887", "原始 16 字节，按小端整数转为十六进制。最低位按 0 计，其中一些位可能是组合字段。"),
    ("单位魔法道", "unit_id / code / value", "0 / 4 / 8", "独立表中每行三个 32 位整数。code 0–9 是固定道系，value 是等级。掩码以 128 左移道系编号，value 原样保留。同一单位有多行。"),
    ("单位魔法道", "fixed_paths / random_codes", "派生", "固定道按记录顺序合并。可识别的随机道以候选字母和原值显示。特殊代码 50、51、56 保留编号。100 以上不能直接解释成百分比。"),
    ("魔法物品", "construction_code / construction_level", "36", "本版非零物品的图鉴锻造等级等于 2 × 编码 + 1。高于常规锻造等级的值仍保留。"),
    ("魔法物品", "path1 path2 pathlevel1 pathlevel2", "37–40", "主道、副道、主道等级、副道等级。-1 表示无该道。"),
    ("魔法物品", "slot / sprite / weapon / armor", "41 / 42 / 44 / 46", "槽位、图帧编号、武器编号、护甲编号。头部类同时含头盔和冠。装备效果需查对应的独立表。"),
    ("魔法物品", "itemspell / battle_spell", "48 / 84", "两个 36 字节法术名。第二项按属性 133 的存在区分自动施法与开战施法，分类与旧库核对。重名法术不可按名唯一定位。"),
    ("魔法物品", "attributes / flags_hex", "120–503 / 504–527", "先是 24 组 64 位键值，再是 24 字节尾部标记。"),
    ("法术", "school researchlevel path1 path2 pathlevel1 pathlevel2", "36–41", "六个有符号字节。学派、研究等级、主道、副道、主道等级、副道等级。保留内部法术和负值。"),
    ("法术", "cost_raw / gemcost / fatiguecost", "42", "16 位原始值除以 100，商是基础宝石或血奴数量，余数是疲劳字段。实际战斗用量取决于施法情况。"),
    ("法术", "area_raw / effect_raw / range_raw / precision", "44 / 46 / 48 / 50", "效果码达到 10000 时为仪式，减去 10000 得效果类型。范围和射程按千位分解为每级增量与基础数值。范围特殊码 663、664、666 对应战场的 50%、10%、100%。"),
    ("法术", "raw_argument / effects_count", "56 / 64", "64 位效果参数与 16 位效果数量码。语义依赖效果类型。召唤参数有时是单位 ID，数量码也可能包含等级缩放。"),
    ("法术", "mask_raw / mask2_raw / next_spell", "80 / 88 / 96", "两段 64 位原始标记和后续法术编号。未给第二段标记强行命名。"),
    ("法术", "attributes", "100 / 160", "15 个 32 位键和 15 个 64 位值分开连续排列，按同一槽号配对。"),
    ("武器", "raw_argument / att / def / effect_number / len", "40 / 48 / 50 / 52 / 54", "64 位效果参数、攻击和防御修正、效果编号、长度。只有相应效果类型的参数才可作伤害读取。"),
    ("武器", "range_raw / nratt / ammo / mask_raw", "56 / 58 / 60 / 64", "射程、攻击次数、弹药、64 位效果标记。负射程表示以力量除以其绝对值计算。"),
    ("武器", "secondary_raw / area_raw / rcost", "80 / 90 / 94", "次级武器编号，正值对应 secondaryeffect，负值取绝对值对应 secondaryeffectalways。随后为作用范围及资源值。"),
    ("武器", "attributes", "96–151", "7 组 32 位键值对。"),
    ("护甲", "zone1…6 / armor_zones", "36–59", "6 组 16 位部位与防护值。部位 1 头、2 躯干、3 与 4 为四肢分区、5 盾、6 通用。空槽不等于明确的 0 点防护。"),
    ("护甲", "def / enc / type / rcost", "62 / 64 / 66 / 68", "防御修正、负重、类别、资源值，均为 16 位。"),
    ("护甲", "attributes", "72 / 88", "4 个 32 位键与 4 个 32 位值分两段存储。"),
    ("辅助表", "dictionary", "对照", "source 为 attr 或 bit。key_637 是旧版属性字典，match_637 为至少三个非零样本且整列命中唯一旧字段的推断。unknown 不作解释。"),
    ("辅助表", "differences / unresolved_links", "对照", "前者只列有旧版对应条目且已核验字段的差异，后者记录指向表外的编号。"),
]


def sqlite_export(path, tables):
    # Only fixed internal column and table names are used in DDL.
    with closing(sqlite3.connect(path)) as conn, conn:
        for k,rows in tables.items():
            fields = list(rows[0])
            cols = []
            for f in fields:
                tp = "INTEGER" if all(r[f] is None or type(r[f]) is int for r in rows) else "TEXT"
                cols.append(f'"{f}" {tp}' + (" PRIMARY KEY" if k in SPECS and f=="id" else ""))
            conn.execute(f'CREATE TABLE "{k}" ({", ".join(cols)})')
            conn.executemany(f'INSERT INTO "{k}" VALUES ({",".join("?" for f in fields)})',
                             ([row[f] for f in fields] for row in rows))
        conn.executescript("""
        CREATE UNIQUE INDEX idx_attr ON attributes(kind,id,slot);
        CREATE INDEX idx_magic ON unit_magic(unit_id);
        CREATE INDEX idx_zone ON armor_zones(armor_id);
        CREATE UNIQUE INDEX idx_dict ON dictionary(kind,source,code);
        CREATE VIEW attributes_named AS
          SELECT a.*, d.reference_label, d.evidence FROM attributes a
          LEFT JOIN dictionary d ON a.kind=d.kind AND a.attribute=d.code AND d.source='attr';
        CREATE VIEW items_equipped AS
          SELECT i.*, w.name AS weapon_name, a.name AS armor_name FROM items i
          LEFT JOIN weapons w ON i.weapon=w.id AND i.weapon>0
          LEFT JOIN armors a ON i.armor=a.id AND i.armor>0;
        """)
        require(conn.execute("PRAGMA integrity_check").fetchone()[0]=="ok","SQLite 校验失败")


def export(executable, output):
    t,meta = build_tables(executable)
    t["field_guide"] = [dict(kind=k,field=f,offset=o,meaning=m) for k,f,o,m in GUIDE]
    meta["sizes"]["field_guide"]=len(GUIDE)
    output.mkdir(parents=True, exist_ok=True)
    sql = output/"dom6_640.sqlite3"
    html = output/"dom6_640.html"
    bundle = output/"dom6_640_tables.zip"
    require(not any(f.exists() for f in [sql,html,bundle,output/"manifest.json",*(output/(k+".csv") for k in t)]),
            "输出文件已存在，请选择新的目录")
    for k,rows in t.items():
        require(rows and all(r.keys()==rows[0].keys() for r in rows),f"{k} 列不一致")
        with (output/(k+".csv")).open("w",encoding="utf-8-sig",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    sqlite_export(sql,t)
    (output/"manifest.json").write_text(json.dumps(meta,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    # JS cannot faithfully read 64-bit integer arguments as Numbers.
    def safe(v):
        return str(v) if type(v) is int and abs(v)>2**53-1 else v
    js = {k:[{f:safe(v) for f,v in row.items()} for row in rows] for k,rows in t.items()}
    payload = json.dumps([js,meta],ensure_ascii=False,separators=(",",":")).replace("<",r"\u003c")
    template = Path(__file__).with_name("game_tables.html").read_text(encoding="utf-8")
    html.write_text(template.replace("/*TABLE_PAYLOAD*/",payload),encoding="utf-8")
    with zipfile.ZipFile(bundle,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=7) as z:
        for path in [html,sql,output/"manifest.json",*(output/(k+".csv") for k in t)]:
            z.write(path,path.name)
    return meta


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    print(export(engine_file(args.executable or default_engine()),args.output)["sizes"])
