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

from .. import arena_maps, battlefield, chronicle, plan_runs, plans
from .. import platforms
from ..desktop_jobs import run_worker
from .files import dump, emit, load, manifest, portable_settings
from .staging import stage_request
from .progress import batch_log, brief, read_stages


def publish(job, row, compress=False):
    game = row["game"]
    work = job / "work" / game
    arena_maps.compact(work / "user-data" / "maps" / game, row.get("world_game"))
    if row.get("opening"):
        if (job / "world.zip").exists():
            row.pop("opening")
        else:
            plans.copy_files(work / "user-data" / "maps" / game, job / "world_maps" / game)
            (work / "world.zip").rename(job / "world.zip")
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
    req = dict(payload["request"], mode="prebattle", count=1, compress=False, capture=False, original=False)
    notes = chronicle.clean_notes(payload)
    if not notes["title"]:
        raise ValueError("请给方案命名")
    job, hashes, source = stage_request(req, output)
    trials(job, req, hashes, source)
    entry = plans.import_job(output, job, notes)
    shutil.rmtree(job)
    return {"entry": entry}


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
    create = chronicle.clean_notes(payload["create"]) if "create" in payload else None
    digest = chronicle.plan_digest(output, entries[0]) if prebattle and not create else None
    if create is not None and (not prebattle or not create["title"]):
        raise ValueError("请选择一份测试记录并给方案命名")
    inputs = []
    for entry in entries:
        folder = chronicle.folder_for(output, entry)
        if not prebattle and folder.parent == plans.root(output):
            req = plan_runs.request(output, entry, payload["engine"], count)
            req["original"] = payload.get("original") is True
            inputs.append((folder, req, None, None))
        else:
            inputs.append(chronicle.snapshot(output, entry, for_battle=not prebattle))
    for _, settings, _, _ in inputs:
        battlefield.validate(settings.get("conditions", {}))
    if create and (inputs[0][0] / "world.zip").is_file():
        entry = plans.import_opening(output, inputs[0][0], create)
        emit(plan=entry, message="已从实际开战前的副本创建方案")
        return plans.directory(output, entry)
    series_id = None
    results = chronicle.checked(output, "results")
    results.mkdir(parents=True, exist_ok=True)
    for i, (parent, request, hashes, source) in enumerate(inputs, 1):
        started = time.monotonic()
        current = hashes is None
        if current:
            request.update(compress=payload.get("compress", True) is True, capture=capture)
            job, hashes, source = stage_request(request, output)
        else:
            job = Path(tempfile.mkdtemp(prefix="Arena" + time.strftime("%y%m%d") + "_", dir=results))
        series_id = series_id or job.name
        notes = chronicle.notes_for(parent)
        title = notes["title"] or (source + " · " + parent.name[-8:])
        req = dict(request, count=count, parent=parent.name, engine=payload["engine"], capture=capture)
        if prebattle:
            req.update(mode="prebattle", compress=False, plan_digest=digest)
            if create:
                req["parent"] = request.get("plan_links", {}).get("player", {}).get("id")
                req["created_from"] = parent.name
            label = title[:74] + " · 战前"
            emit(job=str(job), message="正在创建战术方案")
        else:
            req.update(mode="auto", series=series_id, series_index=i, compress=payload.get("compress", True) is True)
            label = title.removesuffix(" · 复测")[:74] + " · 复测" if parent.name.startswith("Arena") else title
            emit(job=str(job), group=i, title=title, message=f"正在测试第 {i} 组 · {title}")
        folders = ["source", "mods"]
        if req.get("opponent"):
            folders.append("opponent")
        if not current:
            for name in folders:
                shutil.copytree(parent / name, job / name)
            if req.get("original"):
                plan_runs.copy_original(parent, job, req["arena_world"])
        dump(job / "request.json", portable_settings(req))
        chronicle.write_notes(job, {"title": label, "tags": notes["tags"], "notes": notes["notes"]})
        trials(job, req, hashes, source, started=started)
        if create:
            entry = plans.import_job(output, job, create)
            shutil.rmtree(job)
            emit(plan=entry, message="战术方案已创建")
            return plans.directory(output, entry)
    return job


def run(request_path, output):
    started = time.monotonic()
    req = json.loads(load(request_path))
    notes = req.pop("plan_notes", None)
    if req["mode"] == "prebattle" and notes is not None:
        notes = chronicle.clean_notes(notes)
        if not notes["title"]:
            raise ValueError("请给方案命名")
    elif req["mode"] == "auto":
        req.setdefault("compress", True)
    job, hashes, source = stage_request(req, output)
    trials(job, req, hashes, source, started=started)
    if req["mode"] == "prebattle" and notes is not None:
        entry = plans.import_job(output, job, notes)
        emit(plan=entry, message="战术方案已创建")
        shutil.rmtree(job)


def trials(job, req, digests, source, *, started=None):
    started = time.monotonic() if started is None else started
    with batch_log(job, started) as report:
        count = 1 if req["mode"] == "prebattle" else int(req["count"])
        report(f"存档快照已就绪 · 耗时 {time.monotonic() - started:.2f} 秒",
               detail=f"{job.name} · {source} · 第 {req.get('source_turn', '?')} 回合 · {req['turn_name']}")
        attacker = req["attacker"]
        defender = "enemy" if attacker == "player" else "player"
        mods = ", ".join(Path(m).name for m in req.get("mods", ())) or "无"
        engine = f" · 引擎 {Path(req['engine']).name}" if req.get("engine") else ""
        report(f"正在准备 {count} 场 · 并行 {min(4, count)} 场",
               detail=f"{req[attacker]['nation']} 进攻 {req[defender]['nation']} · {req['terrain']}{engine} · Mod {mods}")
        _schedule(job, req, digests, source, count, report)


def _schedule(job, req, digests, source, count, report):
    rows = []
    failures = []
    seeds = set()
    signature = None

    def trial(number):
        path = job / f"attempt-{number:03d}.log"
        with path.open("wb") as handle:
            status = run_worker(job, number, handle)
        if status:
            # Only the last exception line belongs in the live UI. Preserve
            # the full traceback, including chained causes, in attempt-N.log.
            with path.open("rb") as handle:
                handle.seek(max(0, path.stat().st_size - 8192))
                tail = handle.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(brief(tail) if tail else f"测试进程退出 {status}")
        return json.loads(load(job / "work" / f"{job.name}_{number:03d}" / "result.json"))

    stages = {}
    last_update = time.monotonic()
    limit = min(4, count)
    with ThreadPoolExecutor(max_workers=limit) as pool:
        pending = {}
        attempt = 0
        while len(rows) < count:
            while len(pending) < min(limit, count - len(rows)):
                attempt += 1
                pending[pool.submit(trial, attempt)] = attempt
            done, _ = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
            for number in pending.values():
                offset, lines = read_stages(job, number, stages.get(number, 0))
                stages[number] = offset
                for line in lines:
                    report(f"试跑 {number} · {line}")
                    last_update = time.monotonic()
            if not done and time.monotonic() - last_update >= 10:
                active = "、".join(map(str, pending.values()))
                report(f"正在等待试跑 {active} · 已通过 {len(rows)} / {count} 场")
                last_update = time.monotonic()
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
                    reason = "测试进程超过 300 秒" if isinstance(error, subprocess.TimeoutExpired) else brief(error)
                    failures.append({"attempt": number, "error": reason})
                    # The builder handles its own recoverable host failures.
                    # Do not repeat an exhausted setup or an early victory.
                    retryable = any(marker in reason for marker in
                                    ("was not reached by the com chain", "种子重复", "起始阵容", "名单与编队"))
                    detail = f"试跑 {number} 失败 · {reason} · attempt-{number:03d}.log"
                    if not retryable:
                        raise RuntimeError(detail) from error
                    if len(failures) >= 12:
                        raise RuntimeError(f"已达到补跑上限 · {detail}") from error
                    report(f"准备补跑（{len(failures)}/12）· {detail}", retry=True)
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
                detail = f"试跑 {number}"
                if "seed" in row:
                    sizes = [row["sides"][str(row[key])]["starting_units"] for key in ("player", "enemy")]
                    detail += (f" · 种子 {row['seed']} · 我方 {sizes[0]} / 敌方 {sizes[1]}"
                               f" · 胜方 {row['winner']} · 结算 {row.get('host_seconds', '?')} 秒")
                report(f"已通过 {len(rows)} / {count} 场", detail=detail, result=row, summary=summary)
    report(f"已完成 {len(rows)} 场 · 补跑 {len(failures)} 次", done=True, job=str(job))
