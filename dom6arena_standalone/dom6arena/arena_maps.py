"""Only immutable arena images can be shared. Scripted .map files and
engine-generated __under_ terrain stay with their own campaign."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import shutil

from .config import RESOURCES_DIR
from .portable_paths import filename

ROOT = RESOURCES_DIR / "maps" / "ww21duel"
MARKER = ".arena-images.json"
SUFFIXES = (".d6m", "_plane2.d6m")


@lru_cache(maxsize=4)
def _digest(path, size, modified):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def signature(path):
    st = path.stat()
    return _digest(path, st.st_size, st.st_mtime_ns)


def shared(folder, stem=None):
    images = {}
    stem = folder.name if stem is None else filename(stem)
    for suffix in SUFFIXES:
        target = folder / (stem + suffix)
        base = ROOT / ("ww21duel" + suffix)
        if (target.is_file() and not target.is_symlink() and base.is_file()
                and target.stat().st_size == base.stat().st_size):
            key = signature(base)
            if hashlib.sha256(target.read_bytes()).hexdigest() == key:
                images[suffix] = key
    return images


def compact(folder, stem=None):
    stem = folder.name if stem is None else filename(stem)
    images = shared(folder, stem)
    if not images:
        return
    marker = folder / MARKER
    if marker.exists():
        raise ValueError("地图包含重复的共享记录")
    record = dict(images, stem=stem) if stem != folder.name else images
    marker.write_text(json.dumps(record), encoding="utf-8")
    for suffix in images:
        (folder / (stem + suffix)).unlink()


def _record(marker):
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 2048:
        raise ValueError("无效的竞技场底图记录")
    data = json.loads(marker.read_text("utf-8"))
    if not isinstance(data, dict) or not set(data).intersection(SUFFIXES):
        raise ValueError("竞技场共享底图记录缺失")
    return data, filename(data.get("stem", marker.parent.name))


def resolve(image: Path):
    if image.is_file():
        return image
    folder = image.parent
    marker = folder / MARKER
    if not marker.is_file():
        return image
    images, stem = _record(marker)
    for suffix in SUFFIXES:
        if image.name != stem + suffix:
            continue
        if suffix not in images:
            return image
        base = ROOT / ("ww21duel" + suffix)
        if not base.is_file() or signature(base) != images[suffix]:
            raise ValueError("缺少匹配的竞技场底图，请恢复随程序提供的 ww21duel 地图")
        return base
    return image


def expand(folder):
    """Supply the exact embedded filenames in the game's private working copy."""
    marker = folder / MARKER
    if not marker.is_file():
        return
    images, stem = _record(marker)
    for suffix in SUFFIXES:
        if suffix not in images:
            continue
        file = folder / (stem + suffix)
        src = resolve(file)
        if src != file:
            shutil.copyfile(src, file)
    marker.unlink()
