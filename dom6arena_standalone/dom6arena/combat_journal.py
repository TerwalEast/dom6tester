"""Validate a native capture against the participating players' replays and publish the portable journal."""
from __future__ import annotations

from contextlib import suppress
import gzip
import json
from pathlib import Path

from . import battlelog
from .platforms import Capture

MAX_ROWS = 50_000


def check_host(log, result, attacker, defender):
    starts = list(battlelog.BATTLE_STARTED.finditer(log))
    if len(starts) != 1 or tuple(map(int, starts[0].groups()[:3])) != (attacker, defender, result["province"]):
        raise ValueError("无法将详细日志唯一对应到本场战斗")
    views = [tuple(map(int, fields)) for fields in battlelog.REPLAY_CREATED.findall(log)]
    expected = [(side, result["province"], defender, attacker, result["seed"])
                for side in battlelog.player_views(attacker, defender)]
    if sorted(views) != sorted(expected):
        raise ValueError("详细日志与回放的种子、胜方或省份不一致")


def replay_block(log, result):
    """A replay is one battle even when a province elsewhere was also attacked."""
    matches = [b for b in battlelog.battles(log)
               if b.province == result["province"] and b.has_replay(result["seed"])]
    if len(matches) != 1 or matches[0].winner != result["winner"]:
        raise ValueError("原战斗的种子、省份或胜方与主机日志不符")
    return matches[0]


def encode(battle, result, *, replay=False):
    if battle.winner != result["winner"] or battle.province != result["province"]:
        raise ValueError("详细日志与战报中的胜方或省份不一致")
    rows = battle.rows
    if not 0 < len(rows) <= MAX_ROWS:
        raise ValueError("详细战斗记录数量无效")
    levels = [0] * 4
    for a, b, level, flag, text in rows:
        if (type(a) is not int or type(b) is not int or type(level) is not int
                or not 1 <= level <= 4 or flag not in (0, 1) or not isinstance(text, str) or not text):
            raise ValueError("详细战斗记录行格式无效")
        levels[level - 1] += 1
    summary = dict(province=battle.province, winner=battle.winner, round=battle.round,
                   ticks=battle.ticks, count=len(rows), seed=result["seed"],
                   truncated=battle.truncated, levels=levels)
    if replay:
        summary["replay"] = True
    payload = {"format": 1, "engine": battle.engine, **summary, "rows": rows}
    packed = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    return summary, gzip.compress(packed, compresslevel=3)


def archived_summary(path, result):
    """Read only the fixed header of a journal added after the batch closed."""
    with gzip.open(path, "rb") as file:
        header, sep, _ = file.read(2048).partition(b',"rows":')
    if not sep:
        raise ValueError("详细战斗日志头部缺失")
    data = json.loads(header + b"}")
    if data.pop("format") != 1 or any(data[k] != result[k] for k in ("province", "seed", "winner")):
        raise ValueError("详细战斗日志与场次不符")
    data.pop("engine", None)
    return data


def finish(provider: Capture, run: Path, destination: Path, log: str,
           result: dict, attacker: int, defender: int) -> dict:
    """An absent or ambiguous journal must not replace the normal host result."""
    temp = destination.with_suffix(".tmp")
    try:
        battle = provider.read(run)
        check_host(log, result, attacker, defender)
        summary, packed = encode(battle, result)
        temp.write_bytes(packed)
        temp.replace(destination)
        return summary
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"详细战斗日志未保存：{exc}", flush=True)
        return {"error": str(exc)}
    finally:
        with suppress(OSError):
            temp.unlink(missing_ok=True)
