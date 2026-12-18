"""Native paths and engine discovery. The web client treats paths as opaque text."""
from __future__ import annotations

import os
from pathlib import Path
import plistlib
import re
import sys

PROJECT = Path(__file__).resolve().parent.parent
WORKSPACE = PROJECT.parent.parent
WORKSHOP_ID = "2511500"


def executable_name():
    return {"darwin": "dom6_mac", "win32": "dominions6.exe"}.get(sys.platform, "dom6_amd64")


def headless_flags():
    flags = ("--nosteam", "--nopopups", "--textonly")
    # Mac 6.40 otherwise probes the OpenGL renderer without a context.
    if sys.platform == "darwin":
        flags += ("--gfxlevel", "10", "--nosound")
    return (*flags, "--dbgfile")


def local_path(value):
    """Canonicalize user-entered paths once, on the host that will use them."""
    text = os.fspath(value).strip()
    if len(text) > 1 and text[0] == text[-1] == '"':
        text = text[1:-1]
    if not text or "\x00" in text:
        raise ValueError("路径不能为空或包含空字符")
    try:
        return Path(text).expanduser().resolve()
    except (RuntimeError, OSError) as error:
        raise ValueError(f"无法读取路径 {text}") from error


def user_data():
    for key in ("DOM6_APPDATA", "DOM6_CONF"):
        if value := os.getenv(key):
            return local_path(value)
    if sys.platform == "win32":
        roaming = os.getenv("APPDATA")
        return (local_path(roaming) if roaming else Path.home() / "AppData/Roaming") / "Dominions6"
    return Path.home() / ".dominions6"


def default_save_root():
    value = os.getenv("DOM6_SAVE")
    return local_path(value) if value else user_data() / "savedgames"


def default_output():
    if value := os.getenv("DOM6_DESKTOP_OUTPUT"):
        return local_path(value)
    # Preserve existing installations. Do not put a fresh archive in a system
    # directory when the project was extracted outside the original layout.
    folder = WORKSPACE / "arena_runs"
    if folder.is_dir() or ((WORKSPACE / "Dominions6").is_dir() and os.access(WORKSPACE, os.W_OK)):
        return folder
    return Path.home() / "Dom6Tester" / "arena_runs"


def save_root(path):
    path = local_path(path)
    if not path.is_dir():
        raise ValueError(f"存档目录不存在：{path}")
    if (path / "savedgames").is_dir():
        return path / "savedgames", ""
    if any(file.is_file() for file in path.glob("*.trn")):
        return path.parent, path.name
    return path, ""


def steam_roots():
    if sys.platform == "darwin":
        return [Path.home() / "Library/Application Support/Steam"]
    if sys.platform == "win32":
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
    return [Path.home() / ".local/share/Steam", Path.home() / ".steam/steam"]


def steam_libraries(engine=None):
    """Include secondary Steam libraries and a manually selected install."""
    roots = steam_roots()
    libraries = []
    if engine:
        libraries.extend(p for p in Path(engine).parents if p.name.lower() == "steamapps")
    for root in roots:
        folder = root / "steamapps"
        libraries.append(folder)
        try:
            text = (folder / "libraryfolders.vdf").read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        for name in re.findall(r'(?im)^\s*"path"\s+"([^"]+)"', text):
            base = Path(name.replace("\\\\", "\\"))
            if base.is_absolute():
                libraries.append(base / "steamapps")
    return list(dict.fromkeys(libraries))


def engine_candidates(start=PROJECT):
    if value := os.getenv("DOM6_DIR"):
        try:
            yield local_path(value)
        except ValueError:
            pass
    yield WORKSPACE / "Dominions6"
    for folder in (start, *start.parents[:3]):
        yield folder
    for steam in steam_libraries():
        yield steam / "common/Dominions6"


def engine_file(path):
    path = local_path(path)
    if path.is_dir() and path.suffix.lower() != ".app":
        exe = path / executable_name()
        if sys.platform == "darwin" and not exe.is_file():
            apps = sorted(path.glob("*[Dd]om*6*.app"))
            if len(apps) == 1:
                exe = apps[0]
        path = exe
    if sys.platform == "darwin" and path.suffix.lower() == ".app" and path.is_dir():
        try:
            with (path / "Contents" / "Info.plist").open("rb") as file:
                name = plistlib.load(file)["CFBundleExecutable"]
        except (OSError, KeyError, TypeError, plistlib.InvalidFileException):
            raise ValueError(f"无法读取应用程序的可执行文件：{path}") from None
        if not isinstance(name, str) or not name or Path(name).name != name:
            raise ValueError(f"找不到应用程序的可执行文件：{path}")
        path = path / "Contents" / "MacOS" / name
    valid = path.suffix.lower() == ".exe" if sys.platform == "win32" else os.access(path, os.X_OK)
    if not valid or not path.is_file():
        raise ValueError(f"请选择可执行的 Dominions 6 游戏程序：{path}")
    return path


def default_engine():
    for candidate in engine_candidates():
        try:
            return str(engine_file(candidate))
        except ValueError:
            continue
    return ""


def map_roots(save):
    folders = [save]
    roots = [save.parent.parent / "maps"]
    if custom := os.getenv("DOM6_LOCALMAPS"):
        roots.append(local_path(custom))
    roots.append(user_data() / "maps")
    for root in dict.fromkeys(roots):
        folders.extend((root / save.name, root))
    return folders


def mod_roots(root, engine=None):
    folders = [root / "mods"]
    if custom := os.getenv("DOM6_MODS"):
        folders.append(local_path(custom))
    folders.append(user_data() / "mods")
    folders.extend(p / "workshop/content" / WORKSHOP_ID for p in steam_libraries(engine))
    return list(dict.fromkeys(folders))


def native_environment(data, engine):
    assets = engine.parent / "data"
    bundled = engine.parent.parent / "Resources/data"
    if not assets.is_dir() and bundled.is_dir():
        assets = bundled
    return {**os.environ, "DOM6_APPDATA": str(data), "DOM6_CONF": str(data),
            "DOM6_SAVE": str(data / "savedgames"), "DOM6_LOCALMAPS": str(data / "maps"),
            "DOM6_MODS": str(data / "mods"), "DOM6_DATA": str(assets)}

