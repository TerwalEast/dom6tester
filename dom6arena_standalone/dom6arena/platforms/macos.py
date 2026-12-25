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

    @staticmethod
    def _bundle_executable(app: Path) -> Path:
        try:
            with (app / "Contents" / "Info.plist").open("rb") as file:
                name = plistlib.load(file)["CFBundleExecutable"]
        except (OSError, KeyError, TypeError, plistlib.InvalidFileException):
            raise ValueError(f"无法读取应用程序的可执行文件：{app}") from None
        if not isinstance(name, str) or not name or Path(name).name != name:
            raise ValueError(f"找不到应用程序的可执行文件：{app}")
        return app / "Contents" / "MacOS" / name

    def executable_file(self, path: Path) -> bool:
        if not super().executable_file(path):
            return False
        # Keep explicit standalone executables and wrappers supported. A saved
        # request may point directly into an .app, bypassing its Info.plist.
        if path.parent.parts[-2:] != ("Contents", "MacOS"):
            return True
        return path.name.casefold() == self.executable or (self.assets(path) / "res.trs").is_file()

    def resolve_engine(self, path: Path) -> Path:
        if not path.is_dir():
            return path
        if path.suffix.lower() == ".app":
            return self._bundle_executable(path)
        exe = path / self.executable
        if exe.is_file():
            return exe
        # Dom6Tester.app itself matches the name pattern. Only count actual
        # game binaries when deciding whether a directory is unambiguous.
        matches = []
        for app in path.glob("*[Dd]om*6*.app"):
            try:
                binary = self._bundle_executable(app)
            except ValueError:
                continue
            if binary.is_file() and self.executable_file(binary):
                matches.append(binary)
        return matches[0] if len(matches) == 1 else exe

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
