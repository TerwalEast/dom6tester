"""Export completed prebattle jobs into the local game's savedgames directory."""
from __future__ import annotations

import filecmp
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from threading import Lock

from . import chronicle, gamedata, lineage, prebattle_orders
from .portable_paths import basename, filename, mod_name

_EXPORT_LOCK = Lock()
_TRIAL = lineage.TRIAL


def _entries(job):
    manifest = job / "batch_results.json"
    if job.is_symlink() or manifest.is_symlink() or (job / "savedgames").is_symlink():
        raise ValueError("战前存档路径无效")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    settings = data["settings"]
    if settings["mode"] != "prebattle":
        return
    for source, rows in data["battles"].items():
        for row in rows:
            match = _TRIAL.fullmatch(row["game"])
            if match and match[1] == job.name and row["mode"] == "prebattle":
                yield settings, source, row


def prebattle_list(output):
    entries = []
    for manifest in _manifests(output):
        try:
            for settings, source, row in _entries(manifest.parent):
                folder = manifest.parent / "savedgames" / row["game"]
                if folder.is_symlink() or not (folder / "ftherlnd").is_file():
                    continue
                labels = []
                for key in ("player", "enemy"):
                    nation = gamedata.nations().get(row[key])
                    labels.append(nation.name if nation else str(row[key]))
                entries.append({"game": row["game"], "source": source, "nations": labels,
                                "time": manifest.stat().st_mtime, "mods": settings["mods"],
                                "mod_names": [basename(m) for m in settings["mods"]]})
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            continue
    return sorted(entries, key=lambda entry: entry["time"], reverse=True)


def _entry(output, game):
    match = _TRIAL.fullmatch(game)
    if not match:
        raise ValueError("战前存档编号无效")
    job = chronicle.folder_for(output, match[1])
    for settings, _, row in _entries(job):
        if row["game"] == game:
            return job, settings, row
    raise ValueError("只能复制已生成的战前存档")


def _assets(folder):
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError(f"缺少有效的资源目录 {folder.name}")
    for asset in folder.rglob("*"):
        if asset.is_symlink():
            raise ValueError(f"资源包含外部链接 {asset.name}")
        if asset.is_file():
            yield asset


def _required_mods(job, mods):
    root = job / "mods"
    if root.is_symlink():
        raise ValueError("Mod 目录无效")
    for name in mods:
        dm = chronicle.checked(root, *mod_name(name).split("/"))
        if not dm.is_file() or dm.is_symlink():
            raise ValueError(f"缺少 Mod {name}")
        yield dm
        if dm.parent != root:
            for asset in _assets(dm.parent):
                if asset.suffix.lower() != ".dm" and asset.name not in ("dom6ws.tmp", "dom6ws_pfid"):
                    yield asset


def _manifests(output):
    for folder in chronicle.directories(output):
        if folder.name.startswith("Arena") and (folder / "batch_results.json").is_file():
            yield folder / "batch_results.json"


def prepared_game(output, entry):
    """Copies of a plan must share the same generated world, including its seed."""
    digest = chronicle.plan_digest(output, entry)
    for manifest in _manifests(output):
        try:
            for settings, _, row in _entries(manifest.parent):
                if settings.get("parent") != entry or settings.get("plan_digest") != digest:
                    continue
                save = manifest.parent / "savedgames" / row["game"]
                if not save.is_symlink() and (save / "ftherlnd").is_file():
                    return row["game"]
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            continue
    return None


def check_destination(root, name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", name) or name.lower() == "newlords":
        raise ValueError("副本名须以英文字母或数字开头，最多 40 个字符，可用下划线和短横线")
    destination = root / filename(name)
    if os.path.lexists(destination):
        raise ValueError(f"已有同名存档 {name}，请更换副本名")
    return destination


def copy_prebattle(output, game, root, name, *, plan=None):
    job, settings, row = _entry(output, game)
    if plan is not None and (settings.get("parent") != plan
                             or settings.get("plan_digest") != chronicle.plan_digest(output, plan)):
        raise ValueError("战前存档与所选方案不符，请重新打开档案")
    source = job / "savedgames" / game
    maps = job / "maps" / game
    if (source.parent.is_symlink() or maps.parent.is_symlink() or not (source / "ftherlnd").is_file()
            or not any(source.glob("*.trn")) or not (maps / f"{game}.map").is_file()
            or not (maps / f"{game}.d6m").is_file()):
        raise ValueError("战前存档或地图不完整")
    mods = root.parent / "mods"
    with _EXPORT_LOCK:
        destination = check_destination(root, name)
        missing = {}
        for asset in _required_mods(job, settings["mods"]):
            target = mods / asset.relative_to(job / "mods")
            if not target.resolve().is_relative_to(mods.resolve()):
                raise ValueError(f"Mod 路径无效 {target}")
            if not os.path.lexists(target):
                missing[target] = asset
            elif not target.is_file() or not filecmp.cmp(asset, target, shallow=False):
                raise ValueError(f"本机已有不同版本的文件，已停止复制：{target}")
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root, prefix=".dom6-export-") as temp:
            staged = Path(temp) / name
            staged.mkdir()
            # The engine reads local map files by their original embedded names.
            for folder in (source, maps):
                for asset in _assets(folder):
                    target = staged / asset.relative_to(folder)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if target.exists() and not filecmp.cmp(asset, target, shallow=False):
                        raise ValueError(f"地图文件重名 {target.name}")
                    shutil.copy2(asset, target)
            prebattle_orders.ensure_prebattle(staged, row)
            lineage.write_backup(staged, game, chronicle.describe(output, job.name))
            created = []
            try:
                for target, asset in missing.items():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as out:
                        created.append(target)
                        with asset.open("rb") as src:
                            shutil.copyfileobj(src, out)
                staged.rename(destination)
            except BaseException:
                for path in reversed(created):
                    path.unlink(missing_ok=True)
                raise
    return {"name": name, "path": str(destination),
            "turns": sorted(p.name for p in destination.glob("*.trn"))}
