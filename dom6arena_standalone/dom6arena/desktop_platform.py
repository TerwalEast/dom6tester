"""Optional local desktop integrations. No UI or debugger imports at startup."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys

from .platforms import current

from .platform_paths import (PROJECT, default_engine, default_output, default_save_root,
                             engine_file, local_path, save_root)

PICKERS = {"root": "选择 Dominions 6 存档目录", "engine": "选择 Dominions 6 游戏程序",
           "output": "选择测试输出目录"}


def picker_command(kind, folder):
    return current().picker_command(kind, folder)


def desktop_settings(preferred):
    host = current()
    picker = bool(picker_command("root", Path.home()))
    provider = host.capture()
    capture = provider is not None
    return dict(root=str(default_save_root()), engine=default_engine(), output=str(default_output()),
                preferred=preferred, native_picker=picker, is_default=True,
                capabilities=dict(picker=picker, combat_capture=capture, lldb_check=sys.platform == "darwin",
                                  replay_capture=callable(getattr(provider, "replay_command", None)),
                                  auto_replay=callable(getattr(provider, "auto_replay_command", None)),
                                  capture_hint=host.capture_hint if capture else ""))


def normalize_paths(values):
    root, preferred = save_root(values.get("root") or default_save_root())
    output = local_path(values.get("output") or default_output())
    if output.exists() and not output.is_dir():
        raise ValueError("输出位置必须是目录")
    engine = engine_file(values["engine"]) if values.get("engine") else ""
    return dict(root=str(root), preferred=preferred, output=str(output), engine=str(engine),
                is_default=root == default_save_root().resolve())


def pick_path(kind, initial):
    if not isinstance(kind, str) or kind not in PICKERS or not isinstance(initial, str):
        raise ValueError("无效的路径设置")
    try:
        path = local_path(initial)
    except ValueError:
        path = Path.home()
    folder = next((p for p in (path, *path.parents) if p.is_dir()), Path.home())
    command = picker_command(kind, folder)
    if not command:
        raise ValueError("当前环境无法打开系统选择器，请直接填写路径")
    process = subprocess.run(command, cwd=PROJECT, capture_output=True, encoding="utf-8", errors="replace")
    if process.returncode:
        raise ValueError("无法打开系统选择器，请直接填写路径")
    chosen = process.stdout.rstrip("\r\n")
    if not chosen:
        return {"path": None}
    path = local_path(chosen)
    preferred = ""
    if kind == "root":
        path, preferred = save_root(path)
    elif kind == "engine":
        path = engine_file(path)
    return {"path": str(path), "preferred": preferred}


def _tk_dialog(kind, folder):
    # Keep Tk on the main thread of a separate process, outside the HTTP server.
    import tkinter as tk
    from tkinter import filedialog
    window = tk.Tk()
    window.withdraw()
    try:
        options = dict(parent=window, title=PICKERS[kind], initialdir=folder)
        if kind == "engine":
            if filters := current().engine_filter:
                options["filetypes"] = filters
            result = filedialog.askopenfilename(**options)
        else:
            result = filedialog.askdirectory(**options)
        sys.stdout.buffer.write((result or "").encode("utf-8"))
    finally:
        window.destroy()


def open_frontend(url):
    current().open_frontend(url)


if __name__ == "__main__":
    _tk_dialog(*sys.argv[1:])
