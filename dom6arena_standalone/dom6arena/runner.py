"""Run an unattended engine command inside the current trial."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

from . import config, platforms

GAME_OVER = "Game Over!"


class RunnerError(RuntimeError):
    pass


def run_engine(args: list[str], timeout: float) -> str:
    """Run one unattended engine command and read only its own log."""
    config.log_path().unlink(missing_ok=True)
    # Keep the task's process group. The host progressively rewrites
    # ftherlnd, so never stop it merely because the mtime changed.
    process = subprocess.Popen(args, **config.launch_options())
    try:
        process.wait(timeout=timeout)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
    return _read_log()


def _read_log(settle: float = 0.4) -> str:
    path = config.log_path()
    if not path.exists():
        return ""
    size = -1
    text = ""
    for _ in range(10):
        text = path.read_text(encoding="utf-8", errors="replace")
        if len(text) == size:
            break
        size = len(text)
        time.sleep(settle / 4)
    return text


def _ftherlnd(game: str) -> Path:
    return config.save_dir(game) / "ftherlnd"


def host_turn(game: str, timeout: float = 180.0,
              mods: list[str] | None = None, *, capture: platforms.Capture | None = None) -> tuple[str, bool]:
    """Host one turn of ``game``; returns (log text, game_over)."""
    ftherlnd = _ftherlnd(game)
    if not ftherlnd.exists():
        raise RunnerError(f"{game}: no ftherlnd in {config.save_dir(game)}")
    before = ftherlnd.stat().st_mtime_ns

    args = [str(config.executable()), "-g", game, "-d", *platforms.current().headless_flags(), "--dumpfights", *config.mod_flags(mods)]
    if capture is not None:
        args = capture.host_command(args)
    try:
        text = run_engine(args, timeout)
    except subprocess.TimeoutExpired:
        if capture is not None:
            raise RunnerError("详细日志结算超时，请检查采集权限和试跑日志") from None
        raise RunnerError(f"{game} 回合结算超时") from None
    advanced = ftherlnd.exists() and ftherlnd.stat().st_mtime_ns != before
    if capture is not None and not advanced and "hostack 1" not in text:
        raise RunnerError("未能在采集过程中完成结算，请检查采集权限和试跑日志")
    return text, (GAME_OVER in text and not advanced)
