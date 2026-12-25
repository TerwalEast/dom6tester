"""Preview and confirm precisely the same selection of local tester records."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from . import chronicle, plans
from .jobs.files import dump

REPLAYS = frozenset(("savedgames", "maps", "replays"))


def _item(job):
    # Never use a path supplied by the browser. In particular, a project root,
    # a turn backup or the user's own savedgames directory is not an entry.
    output = job.parent
    if job.name.startswith("Plan"):
        if (job / "plan.json").is_symlink():
            raise ValueError("无效的方案档案")
        folder, data, _, _ = chronicle.manifest(output, job.name)
        if folder != job:
            raise ValueError("方案路径不唯一")
        if data.get("world"):
            plans.require_idle(job)
        return "plan", data["settings"]
    if (job / "batch_results.json").exists():
        folder, data, _, _ = chronicle.manifest(output, job.name)
        if folder != job:
            raise ValueError("测试记录路径不唯一")
        return data["settings"]["mode"], data["settings"]
    if not any(job.iterdir()):
        return "incomplete", {}
    cfg = chronicle.read_json(chronicle.checked(job, "request.json"))
    if (cfg.get("mode") not in ("auto", "prebattle") or not cfg.get("turn_name")
            or not all(s in cfg for s in chronicle.SIDES) or not (job/"source").is_dir()):
        raise ValueError("未能识别此测试目录")
    return "incomplete", cfg


def _measure(job, replay_only=False):
    size = replay = 0
    mark = hashlib.sha256(job.name.encode())
    mark.update(str(job.stat().st_ino).encode())
    for f in plans.plain_files(job, include_metadata=True):
        rel = f.relative_to(job)
        st = f.stat()
        size += st.st_size
        if rel.parts[0] in REPLAYS:
            replay += st.st_size
        mark.update(f"{rel.as_posix()}\0{st.st_size}:{st.st_mtime_ns}:{st.st_ino}\n".encode())
    return (replay if replay_only else size), replay, mark.hexdigest()


def listing(output):
    result, skipped = [], 0
    for job in chronicle.directories(output):
        try:
            kind, cfg = _item(job)
            size, replay, _ = _measure(job)
            notes = chronicle.notes_for(job)
            ancestry = cfg.get("lineage", [])
            campaign = ancestry[-1]["name"] if ancestry else ""
            title = notes["title"] or " × ".join(cfg.get("nation_names", {}).values()) or job.name
            marker = "plan.json" if kind == "plan" else "batch_results.json"
            date = (job/marker) if (job/marker).exists() else job
            result.append(dict(id=job.name, kind=kind, title=title, campaign=campaign,
                               date=date.stat().st_mtime, size=size, parent=cfg.get("parent"),
                               replay=replay if kind=="auto" else 0, stars=len(notes["stars"])))
        except (ValueError, KeyError, OSError, TypeError, IndexError, AttributeError, StopIteration):
            skipped += 1
    return dict(items=sorted(result,key=lambda r:r["date"],reverse=True), skipped=skipped)


def _selection(output, payload):
    entries = payload["entries"]
    if (not isinstance(entries, list) or not entries or len(entries) > 10000
            or not all(isinstance(n,str) and chronicle.ENTRY.fullmatch(n) for n in entries)):
        raise ValueError("请选择有效的测试档案")
    selected = set(entries)
    action = payload.get("mode")
    if action not in ("trim","delete"):
        raise ValueError("未知的清理方式")
    trim = action == "trim"
    jobs = {j.name:j for j in chronicle.directories(output)}
    if selected - jobs.keys():
        raise ValueError("档案已移动或删除，请刷新列表")
    parents = {}
    if not trim:
        for name, job in jobs.items():
            if name in selected or name.startswith("Plan") or (job/"batch_results.json").is_file():
                try:
                    _, cfg = _item(job)
                    if cfg.get("parent"):
                        parents[name] = cfg["parent"]
                except (ValueError, OSError, KeyError):
                    if name in selected:
                        raise
        if payload.get("descendants") is True:
            while new := {k for k,p in parents.items() if p in selected} - selected:
                selected |= new
    edits = {}
    for name, parent in parents.items():
        if name in selected or parent not in selected:
            continue
        visited = set()
        while parent in selected:
            if parent in visited:
                raise ValueError("档案来源出现循环")
            visited.add(parent)
            parent = parents.get(parent)
        edits[name] = parent
    paths, types, fingerprints, size = [], Counter(), [], 0
    for name in sorted(selected):
        job = jobs[name]
        kind, _ = _item(job)
        if trim and kind != "auto":
            raise ValueError("只能精简自动或批量测试的回放")
        notes = chronicle.notes_for(job)
        if notes["stars"] and payload.get("include_stars") is not True:
            raise ValueError("所选记录中含收藏的场次，请取消勾选该记录或选择包含收藏")
        amount, _, mark = _measure(job, trim)
        size += amount
        types[kind] += 1
        fingerprints.append(mark)
        if trim:
            paths.extend(job/k for k in sorted(REPLAYS) if (job/k).is_dir())
        else:
            paths.append(job)
    consent = json.dumps([str(output.resolve()),action,fingerprints,edits,
                          payload.get("descendants") is True, payload.get("include_stars") is True],sort_keys=True)
    token = hashlib.sha256(consent.encode()).hexdigest()
    return paths, {jobs[k]:v for k,v in edits.items()}, dict(
        bytes=size, counts=dict(types), items=sorted(selected), moved=len(edits), token=token)


def manage(output, payload):
    with plans.LOCK, chronicle.LOCK:
        paths, edits, preview = _selection(output, payload)
        if "confirm" not in payload:
            return preview
        if payload["confirm"] != preview["token"]:
            raise ValueError("所选档案已改变，请重新核对清理范围")
        # Move all targets out of the index together. Roll back on a failed
        # rename or ancestry update before permanently releasing any files.
        temp = Path(tempfile.mkdtemp(prefix=".prune-", dir=output))
        moved, originals = [], {}
        try:
            for job, parent in edits.items():
                file = job / ("plan.json" if job.name.startswith("Plan") else "batch_results.json")
                originals[file] = file.read_bytes()
                data = json.loads(originals[file])
                req = data["settings"]
                req["parent"] = parent
                req.pop("parent_revision", None)
                dump(file, data)
            for i, path in enumerate(paths):
                dest = temp / f"{i}-{path.name}"
                path.rename(dest)
                moved.append((dest, path))
        except BaseException:
            # Leave the staging folder intact if the filesystem itself
            # prevents rollback. Never discard unrecovered saves on cleanup.
            for dest, path in reversed(moved):
                dest.rename(path)
            for file, raw in originals.items():
                file.write_bytes(raw)
            temp.rmdir()
            raise
        shutil.rmtree(temp)
        return preview
