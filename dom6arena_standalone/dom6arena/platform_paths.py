"""Native paths and engine discovery. The web client treats paths as opaque text."""
from __future__ import annotations

import os
from pathlib import Path
import re

from .platforms import current

PROJECT = Path(__file__).resolve().parent.parent
WORKSPACE = PROJECT.parent.parent
WORKSHOP_ID = "2511500"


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
    return current().user_data()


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


def steam_libraries(engine=None):
    """Include secondary Steam libraries and a manually selected install."""
    roots = current().steam_roots()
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
    host = current()
    path = host.resolve_engine(local_path(path))
    if not path.is_file() or not host.executable_file(path):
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
