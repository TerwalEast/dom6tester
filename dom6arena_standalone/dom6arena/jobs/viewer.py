"""Open an archived game in a separate interactive viewer."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from threading import Thread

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


def open_save(job, name, engine=None, *, cleanup=False):
    if engine is None:
        engine = Path(json.loads(load(job / "request.json"))["engine"])
    viewer = Path(tempfile.mkdtemp(prefix="dom6-view-"))
    try:
        run = prepare_viewer(job, name, viewer)
        return launch_viewer(viewer, run, name, engine, cleanup=cleanup)
    except BaseException:
        shutil.rmtree(viewer, ignore_errors=True)
        raise


def turn_loaded(log, name, *, require_menu=True):
    """The initial playturn line precedes the mod check, even for a missing mod."""
    marker = f"playturn: {name}"
    if not require_menu:
        return marker in log
    _, found, rest = log.partition(marker + "\n")
    return bool(found and ("modechange: mode 5, oldmode 4" in rest or "Viewmessages player " in rest))


def launch_viewer(viewer, run, name, engine, *, cleanup=False, local_maps=None):
    host = platforms.current()
    options = host.launch_options(engine, run, viewer, viewer=True)
    if local_maps is not None:
        options["env"]["DOM6_LOCALMAPS"] = str(local_maps)
    with (run / "launch.log").open("wb") as stream:
        process = subprocess.Popen(
            [str(engine), "--window", "--nosteam", "--nocredits",
             "--dbgfile", "-d", name],
            **options,
            stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
        )
    log_path = host.engine_log(run)
    log = ""
    deadline = time.monotonic() + (60 if cleanup else 20)
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise ValueError("游戏启动失败" if cleanup else f"游戏启动失败，详见 {run}")
            if log_path.is_file():
                log = log_path.read_text(encoding="utf-8", errors="replace")
                if turn_loaded(log, name, require_menu=cleanup or local_maps is not None):
                    break
            time.sleep(.3)
        else:
            if cleanup and "ConfirmGameInfoMods" in log and "EnableGameInfoMods" not in log:
                raise ValueError("游戏未通过 Mod 校验，请核对存档对应的 Mod 版本")
            raise ValueError("游戏没有确认载入" if cleanup else f"游戏没有确认载入，详见 {run}")
    except BaseException:
        if (cleanup or local_maps is not None) and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        raise

    if cleanup:
        def reap():
            process.wait()
            shutil.rmtree(viewer, ignore_errors=True)
        Thread(target=reap, daemon=True).start()
    return process


def prepare_turn_viewer(output, key, filename, viewer, engine):
    """Expose just the chosen observer to the game, without a host or other turns."""
    from .. import turn_archive
    from ..turn_sources import paired_orders
    from .inspection import map_assets
    from .staging import stage_turn_mods

    path, data, nation, _ = turn_archive.selected_view(output, key, filename)
    folder = path.parent
    game = folder.name if not folder.name.startswith("-") else "ArchivedTurn"
    save = viewer / "savedgames" / game
    save.mkdir(parents=True)
    (save / path.name).write_bytes(data)
    orders, _ = paired_orders(path, data)
    if orders:
        (save / path.with_suffix(".2h").name).write_bytes(orders)
    (save / "lastnation").write_bytes(nation.to_bytes(4, "little"))
    for plane in map_assets(folder, data):
        for kind in ("map", "image"):
            source = Path(plane[kind])
            shutil.copy2(source, save / source.name)
    stage_turn_mods(data, folder.parent.parent, viewer / "mods", engine)
    run = viewer / "run"
    run.mkdir()
    return run, game


def open_turn(output, key, filename, engine):
    viewer = Path(tempfile.mkdtemp(prefix="dom6-turn-"))
    try:
        run, name = prepare_turn_viewer(output, key, filename, viewer, engine)
        return launch_viewer(viewer, run, name, engine, cleanup=True)
    except BaseException:
        shutil.rmtree(viewer, ignore_errors=True)
        raise
