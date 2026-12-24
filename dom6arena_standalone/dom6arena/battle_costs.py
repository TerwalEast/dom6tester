"""Per-battle resource accounting from format-641 turn and replay snapshots."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import struct

from . import inspector, recruitment_cost, research, savecrc, trn_parse
from .arena import commander_io, layout

_END = research.VECTOR_END
_NATIONAL_ARMY = b"\x86\x22" + _END


@dataclass(frozen=True)
class Unit:
    nation: int
    kind: int
    location: int
    hp: int
    name: str = ""
    tail: bytes | None = None

    @property
    def commander(self):
        return self.tail is not None

    @property
    def gems(self):
        first = commander_io.T_GEMS
        return Counter({p: v for p, v in zip(commander_io.PATH_LETTERS[:-1],
                                              self.tail[first:first + 9]) if v})

    @property
    def items(self):
        return Counter(i for i in commander_io.items_of(self.tail) if 0 < i <= commander_io.ITEM_MAX_ID)


def _tables(raw, pos, limit, *, replay=False):
    """Read consecutive unit and commander vectors, never search outside their bounds."""
    units = {}
    while pos + trn_parse.TRN_STRIDE <= limit and not raw.startswith(_END, pos):
        uid, = struct.unpack_from("<I", raw, pos)
        kind, hp, location = struct.unpack_from("<Hhh", raw, pos + 32)
        nation, = struct.unpack_from("<H", raw, pos + 64)
        master, = struct.unpack_from("<i", raw, pos + 81)
        # Cleared, randomly generated garrison slots still occur in the
        # replay vector as type 0, owner 0. They carry no army or cost.
        if uid in units or not uid or (not kind and not (replay and nation == 0)):
            return None
        # The rider's price already includes its mount.
        if kind and master <= 0:
            units[uid] = Unit(nation, kind, location, hp)
        pos += trn_parse.TRN_STRIDE
    if not raw.startswith(_END, pos, limit):
        return None
    pos += 4
    while pos + 4 <= limit and not raw.startswith(_END, pos):
        end = raw.find(bytes([layout.XOR]), pos + 4, min(pos + 132, limit))
        if end < 0 or end + 1 + commander_io.COM_BODY > limit:
            return None
        uid, = struct.unpack_from("<I", raw, end + 1)
        if uid in units:
            u = units[uid]
            if u.commander:
                return None
            tail = raw[end + 25:end + 1 + commander_io.COM_BODY]
            name = trn_parse._dec(raw, pos + 4, end)
            units[uid] = Unit(u.nation, u.kind, u.location, u.hp, name, tail)
        pos = end + 1 + commander_io.COM_BODY
    if raw.startswith(_END + bytes(4) + b"\x02\x31", pos, limit) or raw.startswith(_END * 2, pos, limit):
        return units
    return None


def _army(raw, marker, start, stop):
    pos = raw.find(marker, start, stop)
    while pos >= 0:
        units = _tables(raw, pos + len(marker), stop, replay=marker == trn_parse.REPLAY_ARMY)
        if units is not None:
            return units
        pos = raw.find(marker, pos + 1, stop)
    return None


def current_army(raw):
    stop = raw.find(trn_parse.VCR_MAGIC)
    return _army(raw, _NATIONAL_ARMY, 0, stop if stop >= 0 else len(raw))


def starting_army(raw, report):
    return _army(raw, trn_parse.REPLAY_ARMY, report["vcr"], report["bcd"])


def _items(missing, pickups, unknown, item_names):
    """Reconcile copies by item ID across all friendly participants."""
    rows = []
    for i, holders in missing.items():
        name = item_names.get(i) or inspector.items().get(i, ("", ""))[0] or f"物品 #{i}"
        count = len(holders)
        recovered = min(count, len(pickups[i]))
        pending = count - recovered if unknown else 0
        rows.append(dict(id=i, name=name, dropped=count, recovered=recovered,
                         holders=holders, recipients=pickups[i],
                         lost=count - recovered - pending, pending=pending))
    return sorted(rows, key=lambda row: (-row["lost"], -row["pending"], row["name"]))


def _state(uid, unit, post, next_start):
    """A subsequent participation supersedes the final national roster."""
    if uid in next_start:
        state, other = "next", next_start[uid]
    elif post is None:
        return "unseen", None
    else:
        state, other = "final", post.get(uid)
        if other is None or (other.hp <= 0 and other.location <= 0):
            return "dead", None
        if other.hp <= 0 or other.location <= 0:
            return "unknown", None
    # Reused IDs and changed forms must not become a spurious gem balance.
    if (other.nation, other.kind, other.commander, other.name) != (
            unit.nation, unit.kind, unit.commander, unit.name):
        return "unknown", None
    return state, other


def account(report, nation, opening, post, *, next_start=None, retreats=(), item_names=None):
    """Reconcile BCD totals with identities. Only pass the side's own national table."""
    next_start = next_start or {}
    rows = recruitment_cost.casualties(report, nation)
    groups = defaultdict(dict)
    for uid, unit in (opening or {}).items():
        if unit.nation == nation:
            groups[unit.kind, unit.commander][uid] = unit
    spent, fallen = Counter(), Counter()
    missing, pickups = defaultdict(list), defaultdict(list)
    commanders, incomplete = [], set()
    unresolved = unspecified = bad_items = 0
    # A gap in survivor loadouts could conceal a friendly pickup.
    uncertain_pickups = False
    for row in rows:
        group = groups[row["type"], row["commander"]]
        aligned = len(group) == row["before"] and 0 <= row["after"] <= row["before"]
        states = {uid: _state(uid, u, post, next_start) for uid, u in group.items()}
        living = sum(after is not None for _, after in states.values())
        # With only an observer's replay we can identify the dead if every
        # reported survivor is already accounted for by a later engagement.
        statuses = {state for state, _ in states.values()}
        verified = (aligned and living <= row["after"] and "unknown" not in statuses
                    and ("unseen" not in statuses or living == row["after"]))
        extra = row["after"] - living if verified else 0
        if not verified and row["before"]:
            incomplete.add("roster")
        if not aligned or living > row["after"]:
            incomplete.add("alignment")
        row.update(battle_lost=row["lost"], additional=extra, reported_after=row["after"],
                   verified=verified, retreat_ids=[], lost_ids=[], escaped_ids=[], present_ids=[])
        if extra:
            row["lost"] += extra
            row["after"] -= extra
            if row["unit_gold"] is not None:
                row["gold_loss"] = row["lost"] * row["unit_gold"]
        if not aligned:
            if row["commander"]:
                unspecified += row["before"]
                uncertain_pickups |= bool(row["after"])
            continue
        for uid, unit in group.items():
            state, after = states[uid]
            if state == "unseen":
                state = "dead" if verified else "unknown"
            if living > row["reported_after"] or (state == "dead" and not verified and row["reported_after"]):
                state, after = "unknown", None
            if state == "dead":
                row["lost_ids"].append(uid)
                if uid in retreats:
                    row["retreat_ids"].append(uid)
            if state == "final":
                if after.location == report["province"]:
                    row["present_ids"].append(uid)
                else:
                    row["escaped_ids"].append(uid)
            if not unit.commander:
                continue
            before = unit.gems
            dead = state == "dead"
            known = dead or after is not None
            delta = None
            if known:
                delta = before if dead else before - after.gems
                (fallen if dead else spent).update(delta)
                # An unrecognised equipment slot does not invalidate gem
                # fields in a structurally complete commander vector.
                valid = commander_io.com_tail_ok(unit.tail) and (
                    dead or commander_io.com_tail_ok(after.tail))
                if not valid:
                    bad_items += 1
                    uncertain_pickups = True
                carried = Counter() if dead else after.items
                for item in (unit.items - carried).elements():
                    missing[item].append(uid)
                if valid:
                    for item in (carried - unit.items).elements():
                        pickups[item].append(uid)
            else:
                unresolved += 1
                uncertain_pickups = True
            commanders.append(dict(uid=uid, name=unit.name, type=row["name"],
                state=("retreat_loss" if uid in row["retreat_ids"] else
                       "post_loss" if dead and not row["battle_lost"] else state),
                before=dict(before), after=dict(after.gems) if known and not dead else None,
                loss=dict(delta) if known else None,
                location=after.location if state == "final" else None))
    omitted = groups.keys() - {(r["type"], r["commander"]) for r in rows}
    if opening is None or omitted:
        incomplete.add("alignment")
        unspecified += sum(len(groups[key]) for key in omitted if key[1])
        uncertain_pickups |= any(key[1] for key in omitted)
    if unresolved or unspecified:
        incomplete.add("gems")
    if unresolved or unspecified or bad_items:
        incomplete.add("gear")
    if post is None and "roster" in incomplete:
        incomplete.add("no_post")
    items = _items(missing, pickups, uncertain_pickups, item_names or {})
    return dict(nation=nation, rows=rows, gold=sum(row["gold_loss"] or 0 for row in rows),
                unpriced=sum(max(0, row["lost"]) for row in rows if row["unit_gold"] is None),
                additional=sum(row["additional"] for row in rows),
                retreat_ids=sorted(uid for row in rows for uid in row["retreat_ids"]),
                spent=dict(spent), fallen=dict(fallen), gems=dict(spent + fallen),
                items=items, commanders=commanders, unresolved=unresolved + unspecified, bad_items=bad_items,
                incomplete=sorted(incomplete))


def retreat_deaths(analysis):
    """Only a positive log identification can establish the cause of a loss."""
    return {u["uid"] for u in analysis.get("participants", ())
            if u["starting"] and u["death"] and (u["death"]["cause"] == "retreat_loss"
            or (u.get("escaped") and u["death"].get("after")))}


def turn_costs(views, item_names=None):
    """Merge matching national views and stop each UID at its next engagement."""
    battles = {}
    for _, raw, owner in views:
        reports = trn_parse.battle_reports(raw, None)
        if not reports:
            continue
        post = current_army(raw) if savecrc.fix(raw) == raw else None
        following = defaultdict(dict)
        indexed = []
        view_hash = hashlib.sha256(raw).hexdigest()
        for report in reports:
            key = tuple(report[k] for k in ("province", "attacker", "defender", "seed"))
            battle = battles.setdefault(key, dict(province=key[0], attacker=key[1],
                                                   defender=key[2], seed=key[3], view_hash=view_hash,
                                                   view_nation=owner, sides={}))
            indexed.append((report, battle))
        for report, battle in reversed(indexed):
            opening = starting_army(raw, report)
            for nation in report["start"]:
                if not report["start"][nation]:
                    continue
                if nation == owner or nation not in battle["sides"]:
                    battle["sides"][nation] = account(
                        report, nation, opening, post if nation == owner else None,
                        next_start=following[nation], item_names=item_names)
                # Never bridge a missing intermediate replay with a final balance.
                if opening is None:
                    following[nation].clear()
                    if nation == owner:
                        post = None
                else:
                    following[nation].update((uid, u) for uid, u in opening.items() if u.nation == nation)
    return [b for b in battles.values() if b["sides"]]
