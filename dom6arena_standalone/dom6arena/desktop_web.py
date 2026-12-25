"""HTTP adapter for the local desktop UI."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
from threading import Event, Lock, Thread
from time import monotonic
import zlib
from urllib.parse import parse_qs, urlsplit

from . import archive_manage, chronicle, game_snapshot, inspector, map_art, turn_archive
from . import plans, plan_editor, plan_runs, lineage
from .desktop_jobs import Job, call
from .desktop_map import plane_payload
from .battle_views import battle_view
from .desktop_platform import desktop_settings, normalize_paths, open_frontend, pick_path
from .platform_paths import default_save_root, engine_file, local_path, save_root
from .portable_paths import filename

STATIC = Path(__file__).with_name("desktop_web")
FLAGS = STATIC / "flags"
ASSETS = {
    "plans.js": ("plans.js", "text/javascript; charset=utf-8"),
    "plans.css": ("plans.css", "text/css; charset=utf-8"),
    "api.js": ("api.js", "text/javascript; charset=utf-8"),
    "run-log.js": ("run-log.js", "text/javascript; charset=utf-8"),
    "codex.js": ("codex.js", "text/javascript; charset=utf-8"),
    "codex-sites.js": ("codex-sites.js", "text/javascript; charset=utf-8"),
    "armory.js": ("armory.js", "text/javascript; charset=utf-8"),
    "codex-icons.js": ("codex-icons.js", "text/javascript; charset=utf-8"),
    "codex-help.js": ("codex-help.js", "text/javascript; charset=utf-8"),
    "codex-icons.png": ("codex-icons.png", "image/png"),
    "codex-costs.png": ("codex-costs.png", "image/png"),
    "codex.css": ("codex.css", "text/css; charset=utf-8"),
    "independent.json": ("independent.json", "application/json; charset=utf-8"),
    "independent_rules.js": ("independent_rules.js", "text/javascript; charset=utf-8"),
    "independent.js": ("independent.js", "text/javascript; charset=utf-8"),
    "independent.css": ("independent.css", "text/css; charset=utf-8"),
    "independent_scout.js": ("independent_scout.js", "text/javascript; charset=utf-8"),
    "independent_planner.js": ("independent_planner.js", "text/javascript; charset=utf-8"),
    "independent_planner.css": ("independent_planner.css", "text/css; charset=utf-8"),
    "": ("index.html", "text/html; charset=utf-8"),
    "app.js": ("app.js", "text/javascript; charset=utf-8"),
    "battle_costs.js": ("battle_costs.js", "text/javascript; charset=utf-8"),
    "battle_costs.css": ("battle_costs.css", "text/css; charset=utf-8"),
    "site-history.js": ("site-history.js", "text/javascript; charset=utf-8"),
    "site-history.css": ("site-history.css", "text/css; charset=utf-8"),
    "replay.js": ("replay.js", "text/javascript; charset=utf-8"),
    "combat_review.js": ("combat_review.js", "text/javascript; charset=utf-8"),
    "combat_metrics.js": ("combat_metrics.js", "text/javascript; charset=utf-8"),
    "combat_review.css": ("combat_review.css", "text/css; charset=utf-8"),
    "views.js": ("views.js", "text/javascript; charset=utf-8"),
    "orders.js": ("orders.js", "text/javascript; charset=utf-8"),
    "roster.js": ("roster.js", "text/javascript; charset=utf-8"),
    "tracking.js": ("tracking.js", "text/javascript; charset=utf-8"),
    "tracking_metrics.js": ("tracking_metrics.js", "text/javascript; charset=utf-8"),
    "tracking.css": ("tracking.css", "text/css; charset=utf-8"),
    "research.js": ("research.js", "text/javascript; charset=utf-8"),
    "research_metrics.js": ("research_metrics.js", "text/javascript; charset=utf-8"),
    "research.css": ("research.css", "text/css; charset=utf-8"),
    "pretenders.js": ("pretenders.js", "text/javascript; charset=utf-8"),
    "pretenders.css": ("pretenders.css", "text/css; charset=utf-8"),
    "archive.css": ("archive.css", "text/css; charset=utf-8"),
    "turn_library.js": ("turn_library.js", "text/javascript; charset=utf-8"),
    "archive.js": ("archive.js", "text/javascript; charset=utf-8"),
    "night-sky.js": ("night-sky.js", "text/javascript; charset=utf-8"),
    "map-render.js": ("map-render.js", "text/javascript; charset=utf-8"),
    "map-layers.js": ("map-layers.js", "text/javascript; charset=utf-8"),
    "map-landmarks.js": ("map-landmarks.js", "text/javascript; charset=utf-8"),
    "map-thrones.png": ("map-thrones.png", "image/png"),
    "map-sites.png": ("map-sites.png", "image/png"),
    "map-flags.js": ("map-flags.js", "text/javascript; charset=utf-8"),
    "map-armies.js": ("map-armies.js", "text/javascript; charset=utf-8"),
    "crosspaths.js": ("crosspaths.js", "text/javascript; charset=utf-8"),
    "crosspaths.css": ("crosspaths.css", "text/css; charset=utf-8"),
    "app.css": ("app.css", "text/css; charset=utf-8"),
}


def inspect_source(args):
    name = filename(args["turn"][0])
    if not name.lower().endswith(".trn"):
        raise ValueError("请选择回合文件")
    snapshot = args.get("snapshot", [None])[0]
    plan = args.get("plan", [None])[0]
    if plan is not None:
        if snapshot is not None:
            raise ValueError("请选择一种存档来源")
        path, selected = plan_runs.selected_view(local_path(args["output"][0]), plan, name)
    elif snapshot is not None:
        output = local_path(args["output"][0])
        path, data, _, files = turn_archive.selected_view(output, snapshot, name)
        expected = hashlib.sha256(data).hexdigest()
    else:
        root, _ = save_root(args["root"][0])
        path = root / filename(args["game"][0]) / name
    engine = args.get("engine", [""])[0]
    params = ("--engine", local_path(engine)) if engine else ()
    info = call("inspect", path, *params, timeout=60)
    if plan is not None:
        if selected["hash"] != plans.fingerprint(path.parent):
            raise ValueError("方案在读取期间发生变化，请刷新")
        info.update(plan=selected, files=selected["files"])
    if snapshot is not None:
        if expected != info["turn_hash"]:
            raise ValueError("回合备份在读取期间发生变化，请重新选择")
        info.update(snapshot=snapshot, files=files)
    info["game"] = path.parent.name
    return path, params, info


def games_in(root, *, copies=None):
    games = {}
    for folder in sorted(root.iterdir()):
        try:
            if folder.is_dir():
                turns = sorted((p for p in folder.glob("*.trn") if p.is_file()),
                               key=lambda p: (-p.stat().st_mtime, p.name))
                if turns:
                    if copies is not None:
                        head = lineage.header_of(turns[0])
                        copied = lineage.is_copy(folder, head)
                        if copied != copies:
                            continue
                    games[folder.name] = [p.name for p in turns]
        except (FileNotFoundError, PermissionError):
            # A sync client may be swapping a single save while listing it.
            continue
    return games


class DesktopServer(ThreadingHTTPServer):
    daemon_threads = True
    # Give reloads, history restores and EventSource reconnects time to arrive.
    disconnect_grace = 4.0

    def __init__(self, default_game):
        self.token = secrets.token_urlsafe(24)
        self.game = default_game
        self.turns = {}
        self.job = None
        self.replay = None
        self.state_lock = Lock()
        self.picker_lock = Lock()
        self.trace_lock = Lock()
        self.closing = Event()
        self.windows = self.operations = 0
        self.close_at = None
        self.stopping = False
        super().__init__(("127.0.0.1", 0), Handler)

    def task_for(self, token):
        if token and self.replay and self.replay.task == token:
            return self.replay
        return self.job

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.server_port}"

    @contextmanager
    def operation(self):
        # Don't exit midway through a copy, archive write or worker launch.
        with self.state_lock:
            if self.closing.is_set():
                raise ValueError("测试机正在退出")
            self.operations += 1
        try:
            yield
        finally:
            with self.state_lock:
                self.operations -= 1

    def busy_reason(self):
        if plan_editor.active():
            return "战术方案正在游戏中编辑，请先保存并退出编辑窗口"
        if self.replay and not self.replay.done:
            return "请先完成或取消回放补抓"
        if self.job and not self.job.done:
            return "请先完成或取消正在运行的批次"
        if self.trace_lock.locked():
            return "请先完成或关闭正在采集的回放"
        return None

    def service_actions(self):
        # Called by serve_forever even when there is no HTTP traffic.
        with self.state_lock:
            if self.stopping or self.windows or self.operations or self.busy_reason():
                return
            if not self.closing.is_set() and (self.close_at is None or monotonic() < self.close_at):
                return
            self.closing.set()
            self.stopping = True
        # shutdown() waits for the serve_forever loop and must run off it.
        Thread(target=self.shutdown, daemon=True).start()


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
        try:
            self.end_headers()
            self.wfile.write(data)
        except ConnectionError:
            # A tab can close while a map is loading or a save is being copied.
            self.close_connection = True

    def failure(self, error, code=400):
        self.reply({"error": str(error)}, code=code)

    def watch_window(self):
        """Watch the page's actual connection, independent of background JS timers."""
        server = self.server
        if (self.headers.get("Origin", server.origin) != server.origin
                or "text/event-stream" not in self.headers.get("Accept", "")):
            return self.failure("请求不来自当前 Dom6Tester 窗口", 403)
        with server.state_lock:
            if server.closing.is_set():
                self.send_response(204)
                self.end_headers()
                return
            server.windows += 1
            server.close_at = None
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(b"retry: 750\n\n")
            while not server.closing.wait(1):
                self.wfile.write(b":\n\n")
            self.wfile.write(b"event: quit\ndata: ok\n\n")
        except OSError:
            pass  # Normal disconnect on navigation, closing a tab or browser exit.
        finally:
            with server.state_lock:
                server.windows -= 1
                if not server.windows:
                    server.close_at = monotonic() + server.disconnect_grace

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
            directory = chronicle.game_folder(local_path(args["output"][0]), args["entry"][0], game)
        elif job and job.directory:
            directory = job.directory
        else:
            raise ValueError("找不到测试结果")
        result = battle_view(directory, game, action, unit=args.get("unit", [None])[0],
                             offset=args.get("offset", [0])[0])
        if action == "battle-log":
            self.reply(result.read_bytes(), "application/gzip", attachment=result.name)
        else:
            self.reply(result)

    def do_GET(self):
        action, args = self.route()
        if action is None:
            return
        try:
            if action == "window":
                self.watch_window()
            elif action in ASSETS:
                name, kind = ASSETS[action]
                self.reply(game_snapshot.web_asset(name) or (STATIC / name).read_bytes(), kind)
            elif action == "codex":
                kind = args["kind"][0]
                n = 0 if kind == "index" else int(args["id"][0])
                value = inspector.lookup(kind, n, args.get("frame", ["1"])[0])
                self.reply(value, "image/png" if kind in inspector.IMAGE_KINDS else "application/json; charset=utf-8")
            elif action == "settings":
                self.reply({**desktop_settings(self.server.game), "game_data": game_snapshot.manifest(),
                            "flags": sorted(int(path.stem) for path in FLAGS.glob("*.png")
                                            if path.stem.isascii() and path.stem.isdecimal())})
            elif action.startswith("flags/"):
                flag = action.removeprefix("flags/")
                nation, extension = os.path.splitext(flag)
                if extension != ".png" or not nation.isascii() or not nation.isdecimal():
                    return self.failure("找不到国家旗帜", 404)
                path = FLAGS / flag
                if not path.is_file():
                    return self.failure("找不到国家旗帜", 404)
                self.reply(path.read_bytes(), "image/png")
            elif action == "batch-log":
                job, _, _, _ = chronicle.manifest(local_path(args["output"][0]), args["entry"][0])
                path = chronicle.checked(job, "batch.log")
                if not job.name.startswith("Arena") or not path.is_file():
                    raise ValueError("此批次没有运行日志")
                self.reply(path.read_bytes(), "text/plain; charset=utf-8", attachment=job.name + "-batch.log")
            elif action in ("plans", "plan-status", "manage-list"):
                output = local_path(args["output"][0])
                if action == "plans":
                    self.reply({"entries":plans.catalog(output)})
                elif action == "plan-status":
                    folder = plans.directory(output, args["entry"][0])
                    self.reply(plans.overview(folder, plans.record(folder), detail=True))
                else:
                    self.reply(archive_manage.listing(output))
            elif action in ("archive", "archive-detail", "archive-units"):
                output = local_path(args["output"][0])
                if action == "archive":
                    self.reply(chronicle.catalog(output))
                elif action == "archive-units":
                    self.reply(chronicle.unit_losses(output, args["entry"][0]))
                else:
                    self.reply(chronicle.describe(output, args["entry"][0], True))
            elif action in ("turn-backups", "turn-backup"):
                output = local_path(args["output"][0])
                self.reply(turn_archive.catalog(output) if action == "turn-backups"
                           else turn_archive.detail(output, args["snapshot"][0]))
            elif action == "games":
                root, _ = save_root(args["root"][0])
                self.reply(games_in(root, copies=args["copies"][0]=="1" if "copies" in args else None))
            elif action == "inspect":
                with self.server.operation():
                    path, params, info = inspect_source(args)
                token = secrets.token_urlsafe(12)
                with self.server.state_lock:
                    # Keep the opposite map available while browsing other campaigns.
                    retain = args.get("retain", [""])[0]
                    if retain in self.server.turns:
                        self.server.turns[retain] = self.server.turns.pop(retain)
                    self.server.turns[token] = (path, dict(info, engine_args=params))
                    while len(self.server.turns) > 16:
                        self.server.turns.pop(next(iter(self.server.turns)))
                planes = [{k: plane[k] for k in ("first", "last", "title")} for plane in info["planes"]]
                self.reply({**info, "planes": planes, "id": token})
            elif action in ("map-units", "map-flags"):
                _, info = self.server.turns[args["id"][0]]
                bundle = map_art.flag_bundle if action == "map-flags" else map_art.army_bundle
                data = bundle(info, int(args["index"][0]))
                self.reply(data, "application/octet-stream")
            elif action in ("plane", "map-art"):
                _, info = self.server.turns[args["id"][0]]
                if action == "plane":
                    data = plane_payload(info, int(args["index"][0]), game_snapshot.manifest().get("revision"),
                                         relief=args.get("relief") == ["1"])
                else:
                    data = game_snapshot.terrain()
                    if not data:
                        raise ValueError("未找到地图快照，请用 --update-game-data 启动")
                self.reply(data, "application/octet-stream")
            elif action == "progress":
                job = self.server.task_for(args.get("task", [None])[0])
                if "task" in args and (not job or args["task"][0] != job.task):
                    raise ValueError("任务已结束或已切换")
                self.reply(job.snapshot(int(args.get("offset", ["0"])[0])) if job
                           else {"events": [], "offset": 0, "done": True})
            elif action in ("battle-detail", "battle-events", "battle-log", "combat-log", "combat-analysis"):
                self.read_battle(action, args)
            else:
                self.failure("未知操作", 404)
        except (AttributeError, IndexError, KeyError, OSError, ValueError, TypeError,
                StopIteration, EOFError, zlib.error, subprocess.SubprocessError) as error:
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
            if not isinstance(data, dict):
                raise ValueError("请求内容无效")
            with self.server.operation():
                self.post_action(action, data)
        except (OSError, ValueError) as error:
            self.failure(error)

    def post_action(self, action, data):
        try:
            if action == "paths":
                self.reply(normalize_paths(data))
            elif action == "lldb-check":
                from .platforms.combat_capture import diagnose
                self.reply(diagnose(data.get("engine")))
            elif action == "pick-path":
                lock = self.server.picker_lock
                if not lock.acquire(blocking=False):
                    raise ValueError("已有一个系统选择器，请先完成选择")
                try:
                    result = pick_path(data["kind"], data["initial"])
                finally:
                    lock.release()
                self.reply(result)
            elif action in ("branch-plan", "edit-plan", "undo-plan", "import-plan", "manage-archive"):
                with self.server.state_lock:
                    reason = self.server.busy_reason()
                    if reason:
                        raise ValueError(reason)
                    output = local_path(data["output"])
                    if action == "manage-archive":
                        result = archive_manage.manage(output, data)
                    else:
                        entry = data["entry"]
                        if action == "branch-plan":
                            result = {"entry":plans.branch(output, entry, data, data.get("version"))}
                        elif action == "edit-plan":
                            result = plan_editor.start(output, entry, engine_file(data["engine"]))
                        elif action == "undo-plan":
                            result = plan_editor.undo(output, entry)
                        else:
                            job, _, _, _ = chronicle.manifest(output, entry)
                            restore = plans.import_opening if (job / "world.zip").is_file() else plans.import_job
                            result = {"entry":restore(output, job, data)}
                    self.reply(result)
            elif action == "copy-turn":
                self.reply(turn_archive.copy_to_main(local_path(data["output"]), data["snapshot"],
                                                     default_save_root(), data["name"]))
            elif action == "open-turn":
                from .jobs.viewer import open_turn
                open_turn(local_path(data["output"]), data["snapshot"], filename(data["turn"]),
                          engine_file(data["engine"]))
                self.reply({"ok": True})
            elif action == "turn-history":
                path, info = self.server.turns[data["id"]]
                output = local_path(data["output"])
                self.reply(turn_archive.collect(path, info, output, default_save_root()))
            elif action == "turn-sites":
                path, info = self.server.turns[data["id"]]
                self.reply(turn_archive.backfill_sites(path, info, local_path(data["output"])))
            elif action == "turn-trace":
                path, info = self.server.turns[data["id"]]
                index = data["index"]
                if type(index) is not int or not 0 <= index < len(info["battle_costs"]):
                    raise ValueError("请选择当前回合的战斗")
                battle = info["battle_costs"][index]
                query = {k: battle[k] for k in ("province", "attacker", "defender", "seed", "view_hash")}
                query["turn_hash"] = info["turn_hash"]
                query["auto"] = data.get("auto") is True
                if query["auto"] and data.get("password"):
                    if data.get("view") != battle["view_hash"]:
                        raise ValueError("回放视角已变更，请重新输入")
                    query["password"] = data["password"]
                if not self.server.trace_lock.acquire(blocking=False):
                    raise ValueError("已有回放正在采集，请先完成或关闭回放窗口")
                try:
                    result = call("turn-trace", path, *info["engine_args"], payload=query, timeout=360)
                finally:
                    self.server.trace_lock.release()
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
                    query = groups.setdefault((path, info["turn_hash"], info["engine_args"]), {"hash": info["turn_hash"], "attacker": data["attacker"],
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
                for (path, _, params), query in groups.items():
                    if not query["player"] and not query["enemy"]:
                        continue
                    preview = call("preview", path, *params, payload=query)
                    for side in ("player", "enemy"):
                        result[side].extend(preview[side])
                    result["stale_orders"] |= preview["stale_orders"]
                self.reply(result)
            elif action == "annotate":
                self.reply(chronicle.annotate(local_path(data["output"]), data))
            elif action in ("run", "series"):
                output = local_path(data["output"])
                if action == "series":
                    request = {"entries": data["entries"], "count": data["count"], "engine": data["engine"],
                               "compress": data.get("compress",True) is True, "capture": data.get("capture") is True,
                               "original": data.get("original") is True}
                    if "create" in data:
                        notes = chronicle.clean_notes(data["create"])
                        if not notes["title"] or len(data["entries"]) != 1 or data["count"] != 1:
                            raise ValueError("请选择一份测试记录并给方案命名")
                        request.update(prebattle=True, create=notes, original=False, compress=False)
                else:
                    path, info = self.server.turns[data["id"]]
                    other, view = self.server.turns[data.get("enemy_id", data["id"])]
                    request = data["request"]
                    for key in ("parent", "parent_revision", "plan_links", "original_config", "arena_world",
                                "plan_sources", "series", "series_index", "plan_digest", "origin_turn"):
                        request.pop(key, None)
                    sources = {}
                    for side, source in (("player", info), ("enemy", view)):
                        if source.get("plan") and (side == "player" or other != path):
                            sources[side] = {k:source["plan"][k] for k in ("id","hash")}
                    if sources:
                        request["plan_sources"] = sources
                    if request.get("mode") == "prebattle":
                        request["plan_notes"] = chronicle.clean_notes(data)
                        if not request["plan_notes"]["title"]:
                            raise ValueError("请给方案命名")
                    request.update(turn=str(path), turn_hash=info["turn_hash"],
                                   enemy_turn=str(other), enemy_hash=view["turn_hash"],
                                   nation_names={str(request[s]["nation"]): src["nations"][str(request[s]["nation"])]
                                                 for s, src in (("player", info), ("enemy", view))})
                request["engine"] = str(engine_file(request["engine"]))
                with self.server.state_lock:
                    if plan_editor.active():
                        raise ValueError("请先退出方案编辑窗口")
                    if self.server.job and not self.server.job.done:
                        raise ValueError("已有一批正在测试")
                    self.server.job = Job(request, output, action)
                    task = self.server.job.task
                self.reply({"started": True, "task": task})
            elif action == "recapture":
                from .jobs.recapture import selection
                output = local_path(data["output"])
                selection(output, data)
                key = "games" if "games" in data else "game"
                request = {"entry": data["entry"], key: data[key], "engine": str(engine_file(data["engine"]))}
                with self.server.state_lock:
                    if self.server.replay and not self.server.replay.done:
                        raise ValueError("已有补抓任务，请先完成或取消")
                    self.server.replay = Job(request, output, "recapture")
                    token = self.server.replay.task
                self.reply({"task": token})
            elif action == "cancel":
                job = self.server.task_for(data.get("task"))
                if job and ("task" not in data or job.task == data["task"]):
                    job.stop()
                self.reply({"ok": True})
            elif action == "open":
                from .jobs.viewer import open_save
                job = self.server.job
                game = data["game"]
                if "entry" in data:
                    directory = chronicle.game_folder(local_path(data["output"]), data["entry"], game)
                    engine = engine_file(data["engine"])
                elif job and job.directory and filename(game) == game:
                    directory, engine = job.directory, None
                else:
                    raise ValueError("没有选中的测试存档")
                # Keep the cleanup watcher in the long-lived desktop server.
                open_save(directory, game, engine, cleanup=True)
                self.reply({"ok": True})
            elif action == "quit":
                with self.server.state_lock:
                    reason = self.server.busy_reason()
                    if reason:
                        raise ValueError(reason)
                    self.reply({"ok": True})
                    self.server.closing.set()
            else:
                self.failure("未知操作", 404)
        except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError, StopIteration, subprocess.SubprocessError) as error:
            self.failure(error)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Dom6Tester 本地战斗测试机", allow_abbrev=False)
    parser.add_argument("--game", default="")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--update-game-data", nargs="?", const="start", choices=("start","only"),
                        help="从游戏重建数据和图片快照后启动。加 only 只更新并退出")
    parser.add_argument("--engine", metavar="PATH", help="更新快照使用的游戏程序或安装目录")
    args = parser.parse_args(argv)
    if args.engine and not args.update_game_data:
        parser.error("--engine 仅用于 --update-game-data")
    if args.update_game_data:
        import sqlite3
        import struct
        from .snapshot_build import refresh
        try:
            meta = refresh(args.engine, report=lambda msg: print(msg, flush=True))
        except (OSError, ValueError, KeyError, IndexError, struct.error, sqlite3.Error, zlib.error) as exc:
            parser.exit(1, f"更新失败，原有快照未替换。{exc}\n")
        c = meta["counts"]
        print(f"快照已更新 · {c['units']} 个单位 · {c['items']} 件物品 · {c['spells']} 条法术 · "
              f"{c['sprites']} 帧兵模\n{game_snapshot.FILE}", flush=True)
        if c.get("sites"):
            print(f"已更新 {c['sites']} 个魔法地点 · {c['site_images']} 帧地点图像"
                  f" · {c['site_markers']} 枚地图标记", flush=True)
        if meta["fallback_units"] or meta["missing_units"]:
            print(f"图鉴沿用底库图片 {len(meta['fallback_units'])} 个单位，"
                  f"保留无图条目 {len(meta['missing_units'])} 个。", flush=True)
        if args.update_game_data == "only":
            return
    with DesktopServer(args.game) as server:
        url = f"{server.origin}/{server.token}/"
        print(f"Dom6Tester  {url}", flush=True)
        if not args.no_browser:
            # A Finder launch has no console to fall back to if Safari never
            # connects. Console and --no-browser launches can wait indefinitely.
            if os.environ.get("DOM6_WINDOWLESS") == "1":
                server.close_at = monotonic() + 90
            Thread(target=open_frontend, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            for task in (server.replay, server.job):
                if task:
                    task.stop()


if __name__ == "__main__":
    main()
