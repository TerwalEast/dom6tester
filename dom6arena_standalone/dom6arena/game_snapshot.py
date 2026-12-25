"""Read the portable game snapshot. Only the explicit startup action builds it."""
from __future__ import annotations

from contextlib import closing
from functools import lru_cache
import json
import sqlite3
import zlib

from .config import DATA_DIR


FILE = DATA_DIR / "game-snapshot.sqlite3"
FORMAT = 1
IMAGES = {"map-thrones.png", "map-sites.png", "codex-icons.png", "codex-costs.png"}
SCRIPTS = {"codex-icons.js": "CodexIcons", "codex-help.js": "CodexHelp"}


def connect(path):
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True))


@lru_cache(maxsize=1)
def manifest():
    try:
        with connect(FILE) as db:
            if db.execute("PRAGMA user_version").fetchone() == (FORMAT,):
                data = json.loads(db.execute("SELECT content FROM assets WHERE name='manifest'").fetchone()[0])
                if isinstance(data, dict) and data.get("revision") and data.get("counts"):
                    return data
    except (OSError, sqlite3.Error, ValueError, TypeError):
        pass
    return {}


def asset(name):
    if manifest():
        try:
            with connect(FILE) as db:
                row = db.execute("SELECT content FROM assets WHERE name=?", (name,)).fetchone()
                if row:
                    return row[0]
        except sqlite3.Error:
            pass
    return None


def document(name, default=None):
    try:
        data = asset(name)
        return json.loads(zlib.decompress(data)) if data else default
    except (zlib.error, ValueError, TypeError):
        return default


def web_asset(name):
    if name in IMAGES:
        return asset(name)
    if name in SCRIPTS:
        # Never execute script contents supplied by an imported database.
        data = document(name)
        if data:
            return ("const " + SCRIPTS[name] + " = " + json.dumps(data) + ";\n").encode()
    return None


@lru_cache(maxsize=1)
def terrain():
    return asset("terrain")


def _pixels(width, height, blob):
    if not (0 < width <= 255 and 0 < height <= 255):
        raise ValueError("兵模尺寸异常")
    pixels = zlib.decompress(blob)
    if len(pixels) != 4 * width * height:
        raise ValueError("兵模长度异常")
    return pixels


def standing(kinds):
    """Read only requested standing poses, retaining the map pivot and padding."""
    if not manifest() or not kinds:
        return
    with connect(FILE) as db:
        for n in sorted(kinds):
            row = db.execute("""
                SELECT w,h,divisor,pixels FROM poses JOIN sprites USING(sprite)
                WHERE number=? AND frame='1'""", (n,)).fetchone()
            if row:
                width, height, divisor, blob = row
                try:
                    yield n, width, height, divisor, _pixels(width, height, blob)
                except (ValueError, zlib.error):
                    continue


def portrait(db, number, frame):
    from .inspector_game import rgba_png
    row = db.execute("""
        SELECT w,h,pixels FROM poses JOIN sprites USING(sprite)
        WHERE number=? AND frame=?""", (number, frame)).fetchone()
    if not row:
        legacy = db.execute("SELECT content FROM source WHERE path=?",
                            (f"images/sprites/{number:04}_{frame}.png",)).fetchone()
        if legacy:
            return legacy[0]
        raise ValueError("此姿态没有图像")
    w, h, blob = row
    try:
        return rgba_png(w, h, _pixels(w, h, blob), crop=True)
    except zlib.error as exc:
        raise ValueError("兵模数据损坏，请更新游戏快照") from exc
