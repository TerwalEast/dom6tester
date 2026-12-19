"""Open an archived game in a separate interactive viewer."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from .. import chronicle
from .. import platforms
from .files import load


def prepare_viewer(job, name, viewer):
    mods = chronicle.checked(job, "mods")
    if not mods.is_dir() or any(p.is_symlink() for p in mods.rglob("*")):
        raise ValueError("历史 Mod 目录缺失或包含替身")
    run = viewer / "run"
    run.mkdir()
    chronicle.copy_replay(job, name, viewer)
    shutil.copytree(mods, viewer / "mods")
    return run


def open_save(job, name, engine=None):
    if engine is None:
        engine = Path(json.loads(load(job / "request.json"))["engine"])
    viewer = Path(tempfile.mkdtemp(prefix="dom6-view-"))
    run = prepare_viewer(job, name, viewer)
    host = platforms.current()
    with (run / "launch.log").open("wb") as log:
        process = subprocess.Popen(
            [str(engine), "--window", "--nosteam", "--nocredits",
             "--dbgfile", "-d", name],
            **host.launch_options(engine, run, viewer, viewer=True),
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        )
    log_path = host.engine_log(run)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise ValueError(f"游戏启动失败，详见 {run}")
        if log_path.is_file() and f"playturn: {name}" in log_path.read_text(encoding="utf-8", errors="replace"):
            return
        time.sleep(.3)
    raise ValueError(f"游戏没有确认载入，详见 {run}")
