"""Validate a native capture against both replays and publish the portable journal."""
from __future__ import annotations

from contextlib import suppress
import gzip
import json
from pathlib import Path

from . import battlelog
from .platforms import Capture

MAX_ROWS = 50_000


def finish(provider: Capture, run: Path, destination: Path, log: str,
           result: dict, attacker: int, defender: int) -> dict:
    """An absent or ambiguous journal must not replace the normal host result."""
    temp = destination.with_suffix(".tmp")
    try:
        battle = provider.read(run)
        rows = battle.rows
        if not 0 < len(rows) <= MAX_ROWS:
            raise ValueError("详细战斗记录数量无效")
        levels = [0] * 4
        for a, b, level, flag, text in rows:
            if (type(a) is not int or type(b) is not int or type(level) is not int
                    or not 1 <= level <= 4 or flag not in (0, 1) or not isinstance(text, str) or not text):
                raise ValueError("详细战斗记录行格式无效")
            levels[level - 1] += 1
        starts = list(battlelog.BATTLE_STARTED.finditer(log))
        if len(starts) != 1 or tuple(map(int, starts[0].groups()[:3])) != (attacker, defender, result["province"]):
            raise ValueError("无法将详细日志唯一对应到本场战斗")
        views = [tuple(map(int, fields)) for fields in battlelog.REPLAY_CREATED.findall(log)]
        expected = [(side, result["province"], defender, attacker, result["seed"])
                    for side in (attacker, defender)]
        if (sorted(views) != sorted(expected) or battle.winner != result["winner"]
                or battle.province != result["province"]):
            raise ValueError("详细日志与回放的种子、胜方或省份不一致")
        summary = dict(province=battle.province, winner=battle.winner, round=battle.round,
                       ticks=battle.ticks, count=len(rows), seed=result["seed"],
                       truncated=battle.truncated, levels=levels)
        payload = {"format": 1, "engine": battle.engine, **summary, "rows": rows}
        packed = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        temp.write_bytes(gzip.compress(packed, compresslevel=3))
        temp.replace(destination)
        return summary
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"详细战斗日志未保存：{exc}", flush=True)
        return {"error": str(exc)}
    finally:
        with suppress(OSError):
            temp.unlink(missing_ok=True)
