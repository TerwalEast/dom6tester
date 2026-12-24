"""Index the events that the host log can attribute to a battle participant."""

from collections import defaultdict
from dataclasses import asdict, replace
import gzip
import json
import re
import struct

from .arena import battle_reports, commander_io
from . import battlelog, communion_losses as combat, gamedata


UNIT_REF = re.compile(r"([^()]+?) \(unr (\d+), hp (-?\d+), lnr (-?\d+)(?=[ ,)])")
REF_PREFIX = re.compile(
    r"^(?:expirebattleenches |broken unit: |killing fleeing mindless unit: |"
    r"flee: unit |dispunits: flee |eff_\w+ \S+ on |newench \d+ by |tmpgems: |"
    r"separated: |Separate |important rider/mount died \()"
)
CASTER = re.compile(r"^===== (.+?) cast spell \(")
SPELL_TARGET = re.compile(r"^spell target anticipation \((.+?) -> (.+)")
DECLARE = re.compile(r"^battlecount (.+?), kills \d+")
RETREAT = re.compile(r"^flee: (.+?)(?:, smart \d+| marked for killing)")
DAMAGE = re.compile(r"^(\w+) dmg (\d+) on (.+?)(?:,|$)")
ESTIMATED_HIT = {"cold": "cold", "fire": "fire", "poison": "poison",
                 "shock": "shock", "acid": "acid"}


def write(path, report):
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=5) as file:
        json.dump(report, file, separators=(",", ":"), ensure_ascii=False)


def battle_block(text, report, province):
    for battle in battlelog.battles(text):
        if ((battle.attacker, battle.defender, battle.province) ==
                (report["attacker"], report["defender"], province) and battle.has_replay(report["seed"])):
            return battle.text.split("\n"), text.count("\n", 0, battle.offset) + 1
    return [], 1


def starting_roster(raw, report, province):
    commander_records = {com["uid"]: com for com in battle_reports.battle_com_candidates(raw, report)}
    table = gamedata.units()
    for nation in (report["attacker"], report["defender"]):
        units = battle_reports.scan_vcr_snapshots(raw, report["vcr"], report["bcd"], nation)
        for uid, unit in units.items():
            if unit["province"] != province:
                continue
            unit_type = table[unit["type"]].name
            com = commander_records.get(uid) if unit["squad"] == 0xffffffff else None
            yield {"uid": uid, "type": unit_type, "type_id": unit["type"], "nation": nation,
                   "name": f"{com['name']} the {unit_type}" if com else unit_type,
                   "commander": unit["squad"] == 0xffffffff, "starting": True,
                   **({"script": list(struct.unpack_from("<5h", com["tail"], commander_io.T_SPELL_SCRIPTS))} if com else {})}, com


class ParticipantIndex:
    def __init__(self, roster):
        self.by_uid = defaultdict(list)
        self.last_name = {}
        self.by_name = defaultdict(set)
        self.by_commander = {}
        self.rows = []
        for row, com in roster:
            index = self.add(row)
            if com:
                self.by_commander[com["comid"]] = index
                self.by_name[com["name"]].add(index)
                self.by_name[row["type"]].add(index)

    def add(self, row):
        index = len(self.rows)
        self.by_uid[row["uid"]].append(index)
        self.by_name[row["name"]].add(index)
        self.rows.append({**row, "id": index, "death": None, "events": []})
        return index

    def identify(self, uid, name, hp):
        ids = self.by_uid[uid]
        if ids:
            index = ids[-1]
            row = self.rows[index]
            if row["death"] is None or (name == self.last_name.get(uid) and hp <= 0):
                self.by_name[name].add(index)
                self.last_name[uid] = name
                return index
        self.last_name[uid] = name
        return self.add({"uid": uid, "name": name, "type": name, "type_id": None, "nation": None,
                         "commander": None, "starting": False})

    def unique(self, name):
        rows = self.by_name.get(name)
        return next(iter(rows)) if rows and len(rows) == 1 else None


def explicit_ref(line):
    """Return the first subject reference and its event kind."""
    prefix = REF_PREFIX.match(line)
    if prefix:
        ref = UNIT_REF.match(line, prefix.end())
        tag = prefix[0].split()[0].rstrip(":")
        return ref, {"expirebattleenches": "death", "broken": "retreat", "killing": "retreat",
                     "flee": "retreat", "dispunits": "retreat", "tmpgems": "gems"}.get(tag, "effect")
    ref = UNIT_REF.match(line)
    if ref and line[ref.end():].startswith(") died from "):
        return ref, "death"
    return None, None


def cause_at(lines, index, first_line, name, unit_type, aftermath, uid):
    if index:
        prior = lines[index - 1].strip()
        # Soldiers can die immediately after a failed retreat destination.
        # Match the ID as well as the type since dozens may share a name.
        if aftermath and (prior.startswith(f"killing fleeing mindless unit: {name} (unr {uid},")
                          or (prior.startswith(f"flee: unit {name} (unr {uid},") and ", dest " in prior)):
            return combat.Cause("retreat_loss", None, first_line + index - 1, prior, "explicit")
        if not aftermath and (damage := DAMAGE.match(prior)) and damage[3] == name and int(damage[2]) > 0:
            if damage[1] in ESTIMATED_HIT:
                return combat.Cause(ESTIMATED_HIT[damage[1]], None, first_line + index - 1, prior, "context")
    cause = combat.death_cause(lines, index, first_line, name, unit_type, aftermath)
    return replace(cause, evidence_kind="context") if cause.cause == "fatigue" else cause


def analyze(raw, report, log, province, *, targets=None):
    lines, first = battle_block(log, report, province)
    participants = ParticipantIndex(starting_roster(raw, report, province))
    # The VCR may have a padded commander number for the pretender. Use the
    # actual pre-battle command chain for tracked commanders, even for namesakes.
    tracked = {}
    for target in (targets or {}).values():
        for i in participants.by_uid.get(target["uid"], ()):
            row = participants.rows[i]
            if "cnr" in target and row["nation"] == target["nation"] and row["type_id"] == target["type"]:
                tracked[target["cnr"]] = i
    unlinked_casts, spells = 0, {}
    # Avoid attributing any name-only event to a unit type that has multiple observed IDs.
    observed_names = defaultdict(set)
    end = next((i for i, line in enumerate(lines) if line.startswith("battle winner ")), 0)
    # Retreats are resolved after the winner is logged, before turn-wide enchantments and events.
    cutoff = next((i for i in range(end + 1, len(lines)) if lines[i].startswith(
        ("host status: Enchantments", "hostack "))), len(lines))
    lines = lines[:cutoff]
    for line in lines:
        ref, _ = explicit_ref(line.strip())
        if ref:
            name, uid = ref[1], int(ref[2])
            observed_names[name].add(uid)
            if ids := participants.by_uid.get(uid):
                row = participants.rows[ids[0]]
                # A padded VCR name can carry an extra leading "O" (XOR of zero).
                if row["commander"] and row["name"] != name and row["name"].lstrip("O") == name:
                    row["name"] = name
                    participants.by_name[name].add(ids[0])
        if spell := SPELL_TARGET.match(line):
            if ref := UNIT_REF.match(spell[2]):
                observed_names[ref[1]].add(int(ref[2]))

    def named(name):
        return participants.unique(name) if len(observed_names.get(name, ())) <= 1 else None

    def link(index, source_line, kind):
        if index is not None:
            participants.rows[index]["events"].append([first + source_line, round_number, kind])

    # Search named commanders in debug lines that do not use a unit ID or commander index.
    names = sorted((row["name"] for row in participants.rows if row["commander"]), key=len, reverse=True)
    commander_names = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)") if names else None
    round_number, aftermath, unlinked = 0, False, 0
    cast_header = None
    for index, raw_line in enumerate(lines):
        line = raw_line.strip()
        # Round counters are periodic; the UI marks their timestamps as approximate.
        if round_match := combat.ROUND.match(line):
            round_number = int(round_match[1])
        if line.startswith("battle winner "):
            aftermath = True
        ref, kind = explicit_ref(line)
        if ref:
            name, uid, hp, place = ref[1], int(ref[2]), int(ref[3]), int(ref[4])
            if aftermath and place >= 0 and place != province:
                continue
            unit = participants.identify(uid, name, hp)
            link(unit, index, kind if kind != "death" or hp <= 0 else "effect")
            if place == -9 and hp > 0 and line.startswith(("expirebattleenches ", "broken unit: ")):
                participants.rows[unit]["escaped"] = True
            if kind == "death" and hp <= 0:
                row = participants.rows[unit]
                source = cause_at(lines, index, first, name, row["type"], aftermath, uid)
                if reason := re.search(r"\) died from (.+)$", line[ref.end():]):
                    source = combat.Cause("explicit", reason[1], first + index, line, "explicit")
                if row["death"] is None or source.cause == "explicit":
                    row["death"] = {"line": first + index, "round": round_number, "after": aftermath, **asdict(source)}
            continue
        if spell := SPELL_TARGET.match(line):
            link(named(spell[1]), index, "target")
            if ref := UNIT_REF.match(spell[2]):
                unit = participants.identify(int(ref[2]), ref[1], int(ref[3]))
                link(unit, index, "target")
            continue
        if cast := combat.CAST.match(line):
            unit = tracked.get(int(cast[1]))
            if unit is None and cast_header and index - cast_header[0] <= 8:
                unit = named(cast_header[1])
            if unit is None:
                unit = participants.by_commander.get(int(cast[1]))
            if unit is not None and participants.rows[unit]["death"]:
                # A fresh summon can reuse a dead commander's number.
                unit = None
            cast_header = None
            link(unit, index, "spell")
            unlinked += unit is None
            if targets is not None and not aftermath:
                spell_id = int(re.search(r" spl(\d+)", line)[1])
                spells[spell_id] = cast[2]
                if unit is None:
                    unlinked_casts += 1
                elif participants.rows[unit]["starting"]:
                    participants.rows[unit].setdefault("casts", []).append([spell_id, round_number])
            continue
        if strike := combat.MELEE.match(line):
            attacker, target = named(strike["attacker"]), named(strike["target"])
            link(attacker, index, "attack")
            if target != attacker:
                link(target, index, "target")
            unlinked += attacker is None or target is None
            continue
        if header := CASTER.match(line):
            cast_header = (index, header[1])
            link(named(header[1]), index, "spell")
            continue
        for pattern, event in ((combat.FATIGUE, "fatigue"), (DAMAGE, "damage"), (RETREAT, "retreat"),
                               (DECLARE, "kills")):
            if match := pattern.match(line):
                unit = named(match[3] if event == "damage" else match[1])
                link(unit, index, event)
                if targets is not None and event == "fatigue" and unit is not None and not aftermath:
                    peaks = participants.rows[unit].setdefault("fatigue", {})
                    peaks[round_number] = max(peaks.get(round_number, 0), int(match[3]))
                unlinked += unit is None
                break
        else:
            if commander_names:
                for unit in {named(name) for name in commander_names.findall(line)} - {None}:
                    link(unit, index, "log")
    result = {"participants": participants.rows, "unlinked": unlinked, "log_matched": bool(lines)}
    if targets is not None:
        result.update(spells=spells, rounds=round_number, unlinked_casts=unlinked_casts)
    return result
