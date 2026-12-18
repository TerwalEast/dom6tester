"""Local browser UI for the desktop runner, including macOS without working Tk."""
from __future__ import annotations

import argparse
from collections import deque
from functools import lru_cache
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import plistlib
import secrets
import signal
import subprocess
import sys
import tempfile
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit
import webbrowser

from . import chronicle, combat_analysis, inspector
from .desktop_backend import load
from .desktop_backup import check_destination, copy_prebattle, prebattle_list, prepared_game

PROJECT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).with_name("desktop_web")
FLAGS = STATIC / "flags"
WORKSPACE = PROJECT.parent.parent
ASSETS = {
    "codex.js": ("codex.js", "text/javascript; charset=utf-8"),
    "armory.js": ("armory.js", "text/javascript; charset=utf-8"),
    "codex-icons.js": ("codex-icons.js", "text/javascript; charset=utf-8"),
    "codex-help.js": ("codex-help.js", "text/javascript; charset=utf-8"),
    "codex-icons.png": ("codex-icons.png", "image/png"),
    "codex-costs.png": ("codex-costs.png", "image/png"),
    "codex.css": ("codex.css", "text/css; charset=utf-8"),
    "": ("index.html", "text/html; charset=utf-8"),
    "app.js": ("app.js", "text/javascript; charset=utf-8"),
    "combat_review.js": ("combat_review.js", "text/javascript; charset=utf-8"),
    "combat_review.css": ("combat_review.css", "text/css; charset=utf-8"),
    "views.js": ("views.js", "text/javascript; charset=utf-8"),
    "roster.js": ("roster.js", "text/javascript; charset=utf-8"),
    "tracking.js": ("tracking.js", "text/javascript; charset=utf-8"),
    "tracking_metrics.js": ("tracking_metrics.js", "text/javascript; charset=utf-8"),
    "tracking.css": ("tracking.css", "text/css; charset=utf-8"),
    "research.js": ("research.js", "text/javascript; charset=utf-8"),
    "research.css": ("research.css", "text/css; charset=utf-8"),
    "pretenders.js": ("pretenders.js", "text/javascript; charset=utf-8"),
    "pretenders.css": ("pretenders.css", "text/css; charset=utf-8"),
    "archive.css": ("archive.css", "text/css; charset=utf-8"),
    "archive.js": ("archive.js", "text/javascript; charset=utf-8"),
    "crosspaths.js": ("crosspaths.js", "text/javascript; charset=utf-8"),
    "crosspaths.css": ("crosspaths.css", "text/css; charset=utf-8"),
    "app.css": ("app.css", "text/css; charset=utf-8"),
}
PATH_FIELDS = {"root", "engine", "output"}


def default_save_root():
    standard = Path.home() / ".dominions6" / "savedgames"
    if sys.platform == "win32" and os.getenv("APPDATA"):
        standard = Path(os.environ["APPDATA"]) / "Dominions6" / "savedgames"
    candidates = []
    if directory := os.getenv("DOM6_SAVE"):
        candidates.append(Path(directory).expanduser())
    for name in ("DOM6_APPDATA", "DOM6_CONF"):
        if directory := os.getenv(name):
            candidates.append(Path(directory).expanduser() / "savedgames")
    return next((path for path in candidates if path.is_dir()), standard)


def save_root(path):
    """Accept the savedgames directory, the game data directory, or one game."""
    if not path.is_dir():
        raise ValueError(f"存档目录不存在：{path}")
    if (path / "savedgames").is_dir():
        return path / "savedgames", ""
    if any(file.is_file() for file in path.glob("*.trn")):
        return path.parent, path.name
    return path, ""


def engine_file(path):
    if path.suffix.lower() == ".app" and path.is_dir():
        try:
            with (path / "Contents" / "Info.plist").open("rb") as file:
                name = plistlib.load(file)["CFBundleExecutable"]
        except (OSError, KeyError, plistlib.InvalidFileException):
            raise ValueError(f"无法读取应用程序的可执行文件：{path}") from None
        if not isinstance(name, str) or not name or Path(name).name != name:
            raise ValueError(f"找不到应用程序的可执行文件：{path}")
        path = path / "Contents" / "MacOS" / name
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f"请选择可执行的 Dominions 6 游戏程序：{path}")
    return path


def default_engine():
    name = "dom6_mac" if sys.platform == "darwin" else "dominions6.exe"
    steam = Path.home() / "Library/Application Support/Steam/steamapps/common/Dominions6"
    candidates = [WORKSPACE / "Dominions6" / name, steam / name, *steam.glob("*.app")]
    for candidate in candidates:
        try:
            return str(engine_file(candidate))
        except ValueError:
            continue
    return ""


def pick_path(kind, initial):
    if not isinstance(kind, str) or kind not in PATH_FIELDS or not isinstance(initial, str):
        raise ValueError("无效的路径设置")
    initial = Path(initial).expanduser().absolute() if initial else Path.home()
    folder = next((path for path in (initial, *initial.parents) if path.is_dir()), Path.home())
    if sys.platform != "darwin":
        raise ValueError("当前平台未提供系统路径选择器")
    script = Path(__file__).with_name("desktop_pick_path.js")
    process = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", str(script), kind, str(folder)],
                             capture_output=True, text=True)
    if process.returncode:
        raise ValueError(f"无法打开系统选择器：{process.stderr.strip()}")
    result = process.stdout.removesuffix("\n")
    if not result:
        return {"path": None}
    path = Path(result)
    preferred = ""
    if kind == "root":
        path, preferred = save_root(path)
    elif kind == "engine":
        path = engine_file(path)
    return {"path": str(path), "preferred": preferred}


def command(action, *args):
    return [sys.executable, "-B", "-m", "dom6arena.desktop_backend", action, *map(str, args)]


@lru_cache(maxsize=4)
def read_battle_detail(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return json.load(file)


@lru_cache(maxsize=3)
def read_battle_log(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return file.read().split("\n")


class Job:
    def __init__(self, request, output, action="run"):
        self.task = secrets.token_hex(12)
        self.events = deque()
        self.lock = Lock()
        self.directory = None
        self.done = False
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as handle:
            json.dump(request, handle, ensure_ascii=False)
            self.path = Path(handle.name)
        try:
            self.process = subprocess.Popen(command(action, self.path, output), cwd=PROJECT, text=True,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            start_new_session=True)
        except OSError:
            self.path.unlink()
            raise
        Thread(target=self.read, daemon=True).start()

    def read(self):
        with self.process.stdout as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    event = {"line": line.rstrip()}
                with self.lock:
                    if event.get("job"):
                        self.directory = Path(event["job"])
                    self.events.append(event)
        code = self.process.wait()
        self.path.unlink(missing_ok=True)
        with self.lock:
            self.done = True
            self.events.append({"exit": code})

    def snapshot(self, offset):
        with self.lock:
            return {"events": list(self.events)[offset:], "offset": len(self.events), "done": self.done}

    def stop(self):
        if self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


class DesktopServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, default_game):
        self.token = secrets.token_urlsafe(24)
        self.game = default_game
        self.turns = {}
        self.job = None
        self.state_lock = Lock()
        self.picker_lock = Lock()
        super().__init__(("127.0.0.1", 0), Handler)

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        return

    def reply(self, value, kind="application/json; charset=utf-8", code=200, attachment=None):
        data = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=86400" if kind == "image/png" else "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def failure(self, error, code=400):
        self.reply({"error": str(error)}, code=code)

    def route(self):
        parsed = urlsplit(self.path)
        prefix = "/" + self.server.token + "/"
        if (self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
                or not parsed.path.startswith(prefix)):
            self.failure("页面已失效，请重新打开启动器。", 404)
            return None, {}
        return parsed.path[len(prefix):], parse_qs(parsed.query)

    def read_battle(self, action, args):
        job = self.server.job
        game = args["game"][0]
        if "entry" in args:
            directory = chronicle.game_folder(Path(args["output"][0]).expanduser().resolve(), args["entry"][0], game)
        elif job and job.directory:
            directory = job.directory
        else:
            raise ValueError("找不到测试结果")
        trial = game.removeprefix(directory.name + "_")
        if trial == game or not trial.isascii() or not trial.isdecimal():
            raise ValueError("测试场次无效")
        logs = chronicle.checked(directory, "host_logs", f"{game}.log.gz")
        if action == "battle-log":
            self.reply(logs.read_bytes(), "application/gzip", attachment=logs.name)
            return
        if action in ("combat-log", "combat-analysis"):
            path = chronicle.checked(directory, "combat_logs", f"{game}.json.gz")
            if not path.is_file():
                raise ValueError("本场没有保存详细战斗日志")
            with gzip.open(path, "rb") as journal:
                # 50,000 rows of up to 200 bytes each, including JSON escapes.
                limit = 64 * 1024 * 1024
                raw = journal.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("详细战斗日志超出格式容量")
            if action == "combat-log":
                self.reply(raw)
            else:
                detail = read_battle_detail(chronicle.checked(directory, "battle_details", f"{game}.json.gz"))
                self.reply(combat_analysis.analyze(json.loads(raw), detail, read_battle_log(logs) if logs.is_file() else ()))
            return
        detail = read_battle_detail(chronicle.checked(directory, "battle_details", f"{game}.json.gz"))
        if action == "battle-detail":
            participants = []
            for row in detail["participants"]:
                metadata = {key: value for key, value in row.items() if key != "events"}
                participants.append({**metadata, "event_count": len(row["events"])})
            self.reply({**detail, "participants": participants})
            return

        index, offset = int(args["unit"][0]), int(args.get("offset", ["0"])[0])
        if not 0 <= index < len(detail["participants"]) or offset < 0:
            raise ValueError("日志页码或单位无效")
        timeline = detail["participants"][index]["events"]
        page = timeline[offset:offset + 100]
        raw = read_battle_log(logs) if page else []
        self.reply({"total": len(timeline), "events": [
            {"line": line, "round": round_number, "kind": kind, "text": raw[line - 1].strip()}
            for line, round_number, kind in page
        ]})

    def do_GET(self):
        action, args = self.route()
        if action is None:
            return
        try:
            if action in ASSETS:
                name, kind = ASSETS[action]
                self.reply((STATIC / name).read_bytes(), kind)
            elif action == "codex":
                kind = args["kind"][0]
                n = 0 if kind == "index" else int(args["id"][0])
                value = inspector.lookup(kind, n, args.get("frame", ["1"])[0])
                self.reply(value, "image/png" if kind in inspector.IMAGE_KINDS else "application/json; charset=utf-8")
            elif action == "settings":
                self.reply({"root": str(default_save_root()), "engine": default_engine(),
                            "output": os.getenv("DOM6_DESKTOP_OUTPUT", str(WORKSPACE / "arena_runs")),
                            "preferred": self.server.game, "native_picker": sys.platform == "darwin",
                            "flags": sorted(int(path.stem) for path in FLAGS.glob("*.png")
                                            if path.stem.isascii() and path.stem.isdecimal())})
            elif action.startswith("flags/"):
                filename = action.removeprefix("flags/")
                nation, extension = os.path.splitext(filename)
                if extension != ".png" or not nation.isascii() or not nation.isdecimal():
                    return self.failure("找不到国家旗帜", 404)
                path = FLAGS / filename
                if not path.is_file():
                    return self.failure("找不到国家旗帜", 404)
                self.reply(path.read_bytes(), "image/png")
            elif action in ("archive", "archive-detail", "archive-units"):
                output = Path(args["output"][0]).expanduser().resolve()
                if action == "archive":
                    self.reply(chronicle.catalog(output))
                elif action == "archive-units":
                    self.reply(chronicle.unit_losses(output, args["entry"][0]))
                else:
                    self.reply(chronicle.describe(output, args["entry"][0], True))
            elif action == "prebattles":
                output = Path(args["output"][0]).expanduser().resolve()
                self.reply(prebattle_list(output))
            elif action == "games":
                root, _ = save_root(Path(args["root"][0]).expanduser())
                games = {}
                for folder in sorted(root.iterdir()):
                    if folder.is_dir():
                        turns = sorted(folder.glob("*.trn"), key=lambda p: (-p.stat().st_mtime, p.name))
                        if turns:
                            games[folder.name] = [p.name for p in turns]
                self.reply(games)
            elif action == "inspect":
                root, _ = save_root(Path(args["root"][0]).expanduser())
                game, name = args["game"][0], args["turn"][0]
                if any(Path(value).name != value or value in (".", "..") for value in (game, name)):
                    raise ValueError("存档名称无效")
                if not name.endswith(".trn"):
                    raise ValueError("请选择回合文件")
                path = (root / game / name).resolve()
                child = subprocess.run(command("inspect", path), cwd=PROJECT, text=True,
                                       capture_output=True, timeout=60)
                if child.returncode:
                    raise ValueError(child.stderr.splitlines()[-1] if child.stderr else "读取存档失败")
                info = json.loads(child.stdout)
                token = secrets.token_urlsafe(12)
                with self.server.state_lock:
                    # Keep the opposite map available while browsing other campaigns.
                    retain = args.get("retain", [""])[0]
                    if retain in self.server.turns:
                        self.server.turns[retain] = self.server.turns.pop(retain)
                    self.server.turns[token] = (path, info)
                    while len(self.server.turns) > 16:
                        self.server.turns.pop(next(iter(self.server.turns)))
                self.reply({**info, "id": token})
            elif action == "plane":
                from .desktop_map import CAVE_WALL, Plane, TERRAIN, terrain_types

                _, info = self.server.turns[args["id"][0]]
                entry = info["planes"][int(args["index"][0])]
                plane = Plane.read(entry["image"], entry["first"], entry["map"])
                from array import array
                pixels = array("H", plane.pixels)
                if sys.byteorder != "little":
                    pixels.byteswap()
                import struct
                # Counts and offsets come from Plane.read, which validates every anchor.
                anchors = []
                for num, (x, y, mask) in enumerate(plane.anchors, plane.first):
                    current = info["provinces"].get(str(num), {}).get("terrain")
                    types = current.split("+") if current and not mask & CAVE_WALL else terrain_types(mask)
                    anchors.append((x, y, types))
                header = json.dumps({"width": plane.width, "height": plane.height, "first": plane.first,
                                     "terrain": {kind: (label, color)
                                                 for kind, (_, label, color) in TERRAIN.items()},
                                     "anchors": anchors}).encode()
                self.reply(struct.pack("<I", len(header)) + header + pixels.tobytes(),
                           "application/octet-stream")
            elif action == "progress":
                job = self.server.job
                if "task" in args and (not job or args["task"][0] != job.task):
                    raise ValueError("任务已结束，请重新复制")
                self.reply(job.snapshot(int(args.get("offset", ["0"])[0])) if job
                           else {"events": [], "offset": 0, "done": True})
            elif action in ("battle-detail", "battle-events", "battle-log", "combat-log", "combat-analysis"):
                self.read_battle(action, args)
            else:
                self.failure("未知操作", 404)
        except (IndexError, KeyError, OSError, ValueError, TypeError, StopIteration, EOFError, subprocess.SubprocessError) as error:
            self.failure(error)

    def do_POST(self):
        action, _ = self.route()
        if action is None:
            return
        if (self.headers.get("Origin") != self.server.origin
                or self.headers.get_content_type() != "application/json"):
            self.failure("请求不来自当前 Dom6Tester 窗口", 403)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 262144:
                raise ValueError("请求大小无效")
            data = json.loads(self.rfile.read(size))
            if action == "pick-path":
                lock = self.server.picker_lock
                if not lock.acquire(blocking=False):
                    raise ValueError("已有一个系统选择器，请先完成选择")
                try:
                    result = pick_path(data["kind"], data["initial"])
                finally:
                    lock.release()
                self.reply(result)
            elif action == "preview":
                if data["attacker"] not in ("player", "enemy"):
                    raise ValueError("进攻方无效")
                # Parse separate maps/mod sets in isolated processes. A view
                # token, never a client-provided path, identifies each turn.
                groups = {}
                for side in ("player", "enemy"):
                    token = data["id"] if side == "player" else data.get("enemy_id", data["id"])
                    path, info = self.server.turns[token]
                    query = groups.setdefault((path, info["turn_hash"]), {"hash": info["turn_hash"], "attacker": data["attacker"],
                        "roster": data.get("roster") is True, "player": [], "enemy": [],
                        "planes": [(plane["first"], plane["last"]) for plane in info["planes"]]})
                    picks = data[side]
                    seen = set()
                    for pick in picks:
                        province = pick["province"]
                        if province in seen or not any(a <= province <= b for a, b in query["planes"]):
                            raise ValueError("所选省份无效")
                        seen.add(province)
                        if pick.get("phase") not in ("before", "after"):
                            raise ValueError("战报时间无效")
                    query[side] = picks
                result = {"player": [], "enemy": [], "stale_orders": False}
                for (path, _), query in groups.items():
                    if not query["player"] and not query["enemy"]:
                        continue
                    child = subprocess.run(command("preview", path), cwd=PROJECT, text=True,
                                           input=json.dumps(query), capture_output=True, timeout=90)
                    if child.returncode:
                        raise ValueError(child.stderr.splitlines()[-1] if child.stderr else "读取布阵失败")
                    preview = json.loads(child.stdout)
                    for side in ("player", "enemy"):
                        result[side].extend(preview[side])
                    result["stale_orders"] |= preview["stale_orders"]
                self.reply(result)
            elif action == "annotate":
                self.reply(chronicle.annotate(Path(data["output"]).expanduser().resolve(), data))
            elif action in ("run", "plan", "series"):
                output = Path(data["output"]).expanduser().resolve()
                if action == "series":
                    request = {"entries": data["entries"], "count": data["count"], "engine": data["engine"],
                               "compress": data.get("compress") is True, "capture": data.get("capture") is True}
                else:
                    path, info = self.server.turns[data["id"]]
                    other, view = self.server.turns[data.get("enemy_id", data["id"])]
                    request = data["request"]
                    request.update(turn=str(path), turn_hash=info["turn_hash"],
                                   enemy_turn=str(other), enemy_hash=view["turn_hash"],
                                   nation_names={str(request[s]["nation"]): src["nations"][str(request[s]["nation"])]
                                                 for s, src in (("player", info), ("enemy", view))})
                request["engine"] = str(engine_file(Path(request["engine"]).expanduser()))
                if action == "plan":
                    child = subprocess.run(command("plan", output), cwd=PROJECT, text=True,
                                           input=json.dumps(data), capture_output=True, timeout=90)
                    if child.returncode:
                        raise ValueError(child.stderr.splitlines()[-1] if child.stderr else "无法保存方案")
                    self.reply(json.loads(child.stdout))
                    return
                with self.server.state_lock:
                    if self.server.job and not self.server.job.done:
                        raise ValueError("已有一批正在测试")
                    self.server.job = Job(request, output, action)
                self.reply({"started": True})
            elif action == "cancel":
                job = self.server.job
                if job and ("task" not in data or job.task == data["task"]):
                    job.stop()
                self.reply({"ok": True})
            elif action == "prepare-plan":
                output = Path(data["output"]).expanduser().resolve()
                check_destination(default_save_root(), data["name"])
                entry = data["entry"]
                with self.server.state_lock:
                    game = prepared_game(output, entry)
                    if not game:
                        if self.server.job and not self.server.job.done:
                            raise ValueError("请先完成正在运行的测试")
                        request = dict(entries=[entry], count=1, prebattle=True,
                                       engine=str(engine_file(Path(data["engine"]).expanduser())))
                        self.server.job = Job(request, output, "series")
                    task = None if game else self.server.job.task
                self.reply({"game": game, "task": task})
            elif action == "copy-prebattle":
                output = Path(data["output"]).expanduser().resolve()
                self.reply(copy_prebattle(output, data["game"], default_save_root(), data["name"],
                                           plan=data.get("plan")))
            elif action == "open":
                job = self.server.job
                game = data["game"]
                if "entry" in data:
                    directory = chronicle.game_folder(Path(data["output"]).expanduser().resolve(), data["entry"], game)
                    folder = chronicle.checked(directory, "mods")
                    if not folder.is_dir() or any(p.is_symlink() for p in folder.rglob("*")):
                        raise ValueError("历史 Mod 目录缺失或包含替身")
                    params = ("--engine", engine_file(Path(data["engine"]).expanduser()))
                elif job and job.directory and Path(game).name == game and game not in (".", ".."):
                    directory, params = job.directory, ()
                else:
                    raise ValueError("没有选中的测试存档")
                child = subprocess.run(command("open", directory, game, *params), cwd=PROJECT,
                                       text=True, capture_output=True, timeout=35)
                if child.returncode:
                    raise ValueError(child.stderr.splitlines()[-1] if child.stderr else "打开游戏失败")
                self.reply({"ok": True})
            elif action == "quit":
                if self.server.job and not self.server.job.done:
                    raise ValueError("请先完成或取消正在运行的批次")
                self.reply({"ok": True})
                Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self.failure("未知操作", 404)
        except (AttributeError, KeyError, OSError, TypeError, ValueError, StopIteration, subprocess.SubprocessError) as error:
            self.failure(error)


def open_frontend(url):
    if sys.platform != "darwin":
        webbrowser.open(url)
        return
    try:
        subprocess.run(["/usr/bin/open", "-b", "com.apple.Safari", url], check=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        print("无法自动打开 Safari，请将上方的本机地址粘贴到 Safari 地址栏。", file=sys.stderr, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--game", default="")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    with DesktopServer(args.game) as server:
        url = f"{server.origin}/{server.token}/"
        print(f"Dom6Tester  {url}", flush=True)
        if not args.no_browser:
            Thread(target=open_frontend, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if server.job:
                server.job.stop()


if __name__ == "__main__":
    main()
