"""One immutable, playable snapshot per campaign branch and turn."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
import shutil
import sqlite3
import tempfile
from threading import Lock

from . import chronicle, gamedata, lineage, research, savecrc, site_history, trn_parse

_LOCK = Lock()


def check_files(folder):
    result = {}
    for path in folder.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"存档包含链接或特殊文件 {path.name}")
        if path.is_file():
            stat = path.stat()
            result[path.relative_to(folder)] = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
    return result


def _copy_checked(turn, destination, digest):
    """Copy a whole save and reject changes during the transfer before publishing."""
    source = turn.parent
    before = check_files(source)
    shutil.copytree(source, destination, symlinks=True)
    copied = check_files(destination)
    if (before != check_files(source) or before.keys() != copied.keys()
            or any(copied[p][0] != before[p][0] for p in before)
            or hashlib.sha256((destination / turn.name).read_bytes()).hexdigest() != digest):
        raise ValueError("复制期间存档发生变化，请重新打开")


def _summary(profiles):
    return {k: {f: v[f] for f in ("levels", "points", "source")} for k, v in profiles.items()}


def _outside_save(root, turn):
    if root.resolve().is_relative_to(turn.parent.resolve()):
        raise ValueError("测试目录不能放在原存档内")


def _backup(turn, root, info, digest):
    folder = turn.parent
    number = info["turn"]
    _outside_save(root, turn)
    target = chronicle.checked(root, f"Turn_{number:04d}")
    destination = chronicle.checked(target, folder.name)
    marker = chronicle.checked(target, "snapshot.json")
    with _LOCK:
        if target.exists():
            if not destination.is_dir() or not marker.is_file():
                raise ValueError(f"已有不完整的备份目录 {target}")
            meta = json.loads(marker.read_text("utf-8"))
            if (not isinstance(meta, dict) or meta.get("turn") != number
                    or not chronicle.checked(destination, meta.get("file")).is_file()
                    or hashlib.sha256((destination / meta["file"]).read_bytes()).hexdigest() != meta.get("sha256")):
                raise ValueError(f"已有备份缺少原回合文件 {target}")
            return dict(created=False, path=str(destination))
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root, prefix=".copy-") as tmp:
            stage = Path(tmp) / "snapshot"
            _copy_checked(turn, stage / folder.name, digest)
            (stage / "snapshot.json").write_text(json.dumps(
                dict(turn=number, file=turn.name, sha256=digest, difficulty=info.get("difficulty"),
                     research=_summary(info.get("research", {}))), ensure_ascii=False), "utf-8")
            stage.rename(target)
    return dict(created=True, path=str(destination))


def _previous(root, output, branch, game):
    if root.is_dir():
        for snap in sorted(root.glob("Turn_*"), reverse=True):
            if not snap.is_symlink() and not (snap / game).is_symlink():
                yield snap / game, "backup"
    # Older jobs already have read-only source turns, but not a complete save.
    for job in sorted(chronicle.directories(output), reverse=True):
        try:
            request = chronicle.checked(job, "request.json")
            if not request.is_file() or request.stat().st_size > 4_194_304:
                continue
            data = json.loads(request.read_text("utf-8"))
            for folder, config in (("source", data), ("opponent", data.get("opponent") or {})):
                if config.get("lineage") and config["lineage"][-1]["id"] == branch["id"]:
                    yield chronicle.checked(job, folder), "job"
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            continue


def collect(turn, info, output, main):
    """Opening a copied snapshot is read-only. Only the game's own root is backed up."""
    raw = turn.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != info["turn_hash"] or savecrc.fix(raw) != raw:
        raise ValueError("回合文件已改变或校验失败")
    branch = lineage.from_save(turn.parent, raw)[-1]
    root = chronicle.checked(output, "turn_backups", branch["id"])
    result = dict(history=[])
    if info.get("plan"):
        return dict(history=[], site_history=site_history.current(info, raw))
    if info.get("snapshot"):
        # Archived sources are always read-only, including with a custom save root.
        result["snapshot"] = info["snapshot"]
    elif lineage.is_copy(turn.parent, raw):
        result["turn_copy"] = True
    elif turn.parent.parent.resolve() == main.resolve() and not turn.parent.is_symlink() and not turn.is_symlink():
        try:
            result["backup"] = _backup(turn, root, info, digest)
        except (OSError, ValueError, shutil.Error) as exc:
            result["backup_error"] = str(exc)
    found, backups = {}, set()
    for directory, source in _previous(root, output, branch, turn.parent.name):
        if source == "backup":
            match = re.fullmatch(r"Turn_([0-9]{4,10})", directory.parent.name)
            if match and 0 < int(match[1]) < info["turn"]:
                backups.add(int(match[1]))
            # Use the immutable snapshot's compact index so reopening a long
            # campaign does not require decoding every prior battle replay.
            try:
                marker = chronicle.checked(directory.parent, "snapshot.json")
                if marker.stat().st_size < 2**20:
                    meta = json.loads(marker.read_text("utf-8"))
                    n = meta["turn"]
                    if type(n) is int and n >= info["turn"]:
                        continue
                    first = chronicle.checked(directory, meta["file"])
                    if (type(n) is int and n > 0 and meta.get("research")
                            and lineage.identity(lineage.header_of(first))[0] == branch["signature"]):
                        found[n] = dict(turn=n, source=source, difficulty=meta.get("difficulty"),
                                        research=_summary(meta["research"]))
                        continue
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass
        for old in sorted(directory.glob("*.trn")):
            try:
                header = lineage.header_of(old)
                number = int.from_bytes(header[14:18], "little")
                if (not 0 < number < info["turn"] or number in found
                        or lineage.identity(header)[0] != branch["signature"]):
                    continue
                data = old.read_bytes()
                profiles = research.available_turn_levels(old, data)
                if profiles:
                    found[number] = dict(turn=number, source=source, difficulty=research.difficulty(data),
                                         research=_summary(profiles))
            except (OSError, ValueError):
                continue
    result["history"] = [found[n] for n in sorted(found, reverse=True)]
    try:
        _outside_save(output, turn)
        result["site_history"] = site_history.capture(output, branch["id"], info, raw, backups)
    except (OSError, ValueError, TypeError, KeyError, IndexError, sqlite3.Error) as exc:
        # Index storage is optional. Never fail inspection, backup or research with it.
        result["site_history"] = dict(site_history.current(info, raw), error=str(exc))
    return result


def _snapshot(output, key):
    """Resolve an opaque campaign/turn key inside turn_backups, including older snapshots."""
    match = re.fullmatch(r"([a-f0-9]{32})-(\d{1,10})", key)
    if not match:
        raise ValueError("回合备份编号无效")
    branch, number = match[1], int(match[2])
    root = chronicle.checked(output, "turn_backups", branch, f"Turn_{number:04d}")
    marker = chronicle.checked(root, "snapshot.json")
    if not marker.is_file() or marker.stat().st_size > 2**20:
        raise ValueError("回合备份索引无效")
    meta = json.loads(marker.read_text("utf-8"))
    if (not isinstance(meta, dict) or meta.get("turn") != number
            or not isinstance(meta.get("file"), str) or not meta["file"].endswith(".trn")
            or not isinstance(meta.get("sha256"), str)):
        raise ValueError("回合备份与索引不符")
    folders = [p for p in root.iterdir() if p.is_dir()]
    if len(folders) != 1:
        raise ValueError("无法确定备份存档文件夹")
    folder = chronicle.checked(root, folders[0].name)
    turn = chronicle.checked(folder, meta["file"])
    header = lineage.header_of(turn)
    nation = research.file_nation(header)
    if int.from_bytes(header[14:18], "little") != number or not lineage.identity(header)[0]:
        raise ValueError("存档回合与备份目录不符")
    return folder, turn, meta, nation, marker.stat().st_mtime


def catalog(output):
    """Read only indices and headers until the user selects a turn."""
    root = chronicle.checked(output, "turn_backups")
    entries, skipped = [], 0
    for branch in root.iterdir() if root.is_dir() else ():
        if branch.is_symlink() or not lineage.TOKEN.fullmatch(branch.name) or not branch.is_dir():
            continue
        for path in branch.glob("Turn_*"):
            try:
                match = re.fullmatch(r"Turn_([0-9]{4,10})", path.name)
                if not match or path.is_symlink():
                    raise ValueError("无效备份目录")
                key = f"{branch.name}-{int(match[1])}"
                folder, turn, meta, nation, stamp = _snapshot(output, key)
                entries.append(dict(id=key, campaign=branch.name, game=folder.name,
                                    turn=meta["turn"], file=turn.name, time=stamp, nation=nation))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                skipped += 1
    entries.sort(key=lambda entry: entry["time"], reverse=True)
    return dict(entries=entries, skipped=skipped, path=str(root))


def verified(output, key):
    folder, turn, meta, _, _ = _snapshot(output, key)
    raw = turn.read_bytes()
    if hashlib.sha256(raw).hexdigest() != meta["sha256"] or savecrc.fix(raw) != raw:
        raise ValueError("备份的原回合文件校验失败")
    return folder, turn, raw


def _site_view(output, branch, number, observer):
    """Only read the selected nation's file, even if a different view made the backup."""
    folder, first, meta, nation, _ = _snapshot(output, f"{branch['id']}-{number}")
    header = lineage.header_of(first)
    if lineage.identity(header)[0] != branch["signature"]:
        raise ValueError("备份与对局不符")
    if observer == nation:
        raw = first.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        # The original was validated before the immutable snapshot was published.
        if digest != meta["sha256"]:
            raise ValueError("备份的原回合文件校验失败")
        return digest, raw
    for path in sorted(folder.glob("*.trn")):
        if path == first or path.is_symlink():
            continue
        other = lineage.header_of(path)
        if other[14:26] != header[14:26] or lineage.identity(other)[0] != branch["signature"]:
            continue
        if research.file_nation(other) == observer:
            raw = path.read_bytes()
            if not raw.startswith(other) or savecrc.fix(raw) != raw:
                raise ValueError("备份中的国家回合校验失败")
            return hashlib.sha256(raw).hexdigest(), raw
    return None, None


def backfill_sites(turn, info, output):
    """A separate request lets the map open while old backups are being imported."""
    _outside_save(output, turn)
    raw = turn.read_bytes()
    if hashlib.sha256(raw).hexdigest() != info["turn_hash"]:
        raise ValueError("回合文件已改变，请重新打开")
    branch = lineage.from_save(turn.parent, raw)[-1]
    root = chronicle.checked(output, "turn_backups", branch["id"])
    numbers = {int(m[1]) for p in root.glob("Turn_*") if not p.is_symlink()
               and (m := re.fullmatch(r"Turn_([0-9]{4,10})", p.name))}
    try:
        return site_history.backfill(output, branch["id"], info, numbers,
                                     lambda n: _site_view(output, branch, n, info["nation"]))
    except sqlite3.Error as exc:
        raise ValueError(f"无法读取战报地点索引 · {exc}") from exc


def selected_view(output, key, filename):
    """Bind the chosen observer to this snapshot, even for identically named live turns."""
    folder, first, raw = verified(output, key)
    check_files(folder)
    selected, files = None, []
    for path, data, nation in research.matching_turns(first, raw):
        files.append(path.name)
        if path.name == filename:
            selected = (path, data, nation)
    if selected is None:
        raise ValueError("该国家的回合缺失或与备份不符")
    return (*selected, files)


def detail(output, key):
    folder, turn, raw = verified(output, key)
    names = gamedata.nations()
    views = []

    def side(report, key):
        n = report[key]
        name = names[n].name if n in names else ("独立势力" if not n else str(n))
        return dict(nation=n, name=name, before=sum(report["start"][n].values()),
                    after=sum(report["end"][n].values()))

    for path, data, nation in research.matching_turns(turn, raw):
        reports = []
        for report in trn_parse.battle_reports(data, None):
            reports.append(dict(province=report["province"], attacker=side(report, "attacker"),
                                defender=side(report, "defender")))
        views.append(dict(file=path.name, nation=nation, name=names[nation].name if nation in names else str(nation),
                          reports=reports))
    return dict(path=str(folder), views=views)


def copy_to_main(output, key, main, name):
    from .desktop_backup import _EXPORT_LOCK, check_destination
    folder, turn, raw = verified(output, key)
    if main.resolve().is_relative_to(folder.resolve()):
        raise ValueError("主存档目录不能放在备份内")
    origin = dict(lineage=lineage.from_save(folder, raw), turn=int.from_bytes(raw[14:18], "little"))
    with _EXPORT_LOCK:
        destination = check_destination(main, name)
        main.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=main, prefix=".dom6-export-") as tmp:
            staged = Path(tmp) / name
            _copy_checked(turn, staged, hashlib.sha256(raw).hexdigest())
            (staged / lineage.METADATA).unlink(missing_ok=True)
            lineage.write_backup(staged, lineage.identity(raw)[1], origin, snapshot_turn=turn.name)
            check_destination(main, name)
            staged.rename(destination)
    return dict(name=name, path=str(destination), turns=sorted(p.name for p in destination.glob("*.trn")))
