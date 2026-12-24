"""Collect verified journals from isolated offline replays, one viewer at a time."""
from __future__ import annotations

import gzip
import os
from contextlib import contextmanager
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
        if len(matches) > 1:
            raise ValueError("回放中存在重复的战报")
        if len(matches) == 1:
            nation = research.file_nation(raw)
            if nation in reports:
                raise ValueError("回放中存在重复的国家视角")
            reports[nation] = matches[0]
            counts[nation] = len(trn_parse.vcr_ranges(raw))
    if not battlelog.matching_reports(reports, attacker, defender):
        raise ValueError("未找到双方一致的原场战报")
    # Prefer the player unless the other side has fewer reports to navigate.
    return min((n for n in (row["player"], row["enemy"]) if n in reports), key=counts.get)


def isolate_turn(save, nation):
    """Only the disposable viewer sees a single-player perspective.

    With both turn files visible, Return can select the other nation even
    after setting lastnation. Keep the host and other turns outside its save.
    """
    aside = save.parent.parent / "unused"
    aside.mkdir()
    (save / "ftherlnd").rename(aside / "ftherlnd")
    for turn in list(save.glob("*.trn")):
        if research.file_nation(turn.read_bytes()) != nation:
            turn.rename(aside / turn.name)
            orders = turn.with_suffix(".2h")
            if orders.is_file():
                orders.rename(aside / orders.name)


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


@contextmanager
def _viewer_input(password):
    """Pass a single user-supplied entry to LLDB, never via argv, files or env."""
    if not password:
        yield {}, {}
        return
    if not isinstance(password, str) or not 1 <= len(password) <= 64 or not all(" " <= c <= "~" for c in password):
        raise ValueError("自动输入仅支持 1–64 个可打印的英文字符，请留空并在游戏窗口中输入")
    reader, writer = os.pipe()
    try:
        with os.fdopen(writer, "wb") as stream:
            stream.write(password.encode("ascii"))
        yield {"input_fd": reader}, {"pass_fds": (reader,)}
    finally:
        os.close(reader)


def play(provider, engine, viewer, run, game, province, timeout=900, *, auto=None, password=""):
    host = platforms.current()
    options = host.launch_options(engine, run, viewer, viewer=True)
    if auto:
        stages = ("正在选择国家…", "正在打开战报…", f"正在播放第 {province} 省战报…", "正在快进…")
        step = log_size = 0
        step_deadline = time.monotonic() + 60
        emit(message=stages[step])
    else:
        emit(message=f"按回车选择预选国家，按 V 播放第 {province} 省战报，再按 T 快进至结束。")
    log = host.engine_log(run)
    deadline = time.monotonic() + timeout
    with (run / "launch.log").open("wb") as stream:
        with _viewer_input(password if auto else "") as (controls, pipes):
            command = (provider.auto_replay_command(engine, game, *auto, **controls)
                       if auto else provider.replay_command(engine, game))
            process = subprocess.Popen(command, **options, **pipes, stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=subprocess.STDOUT)
        try:
            while process.poll() is None:
                if auto and (run / "replay.error").exists():
                    raise ValueError((run / "replay.error").read_text(encoding="utf-8"))
                if (run / "combat.error").exists():
                    raise ValueError("未能读取完整战斗，请只播放指定战报一次")
                if (run / "combat.table").is_file():
                    emit(message="战斗已结束，正在核对回放。")
                    wait_for_aftermath(process, log)
                    break
                if auto:
                    while step + 1 < len(stages) and (run / f"replay.{step + 1}").exists():
                        step += 1
                        step_deadline = time.monotonic() + (120 if step == 1 and (run / "trace.units").exists() else 30)
                        emit(message=stages[step])
                    if step == len(stages) - 1:
                        size = log.stat().st_size
                        if size > log_size:
                            log_size = size
                            step_deadline = time.monotonic() + 60
                        elif time.monotonic() >= step_deadline:
                            raise ValueError("回放进度已停滞，请在详情中手动播放")
                    elif time.monotonic() >= step_deadline:
                        raise ValueError("自动播放未就绪，请检查调试授权或在详情中手动播放")
                if time.monotonic() >= deadline:
                    raise ValueError("等待回放超时，请在详情中重试")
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


def selection(output, request):
    """A list always means automatic playback. Keep the single manual API."""
    games = request.get("games", [request.get("game")])
    if (("game" in request and "games" in request) or not isinstance(games, list)
            or not 1 <= len(games) <= 500 or not all(isinstance(g, str) for g in games)
            or len(set(games)) != len(games)):
        raise ValueError("请选择 1–500 场不同的战斗")
    job, data, _, rows = chronicle.manifest(output, request["entry"])
    by_game = {r["game"]: r for r in rows}
    if len(by_game) != len(rows) or any(g not in by_game or by_game[g]["mode"] != "auto"
                                       or not by_game[g].get("seed") for g in games):
        raise ValueError("请选择同一档案中已完成自动结算的场次")
    return job, data, [by_game[g] for g in games]


def recapture(output, request):
    job, data, rows = selection(output, request)
    automatic = "games" in request
    for position, row in enumerate(rows, 1):
        game = row["game"]
        emit(game=game, position=position, total=len(rows))
        try:
            summary, skipped = collect(job, data, row, request["engine"], automatic)
        except Exception as exc:
            # A bad save must not discard earlier results or stall other games.
            # Worker cancellation raises SystemExit, which bypasses this handler.
            if not automatic:
                raise
            emit(game=game, failed=str(exc) or type(exc).__name__)
        else:
            emit(game=game, combat=summary, skipped=skipped)
            if not automatic:
                return summary


def collect(job, data, row, engine, automatic):
    game = row["game"]
    destination = chronicle.checked(job, "combat_logs", game + ".json.gz")
    if destination.exists():
        return combat_journal.archived_summary(destination, row), True
    provider = platforms.require_capture()
    command = "auto_replay_command" if automatic else "replay_command"
    if not callable(getattr(provider, command, None)):
        raise ValueError("当前环境不支持回放补抓")
    engine = engine_file(engine)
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
        controls = {}
        if automatic:
            isolate_turn(save, nation)
            controls["auto"] = (nation, row["seed"])
        playback = play(provider, engine, viewer, run, game, row["province"], **controls)
        check_playback(original, playback, row, attacker, defender)
        summary, packed = combat_journal.encode(provider.read(run), row, replay=True)
    publish(destination, packed)
    return summary, False
