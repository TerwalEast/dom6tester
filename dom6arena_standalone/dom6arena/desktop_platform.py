"""Optional local desktop integrations. No UI or debugger imports at startup."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import webbrowser

from .platform_paths import (PROJECT, default_engine, default_output, default_save_root,
                             engine_file, local_path, save_root)

PICKERS = {"root": "选择 Dominions 6 存档目录", "engine": "选择 Dominions 6 游戏程序",
           "output": "选择测试输出目录"}


def picker_command(kind, folder):
    if sys.platform == "darwin":
        script = Path(__file__).with_name("desktop_pick_path.js")
        if script.is_file() and Path("/usr/bin/osascript").is_file():
            return ["/usr/bin/osascript", "-l", "JavaScript", str(script), kind, str(folder)]
    elif ((sys.platform == "win32" or os.getenv("DISPLAY"))
          and importlib.util.find_spec("tkinter") and importlib.util.find_spec("_tkinter")):
        return [sys.executable, "-B", "-X", "utf8", "-m", "dom6arena.desktop_platform", kind, str(folder)]
    return None


def desktop_settings(preferred):
    from .combat_capture import available
    picker = bool(picker_command("root", Path.home()))
    capture = available()
    return dict(root=str(default_save_root()), engine=default_engine(), output=str(default_output()),
                preferred=preferred, native_picker=picker, is_default=True,
                capabilities=dict(picker=picker, combat_capture=capture,
                                  capture_hint="使用 LLDB 采集，首次运行可能需要开发者工具授权。" if capture else ""))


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
            if sys.platform == "win32":
                options["filetypes"] = [("Dominions 6", "*.exe")]
            result = filedialog.askopenfilename(**options)
        else:
            result = filedialog.askdirectory(**options)
        sys.stdout.buffer.write((result or "").encode("utf-8"))
    finally:
        window.destroy()


def open_frontend(url):
    if sys.platform != "darwin":
        webbrowser.open(url)
        return
    try:
        subprocess.run(["/usr/bin/open", "-b", "com.apple.Safari", url], check=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        print("无法自动打开 Safari，请将上方的本机地址粘贴到 Safari 地址栏。", file=sys.stderr, flush=True)


if __name__ == "__main__":
    _tk_dialog(*sys.argv[1:])

