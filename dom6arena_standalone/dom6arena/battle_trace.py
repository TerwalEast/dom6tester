"""Evidence of leaving a battlefield, independent of strategic retreat outcomes."""
from __future__ import annotations

from collections import Counter, defaultdict
import re

from .arena.commander_io import PATH_LETTERS


_EXIT = re.compile(r"^(expirebattleenches|broken unit:) .+? \(unr (\d+), hp (-?\d+), lnr -9\)(?:, canret (-?\d+))?")


def exits(lines, roster, snapshots=()):
    """Read actual departures. A morale check or a rout order alone never qualifies."""
    seen, resolving, died = set(), set(), set()
    for line in lines:
        match = _EXIT.match(line.lstrip())
        if not match:
            continue
        uid = int(match[2])
        if int(match[3]) <= 0:
            died.add(uid)
            continue
        seen.add(uid)
        if match[1] == "broken unit:":
            resolving.add(uid)
    for uid, kind, nation in snapshots:
        person = roster.get(uid)
        if person and (person["type_id"], person["nation"]) == (kind, nation):
            seen.add(uid)
    for uid, person in roster.items():
        if (person.get("death") or {}).get("cause") == "retreat_loss":
            seen.add(uid)
    rows = []
    for uid in sorted(seen & roster.keys()):
        person = roster[uid]
        death = person.get("death") or {}
        state = ("retreat_loss" if death.get("cause") == "retreat_loss" else
                 "died" if uid in died or death.get("after") else
                 "resolving" if uid in resolving else "left")
        rows.append(dict(uid=uid, nation=person["nation"], name=person["name"],
                         commander=person["commander"], state=state))
    return dict(exits=rows, unassigned=sorted(seen - roster.keys()))


def _outcomes(result, roster, standing, fallen):
    # A unit alive on leaving the field always belongs to the escape group.
    # Keep subsequent deaths separate so a viewer can apply the right perspective.
    states = {uid: "standing" for uid in standing - fallen}
    states.update({uid: "dead" for uid in fallen - standing})
    for row in result["exits"]:
        states[row["uid"]] = row["state"]
    result["roster"] = [dict(uid=uid, name=roster[uid]["name"], commander=roster[uid]["commander"],
                             nation=roster[uid]["nation"], state=state)
                        for uid, state in sorted(states.items())]
    return states


def archived(lines, participants, losses):
    """Confirm survivors only in groups matching the original battle counts."""
    roster = {u["uid"]: u for u in participants if u["starting"]}
    result = exits(lines, roster)
    groups = defaultdict(set)
    fallen, standing = set(), set()
    for uid, u in roster.items():
        groups[u["nation"], u["type_id"], u["commander"]].add(uid)
        if u.get("death") and not u["death"].get("after"):
            fallen.add(uid)
    for nation, rows in losses.items():
        for row in rows:
            members = groups[int(nation), row["type"], row["commander"]]
            if (len(members) == row["before"] and
                    len(members & fallen) == row.get("battle_lost", row["lost"])):
                standing.update(members - fallen)
    _outcomes(result, roster, standing, fallen)
    return result


def observations(opening, trace, lines):
    """Reject contradictory data rather than billing an unseen enemy from spell prices."""
    from . import gamedata
    roster = {}
    for uid, unit in opening.items():
        kind = gamedata.units().get(unit.kind)
        name = kind.name if kind else f"单位 {unit.kind}"
        if unit.name:
            name = f"{unit.name} · {name}"
        roster[uid] = dict(type_id=unit.kind, nation=unit.nation, name=name, commander=unit.commander)
    result = exits(lines, roster, trace["escaped"])

    def matched(key):
        return {uid for uid, kind, nation in trace.get(key, ()) if uid in opening
                and (opening[uid].kind, opening[uid].nation) == (kind, nation)}

    states = _outcomes(result, roster, matched("standing"), matched("fallen"))
    accounts = defaultdict(Counter)
    previous = {}
    events = []
    unmatched = set()
    for uid, path, debit, left, temporary, round_no in trace["payments"]:
        unit = opening.get(uid)
        if unit is None or not unit.commander:
            unmatched.add(uid)
            continue
        if not (0 <= path < 8 and 0 < debit <= 127 and 0 <= left <= 127 and type(temporary) is bool):
            raise ValueError("回放宝石记录超出可识别范围")
        key = uid, path, temporary
        letter = PATH_LETTERS[path]
        expected = previous.get(key, None if temporary else unit.gems[letter])
        if expected is not None and left + debit != expected:
            raise ValueError(f"#{uid} 的 {letter} 宝石余额与开战快照或前一次扣除不符，未采用此次采集")
        previous[key] = left
        accounts[unit.nation, temporary][letter] += debit
        events.append(dict(uid=uid, name=roster[uid]["name"], nation=unit.nation,
                           status=states.get(uid, "unknown"),
                           round=round_no, path=letter, amount=debit, temporary=temporary, left=left))
    result.update(events=events, unmatched=sorted(unmatched), totals={
        nation: dict(carried=dict(accounts[nation, False]), temporary=dict(accounts[nation, True]))
        for nation in sorted({u.nation for u in opening.values()})})
    return result
