"""Opt-in local playback of one battle from a selected national turn."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from .. import battle_costs, battle_trace, battlelog, moddata, platforms, research, savecrc, trn_parse
from ..platform_paths import engine_file
from ..turn_sources import source_mods
from . import recapture
from .inspection import map_assets
from .staging import stage_turn_mods


def check(log, report, journal):
    """There is no trusted host log for a normal national turn."""
    expected = (report["province"], report["defender"], report["attacker"], report["seed"])
    plays = [tuple(map(int, fields)) for fields in recapture.PLAY.findall(log)]
    winners = battlelog.WINNER.findall(log)
    if (plays != [expected] or len(winners) != 1 or int(winners[0][0]) != journal.winner
            or journal.province != report["province"]
            or any(len(pattern.findall(log)) != 1 for pattern in recapture.CHECKS)):
        raise ValueError("实际播放场次与所选战报不符，或战斗没有完整结束")


def selection(provider, nation, query, raw, reports, report):
    """Only route to a unique, enumerated replay from this exact player view."""
    controls = {}
    if query.get("auto"):
        if not callable(getattr(provider, "auto_replay_command", None)):
            raise ValueError("此平台暂不支持自动选场，请手动播放")
        if (not 0 < report["seed"] <= 0x7fffffff or
                sum(r["seed"] == report["seed"] for r in reports) != 1 or
                len(reports) != len(trn_parse.vcr_ranges(raw))):
            raise ValueError("无法在当前视角唯一定位战报，请使用手动播放")
        controls["auto"] = (nation, report["seed"])
        if query.get("password"):
            controls["password"] = query["password"]
    return controls


def run(turn, query, engine):
    provider = platforms.require_capture()
    if not engine or not hasattr(provider, "replay_command"):
        raise ValueError("请在设置中选择已支持的 Mac 版游戏程序")
    exe = engine_file(engine)
    provider.verify(exe)
    primary = turn.read_bytes()
    if hashlib.sha256(primary).hexdigest() != query["turn_hash"]:
        raise ValueError("回合文件已变更，请重读存档")
    source = next((view for view in research.matching_turns(turn, primary)
                   if hashlib.sha256(view[1]).hexdigest() == query["view_hash"]), None)
    if not source or savecrc.fix(source[1]) != source[1]:
        raise ValueError("原战报视角缺失、已变化或校验失败")
    path, raw, nation = source
    fields = ("attacker", "defender", "seed")
    reports = trn_parse.battle_reports(raw, None)
    matches = [r for r in reports if r["province"] == query["province"]
               and all(r[k] == query[k] for k in fields)]
    if len(matches) != 1:
        raise ValueError("无法唯一识别这场回放")
    report = matches[0]
    controls = selection(provider, nation, query, raw, reports, report)
    opening = battle_costs.starting_army(raw, report)
    if not opening:
        raise ValueError("未找到该场的完整开战名单")
    root = path.parent.parent.parent
    mods = source_mods(raw, root, exe)
    moddata.apply([p.name for p in mods], {p.name: [p] for p in mods})
    with tempfile.TemporaryDirectory(prefix="dom6-turn-trace-") as folder:
        viewer = Path(folder)
        game = path.parent.name if not path.parent.name.startswith("-") else "TurnReplay"
        save = viewer / "savedgames" / game
        save.mkdir(parents=True)
        (save / path.name).write_bytes(raw)
        (save / "lastnation").write_bytes(nation.to_bytes(4, "little"))
        for plane in map_assets(path.parent, raw):
            for key in ("map", "image"):
                asset = Path(plane[key])
                shutil.copy2(asset, save / asset.name)
        stage_turn_mods(raw, root, viewer / "mods", exe)
        work = viewer / "run"
        work.mkdir()
        (work / "trace.units").write_text(json.dumps(sorted(opening)), encoding="ascii")
        try:
            log = recapture.play(provider, exe, viewer, work, game, report["province"], timeout=300, **controls)
        except ValueError as exc:
            launch = work / "launch.log"
            if launch.exists() and b"error: process exited with status -1" in launch.read_bytes():
                raise ValueError("LLDB 未能启动本地回放进程，请在路径设置中运行「LLDB 自检」。") from exc
            raise
        journal = provider.read(work)
        check(log, report, journal)
        if not (work / "trace.json").is_file():
            raise ValueError("本次回放没有生成独立的宝石与离场记录")
        trace = json.loads((work / "trace.json").read_text(encoding="ascii"))
        return battle_trace.observations(opening, trace, log.splitlines())
