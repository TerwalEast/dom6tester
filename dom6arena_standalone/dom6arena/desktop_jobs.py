"""UTF-8 transport and lifecycle of the desktop backend and its child workers."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
from threading import Lock, Thread

from .platform_paths import PROJECT


def command(action, *args):
    return [sys.executable, "-B", "-u", "-X", "utf8", "-m", "dom6arena.desktop_backend", action, *map(str, args)]


def python_options():
    return dict(cwd=PROJECT, env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def call(action, *args, payload=None, timeout=90):
    child = subprocess.run(command(action, *args), **python_options(), capture_output=True,
                           input=None if payload is None else json.dumps(payload),
                           encoding="utf-8", errors="replace", timeout=timeout)
    if child.returncode:
        lines = (child.stderr or child.stdout).strip().splitlines()
        raise ValueError(lines[-1] if lines else "后端操作失败")
    if action != "open":
        return json.loads(child.stdout)


def stop_process(process, *, group=False):
    """Only terminate descendants of this request, never other game windows."""
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        tool = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
        stopped = subprocess.run([str(tool), "/PID", str(process.pid), "/T", "/F"],
                                 capture_output=True, timeout=15)
        if stopped.returncode and process.poll() is None:
            raise OSError("无法停止当前测试进程")
    elif group:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    else:
        process.terminate()


def _worker_exit(_signum, _frame):
    # Unwind the engine launcher's finally block before exiting on timeout.
    raise SystemExit(1)


def install_worker_cleanup():
    if sys.platform != "win32":
        signal.signal(signal.SIGTERM, _worker_exit)


def run_worker(job, number, handle):
    process = subprocess.Popen(command("worker", job, number), **python_options(),
                               stdout=handle, stderr=subprocess.STDOUT)
    try:
        return process.wait(timeout=300)
    except subprocess.TimeoutExpired:
        stop_process(process)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        raise


class Job:
    def __init__(self, request, output, action="run"):
        self.task = secrets.token_urlsafe(16)
        self.events = []
        self.lock = Lock()
        self.directory = None
        self.done = self.cancelled = False
        data = json.dumps(request, ensure_ascii=False)
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as handle:
            self.path = Path(handle.name)
            handle.write(data)
        try:
            self.process = subprocess.Popen(command(action, self.path, output), **python_options(),
                                            encoding="utf-8", errors="replace", stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, start_new_session=sys.platform != "win32")
        except OSError:
            self.path.unlink(missing_ok=True)
            raise
        Thread(target=self.read, daemon=True).start()

    def read(self):
        try:
            with self.process.stdout as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        event = None
                    if not isinstance(event, dict):
                        event = {"line": line.rstrip()}
                    with self.lock:
                        # Only the backend uses the filesystem path. A browser
                        # identifies an archive solely by its portable entry ID.
                        directory = event.pop("job", None)
                        if isinstance(directory, str) and directory:
                            self.directory = Path(directory)
                            event["entry"] = self.directory.name
                        self.events.append(event)
        finally:
            code = self.process.wait()
            try:
                self.path.unlink(missing_ok=True)
            except OSError as error:
                print(f"无法清理临时请求 {error}", file=sys.stderr)
            with self.lock:
                self.events.append({"exit": code, "cancelled": self.cancelled})
                self.done = True

    def snapshot(self, offset):
        with self.lock:
            if not 0 <= offset <= len(self.events):
                raise ValueError("无效的进度位置")
            return {"events": self.events[offset:], "offset": len(self.events), "done": self.done}

    def stop(self):
        with self.lock:
            if not self.cancelled and self.process.poll() is None:
                stop_process(self.process, group=True)
                self.cancelled = True

