"""Freeze source turns, orders and mods for a plan or test series."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import tempfile
import time

from ..arena import arena_mods, independent
from .. import config, research
from .. import battlefield, chronicle, desktop_map, lineage, tracking
from .. import platforms, veterans
from ..turn_sources import mod_index, source_mods, checked_orders, selected_turns
from ..portable_paths import basename
from ..platform_paths import engine_file, mod_roots
from .files import dump, emit, portable_settings
from .inspection import map_assets


def stage_mods(raw, root, destination, engine=None):
    shutil.copytree(config.RESOURCES_DIR / "mods", destination)
    entries = []
    roots = mod_roots(root, engine)
    for path in source_mods(raw, root, engine):
        folder = destination / path.stem
        folder.mkdir()
        for asset in path.parent.iterdir() if path.parent not in roots else [path]:
            if asset.name.startswith("."):
                continue
            target = folder / asset.name
            if asset.is_dir():
                shutil.copytree(asset, target)
            elif asset.is_file():
                shutil.copy2(asset, target)
        entries.append(f"{folder.name}/{path.name}")
    # An explicit nonempty list selects the installed snapshot even without source mods.
    return arena_mods.resolve_mods(entries)


def stage_turn_mods(raw, root, destination, engine):
    """Replay the saved mod list as-is, without adding or replacing arena mods."""
    index = mod_index(root, engine)
    names, missing = arena_mods.save_mod_names(raw, index)
    if missing:
        raise ValueError("找不到存档所需 Mod：" + ", ".join(missing))
    roots = {*mod_roots(root, engine), config.RESOURCES_DIR / "mods"}
    destination.mkdir()
    copied = {}
    for name in names:
        folder = arena_mods.save_mod_folder(raw, name)
        source = next((p for p in index[name] if ("" if p.parent in roots else p.parent.name) == folder),
                      index[name][0])
        target = destination / folder
        if source.is_symlink():
            raise ValueError(f"Mod 文件包含链接 {name}")
        if folder and source.parent not in roots:
            if folder in copied:
                if source.parent != copied[folder]:
                    raise ValueError(f"Mod 来自不同目录 {folder}")
                continue
            if any(p.is_symlink() for p in source.parent.rglob("*")):
                raise ValueError(f"Mod 目录包含链接 {folder}")
            shutil.copytree(source.parent, target, ignore=shutil.ignore_patterns(".*", "dom6ws.tmp", "dom6ws_pfid"))
            copied[folder] = source.parent
        else:
            target.mkdir(exist_ok=True)
            shutil.copy2(source, target / name)


def stage_source(turn, target, picks=(), *, metadata=None):
    raw = turn.read_bytes()
    views = selected_turns(turn, raw, picks)
    files = set(turn.parent.glob("*.map"))
    pinned = {}
    for path, data, _, _ in views.values():
        pinned[path] = data
        orders, _, _ = checked_orders(path, data, picks)
        if orders:
            pinned[path.with_suffix(".2h")] = orders
    files.update(pinned)
    planes = map_assets(turn.parent, raw)
    if metadata is not None and planes:
        metadata["province_limit"] = max(p["last"] for p in planes)
    for plane in planes:
        files.add(Path(plane["map"]))
    target.mkdir()
    fingerprints = {}
    for path in sorted(files):
        data = path.read_bytes()
        if path in pinned and data != pinned[path]:
            raise ValueError("复制期间源存档发生变化，请重新开始。")
        if (target / path.name).exists():
            raise ValueError(f"存档快照文件名重复 {path.name}")
        (target / path.name).write_bytes(data)
        fingerprints[str(path)] = hashlib.sha256(data).hexdigest()
    if any(hashlib.sha256(Path(p).read_bytes()).hexdigest() != h for p, h in fingerprints.items()):
        raise ValueError("复制期间源存档发生变化，请重新开始。")
    return fingerprints


def stage_request(req, output, prefix="Arena"):
    tracking.marked(req)
    battlefield.validate(req.get("conditions", {}))
    desktop_map.battle_mask(req["terrain"])
    turn = Path(req.pop("turn")).resolve()
    second = req.pop("enemy_turn", None)
    enemy_hash = req.pop("enemy_hash", None)
    req.pop("opponent", None)
    other = Path(second).resolve() if second else turn
    if req["player"]["nation"] == req["enemy"]["nation"]:
        raise ValueError("双方需选择不同的国家")
    for side in ("player", "enemy"):
        research.normalize_levels(req[side].get("research", {}))
        for pick in req[side]["picks"]:
            if "formation" in pick:
                independent.selected(pick, independent.members(pick))
        if "inherit" in req[side]:
            req[side]["inherit"] = veterans.options(req[side]["inherit"])
    engine = engine_file(req["engine"])
    req["engine"] = str(engine)
    req["turn_name"] = turn.name
    count = 1 if req["mode"] == "prebattle" else int(req["count"])
    if not 1 <= count <= 500 or req["mode"] not in ("prebattle", "auto"):
        raise ValueError("测试场数须为 1–500")
    if prefix == "Arena" and req["mode"] == "auto" and req.get("capture") is True:
        platforms.require_capture().verify(engine)
    location = chronicle.checked(output, "results") if prefix == "Arena" else output
    location.mkdir(parents=True, exist_ok=True)
    job = Path(tempfile.mkdtemp(prefix=prefix + time.strftime("%y%m%d") + "_", dir=location))
    try:
        result = _freeze_request(req, job, prefix, turn, other, engine, enemy_hash)
        if req.get("plan_sources") or req.get("original"):
            from .. import plan_runs
            plan_runs.bind(req, output, job, turn, other)
            dump(job / "request.json", portable_settings(req))
        return result
    except Exception:
        # Only this newly created, unpublished snapshot belongs to the request.
        shutil.rmtree(job, ignore_errors=True)
        raise


def _freeze_request(req, job, prefix, turn, other, engine, enemy_hash):
    if prefix == "Arena":
        emit(job=str(job), message="正在固定存档快照")
    picks = req["player"]["picks"] + (req["enemy"]["picks"] if other == turn else [])
    digests = stage_source(turn, job / "source", picks, metadata=req)
    if ((req.get("turn_hash") and req["turn_hash"] != digests[str(turn)])
            or (other == turn and enemy_hash and enemy_hash != digests[str(turn)])):
        raise ValueError("游戏回合在地图载入后有变化，请重新读取存档并确认部队选择。")
    raw = (job / "source" / turn.name).read_bytes()
    req["turn_hash"] = digests[str(turn)]
    req["observer"] = research.file_nation(raw)
    req["lineage"] = lineage.from_save(turn.parent, raw)
    req["source_turn"] = int.from_bytes(raw[14:18], "little")
    if req.get("original"):
        from .. import plans
        src = req.get("plan_sources", {}).get("player")
        if not src or other != turn or req["mode"] != "auto":
            raise ValueError("请在原局测试中使用同一份可编辑方案")
        folder = plans.directory(job.parent.parent, src["id"])
        cfg = plans.record(folder)["settings"]
        req["mods"] = cfg["mods"]
        plans.copy_files(chronicle.checked(folder, "mods"), job / "mods")
        if cfg.get("mod_hash") and cfg["mod_hash"] != chronicle.mod_digest(job / "mods", req["mods"]):
            raise ValueError("方案的 Mod 文件发生变化，无法在原局结算")
    else:
        req["mods"] = stage_mods(raw, turn.parent.parent.parent, job / "mods", engine)
    req["mod_hash"] = chronicle.mod_digest(job / "mods", req["mods"])
    if other != turn:
        metadata = {}
        hashes = stage_source(other, job / "opponent", req["enemy"]["picks"], metadata=metadata)
        if enemy_hash and enemy_hash != hashes[str(other)]:
            raise ValueError("敌方回合文件已更新，请重新选择敌方存档")
        enemy_raw = (job / "opponent" / other.name).read_bytes()
        if raw[10:14] != enemy_raw[10:14]:
            raise ValueError("两份存档的游戏版本不同")
        paths = source_mods(enemy_raw, other.parent.parent.parent, engine)
        expected = [name for name in req["mods"] if not arena_mods.arena_managed_mod(name)]
        names = [p.name for p in paths]
        original = [basename(s) for s in expected]
        if names != original:
            raise ValueError("双方 Mod 或加载顺序不同。我方 " + (", ".join(original) or "原版")
                             + " · 敌方 " + (", ".join(names) or "原版"))
        for name, path in zip(expected, paths, strict=True):
            if (job / "mods" / name).read_bytes() != path.read_bytes():
                raise ValueError("双方同名 Mod 内容不同 · " + path.name)
        req["opponent"] = dict(game=other.parent.name, turn_name=other.name,
                               turn_hash=hashes[str(other)], source_turn=int.from_bytes(enemy_raw[14:18], "little"),
                               observer=research.file_nation(enemy_raw), hashes=hashes,
                               lineage=lineage.from_save(other.parent, enemy_raw), mods=names, **metadata)
    dump(job / "request.json", portable_settings(req))
    return job, digests, turn.parent.name
