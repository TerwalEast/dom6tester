"""Static equipment and sheet values from the bundled Inspector tables.

These are unbuffed type records, never personal inventories or a battle simulator.
Keep effect masks as integers here (some flags exceed JS's safe precision).
"""
from collections import defaultdict
import csv
import io
import re
import zlib

from . import gamedata, recruitment_cost

FORGE = (0, 5, 10, 15, 25, 40, 60, 80, 100, 120)
# Effects whose argument is damage. Other arguments may be bit masks, IDs, etc.
DAMAGE = {2, 3, 7, 24, 25, 32, 33, 46, 66, 73, 74, 96, 103, 104, 107, 109, 134, 139, 142}
EFFECTS = {
    2: "伤害", 3: "疲劳", 4: "恐惧", 7: "毒伤", 11: "战伤", 24: "对亡灵与恶魔双倍",
    25: "对亡灵与恶魔三倍", 28: "奴役", 32: "对大型目标三倍", 33: "对小型目标双倍",
    46: "麻痹毒", 66: "麻痹", 67: "衰弱", 73: "对魔法生物双倍", 74: "不死伤害",
    96: "粉碎", 97: "恐惧", 99: "石化", 103: "汲取生命", 104: "部分吸血",
    107: "对恶魔双倍", 108: "放逐异界", 109: "伤害有上限", 121: "吞噬", 122: "吞噬",
    123: "破坏护甲", 128: "震慑", 134: "连锁伤害", 139: "毒伤有上限", 142: "盐蚀", 146: "云雾",
}
FLAGS = {
    1: "双手", 2: "对幻影与灵体无效", 3: "对恶魔与亡灵", 4: "仅魔法生物", 5: "火焰",
    6: "破甲", 7: "无视护甲", 8: "弑魂", 9: "寒冷", 11: "闪电", 12: "魔抗抵消", 13: "毒素",
    14: "无视盾牌", 15: "仅神圣", 16: "仅呼吸空气者", 17: "对无心智者无效",
    18: "仅敌方", 19: "对亡灵无效", 20: "防御抵消", 22: "仅友方", 23: "水下可用",
    24: "易被魔抗抵消", 25: "仅水下", 26: "铁制", 27: "附加武器", 28: "对恶魔无效",
    29: "对无生命者无效", 31: "首击冲锋", 32: "射线／吐息", 33: "兼作近战", 34: "虚假伤害",
    35: "无视镜像", 36: "重型冲锋", 37: "不可击退", 38: "穿刺", 39: "钝击", 40: "斩击",
    41: "酸蚀", 42: "体型或力量抵消", 43: "概率攻击", 44: "难以用魔抗抵消",
    45: "不受击退", 46: "对飞行与浮空者无效", 48: "仅动物", 49: "易命中头部",
    53: "天生远程", 54: "真实伤害", 55: "内部伤害", 56: "魔法伤害", 57: "贴地",
    61: "魔抗减半",
}
ATTRS = {266: "金属", 267: "金属", 268: "可燃", 269: "可燃", 482: "不受火焰祝福影响",
         557: "魔法", 611: "享受穿透加成", 935: "对盾攻击 +2", 942: "仅骑乘", 943: "仅步战"}


def table(db, name):
    data, = db.execute("SELECT content FROM source WHERE path=?", ("gamedata/"+name+".csv",)).fetchone()
    return csv.DictReader(io.StringIO(zlib.decompress(data).decode("utf-8-sig")), delimiter="\t")


def attributes(db, kind):
    result = defaultdict(dict)
    for r in table(db, "attributes_by_"+kind):
        result[int(r[kind+"_number"])][int(r["attribute"])] = int(r["raw_value"] or 0)
    return result


def protection(natural, body, head, general=0):
    """Inspector 6.37 sheet convention. A shield applies only on a shield hit."""
    def combine(armor):
        return natural + armor - natural * armor / 40

    b, h = combine(body + general), combine(head + general)
    average = (4*b + h) / 5
    total = int(average) if h > 10 and not general else int(average + .5)
    return dict(total=total, natural=natural, body=int(b+.5), head=int(h+.5),
                bodyArmor=body + general, headArmor=head + general)


def attack(w, raw, penalty):
    ranged = w["ranged"]
    base = int(raw.get("prec" if ranged else "att") or 0)
    hit = base + w["att"] - (0 if ranged else penalty)
    strength = int(raw.get("str") or 0)
    num, den = w["strength"]
    bonus = strength * num // den
    dmg = w["damage"]
    reach = w["range"]
    if w["divisor"]:
        reach = strength // w["divisor"]
    return dict(w, hit=hit, attackBase=base, penalty=0 if ranged else penalty,
                bonus=bonus, power=None if dmg is None else dmg+bonus, reach=reach)


def sheet(raw, weapons, armors):
    wielded = [w for w in weapons if not w["ranged"] and not w["extra"]]
    penalty = 0
    if len(wielded) > 1:
        penalty = max(0, sum(max(0, w["length"]) for w in wielded) - int(raw.get("ambidextrous") or 0))
    def armor_value(key):
        return max((a[key] for a in armors), default=0)

    earth = int(raw.get("E") or 0)
    earth = earth if earth >= 3 else 0
    prot = protection(int(raw.get("prot") or 0)+earth, armor_value("body"), armor_value("head"),
                      sum(a["general"] for a in armors))
    prot.update(earth=earth, shield=armor_value("shield"))
    defense = dict(base=int(raw.get("def") or 0), weapons=sum(w["def"] for w in weapons),
                   armor=sum(a["def"] for a in armors), parry=armor_value("parry"),
                   mounted=3 if int(raw.get("mountmnr") or 0) else 0)
    defense["total"] = sum(defense.values())
    return dict(protection=prot, defense=defense, armors=armors,
                weapons=[attack(w, raw, penalty) for w in weapons])


def forge(row):
    level = int(row["constlevel"])
    paths, costs = {}, {}
    for i, name in enumerate(("main", "secondary"), 1):
        path = row.get(name+"path")
        if path:
            skill = int(row[name+"level"])
            paths[path] = skill
            if level in (1, 3, 5, 7, 9):
                pct = 100 + int(row.get("itemcost"+str(i), 0))
                costs[path] = (FORGE[skill] * pct + 50) // 100
    return dict(id=int(row["id"]), name=row["name"], type=row["type"], level=level, paths=paths,
                costs=costs, nations=[int(v) for k,v in row.items() if re.fullmatch(r"restricted\d+", k)])


class Armory:
    def __init__(self, db):
        self.items = {int(r["id"]): {k:v for k,v in r.items() if k and v}
                      for r in table(db, "BaseI")}
        self.catalogue = [forge(r) for r in self.items.values()]
        # BaseU.startitem refers to BaseI.startitem, not to BaseI.id.
        self.starting_items = {r["startitem"]: n for n, r in self.items.items() if r.get("startitem")}
        self.armors = {}
        zones = defaultdict(dict)
        for r in table(db, "protections_by_armor"):
            zones[int(r["armor_number"])][int(r["zone_number"])] = int(r["protection"])
        attrs = attributes(db, "armor")
        for r in table(db, "armors"):
            n, typ, enc, defense = (int(r[k]) for k in ("id", "type", "enc", "def"))
            z, extra = zones[n], attrs[n]
            body = (2*z.get(2, 0)+z.get(3, 0)+z.get(4, 0))//4
            self.armors[n] = {"id":n, "type":typ, "name":r["name"], "head":z.get(1, 0),
                "body":body, "general":z.get(6, 0), "shield":z.get(5, 0), "zones":z,
                "def":-enc if typ==4 else defense, "parry":defense+enc if typ==4 else 0,
                "enc":enc, "resources":int(r["rcost"]), "attributes":extra,
                "flags":[ATTRS[k] for k in extra if k in ATTRS]}

        self.weapons = {}
        effects = {r["record_id"]:r for r in table(db, "effects_weapons")}
        names = {int(r["number"]):r["name"].split("{")[0].strip() for r in table(db,"effects_info")}
        specials = {int(r["bit_value"]):r["bit_name"] for r in table(db, "special_damage_types")}
        attrs = attributes(db, "weapon")
        for r in table(db, "weapons"):
            n = int(r["id"])
            e = effects[r["effect_record_id"]]
            mask, effect, arg = (int(e[k] or 0) for k in ("modifiers_mask", "effect_number", "raw_argument"))
            reach, divisor = int(e["range_base"] or 0), int(e["range_strength_divisor"] or 0)
            ranged = bool(reach or divisor)
            if mask & (1 << 62):
                strength = (1,3)
            elif mask & (1 << 58):
                strength = (1,2)
            elif not mask & 1:
                strength = (0,1)
            else:
                strength = (5,4) if not ranged and mask & 2 else (1,1)
            flags = [name for bit,name in FLAGS.items() if (mask >> bit) & 1]
            if not mask & (1 << 21):
                flags.append("魔法武器")
            flags.extend(ATTRS[k] for k in attrs[n] if k in ATTRS)
            title = EFFECTS.get(effect, names.get(effect, f"效果 #{effect}"))
            if effect == 11:
                title = specials.get(arg, title)
            self.weapons[n] = {"id":n, "name":r["name"], "att":int(r["att"]), "def":int(r["def"]),
                "ranged":ranged, "range":reach, "divisor":divisor, "length":int(r["len"]),
                "attacks":int(r["nratt"]), "ammo":int(r["ammo"]), "area":int(e["area_base"] or 0),
                "damage":arg if effect in DAMAGE else None, "strength":strength, "effect":title,
                "effectId":effect, "argument":str(arg), "extra":bool(mask & (1<<27)), "flags":flags,
                "resources":int(r["rcost"]), "mask":str(mask), "attributes":attrs[n],
                "onDamage":int(r["secondaryeffect"]), "onHit":int(r["secondaryeffectalways"])}
        for w in self.weapons.values():
            for field in ("onDamage","onHit"):
                other = self.weapons.get(w[field])
                w[field] = {k:other[k] for k in ("id","name","effect","damage","flags")} if other else None

    def item(self, n):
        if n not in self.items:
            raise ValueError("未收录此物品")
        r = self.items[n]
        weapon = self.weapons.get(int(r.get("weapon", 0)))
        armor = self.armors.get(int(r.get("armor", 0)))
        return dict(forge(r), raw=r, weapons=[weapon] if weapon else [], armors=[armor] if armor else [],
                    discounts=[int(v) for k,v in r.items() if re.fullmatch(r"nationrebate\d+", k)])

    def resource_cost(self, raw):
        """Inspector scales the sum of gear costs, then rounds once per creature."""
        weapons, armors = self.equipment_ids(raw)
        try:
            weapon_cost = sum(self.weapons[n]["resources"] for n in weapons)
            # Only the last piece in each armor slot contributes.
            worn = {self.armors[n]["type"]:self.armors[n]["resources"] for n in armors}
        except KeyError:
            return None
        base = int(raw.get("rcost") or 1)
        size = int(raw.get("ressize") or 0) or 3
        total = base + (weapon_cost + sum(worn.values())) * size // 3
        return 1 if total > 60000 else max(1, total)

    def recruitment(self, u, templates):
        """Never use an active game's mods or turn a summon into a free recruit."""
        raw = u["raw"]
        prices = u["prices"]
        mount_id = int(raw.get("mountmnr") or 0)
        mount = templates.get(mount_id, {}).get("raw", {}) if mount_id else {}
        mount_base = int(mount.get("basecost") or 0)
        base = int(raw.get("basecost") or 0)
        if not prices:
            if (not base or u["god"] or raw.get("unique") == "1" or
                    (not u["nations"] and (u["summoned"] or u["id"] in gamedata.hero_units()))):
                return None

            def stat(key):
                return int(raw.get(key) or 0)

            # The nation lists omit many independent units. Give the inferred
            # role only a reference price, never use it to classify a combatant.
            roles = (*"FAWESDNGBH", "mask1", "spy", "assassin", "seduce", "succubus",
                     "autohealer", "autodishealer", "inspirational", "inquisitor")
            commander = u["leader"] or (not u["nations"] and
                                        (stat("rt") == 2 or any(stat(k) for k in roles)))
            gold, basis = base, "fixed"
            if base > 9000:
                paths = tuple(stat(k) for k in "FAWESDNGBH")
                leader = stat("leader")
                if leader not in recruitment_cost.LEADERSHIP:
                    leader = 50
                gold, basis = recruitment_cost.automatic_price(
                    base, commander, stat, paths, leader, mount_id, mount_base)
            if not gold:
                return None
            prices = {"commander" if commander else "troop": [gold, basis]}

        resources = self.resource_cost(raw)
        mount_cost = None
        if mount_id:
            mount_cost = self.resource_cost(mount) if mount_base else 0
            if not mount or mount_cost is None:
                resources = None
            elif resources is not None:
                resources += mount_cost
        return dict(prices=prices, resources=resources, mount=mount_cost, inferred=not u["nations"])

    @staticmethod
    def equipment_ids(raw):
        return ([int(raw["wpn"+str(i)]) for i in range(1,8) if raw.get("wpn"+str(i))],
                [int(raw["armor"+str(i)]) for i in range(1,5) if raw.get("armor"+str(i))])

    def unit(self, raw):
        weapons, armors = self.equipment_ids(raw)
        stats = sheet(raw, [self.weapons[n] for n in weapons if n in self.weapons],
                      [self.armors[n] for n in armors if n in self.armors])
        stats["missing"] = [f"武器 #{n}" for n in weapons if n not in self.weapons]
        stats["missing"] += [f"护甲 #{n}" for n in armors if n not in self.armors]
        return stats
