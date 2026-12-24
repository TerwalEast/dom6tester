"""Identify host battles by sides, province and replay seed."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Iterator

REPLAY_CREATED = re.compile(r"^\s*createvcr to(\d+) lnr(\d+) .*?\bdef(\d+) att(\d+) .*?\bseed(\d+)\b", re.M)
BATTLE_STARTED = re.compile(r"^\s*(\d+) vs (\d+) in lnr (\d+) \(castlemode (\d+)\)", re.M)
WINNER = re.compile(r"battle winner (\d+), afterbatticks (\d+)")
VCR_SEED = re.compile(r"^\s*createvcr .*?\bseed(\d+)\b", re.M)


def player_views(attacker, defender):
    """Only participating player nations receive a .trn for this battle."""
    return {attacker, defender} - {0}


def matching_reports(reports, attacker, defender):
    if not reports or set(reports) != player_views(attacker, defender):
        return False
    first = next(iter(reports.values()))
    return all(first[k] == report[k] for report in reports.values() if report is not first
               for k in ("seed", "start", "end", "start_commanders", "end_commanders"))


@dataclass(frozen=True)
class Battle:
    attacker: int
    defender: int
    province: int
    winner: int | None
    offset: int
    text: str

    def has_replay(self, seed: int) -> bool:
        return self.winner is not None and seed in map(int, VCR_SEED.findall(self.text))


def battles(log: str) -> Iterator[Battle]:
    starts = list(BATTLE_STARTED.finditer(log))
    for i, start in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(log)
        block = log[start.start():end]
        winner = WINNER.search(block)
        attacker, defender, province, _ = map(int, start.groups())
        yield Battle(attacker, defender, province, int(winner[1]) if winner else None,
                     start.start(), block)


def outcome(log: str, attacker: int, defender: int, province: int) -> int:
    matches = [b.winner for b in battles(log)
               if (b.attacker, b.defender, b.province) == (attacker, defender, province)]
    if len(matches) != 1 or matches[0] not in (attacker, defender):
        raise ValueError("结算结果中缺少指定双方的唯一战报")
    return matches[0]
