"""Windows integration. Ordinary hosting and replay use the shared engine protocol."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess

from .base import Capture, Host


class Windows(Host):
    executable = "dominions6.exe"
    engine_filter = [("Dominions 6", "*.exe")]

    def user_data(self) -> Path:
        roaming = os.getenv("APPDATA")
        base = Path(roaming).expanduser().resolve() if roaming else Path.home() / "AppData/Roaming"
        return base / "Dominions6"

    def steam_roots(self) -> list[Path]:
        roots = []
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                roots.append(Path(winreg.QueryValueEx(key, "SteamPath")[0]))
        except (ImportError, OSError):
            pass
        for var, default in (("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                             ("ProgramFiles", r"C:\Program Files")):
            roots.append(Path(os.getenv(var) or default) / "Steam")
        return roots + [Path(r"C:\Steam")]

    def executable_file(self, path: Path) -> bool:
        return path.suffix.lower() == ".exe"

    def launch_options(self, engine: Path, cwd: Path, data: Path, *, viewer: bool = False) -> dict:
        options = super().launch_options(engine, cwd, data, viewer=viewer)
        if not viewer and hasattr(subprocess, "CREATE_NO_WINDOW"):
            options["creationflags"] = subprocess.CREATE_NO_WINDOW
        return options

    def desktop_available(self) -> bool:
        return True

    def session_options(self) -> dict:
        # The viewer is launched separately. A batch is cancelled by its PID.
        return {}

    def install_worker_cleanup(self):
        # taskkill /T includes the worker's game process.
        pass

    def stop(self, process, *, group: bool):
        tool = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
        stopped = subprocess.run([str(tool), "/PID", str(process.pid), "/T", "/F"],
                                 capture_output=True, timeout=15)
        if stopped.returncode and process.poll() is None:
            raise OSError("无法停止当前测试进程")

    def capture(self) -> Capture | None:
        """Optional Windows extension. Return a Capture provider to enable it."""
        return None
