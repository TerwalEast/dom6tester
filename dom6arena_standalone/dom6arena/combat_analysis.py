"""Read a captured battle without changing its archive or re-running the host.

The journal has two layers. Level 3 reports the resolved hit, level 4 contains
intermediate rolls, sometimes in a different order or with reversed actors.
Keep unlike quantities apart and preserve zero-based evidence indices.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from functools import lru_cache
import re
import sqlite3
import struct
from zipfile import BadZipFile, ZipFile

from .combat_journal import MAX_ROWS
from .arena import battle_reports, commander_io
from . import chronicle, inspector, savecrc, trn_parse
from .battlelog import REPLAY_CREATED
from .combat_magic import analyze_magic
from .communion_losses import MELEE, FOLLOW_UP

CAST = re.compile(r"^.+? casts (.+)$")
HIT = re.compile(r"^.+? hit .+? with (.+?) for (\d+) points? of (fatigue )?damage\b")
ATTACK = re.compile(r"^a (ranged|melee) attack \((.+?)\)(?: in .*)?$")
TICK = re.compile(r"^(?:.+? took )?(\d+) points? of damage from (.+?)(?: \(.*\))?$")
TRAMPLE = re.compile(r"^.+? (?:trampled|tried to trample) .+?(?: for | \()(\d+) points? of damage")
ROLL = re.compile(r"^Damage roll .+? = (\d+) points? of (.*?)damage\b")
DEATH = re.compile(r"\(unr (\d+), hp (-?\d+), lnr ")
MR = {"resisted the effect": "resist", "failed to resist": "fail", "reduced the effect": "reduce"}
COUNTERS = {"fire shield": "火盾反伤", "the poisonous barbs": "毒刺反击"}
TICKS = {"the lingering poison": "持续中毒", "burning": "燃烧", "excessive fatigue": "过度疲劳"}
CLOUDS = {"a frost cloud": "寒雾", "a heat cloud": "热浪"}
ELEMENTS = {"fire": "火焰", "cold": "寒冷", "shock": "闪电", "poison": "毒素",
            "acid": "酸蚀", "fatigue": "疲劳", "heat fatigue": "炎热疲劳", "cold fatigue": "寒冷疲劳"}


@lru_cache(maxsize=1)
def _weapon_types():
    """Use an Inspector hint only where every same-name entry agrees."""
    labels = defaultdict(set)
    try:
        weapons = inspector.armory().weapons.values()
    except (OSError, ValueError, sqlite3.Error):
        return {}
    for weapon in weapons:
        flags = set(weapon["flags"]) & {"斩击", "穿刺", "钝击", "火焰", "寒冷", "闪电", "酸蚀", "毒素"}
        labels[weapon["name"]].add(next(iter(flags)) if len(flags) == 1 else None)
    return {key: next(iter(values)) for key, values in labels.items() if len(values) == 1 and None not in values}


def _damage_type(event):
    if event["kind"] == "dot":
        return {"燃烧": "火焰", "持续中毒": "毒素", "过度疲劳": "过度疲劳"}.get(event["name"], "未注明")
    if event.get("origin") is not None and "hp" in event and event.get("element", "").endswith("fatigue"):
        return "过度疲劳"
    if "poison" in event:
        return "毒素"
    if element := event.get("element"):
        return ELEMENTS.get(element, element)
    if "fatigue" in event:
        return "疲劳"
    if event.get("explicit_type"):
        return event["explicit_type"]
    if event["kind"] in ("weapon", "ranged") and (label := _weapon_types().get(event["name"])):
        event["type_estimate"] = True
        return label
    return "未注明"


def _details(rows, i):
    """Only conditional detail of this directed pair, never a reversed shield."""
    a, b = rows[i][:2]
    for j in range(i + 1, len(rows)):
        x, y, level, flag, text = rows[j]
        if level != 4 or not flag or (x, y) != (a, b):
            break
        if " is hit by " in text:
            break
        yield j, text


def _check(text):
    if text.startswith("Penetration roll "):
        return next((value for end, value in MR.items() if text.endswith(end)), None)


def _record_check(event, i, target, outcome):
    event.setdefault("resists", []).append(dict(i=i, target=target, result=outcome))
    if "mr" not in event:
        event.update(mr=outcome, mr_i=i, check_target=target)


def _cast_checks(rows, index, event):
    """Allow a short delay before the first roll; never cross another action
    by this caster. Consecutive area checks can span hundreds of units.
    Flagged sublines belong to the specific damage event instead.
    """
    for j in range(index+1, len(rows)):
        a, b, level, flag, text = rows[j]
        if a != event["a"]:
            if "resists" in event or j-index >= 5:
                break
            continue
        if level != 4 or flag or b < 0:
            break
        if check := _check(text):
            _record_check(event, j, b, check)
        elif not text.startswith(("Protective Force ", "Twist Fate ", "Bewilder negated ")):
            break


def _hit(rows, i, match, casts):
    a, b, _, _, text = rows[i]
    label, value, fatigue = match.groups()
    kind = "weapon"
    if attack := ATTACK.match(label):
        label = attack[2]
        if attack[1] == "ranged":
            kind = "spell" if (a, label) in casts else "ranged"
        else:
            kind = "effect"
    event = dict(i=i, a=a, b=b, kind=kind, name=label)
    rolls = []
    for j, detail in _details(rows, i):
        if damage := ROLL.match(detail):
            rolls.append((j, int(damage[1]), damage[2].strip()))
        if check := _check(detail):
            _record_check(event, j, b, check)
        if "due to slash damage" in detail or "due to blunt hit" in detail:
            event.update(explicit_type="斩击" if "slash" in detail else "钝击", type_i=j)
    # A weapon and a poison rider can be summarized together, then both
    # rolled. Do not attach the preceding physical roll to the poison.
    if len(rolls) > 1 and "poison" in label.lower():
        rolls = [x for x in rolls if x[2] == "poison"]
        event.pop("explicit_type", None)
        event.pop("type_i", None)
    if len(rolls) == 1:
        j, points, element = rolls[0]
        event.update(roll_i=j, roll=points, element=element)
    if fatigue:
        field = "fatigue"
    elif event.get("element") == "poison" or label in ("Weak Poison", "Flame Poison"):
        field = "poison"
    else:
        field = "hp"
    event[field] = int(value)
    if "(target was killed)" in text:
        event["kill"] = True
    return event


def _standalone(rows, i, roll):
    """Report an unpaired roll separately. Never add a roll to resolved HP."""
    a, b, _, flag, _ = rows[i]
    points, element = int(roll[1]), roll[2].strip()
    event = dict(i=i, a=a, b=b, element=element, roll=points, kind="other", name="独立掷骰")
    for j in range(i - 1, max(-1, i - 5), -1):
        x, y, lv, _, text = rows[j]
        if (x, y) == (b, a) and " is hit by " in text:
            name = COUNTERS.get(text.split(" is hit by ")[1])
            if name:
                event.update(kind="counter", name=name, origin=j)
                return event
        if (x, y) not in ((a, b), (-1, b)):
            break
        if text.startswith("communion backlash for "):
            event.update(kind="field", name="共鸣反噬", origin=j)
            return event
        if " is affected by " in text:
            name = CLOUDS.get(text.split(" is affected by ")[1])
            if name:
                event.update(kind="field", name=name, origin=j)
                return event
        if lv != 4 or text.startswith("Damage roll "):
            break
    # Flagged rolls without a confirmed counter are normally parts of hits.
    if flag:
        return None
    label = {"poison":"毒素", "fire":"火焰", "cold":"寒冷", "shock":"闪电",
             "fatigue":"疲劳", "cold fatigue":"寒冷疲劳", "heat fatigue":"炎热疲劳"}.get(element, "伤害")
    event.update(kind="field" if a < 0 else "other", name=label + "掷骰")
    return event


def _events(rows):
    casts = set()
    events = []
    actions = {}
    unparsed = []
    for i, (a, b, level, flag, text) in enumerate(rows):
        if level == 1 and a >= 0 and (cast := CAST.match(text)):
            actions[a] = i
            name = cast[1]
            casts.add((a, name))
            event = dict(i=i, a=a, b=-1, kind="spell", name=name, cast=True)
            _cast_checks(rows, i, event)
            events.append(event)
        elif level == 3 and b >= 0:
            if hit := HIT.match(text):
                event = _hit(rows, i, hit, casts)
                if event["kind"] == "weapon":
                    actions[a] = i
                # Excess fatigue can generate two summaries for a single loss.
                if (events and events[-1]["i"] == i-1 and events[-1]["b"] == b
                        and events[-1]["name"] == "过度疲劳" and events[-1].get("hp") == event.get("hp")
                        and event.get("element", "").endswith("fatigue")):
                    event["origin"] = events.pop()["i"]
                events.append(event)
            elif tick := TICK.match(text):
                events.append(dict(i=i, a=a, b=b, kind="dot", name=TICKS.get(tick[2], tick[2]),
                                   hp=int(tick[1]), kill="(target was killed)" in text))
            elif trample := TRAMPLE.match(text):
                actions[a] = i
                events.append(dict(i=i, a=a, b=b, kind="weapon", name="践踏", hp=int(trample[1]),
                                   kill="(target was killed)" in text))
            elif "points of damage" in text or "point of damage" in text or "target was killed" in text:
                unparsed.append(i)
            elif " missed " in text or "'s attack with " in text:
                actions[a] = i
        elif level == 4 and b >= 0 and (roll := ROLL.match(text)):
            if event := _standalone(rows, i, roll):
                events.append(event)
    return events, actions, unparsed


def _host_death(row, lines):
    death = row["death"]
    if not death or not lines:
        return None
    n = death["line"]
    if not 1 <= n <= len(lines):
        return None
    text = lines[n-1]
    match = DEATH.search(text)
    if not match or int(match[1]) != row["uid"] or int(match[2]) > 0:
        return None
    return dict(line=n, hp=int(match[2]), text=text.strip(), after=death["after"])


def _counter_evidence(hit, known, record, lines):
    # A fire shield can kill the attacker on a miss. Check that the names
    # and direction of the immediately preceding host strike agree.
    attacker, defender = known.get(hit["b"]), known.get(hit["a"])
    if not attacker or not defender:
        return None
    i = record["line"] - 2
    if i >= 0 and FOLLOW_UP.match(lines[i].strip()):
        i -= 1
    if i >= 0 and (strike := MELEE.match(lines[i].strip())):
        if (strike["attacker"] in (attacker["type"], attacker["name"]) and
                strike["target"] in (defender["type"], defender["name"])):
            return lines[i].strip()
    return None


def _deaths(events, actions, participants, lines, truncated):
    """Use explicit kills as ordered anchors across the two independent logs."""
    ids = Counter(row["uid"] for row in participants)
    reused = {uid for uid, n in ids.items() if n > 1}
    known = {row["uid"]: row for row in participants if row["uid"] not in reused}
    host = {}
    for uid, row in known.items():
        if record := _host_death(row, lines):
            host[uid] = record
    kills, last = defaultdict(list), {}
    for event in events:
        uid = event["b"]
        if event.get("kill"):
            kills[uid].append(event)
        if event.get("hp") or (event["kind"] == "counter" and event["element"] == "fire" and event["roll"]):
            last[uid] = event
    anchors = sorted((hits[0]["i"], host[uid]["line"]) for uid, hits in kills.items()
                     if uid in host and len(hits) == 1 and not host[uid]["after"])
    ordered = all(x[1] < y[1] for x, y in zip(anchors, anchors[1:]))
    deaths = []
    for uid in sorted(set(kills) | {row["uid"] for row in participants if row["death"]}):
        entry = dict(uid=uid, status="unknown", reason="缺少可核对的致死记录")
        deaths.append(entry)
        if uid in reused or len(kills.get(uid, ())) > 1:
            entry.update(reason="编号重复，无法区分个体")
            continue
        death = known.get(uid, {}).get("death")
        record = host.get(uid)
        if record:
            entry.update(record)
        if uid in kills:
            entry.update(status="confirmed", reason="命中记录明确标注击杀", hit=kills[uid][0]["i"])
            continue
        if not death or not record:
            continue
        if death["cause"] in ("explicit", "retreat_loss") and death.get("evidence_kind") == "explicit":
            entry.update(status="confirmed", reason=("撤退损失" if death["cause"] == "retreat_loss"
                                                     else death.get("source") or "主机记录明确死因"))
            if death.get("evidence"):
                entry["evidence"] = death["evidence"]
            continue
        if death["after"]:
            entry.update(reason="战后善后阶段死亡")
            continue
        if truncated or not ordered:
            entry.update(reason="详细日志截断或两份日志顺序不一致")
            continue
        if death["cause"] == "fatigue" and death.get("evidence"):
            entry.update(status="inferred", reason="死亡紧邻同名单位过劳记录", evidence=death["evidence"])
            continue
        hit = last.get(uid)
        if not hit:
            continue
        pos = hit["i"]
        entry["last"] = pos
        amount = hit.get("hp") or hit.get("roll", 0)
        # A killing blow must start at >= 1 HP. Refuse an earlier hit when
        # the target subsequently took another action or died in another interval.
        if actions.get(uid, -1) > pos:
            entry.update(reason="末次受击后仍有行动")
        elif amount + record["hp"] <= 0:
            entry.update(reason="末次记录的伤害不足以解释死亡生命值")
        elif not anchors:
            entry.update(reason="缺少对应的击杀顺序证据")
        else:
            j = bisect_left(anchors, (pos,))
            if ((j and anchors[j-1][1] >= record["line"]) or
                    (j < len(anchors) and anchors[j][1] <= record["line"])):
                entry.update(reason="末次受击与主机死亡顺序不符")
            elif hit.get("hp"):
                entry.update(status="inferred", reason="末次伤害、死亡生命值与击杀顺序相符", hit=pos)
            elif strike := _counter_evidence(hit, known, record, lines):
                entry.update(status="inferred", reason="主动近战后死亡，反向火盾掷骰与死亡顺序相符",
                             hit=pos, evidence=strike)
            else:
                entry.update(reason="末次仅见反伤掷骰，缺少结算值")
    return deaths, sorted(reused), len(anchors) if ordered else 0


def restore_scripts(directory, game, journal, detail):
    """Older archives have the five orders only in the battle's replay snapshot."""
    people = [p for p in detail["participants"] if p.get("starting") and p.get("commander")]
    if not people or any("script" in p for p in people):
        return
    try:
        pack = chronicle.compressed_replay(directory, game)
        if pack.is_file():
            with ZipFile(pack) as z:
                prefix = "savedgames/" + game + "/"
                raw = next((z.read(m) for m in z.infolist() if m.filename.startswith(prefix)
                            and m.filename.endswith(".trn") and m.file_size <= 64*1024**2), None)
        else:
            folder = chronicle.checked(directory, "savedgames", game)
            raw = next((p.read_bytes() for p in folder.glob("*.trn")
                        if not p.is_symlink() and p.stat().st_size <= 64*1024**2), None)
        if not raw or savecrc.fix(raw) != raw:
            return
        reports = [r for r in trn_parse.battle_reports(raw, journal["province"])
                   if r["seed"] == journal["seed"] and {r["attacker"],r["defender"]} == {p["nation"] for p in people}]
        if len(reports) != 1:
            return
        records = {c["uid"]: c for c in battle_reports.battle_com_candidates(raw, reports[0])}
        for p in people:
            c = records.get(p["uid"])
            if c and c["type"] == p["type_id"]:
                p["script"] = list(struct.unpack_from("<5h", c["tail"], commander_io.T_SPELL_SCRIPTS))
    except (OSError, ValueError, BadZipFile, IndexError, struct.error, RuntimeError, KeyError):
        return


def analyze(journal, detail, host_lines=()):
    rows = journal["rows"]
    if journal["format"] != 1 or not 0 < len(rows) == journal["count"] <= MAX_ROWS:
        raise ValueError("详细日志格式或长度异常")
    if host_lines:
        views = [tuple(map(int, m.groups())) for line in host_lines if "createvcr " in line and (m := REPLAY_CREATED.match(line))]
        if (len(views) != 2 or len({v[1:] for v in views}) != 1 or
                {v[0] for v in views} != set(views[0][2:4]) or
                views[0][1] != journal["province"] or views[0][4] != journal["seed"] or
                journal["winner"] not in views[0][2:4] or not detail.get("log_matched")):
            raise ValueError("主机日志、参战单位和回放未能匹配")
    events, actions, unparsed = _events(rows)
    for event in events:
        if not event.get("cast"):
            event["damage_type"] = _damage_type(event)
    deaths, reused, anchors = _deaths(events, actions, detail["participants"], host_lines, journal["truncated"])
    magic = analyze_magic(rows, events, detail["participants"], host_lines, reused, journal["truncated"])
    return dict(seed=journal["seed"], count=len(rows), winner=journal["winner"], province=journal["province"],
                events=events, magic=magic, deaths=deaths, reused=reused, anchors=anchors, unparsed=unparsed,
                truncated=journal["truncated"], host=bool(host_lines))
