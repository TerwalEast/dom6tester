"""Read-only program assets and the active worker's isolated engine paths."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from . import platform_paths, platforms
from .portable_paths import filename

RESOURCES_DIR = platform_paths.PROJECT / "resources"
DATA_DIR = platform_paths.PROJECT / "data"


@dataclass(frozen=True)
class EngineRun:
    """One isolated desktop run. No links or writes in the installation."""
    engine: Path
    cwd: Path
    data: Path
    output: Path


_active: ContextVar[EngineRun | None] = ContextVar("engine_run", default=None)


@contextmanager
def isolated_run(run: EngineRun):
    token = _active.set(run)
    try:
        yield
    finally:
        _active.reset(token)


def active() -> EngineRun:
    run = _active.get()
    if run is None:
        raise RuntimeError("游戏操作需要独立的测试目录")
    return run


def executable() -> Path:
    return active().engine


def launch_options() -> dict:
    run = active()
    return platforms.current().launch_options(run.engine, run.cwd, run.data)


def saved_games_dir() -> Path:
    return active().data / "savedgames"


def maps_dir() -> Path:
    return active().data / "maps"


def save_dir(game: str) -> Path:
    return saved_games_dir() / filename(game)


def log_path() -> Path:
    return platforms.current().engine_log(active().cwd)


def ensure_output_dir() -> Path:
    output = active().output
    output.mkdir(parents=True, exist_ok=True)
    return output


def mods_dir() -> Path:
    return active().data / "mods"


def mod_flags(mods: list[str] | None) -> list[str]:
    """CLI arguments that enable ``mods`` (``dir/file.dm`` entries), else --nomods."""
    if not mods:
        return ["--nomods"]
    flags: list[str] = []
    for mod in mods:
        flags += ["-M", mod]
    return flags
