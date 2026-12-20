"""Opt-in, per-host detailed combat journal for the verified Mac game build."""
from __future__ import annotations

from contextlib import suppress
import hashlib
import json
import os
import signal
import subprocess
import time
from pathlib import Path
import sys

from .base import CapturedBattle
from . import combat_probe

ENGINE_SHA256 = "7e3dc21f0abab850f6be43f30d6afdc2b8c88bcd5bd56d15f740e1b89354cb69"
DEBUGGER = Path("/usr/bin/lldb")
PROBE = Path(combat_probe.__file__).resolve()


def available():
    return sys.platform == "darwin" and DEBUGGER.is_file()


def verify(engine):
    if not available():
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
    return _launch(args)


def replay_command(engine, game):
    """Use the game's playback window, never the host or its sample VCR test."""
    return _viewer(engine, game)


def auto_replay_command(engine, game, nation, seed):
    return _viewer(engine, game, (int(nation), int(seed)))


def _viewer(engine, game, controls=None):
    verify(engine)
    return _launch([str(engine), "--nosteam", "--window", "--res", "1120", "760",
                    "--nosound", "--nocredits", "--nofade", "--dbgfile", "-d", "-d", "--vcrdebug", game],
                   viewer=True, controls=controls)


def close_replay(run, command):
    """LLDB can detach on SIGTERM. Only close its verified, private viewer."""
    marker = run / "viewer.pid"
    if not marker.is_file():
        return
    pid = int(marker.read_text(encoding="ascii"))
    if pid <= 1:
        return
    expected = " ".join(command[command.index("--") + 1:])

    def same_viewer():
        ps = subprocess.run(["/bin/ps", "-ww", "-p", str(pid), "-o", "command="],
                            capture_output=True, text=True, timeout=3)
        return ps.returncode == 0 and ps.stdout.strip() == expected

    try:
        if same_viewer():
            os.kill(pid, signal.SIGTERM)
            for _ in range(20):
                time.sleep(.1)
                if not same_viewer():
                    return
            # This private viewer may still be stopped by the debugger.
            if same_viewer():
                os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _launch(args, *, viewer=False, controls=None):
    launch = ["-o", "process launch"]
    if viewer:
        # macOS gives the inferior a process group separate from LLDB.
        launch = ["-o", "process launch --stop-at-entry",
                  "-o", "script combat_probe.viewer_pid(lldb.debugger.GetSelectedTarget())"]
        if controls:
            module = json.dumps(str(PROBE.with_name("replay_controls.py")), ensure_ascii=False)
            nation, seed = controls
            launch += ["-o", "command script import " + module,
                       "-o", f"script replay_controls.arm(lldb.debugger.GetSelectedTarget(), {nation}, {seed})"]
        launch += ["-o", "continue"]
    return [str(DEBUGGER), "--no-lldbinit", "-b",
            "-O", "settings set target.preload-symbols false",
            "-O", "settings set symbols.enable-external-lookup false",
            "-o", "settings set target.disable-aslr false",
            "-o", "command script import " + json.dumps(str(PROBE), ensure_ascii=False),
            "-o", "script combat_probe.arm(lldb.debugger.GetSelectedTarget())",
            *launch, "--", *args]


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


def read(run: Path) -> CapturedBattle:
    table = run / "combat.table"
    try:
        if (run / "combat.error").exists() or not table.is_file():
            raise ValueError("未能完整读取战斗记录表，请检查 LLDB 授权及试跑日志")
        with table.open("rb") as stream:
            meta = json.loads(stream.readline(1024))
            data = stream.read(combat_probe.CAPACITY * combat_probe.ROW.size + 1)
        rows = decode_table(data, meta["count"])
        return CapturedBattle(ENGINE_SHA256, meta["province"], meta["winner"], meta["round"],
                              meta["ticks"], rows, (run / "combat.overflow").exists())
    finally:
        with suppress(OSError):
            table.unlink(missing_ok=True)
