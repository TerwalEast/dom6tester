"""The boundary between a local host and portable job logic."""
from __future__ import annotations

from dataclasses import dataclass
import importlib.util
import os
from pathlib import Path
import signal
import sys
from typing import Protocol
import webbrowser


@dataclass(frozen=True)
class CapturedBattle:
    engine: str
    province: int
    winner: int
    round: int
    ticks: int
    rows: list[list]
    truncated: bool = False


class Capture(Protocol):
    """Optional detailed journal collected during a single unattended host."""
    def verify(self, engine: Path | str) -> None: ...
    def host_command(self, args: list[str]) -> list[str]: ...
    def read(self, run: Path) -> CapturedBattle: ...


def _worker_exit(_signum, _frame):
    # Unwind the engine launcher's finally block on a worker timeout.
    raise SystemExit(1)


class Host:
    """Default desktop integration for a POSIX Steam install."""
    executable = "dom6_amd64"
    engine_filter = None
    text_options = ()
    capture_hint = ""

    def capture(self) -> Capture | None:
        return None

    def user_data(self) -> Path:
        return Path.home() / ".dominions6"

    def steam_roots(self) -> list[Path]:
        return [Path.home() / ".local/share/Steam", Path.home() / ".steam/steam"]

    def resolve_engine(self, path: Path) -> Path:
        return path / self.executable if path.is_dir() else path

    def executable_file(self, path: Path) -> bool:
        return os.access(path, os.X_OK)

    def assets(self, engine: Path) -> Path:
        return engine.parent / "data"

    def engine_environment(self, data: Path, engine: Path) -> dict[str, str]:
        return {**os.environ, "DOM6_APPDATA": str(data), "DOM6_CONF": str(data),
                "DOM6_SAVE": str(data / "savedgames"), "DOM6_LOCALMAPS": str(data / "maps"),
                "DOM6_MODS": str(data / "mods"), "DOM6_DATA": str(self.assets(engine))}

    def launch_options(self, engine: Path, cwd: Path, data: Path, *, viewer: bool = False) -> dict:
        options = {"cwd": str(cwd), "env": self.engine_environment(data, engine)}
        if viewer:
            options.update(self.session_options())
        return options

    def engine_log(self, cwd: Path) -> Path:
        return cwd / "log.txt"

    def headless_flags(self) -> tuple[str, ...]:
        return ("--nosteam", "--nopopups", "--textonly", *self.text_options, "--dbgfile")

    def session_options(self) -> dict:
        """For a top-level batch or viewer. Workers must stay in the batch."""
        return {"start_new_session": True}

    def install_worker_cleanup(self):
        signal.signal(signal.SIGTERM, _worker_exit)

    def stop(self, process, *, group: bool):
        if group:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        else:
            process.terminate()

    def open_frontend(self, url: str):
        webbrowser.open(url)

    def desktop_available(self) -> bool:
        return bool(os.getenv("DISPLAY"))

    def picker_command(self, kind: str, folder: Path) -> list[str] | None:
        if (self.desktop_available() and importlib.util.find_spec("tkinter")
                and importlib.util.find_spec("_tkinter")):
            return [sys.executable, "-B", "-X", "utf8", "-m", "dom6arena.desktop_platform", kind, str(folder)]
        return None
