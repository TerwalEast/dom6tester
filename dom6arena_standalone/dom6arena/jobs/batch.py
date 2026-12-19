"""Schedule trial workers and publish validated results."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from .. import battlefield, chronicle
from .. import platforms
from ..desktop_jobs import run_worker
from .files import dump, emit, load, manifest, portable_settings
from .staging import stage_request


def publish(job, row, compress=False):
    game = row["game"]
    work = job / "work" / game
    if compress:
        chronicle.pack_replay(job, game, work / "user-data")
    else:
        for kind in ("savedgames", "maps"):
            target = job / kind / game
            target.parent.mkdir(exist_ok=True)
            shutil.move(work / "user-data" / kind / game, target)
    log = work / "host.log.gz"
    if log.is_file():
        (job / "host_logs").mkdir(exist_ok=True)
        shutil.move(log, job / "host_logs" / f"{game}.log.gz")
    detail = work / "battle.json.gz"
    if detail.is_file():
        (job / "battle_details").mkdir(exist_ok=True)
        shutil.move(detail, job / "battle_details" / f"{game}.json.gz")
    combat = work / "combat.json.gz"
    if combat.is_file():
        (job / "combat_logs").mkdir(exist_ok=True)
        shutil.move(combat, job / "combat_logs" / f"{game}.json.gz")
    shutil.rmtree(work)


def save_plan(payload, output):
    req = payload["request"]
    notes = chronicle.clean_notes(payload)
    if not notes["title"]:
        raise ValueError("请给方案命名")
    job, hashes, source = stage_request(req, output, "Plan")
    chronicle.write_notes(job, notes)
    dump(job / "plan.json", manifest(req, hashes, {source: []}))
    return {"entry": job.name}


def series(payload, output):
    entries, count = payload["entries"], payload["count"]
    if (not isinstance(entries, list) or not entries or len(entries) != len(set(entries))
            or type(count) is not int or not 1 <= count <= 500):
        raise ValueError("请勾选方案并填写每组场数（1–500）")
    # Validate every input before creating the first job. One job at a time
    # keeps the existing four-engine concurrency limit across the whole series.
    prebattle = payload.get("prebattle") is True
    capture = not prebattle and payload.get("capture") is True
    if capture:
        platforms.require_capture().verify(payload["engine"])
    if prebattle and (len(entries) != 1 or count != 1):
        raise ValueError("每次只能为一个方案生成一份战前存档")
    digest = chronicle.plan_digest(output, entries[0]) if prebattle else None
    plans = [chronicle.snapshot(output, entry, for_battle=not prebattle) for entry in entries]
    for _, settings, _, _ in plans:
        battlefield.validate(settings.get("conditions", {}))
    series_id = None
    for i, (parent, request, hashes, source) in enumerate(plans, 1):
        job = Path(tempfile.mkdtemp(prefix="Arena" + time.strftime("%y%m%d") + "_", dir=output))
        series_id = series_id or job.name
        notes = chronicle.notes_for(parent)
        title = notes["title"] or (source + " · " + parent.name[-8:])
        req = dict(request, count=count, parent=parent.name, engine=payload["engine"], capture=capture)
        if prebattle:
            req.update(mode="prebattle", compress=False, plan_digest=digest)
            label = title[:74] + " · 战前"
            emit(job=str(job), message="正在生成战前存档")
        else:
            req.update(mode="auto", series=series_id, series_index=i, compress=payload.get("compress") is True)
            label = title.removesuffix(" · 复测")[:74] + " · 复测" if parent.name.startswith("Arena") else title
            emit(job=str(job), group=i, title=title, message=f"正在测试第 {i} 组 · {title}")
        folders = ["source", "mods"]
        if req.get("opponent"):
            folders.append("opponent")
        for name in folders:
            shutil.copytree(parent / name, job / name)
        dump(job / "request.json", portable_settings(req))
        chronicle.write_notes(job, {"title": label, "tags": notes["tags"], "notes": notes["notes"]})
        trials(job, req, hashes, source)


def run(request_path, output):
    req = json.loads(load(request_path))
    job, hashes, source = stage_request(req, output)
    trials(job, req, hashes, source)


def trials(job, req, digests, source):
    count = 1 if req["mode"] == "prebattle" else int(req["count"])
    rows = []
    failures = []
    seeds = set()
    signature = None

    def trial(number):
        path = job / f"attempt-{number:03d}.log"
        with path.open("wb") as handle:
            status = run_worker(job, number, handle)
        if status:
            raise RuntimeError("\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-9:]) or f"测试进程退出 {status}")
        return json.loads(load(job / "work" / f"{job.name}_{number:03d}" / "result.json"))

    limit = min(4, count)
    with ThreadPoolExecutor(max_workers=limit) as pool:
        pending = {}
        attempt = 0
        while len(rows) < count:
            while len(pending) < min(limit, count - len(rows)):
                attempt += 1
                pending[pool.submit(trial, attempt)] = attempt
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for work in done:
                number = pending.pop(work)
                try:
                    row = work.result()
                    if "seed" in row:
                        if row["seed"] in seeds:
                            raise ValueError("本批回放种子重复")
                        composition = {n: (s["starting_units"], s["starting_commanders"]) for n, s in row["sides"].items()}
                        if signature is not None and composition != signature:
                            raise ValueError("回放起始阵容和本批其它场次不一致")
                        signature = composition
                        seeds.add(row["seed"])
                except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
                    failures.append({"attempt": number, "error": str(error)})
                    emit(message=f"试跑 {number} 校验失败，准备补跑", error=str(error))
                    reason = str(error)
                    retryable = any(marker in reason for marker in
                                    ("unit2com inconsistency", "was not reached by the com chain",
                                     "种子重复", "起始阵容", "host failed", "名单与编队"))
                    if not retryable or len(failures) >= 12:
                        raise RuntimeError(f"生成失败，详见 {job}：\n{error}") from error
                    continue
                publish(job, row, req["mode"] == "auto" and req.get("compress") is True)
                row["attempt"] = number
                rows.append(row)
                for index, entry in enumerate(sorted(rows, key=lambda entry: entry["attempt"]), 1):
                    entry["battle"] = index
                ordered = sorted(rows, key=lambda r: r["attempt"])
                summary = {}
                if req["mode"] == "auto":
                    summary = {
                        "wins": dict(Counter(entry["winner"] for entry in ordered)),
                        "average_losses": {
                            nation: {
                                field: round(sum(entry["sides"][str(nation)][field] for entry in ordered) / len(ordered), 2)
                                for field in ("lost_units", "lost_commanders", "gold_loss", "unpriced_losses")
                            }
                            for nation in (row["player"], row["enemy"])
                        },
                    }
                dump(job / "batch_results.json",
                     manifest(req, digests, {source: ordered}, summary=summary, failures=failures))
                emit(message=f"已通过 {len(rows)} / {count} 场", result=row, summary=summary)
    emit(message="已完成", done=True, job=str(job))
