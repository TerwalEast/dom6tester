"""An editor writes directly into its own plan. The temporary directory holds
only logs, materialized map images and one recoverable pre-edit state."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import tempfile
from threading import Thread

from . import arena_maps, chronicle, plans
from .jobs.files import dump
from .jobs.viewer import launch_viewer

_EDITORS = {}


def _alive(pid):
    if type(pid) is not int or not 0 < pid < 2**31:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        h = k.OpenProcess(0x100000, False, pid)
        if not h:
            return ctypes.get_last_error() == 5
        try:
            return k.WaitForSingleObject(wintypes.HANDLE(h), 0) == 258
        finally:
            k.CloseHandle(wintypes.HANDLE(h))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def active():
    return bool(_EDITORS)


def _finish(folder, session, info):
    data = plans.record(folder)
    save = plans.save_folder(folder, data)
    before = plans.checked(session, "before.zip")
    try:
        if before.is_file() and (not save.is_dir() or plans.fingerprint(save) != info["hash"]):
            before.replace(plans.checked(folder, "undo.zip"))
        plans.update_world(folder, data)
    except (OSError, ValueError) as exc:
        if before.is_file():
            before.replace(plans.checked(folder, "undo.zip"))
        data["world"]["error"] = str(exc)
        dump(folder / "plan.json", data)
    shutil.rmtree(session)


def editing(folder):
    with plans.LOCK:
        if folder in _EDITORS:
            return True
        session = plans.checked(folder, ".edit")
        if not session.is_dir():
            return False
        marker = plans.checked(session, "session.json")
        if not marker.is_file():
            # No game is launched until the session marker exists.
            # Quarantine an interrupted start, never discard unknown files.
            abandoned = Path(tempfile.mkdtemp(dir=folder, prefix=".interrupted-"))
            session.rename(abandoned / "session")
            return False
        info = chronicle.read_json(marker)
        if _alive(info["pid"]):
            return True
        _finish(folder, session, info)
        return False


def start(output, entry, engine):
    folder = plans.directory(output, entry)
    with plans.LOCK:
        plans.require_idle(folder)
        data = plans.record(folder)
        game = data["world"]["game"]
        save = plans.save_folder(folder, data)
        plans.view_files(save)
        session = plans.checked(folder, ".edit")
        session.mkdir()
        try:
            dump(session / "session.json", {"hash":data["world"]["hash"], "pid":os.getpid()})
            key = plans.pack_world(save, session / "before.zip")
            maps = session / "maps"
            plans.copy_files(plans.checked(folder, "maps", game), maps / game)
            arena_maps.expand(maps / game)
            run = session / "run"
            run.mkdir()
            info = {"hash": key, "pid":os.getpid()}
            dump(session / "session.json", info)
            proc = launch_viewer(folder, run, game, engine, local_maps=maps)
        except BaseException:
            _finish(folder, session, {"hash": data["world"].get("hash")})
            raise
        info["pid"] = proc.pid
        _EDITORS[folder] = proc

        def finish():
            proc.wait()
            with plans.LOCK:
                try:
                    _finish(folder, session, info)
                finally:
                    _EDITORS.pop(folder, None)

        try:
            dump(session / "session.json", info)
        finally:
            Thread(target=finish, daemon=True).start()
    return {"editing":True, "id":entry}


def undo(output, entry):
    with plans.LOCK:
        folder = plans.directory(output, entry)
        plans.require_idle(folder)
        data = plans.record(folder)
        live = plans.save_folder(folder, data)
        archive = plans.checked(folder, "undo.zip")
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            fresh = Path(tmp) / "restore"
            plans.unpack_world(archive, fresh)
            if plans.fingerprint(fresh) == data["world"].get("hash") and not data["world"].get("error"):
                raise ValueError("方案已经是编辑前状态")
            old = Path(tmp) / "previous"
            if live.is_dir():
                live.rename(old)
            try:
                fresh.rename(live)
                plans.update_world(folder, data)
            except BaseException:
                if live.exists():
                    live.rename(fresh)
                if old.is_dir():
                    old.rename(live)
                raise
            archive.unlink()
        return plans.overview(folder, data, detail=True)
