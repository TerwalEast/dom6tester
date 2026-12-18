"""One immutable, playable snapshot per campaign branch and turn."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from threading import Lock

from . import chronicle, lineage, research, savecrc

_LOCK = Lock()


def _files(folder):
    result = {}
    for path in folder.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"存档包含链接或特殊文件 {path.name}")
        if path.is_file():
            stat = path.stat()
            result[path.relative_to(folder)] = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
    return result


def _summary(profiles):
    return {k: {f: v[f] for f in ("levels", "points", "source")} for k, v in profiles.items()}


def _backup(turn, root, info, digest):
    folder = turn.parent
    number = info["turn"]
    if root.resolve().is_relative_to(folder.resolve()):
        raise ValueError("测试目录不能放在原存档内")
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
            before = _files(folder)
            shutil.copytree(folder, stage / folder.name, symlinks=True)
            copied = _files(stage / folder.name)
            if (before != _files(folder) or before.keys() != copied.keys()
                    or any(copied[p][0] != before[p][0] for p in before)
                    or hashlib.sha256((stage / folder.name / turn.name).read_bytes()).hexdigest() != digest):
                raise ValueError("备份期间存档发生变化，请重新打开")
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
    for job in sorted(output.glob("*"), reverse=True):
        if job.is_symlink() or not job.name.startswith(("Plan", "Arena")):
            continue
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
    if turn.parent.parent.resolve() == main.resolve() and not turn.parent.is_symlink() and not turn.is_symlink():
        try:
            result["backup"] = _backup(turn, root, info, digest)
        except (OSError, ValueError, shutil.Error) as exc:
            result["backup_error"] = str(exc)
    found = {}
    for directory, source in _previous(root, output, branch, turn.parent.name):
        if source == "backup":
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
    return result
