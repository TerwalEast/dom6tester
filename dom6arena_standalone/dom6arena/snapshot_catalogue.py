"""Translate the installed vanilla tables to Dom6Tester's offline reference format."""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
import io
import json
import re
import struct
import zlib

from . import game_tables as layout, inspector_build, inspector_game, recruitment_cost
from .inspector import PATHS

SLOTS = ("", "1-h wpn", "2-h wpn", "missile", "shield", "armor", "helm", "boots", "misc", "barding")
# Stable bindings from the 6.40 game tables, checked against the 6.37
# reference. For inferred bindings require an exact, unique column match
# across unit/item IDs with at least three examples (game_tables.labels).
# Keep this mapping fixed when importing a later release: new values are
# allowed to disagree with the older reference.
UNIT_ATTRS = {
    **inspector_game.CIRCLE_ABILITIES,
    10: "magicboostF", 11: "magicboostA", 12: "magicboostW", 13: "magicboostE", 14: "magicboostS",
    15: "magicboostD", 16: "magicboostN", 22: "magicboostALL", 24: "sorceryrange", 101: "ivylord",
    103: "standard", 105: "awe", 106: "poisoncloud", 107: "domsummon2", 111: "waterbreathing",
    112: "sailingshipsize", 116: "douse", 117: "reinvigoration", 121: "researchbonus",
    122: "supplybonus", 124: "leper", 125: "siegebonus", 127: "horrormark", 131: "pillagebonus",
    132: "alchemy", 150: "reformtime", 156: "spreaddom", 169: "lamialord", 170: "patrolbonus",
    171: "blind", 172: "diseasecloud", 173: "turmoilsummon", 174: "stormpower", 176: "coldpower",
    177: "firepower", 183: "fear", 184: "heretic", 188: "poisonarmor", 190: "berserk", 191: "iceprot",
    193: "shapechange", 195: "firstshape", 202: "acidres", 204: "deathparalyze", 206: "voidsum",
    209: "onebattlespell", 210: "succubus", 211: "inquisitor", 213: "assassin", 214: "spy",
    216: "adeptsacr", 224: "corrupt", 226: "startingaff", 228: "bringeroffortune", 231: "springpower",
    232: "summerpower", 233: "fallpower", 234: "winterpower", 235: "nobadevents", 236: "corpseeater",
    237: "deadhp", 239: "maxdeadhp", 243: "pathcost", 244: "eyeloss", 245: "landshape",
    246: "watershape", 248: "fixedresearch", 253: "homesick", 258: "uwdamage", 260: "ethtrue",
    270: "dragonlord", 271: "curseattacker", 273: "drainimmune", 274: "horrordeserter", 275: "unique",
    277: "voidsanity", 280: "stonebeing", 281: "darkvision", 293: "darkpower", 294: "powerofdeath",
    297: "deathfire", 298: "seduce", 304: "reincarnation", 306: "sleepaura", 307: "appetite",
    309: "insane", 313: "infernoret", 314: "kokytosret", 317: "addrandomage", 323: "plainshape",
    324: "magicpower", 327: "haltheretic", 328: "shatteredsoul", 330: "speciallook",
    332: "aisinglerec", 334: "bonusspells", 335: "growhp", 336: "shrinkhp", 338: "bugreform",
    353: "incprovdef", 354: "autohealer", 355: "autodishealer", 363: "mastersmith", 364: "preanimator",
    365: "dreanimator", 366: "formationfighter", 367: "undisciplined", 368: "inspirational",
    369: "beastmaster", 371: "drawsize", 373: "trampswallow", 374: "digest", 375: "incorporate",
    376: "unteleportable", 379: "taskmaster", 381: "reclimit", 382: "invulnerable",
    388: "offscriptresearch", 391: "horror", 398: "battlesum5", 403: "mindslime", 406: "woundfend",
    407: "resources", 410: "sailingmaxunitsize", 411: "elegist", 413: "deathcurse", 416: "chaospower",
    418: "noriverpass", 419: "falsearmy", 427: "bug", 428: "uwbug", 430: "makepearls",
    431: "crossbreeder", 432: "bodyguard", 435: "allret", 437: "batstartsum2", 439: "batstartsum4",
    443: "batstartsum3d6", 450: "divineins", 451: "researchwithoutmagic", 453: "fixforgebonus",
    458: "chaosrec", 460: "adventurers", 461: "patience", 465: "cleanshape", 467: "defector",
    468: "nohof", 470: "reqtemple", 480: "indepspells", 481: "dungeon", 483: "scalewalls",
    486: "guardianspiritmodifier", 488: "isashah", 492: "isayazad", 493: "isadaeva", 498: "drake",
    500: "plant", 501: "fireattuned", 502: "airattuned", 503: "waterattuned", 507: "natureattuned",
    511: "mummify", 513: "diseaseres", 514: "raiseonkill", 516: "prophetshape",
    517: "sendlesserhorrormult", 518: "poisonskin", 520: "theftofthesunawe", 522: "hpoverflow",
    525: "blessbers", 530: "aboleth", 534: "latehero", 558: "beartattoo", 559: "horsetattoo",
    560: "wolftattoo", 561: "boartattoo", 562: "snaketattoo", 563: "astralfetters", 566: "startitem",
    581: "combatcaster", 588: "nowish", 594: "mason", 598: "onisummon", 600: "minprison",
    602: "realm1", 605: "sunawe", 608: "invisible", 616: "spellsinger", 618: "magicstudy",
    622: "triplegod", 623: "triplegodmag", 625: "triple3mon", 628: "thronekill", 629: "farthronekill",
    630: "indepmove", 635: "polyimmune", 638: "stunimmunity", 641: "skirmisher", 642: "slaver",
    644: "minsizeleader", 646: "animalawe", 652: "fireshield", 656: "twiceborn", 659: "wolf",
    664: "stygianguide", 670: "lanceok", 676: "mountainrec", 681: "landenc", 684: "autoblessed",
    685: "localsun", 686: "heathensummon", 688: "unseen", 689: "ironvul", 690: "batstartsum1d3",
    691: "bird", 698: "saltvul", 1000: "enchrebate10", 1005: "moreorder", 1006: "moreprod",
    1007: "moreheat", 1008: "moregrowth", 1009: "moreluck", 1010: "moremagic", 1011: "truesight",
    1015: "mountmnr", 1016: "nofmounts", 1017: "unmountedspr", 1020: "smartmount", 1025: "regainmount",
    1031: "holycost", 1033: "fearoftheflood", 1038: "glamourman", 1039: "illusion",
    1051: "pretenderstartsite", 1054: "randomitems", 1056: "mobilearcher", 1062: "deathdiseaseexpl",
    1064: "damagerev", 1065: "regeneration", 1067: "uwregen", 1068: "reformingflesh",
    1069: "reconstruction", 1072: "tightrein", 1079: "reanimpriest", 1081: "airempower",
    1082: "waterempower", 1097: "skilledrider",
    1118: "castledef", 1121: "nothrowoff", 1131: "corpsestitcher", 1132: "lich", 1138: "animatemnr",
    1145: "xpshape",
}
UNIT_BITS = {
    2: "animal", 3: "amphibian", 4: "wastesurvival", 5: "undead", 8: "neednoteat", 11: "aquatic",
    12: "flying", 14: "immobile", 15: "immortal", 17: "forestsurvival", 19: "swampsurvival",
    20: "demon", 21: "holy", 22: "mountainsurvival", 23: "glamour", 24: "noheal", 25: "ethereal",
    26: "pooramphibian", 29: "coldblood", 30: "inanimate", 31: "female", 32: "bluntres",
    33: "slashres", 34: "pierceres", 36: "float", 38: "teleport", 39: "snowmove", 40: "swimming",
    44: "spiritform", 64: "magicbeing", 84: "stupid", 86: "verystupid",
}
ITEM_ATTRS = {
    19: "H", 25: "glamourrange", 30: "gf", 101: "ivylord", 105: "awe", 108: "stealth",
    110: "waterbreathing", 111: "giftofwater", 117: "reinvigoration", 121: "researchbonus",
    122: "supplybonus", 129: "airbr", 154: "corpselord", 157: "ldr-n", 158: "ldr-m", 159: "ldr-u",
    161: "mr", 162: "pen", 170: "patrolbonus", 175: "stormimmune", 183: "fear", 190: "berserk",
    198: "fireres", 199: "shockres", 200: "poisonres", 201: "coldres", 202: "acidres", 218: "beauty",
    230: "flyingmapmove", 262: "taint", 281: "darkvision", 303: "aging", 305: "hpbonus", 308: "morale",
    312: "bearergainsinsanitypermonth", 313: "infernoret", 314: "kokytosret", 333: "voidret",
    344: "tmpfiregems", 346: "tmpwatergems", 348: "tmpastralgems", 350: "tmpnaturegems",
    351: "tmpglamourgems", 368: "inspirational", 377: "def", 382: "invulnerable", 383: "protf",
    390: "stealthb", 406: "woundfend", 419: "armysize", 421: "mount", 422: "forest",
    426: "mapmovebonus", 436: "retinue", 437: "batstartsum2", 461: "patience", 479: "slowaging",
    567: "startitem", 607: "spiritsight", 1038: "glamourman", 1040: "dancingweapon", 1041: "strikes",
    1057: "att", 1058: "str", 1059: "warning", 1065: "regeneration", 1117: "twistfate", 1129: "bers",
    1400: "itemcost1", 1401: "itemcost2", 1402: "noforgebonus", 1414: "strrequired",
    1421: "nomindless", 1423: "crown", 1432: "extraarms", 1435: "heavy", 1437: "bestowtomount",
}
ITEM_BITS = {
    0: "bless", 1: "luck", 16: "stoneskin", 17: "fly", 18: "quick", 27: "eth", 73: "nofind",
    79: "fireshield", 128: "disease", 129: "curse", 143: "cursed", 151: "chestwound",
}


def read_tables(data):
    """Accept additions up to a verified end marker, never a partial table."""
    tables = {"attributes": [], "armor_zones": []}
    for kind, (size, minimum, anchors) in layout.SPECS.items():
        start = inspector_game.locate(data, size, anchors)
        rows = tables[kind] = []
        for n in range(min(65536, (len(data)-start)//size)):
            pos = start + n*size
            if layout.read_text(data, pos) == "end":
                break
            rows.append(layout.read_record(data, kind, n, pos, tables))
        else:
            raise ValueError(f"{kind} 缺少结束标记")
        if len(rows) < minimum:
            raise ValueError(f"{kind} 数据表不完整")
    attrs = defaultdict(list)
    for r in tables.pop("attributes"):
        attrs[r["kind"], r["id"]].append((r["attribute"], r["value"]))
    for kind in layout.SPECS:
        for row in tables[kind]:
            row["attrs"] = attrs[kind, row["id"]]
            row.pop("file_offset")
    return tables


def magic(data, units):
    # A shared run at the start of the magic table. The preceding padding is
    # different in PE, ELF and Mach-O builds. The terminator is identical.
    head = struct.pack("<12i", 41,9,3, 41,4,3, 41,1,2, 41,2,1)
    start = data.find(head)
    if start < 0 or data.find(head, start+1) >= 0:
        raise ValueError("无法定位魔法道表")
    groups = defaultdict(list)
    for pos in range(start, min(start+12*50000, len(data)-11), 12):
        n, path, level = struct.unpack_from("<iii", data, pos)
        if (n, path, level) == (65535, -1, 65535):
            if len(groups) < 1000:
                raise ValueError("魔法道记录不完整")
            return groups
        if not 0 < n < len(units) or path < 0 or not 0 < level <= 1000:
            raise ValueError("魔法道记录越界")
        groups[n].append((path, level))
    raise ValueError("未找到魔法道表尾")


def update_magic(raw, groups):
    for key in list(raw):
        if key in PATHS or re.fullmatch(r"(mask|rand|nbr|link)\d+", key):
            raw.pop(key)
    rolls = Counter()
    for code, value in groups:
        if code < len(PATHS):
            raw[PATHS[code]] = str(value)
        elif code in (50, 51):
            rolls[32640 if code == 50 else 1920, 100, value] += 1
        elif 128 <= code < 128 << len(PATHS) and code % 128 == 0:
            if value > 100 and value % 100:
                raise ValueError("无法解释新的随机魔法道概率")
            rolls[code, min(100, value), max(1, value//100)] += 1
        # Other special rolls (e.g. Adventurer) have no Inspector equivalent.
    for i, ((mask, chance, levels), count) in enumerate(rolls.items(), 1):
        for field, value in zip(("mask","rand","nbr","link"), (mask,chance,count,levels)):
            raw[field+str(i)] = str(value)


def descriptions(data):
    """Use separate text runs, explicit monster IDs and unambiguous direct labels.

    Some linkers pool strings. A :label followed by another label need not
    describe the same entry, so use the matching reference in that case.
    """
    anchors = (b":Blacksteel Sword", b":era1 Abysia", b":Minister of Magic",
               b":ab Dragon mastery", b":Well of Misery", b"getspldscr: bad splnr")
    bounds = [data.find(b"\0"+tag+b"\0") for tag in anchors]
    text = {"item":{}, "unit":{}, "spell":{}}
    if bounds[0]<0 or sorted(bounds)!=bounds or bounds[-1]-bounds[0]>8*1024**2:
        return text
    for kind, start, end in zip(text, bounds[::2], bounds[1::2]):
        records = defaultdict(set)
        for match in re.finditer(rb"\0:([^\0]{1,60})\0([^:\0][^\0]{8,16383})(?=\0)", data[start:end+1]):
            name = match[1].decode("utf-8","replace")
            desc = match[2].decode("utf-8","replace").strip()
            if desc and "\ufffd" not in desc:
                records[name].add(desc)
        text[kind] = {k:next(iter(v)) for k,v in records.items() if len(v)==1}
    return text


def verified_texts(data):
    texts = descriptions(data)
    # ELF can preserve the label order while moving the paragraphs into
    # independent pools. Only trust a section with a complete run of text.
    for kind, floor in (("item",400),("unit",2000),("spell",1000)):
        if len(texts[kind]) < floor:
            texts[kind] = {}
    return texts


def source(db, name, content):
    db.execute("INSERT INTO source VALUES (?,?)", ("gamedata/"+name, zlib.compress(content.encode())))


def store_table(db, name, rows):
    stream = io.StringIO()
    fields = dict.fromkeys(k for r in rows for k in r)
    writer = csv.DictWriter(stream, fields, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    source(db, name+".csv", stream.getvalue())


def select(row, fields):
    return {k:str(row[k]) if row[k] is not None else "" for k in fields.split()}


def traits(raw, row, keys, bits):
    attrs = dict(row["attrs"])
    flags = int(row["flags_hex"], 16)
    for key, field in keys.items():
        if attrs.get(key):
            raw[field] = str(attrs[key])
        else:
            raw.pop(field, None)
    for bit, field in bits.items():
        if flags & (1 << bit):
            raw[field] = "1"
        else:
            raw.pop(field, None)


def item(row, previous):
    if not (0 < row["slot"] < len(SLOTS) and 0 <= row["path1"] < len(PATHS)
            and -1 <= row["path2"] < len(PATHS) and 0 <= row["pathlevel1"] < 10
            and 0 <= row["pathlevel2"] < 10):
        raise ValueError(f"物品 #{row['id']} 的锻造数据异常")
    raw = {k:v for k,v in previous.items() if k and v and not re.fullmatch(r"restricted\d+", k)}
    traits(raw, row, ITEM_ATTRS, ITEM_BITS)
    raw.update(select(row, "id name"), constlevel=str(row["construction_level"]),
               type="crown" if row["slot"] == 6 and raw.get("crown") else SLOTS[row["slot"]])
    for n, label in enumerate(("main", "secondary"), 1):
        code = row["path"+str(n)]
        if code >= 0:
            raw[label+"path"] = PATHS[code]
            raw[label+"level"] = str(row["pathlevel"+str(n)])
        else:
            raw.pop(label+"path", None)
            raw.pop(label+"level", None)
    for key in ("weapon", "armor", "itemspell"):
        raw[key] = str(row[key] or "")
    for trigger, key in (("auto","autocombatspell"), ("start","startbattlespell")):
        raw[key] = row["battle_spell"] if row["battle_trigger"] == trigger else ""
    for i, nation in enumerate((v for k,v in row["attrs"] if k == 278), 1):
        raw["restricted"+str(i)] = str(nation)
    return {k:v for k,v in raw.items() if v}


def equipment(db, base, tables, notes):
    # Armory reads its tables using the same format for a snapshot and the
    # original Inspector. Names of effects are labels supplied by Inspector.
    for name in ("effects_info", "special_damage_types"):
        path = f"gamedata/{name}.csv"
        content, = base.execute("SELECT content FROM source WHERE path=?", (path,)).fetchone()
        db.execute("INSERT INTO source VALUES (?,?)", (path, content))
    for kind, fields in (("armors","id name type def enc rcost"),
                         ("weapons","id name att def len nratt ammo secondaryeffect secondaryeffectalways rcost")):
        records = tables[kind][1:]
        equipment = [select(r, fields) for r in records]
        if kind == "weapons":
            for r in equipment:
                r["effect_record_id"] = r["id"]
            store_table(db, "effects_weapons", [
                dict(select(r, "effect_number raw_argument range_base range_strength_divisor"),
                     record_id=r["id"], modifiers_mask=int(r["mask_raw"], 16), area_base=r["area_raw"])
                for r in records])
        store_table(db, kind, equipment)
        store_table(db, "attributes_by_"+kind[:-1], [
            {kind[:-1]+"_number": r["id"], "attribute": k, "raw_value": v}
            for r in records for k,v in r["attrs"]])
    store_table(db, "protections_by_armor", [
        dict(armor_number=r["armor_id"], zone_number=r["zone"], protection=r["protection"])
        for r in tables["armor_zones"]])
    from .armory import table
    old = {int(r["id"]):r for r in table(base,"BaseI")}
    items = []
    for r in tables["items"][1:]:
        ref = old.get(r["id"], {})
        items.append(item(r, ref if ref.get("name") == r["name"] else {}))
    store_table(db, "BaseI", items)
    files = Counter(inspector_build.spell_filename(r["name"]) for r in items)
    for r in items:
        name = r["name"]
        filename = inspector_build.spell_filename(name)
        if files[filename] != 1:
            continue
        path = "itemdescr/"+filename
        if notes.get(name):
            source(db, path, notes[name])
        else:
            record = base.execute("SELECT path, content FROM source WHERE path=?",
                                  ("gamedata/"+path,)).fetchone()
            if record:
                db.execute("INSERT INTO source VALUES (?,?)", record)


def unit_bonuses(raw, row):
    """The displayed resistances combine explicit bonuses, flags and auras."""
    attrs = dict(row["attrs"])
    flags = int(row["flags_hex"],16)
    heat = attrs.get(316,0) + 3*((flags>>7)&1)
    cold = attrs.get(220,0) + 3*((flags>>16)&1)
    poison_bonus = 25 if flags & (1<<5 | 1<<30) or attrs.get(106) else 15
    fields = dict(heat=heat, cold=cold,
                  fireres=attrs.get(198,0) + 15*((flags>>9)&1) + 10*bool(heat),
                  coldres=attrs.get(201,0) + 15*((flags>>6)&1) + 10*bool(cold),
                  shockres=attrs.get(199,0) + 15*((flags>>18)&1),
                  poisonres=attrs.get(200,0) + poison_bonus*((flags>>10)&1),
                  ressize=attrs.get(265, row["size"]))
    for field, value in fields.items():
        if value:
            raw[field] = str(value)
        else:
            raw.pop(field, None)
    # Keep independently derived defaults when no explicit entry exists.
    for code, field in ((242,"startdom"),(251,"nametype"),(284,"maxage"),(607,"spiritsight")):
        if code in attrs:
            raw[field] = str(attrs[code])


def unit_record(r, ref, rolls, frames, notes, tables):
    n = r["id"]
    raw = ref.get("raw", {}).copy()
    raw.update(select(r, "id name basecost rcost rpcost"), **select(r, " ".join(inspector_game.FIELDS)))
    traits(raw, r, UNIT_ATTRS, UNIT_BITS)
    unit_bonuses(raw, r)
    update_magic(raw, rolls)
    gear = []
    for kind, tag, count in (("weapons","wpn",7), ("armors","armor",4)):
        for i in range(1,count+1):
            key = tag + str(i)
            number = r[key]
            if number:
                raw[key] = str(number)
                if number < len(tables[kind]):
                    gear.append(tables[kind][number]["name"])
            else:
                raw.pop(key, None)
    paths = {p:int(raw[p]) for p in PATHS if raw.get(p)}
    return dict(id=n, name=r["name"], hp=r["hp"], size=r["size"], paths=paths,
                frames=frames, sprite="1" in frames, sacred=raw.get("holy") == "1",
                god=int(raw.get("startdom") or 0)>0, summoned=False, summonedBy=[],
                leader=ref.get("leader",False), nations=ref.get("nations",[]),
                description=notes.get(f"mon{n}") or notes.get(f"mon {n}") or
                            notes.get(r["name"]) or ref.get("description",""),
                prices=ref.get("prices",{}), gear=gear, raw=raw, local=True)


def prices(units):
    for u in units.values():
        r = u["raw"]
        def stat(key):
            return int(r.get(key) or 0)
        base, mount = stat("basecost"), stat("mountmnr")
        mount_cost = int(units.get(mount,{}).get("raw",{}).get("basecost") or 0)
        # The reference provides the available roles, never the updated price.
        for role in list(u["prices"]):
            if base > 9000:
                price, basis = recruitment_cost.automatic_price(
                    base, role == "commander", stat, tuple(stat(p) for p in PATHS),
                    stat("leader"), mount, mount_cost)
            else:
                price, basis = base, "fixed"
            if price and not stat("unique"):
                u["prices"][role] = [price, basis]
            else:
                del u["prices"][role]


def spell_record(r, ref, notes, effects, units, nations):
    if (not -1 <= r["school"] <= 7 or
            any(not -1 <= r[k] < len(PATHS) for k in ("path1", "path2"))):
        raise ValueError(f"法术 #{r['id']} 的学派或道系异常")
    fields = ("id name school researchlevel path1 pathlevel1 path2 pathlevel2 effects_count "
              "precision fatiguecost gemcost next_spell effect_number ritual raw_argument "
              "range_base range_per_level area_base area_per_level area_battlefield_pct")
    raw = ref.get("raw",{}).copy()
    raw.update(select(r,fields), modifiers_mask=str(int(r["mask_raw"],16)),
               modifiers_mask2=str(int(r["mask2_raw"],16)), damage=str(r["raw_argument"]),
               record_id=str(r["id"]), effect_record_id=str(r["id"]))
    paths = {}
    for i in ("1","2"):
        if (code := r["path"+i]) >= 0:
            paths[PATHS[code]] = r["pathlevel"+i]
    target = r["raw_argument"]
    summons = []
    if raw["effect_number"] in inspector_build.DIRECT_SUMMON and target in units:
        summons.append(target)
        units[target]["summonedBy"].append(r["id"])
        units[target]["summoned"] = True
    return dict(id=r["id"], name=r["name"], school=r["school"], level=r["researchlevel"],
                paths=paths, ritual=bool(r["ritual"]), summons=summons, raw=raw,
                nations=[v for k,v in r["attrs"] if k==278 and str(v) in nations],
                local=True, effect=effects.get(raw["effect_number"],""),
                description=notes.get(r["name"]) or ref.get("description",""),
                notes=notes.get("details "+r["name"]) or ref.get("notes",""))


def catalogue(db, base, data, tables, rolls, frames, stamp):
    from .armory import table
    texts = verified_texts(data)
    equipment(db, base, tables, texts["item"])
    effects = {r["number"]:r["name"] for r in table(base,"effects_info")}
    index = json.loads(base.execute("SELECT content FROM catalogue").fetchone()[0])
    index["snapshot"] = stamp
    units, updates = {}, {}
    for kind in ("unit","spell"):
        notes = texts[kind]
        old = {n:json.loads(detail) for n,detail in base.execute(
            "SELECT number,detail FROM book WHERE kind=?", (kind,))}
        counts = Counter(r["name"] for r in old.values())
        rows = tables[kind+"s"]
        current = Counter(r["name"] for r in rows)
        # Distinct units with a shared name can have different descriptions.
        # Retain the reference prose by ID if there is no direct :mon<ID>.
        if kind == "unit":
            notes = {key:value for key,value in notes.items() if current[key] <= 1}
        # A new unit can precede the debug entries. Never borrow text or
        # attributes from a different template that once used the same ID.
        unique = {r["name"]:r for r in old.values() if counts[r["name"]]==current[r["name"]]==1}
        for r in rows:
            n, name = r["id"], r["name"]
            if kind=="unit" and n not in frames:
                continue
            ref = old.get(n, {})
            if ref.get("name") != name:
                ref = unique.get(name,{})
            if not ref and name not in notes and name in ("Brine Bull","Summon Brine Bulls"):
                notes[name] = inspector_game.description(data, name)
            if kind=="unit":
                entry = units[n] = unit_record(r,ref,rolls.get(n,()),frames[n],notes,tables)
                if entry["raw"] != old.get(n,{}).get("raw"):
                    updates[str(n)] = {"name":name, "raw":entry["raw"]}
            else:
                entry = spell_record(r,ref,notes,effects,units,index["nations"])
                db.execute("INSERT INTO book VALUES ('spell',?,?)",(n,inspector_build.encode(entry)))
    prices(units)
    db.executemany("INSERT INTO book VALUES ('unit',?,?)",
                   ((n, inspector_build.encode(u)) for n,u in units.items()))
    for kind in ("unit","spell"):
        fields = index[kind][0].keys()
        records = (json.loads(row[0]) for row in db.execute(
            "SELECT detail FROM book WHERE kind=? ORDER BY number",(kind,)))
        index[kind] = [{key:r[key] for key in fields} for r in records]
    db.execute("INSERT INTO catalogue VALUES (1,?)", (inspector_build.encode(index),))
    return updates
