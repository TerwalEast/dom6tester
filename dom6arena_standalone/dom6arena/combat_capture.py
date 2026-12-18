"""Opt-in, per-host detailed combat journal for the verified Mac game build."""
from __future__ import annotations

from contextlib import suppress
import gzip
import hashlib
import json
from pathlib import Path
import re
import sys

from . import battlelog, combat_probe

ENGINE_SHA256 = "7e3dc21f0abab850f6be43f30d6afdc2b8c88bcd5bd56d15f740e1b89354cb69"
DEBUGGER = Path("/usr/bin/lldb")
PROBE = Path(combat_probe.__file__).resolve()
VCR = re.compile(r"^\s*createvcr to(\d+) lnr(\d+) .*?\bdef(\d+) att(\d+) .*?\bseed(\d+)\b", re.M)


def verify(engine):
    if sys.platform != "darwin" or not DEBUGGER.is_file():
        raise ValueError("详细战斗日志需要 Mac 版游戏与 Xcode 命令行工具中的 LLDB")
    digest = hashlib.sha256()
    with Path(engine).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != ENGINE_SHA256:
        raise ValueError("详细战斗日志只支持已验证的 Mac 版 6.40，请关闭采集或切换游戏程序")


def host_command(args):
    verify(args[0])
    if len(args) < 3 or args[1] != "-g" or "--nosteam" not in args:
        raise ValueError("只支持本地测试局的回合结算")
    return [str(DEBUGGER), "--no-lldbinit", "-b",
            "-O", "settings set target.preload-symbols false",
            "-O", "settings set symbols.enable-external-lookup false",
            "-o", "settings set target.disable-aslr false",
            "-o", "command script import " + json.dumps(str(PROBE), ensure_ascii=False),
            "-o", "script combat_probe.arm(lldb.debugger.GetSelectedTarget())",
            "-o", "process launch", "--", *args]


def decode_table(data, count):
    if (type(count) is not int or not 0 < count <= combat_probe.CAPACITY
            or len(data) != count * combat_probe.ROW.size):
        raise ValueError("战斗记录表长度不匹配")
    rows = []
    for a, b, level, flag, text in combat_probe.ROW.iter_unpack(data):
        line, end, _ = text.partition(b"\0")
        if level not in (1, 2, 3, 4) or flag not in (0, 1) or not end or not line:
            raise ValueError(f"战斗记录格式异常，序号 {len(rows)}")
        rows.append([a, b, level, flag, line.decode("utf-8", "replace")])
    return rows


def finish(run, destination, log, result, attacker, defender):
    """Pair the captured table with the verified two-sided turn result.

    Ambiguous or absent captures never replace the normal host analysis.
    """
    table = run / "combat.table"
    temp = destination.with_suffix(".tmp")
    try:
        if (run / "combat.error").exists() or not table.is_file():
            raise ValueError("未能完整读取战斗记录表，请检查 LLDB 授权及试跑日志")
        with table.open("rb") as stream:
            meta = json.loads(stream.readline(1024))
            data = stream.read(combat_probe.CAPACITY * combat_probe.ROW.size + 1)
        starts = list(battlelog.BATTLE_STARTED.finditer(log))
        if len(starts) != 1 or tuple(map(int, starts[0].groups()[:3])) != (attacker, defender, result["province"]):
            raise ValueError("无法将详细日志唯一对应到本场战斗")
        views = [tuple(map(int, fields)) for fields in VCR.findall(log)]
        expected = [(side, result["province"], defender, attacker, result["seed"])
                    for side in (attacker, defender)]
        if (sorted(views) != sorted(expected) or meta["winner"] != result["winner"]
                or meta["province"] != result["province"]):
            raise ValueError("详细日志与回放的种子、胜方或省份不一致")
        rows = decode_table(data, meta["count"])
        summary = {**meta, "seed": result["seed"], "truncated": (run / "combat.overflow").exists(),
                   "levels": [sum(row[2] == lv for row in rows) for lv in range(1, 5)]}
        payload = {"format": 1, "engine": ENGINE_SHA256, **summary, "rows": rows}
        packed = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        temp.write_bytes(gzip.compress(packed, compresslevel=3))
        temp.replace(destination)
        return summary
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"详细战斗日志未保存：{exc}", flush=True)
        return {"error": str(exc)}
    finally:
        for path in (table, temp):
            with suppress(OSError):
                path.unlink(missing_ok=True)
