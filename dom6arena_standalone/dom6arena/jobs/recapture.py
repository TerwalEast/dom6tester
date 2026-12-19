"""Collect one finished battle from its original offline replay."""
from __future__ import annotations

import gzip
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .. import battlelog, chronicle, combat_journal, platforms, research, savecrc, trn_parse
from ..battle_views import read_battle_detail
from ..platform_paths import engine_file
from .files import emit
from .viewer import prepare_viewer


PLAY = re.compile(r"^Playvcr lnr(\d+) def(\d+) att(\d+) incstle\d+ seed(\d+)\b", re.M)
CHECKS = (re.compile(r"initbattle END lnr\d+ \(check=(-?\d+)\)"),
          re.compile(r"Battle Aftermath \(check=(-?\d+)\)"))


def check_playback(original, playback, row, attacker, defender):
    games = [tuple(map(int, fields)) for fields in PLAY.findall(playback)]
    if games != [(row["province"], defender, attacker, row["seed"])]:
        raise ValueError("回放的省份、攻守方或种子不符，或播放了多场战斗")
    if battlelog.WINNER.findall(playback) != battlelog.WINNER.findall(original):
        raise ValueError("回放未结束或胜方与原战报不符")
    for pattern in CHECKS:
        expected = pattern.findall(original)
        if len(expected) != 1 or pattern.findall(playback) != expected:
            raise ValueError("回放与原战斗的校验值不同，请核对游戏版本和 Mod")


def check_turns(save, row, attacker, defender):
    reports = {}
    counts = {}
    for path in sorted(save.glob("*.trn")):
        raw = path.read_bytes()
        if savecrc.fix(raw) != raw or int.from_bytes(raw[14:18], "little") != row["turn"]:
            raise ValueError("回放文件校验失败或回合不一致")
        matches = [r for r in trn_parse.battle_reports(raw, row["province"])
                   if (r["seed"], r["attacker"], r["defender"]) == (row["seed"], attacker, defender)]
        if len(matches) == 1:
            nation = research.file_nation(raw)
            if nation in reports:
                raise ValueError("回放中存在重复的国家视角")
            reports[nation] = matches[0]
            counts[nation] = len(trn_parse.vcr_ranges(raw))
    if set(reports) != {attacker, defender} or any(
            reports[attacker][key] != reports[defender][key]
            for key in ("start", "end", "start_commanders", "end_commanders")):
        raise ValueError("未找到双方一致的原场战报")
    # Prefer the player unless the other side has fewer reports to navigate.
    return min((row["player"], row["enemy"]), key=counts.get)


def wait_for_aftermath(process, log):
    """The table is published just before the game flushes the last checksum."""
    deadline = time.monotonic() + 5
    position = 0
    while process.poll() is None and time.monotonic() < deadline:
        if log.is_file():
            with log.open("rb") as stream:
                stream.seek(position)
                for line in stream:
                    if b"Battle Aftermath (check=" in line:
                        return
                position = max(0, stream.tell() - 64)
        time.sleep(.25)


def play(provider, engine, viewer, run, game, province, timeout=900):
    host = platforms.current()
    command = provider.replay_command(engine, game)
    options = host.launch_options(engine, run, viewer, viewer=True)
    emit(message=f"按回车选择预选国家，按 V 播放第 {province} 省战报，再按 T 快进至结束。")
    log = host.engine_log(run)
    deadline = time.monotonic() + timeout
    with (run / "launch.log").open("wb") as stream:
        process = subprocess.Popen(command, **options, stdin=subprocess.DEVNULL,
                                   stdout=stream, stderr=subprocess.STDOUT)
        try:
            while process.poll() is None:
                if (run / "combat.error").exists():
                    raise ValueError("未能读取完整战斗，请只播放指定战报一次")
                if (run / "combat.table").is_file():
                    emit(message="战斗已结束，正在核对回放。")
                    wait_for_aftermath(process, log)
                    break
                if time.monotonic() >= deadline:
                    raise ValueError("等待回放超时，请重新补抓并按 T 快进")
                time.sleep(.4)
        finally:
            if process.poll() is None:
                host.stop(process, group=True)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if cleanup := getattr(provider, "close_replay", None):
                cleanup(run, command)
    if not log.is_file() or not (run / "combat.table").is_file():
        raise ValueError("未采集到完整战斗，请检查调试授权并播放至结束")
    return log.read_text(encoding="utf-8", errors="replace")


def publish(destination, data):
    """Make a complete file visible once, without rewriting the batch manifest."""
    destination.parent.mkdir(exist_ok=True)
    f = tempfile.NamedTemporaryFile(dir=destination.parent, delete=False)
    temp = Path(f.name)
    try:
        with f:
            f.write(data)
        destination.hardlink_to(temp)
    finally:
        temp.unlink(missing_ok=True)


def recapture(output, request):
    job, data, _, rows = chronicle.manifest(output, request["entry"])
    game = request["game"]
    row = next((r for r in rows if r["game"] == game), None)
    if not row or row["mode"] != "auto" or not row.get("seed"):
        raise ValueError("请选择已完成自动结算的场次")
    destination = chronicle.checked(job, "combat_logs", game + ".json.gz")
    if destination.exists():
        return combat_journal.archived_summary(destination, row)
    provider = platforms.require_capture()
    if not callable(getattr(provider, "replay_command", None)):
        raise ValueError("当前环境不支持回放补抓")
    engine = engine_file(request["engine"])
    attacker = row[data["settings"]["attacker"]]
    defender = row["enemy"] if attacker == row["player"] else row["player"]
    detail = read_battle_detail(chronicle.checked(job, "battle_details", game + ".json.gz"))
    if not detail.get("log_matched"):
        raise ValueError("原战报与主机日志不匹配")
    with gzip.open(chronicle.checked(job, "host_logs", game + ".log.gz"), "rt", encoding="utf-8") as f:
        original = f.read()
    original = combat_journal.replay_block(original, row).text
    combat_journal.check_host(original, row, attacker, defender)
    emit(message="正在准备原场回放…")
    with tempfile.TemporaryDirectory(prefix="dom6-replay-") as folder:
        viewer = Path(folder)
        run = prepare_viewer(job, game, viewer)
        save = viewer / "savedgames" / game
        nation = check_turns(save, row, attacker, defender)
        (save / "lastnation").write_bytes(nation.to_bytes(4, "little"))
        playback = play(provider, engine, viewer, run, game, row["province"])
        check_playback(original, playback, row, attacker, defender)
        summary, packed = combat_journal.encode(provider.read(run), row, replay=True)
    publish(destination, packed)
    return summary
