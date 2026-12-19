"""macOS app bundles, text renderer, native chooser and Safari."""
from __future__ import annotations

from pathlib import Path
import plistlib
import subprocess
import sys

from .base import Capture, Host


class MacOS(Host):
    executable = "dom6_mac"
    # 6.40 otherwise probes the OpenGL renderer without a context.
    text_options = ("--gfxlevel", "10", "--nosound")
    capture_hint = "使用 LLDB 采集，首次运行可能需要开发者工具授权。"

    def capture(self) -> Capture | None:
        from . import combat_capture
        return combat_capture if combat_capture.available() else None

    def steam_roots(self) -> list[Path]:
        return [Path.home() / "Library/Application Support/Steam"]

    def resolve_engine(self, path: Path) -> Path:
        if path.is_dir() and path.suffix.lower() != ".app":
            exe = path / self.executable
            if not exe.is_file():
                apps = sorted(path.glob("*[Dd]om*6*.app"))
                if len(apps) == 1:
                    exe = apps[0]
            path = exe
        if path.suffix.lower() == ".app" and path.is_dir():
            try:
                with (path / "Contents" / "Info.plist").open("rb") as file:
                    name = plistlib.load(file)["CFBundleExecutable"]
            except (OSError, KeyError, TypeError, plistlib.InvalidFileException):
                raise ValueError(f"无法读取应用程序的可执行文件：{path}") from None
            if not isinstance(name, str) or not name or Path(name).name != name:
                raise ValueError(f"找不到应用程序的可执行文件：{path}")
            path = path / "Contents" / "MacOS" / name
        return path

    def assets(self, engine: Path) -> Path:
        assets = super().assets(engine)
        bundled = engine.parent.parent / "Resources/data"
        return bundled if not assets.is_dir() and bundled.is_dir() else assets

    def picker_command(self, kind: str, folder: Path) -> list[str] | None:
        script = Path(__file__).with_name("desktop_pick_path.js")
        if script.is_file() and Path("/usr/bin/osascript").is_file():
            return ["/usr/bin/osascript", "-l", "JavaScript", str(script), kind, str(folder)]
        return None

    def open_frontend(self, url: str):
        try:
            subprocess.run(["/usr/bin/open", "-b", "com.apple.Safari", url], check=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            print("无法自动打开 Safari，请将上方的本机地址粘贴到 Safari 地址栏。", file=sys.stderr, flush=True)
