"""Local experiment index. A manifest is authoritative, annotations are independent."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import tempfile
import zlib
from threading import Lock
from zipfile import ZIP_DEFLATED, ZipFile

from . import arena_maps, combat_journal, gamedata, lineage
from .portable_paths import basename, digest_names, filename, mod_name

ENTRY = re.compile(r"(?:Arena|Plan)[0-9]{6}_[a-z0-9_]{8}")
LOCK = Lock()
SIDES = ("player", "enemy")


def checked(folder, *parts):
    """Keep archive files under their own job, without following links."""
    for name in parts:
        folder = folder / filename(name)
        if folder.is_symlink():
            raise ValueError("档案中不能使用替身路径")
    return folder


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def folder_for(output, entry):
    if not ENTRY.fullmatch(entry):
        raise ValueError("无效的档案编号")
    root = "plans" if entry.startswith("Plan") else "results"
    job = checked(output, root, entry)
    return job if job.is_dir() else checked(output, entry)


def directories(output):
    seen = set()
    for root, prefix in (("plans","Plan"), ("results","Arena"), ("","")):
        base = checked(output, root) if root else output
        if not base.is_dir():
            continue
        for job in base.iterdir():
            if (job.name.startswith(prefix) and ENTRY.fullmatch(job.name)
                    and job.name not in seen and not job.is_symlink() and job.is_dir()):
                seen.add(job.name)
                yield job


def manifest(output, entry):
    job = folder_for(output, entry)
    plan = entry.startswith("Plan")
    data = read_json(checked(job, "plan.json" if plan else "batch_results.json"))
    settings = data["settings"]
    game, rows = next(iter(data["battles"].items()))
    if not plan and not rows:
        raise ValueError("档案中没有完成的场次")
    if settings["mode"] not in ("auto", "prebattle") or (plan and rows):
        raise ValueError("档案类型不正确")
    for row in rows:
        if not re.fullmatch(entry + r"_[0-9]{3,}", row["game"]):
            raise ValueError("档案中的场次编号不匹配")
        if any(row[side] != settings[side]["nation"] for side in SIDES):
            raise ValueError("档案中的交战国家不匹配")
    return job, data, game, sorted(rows, key=lambda row: row["attempt"])


def game_folder(output, entry, name):
    job, _, _, rows = manifest(output, entry)
    if not any(r["game"] == name for r in rows):
        raise ValueError("档案中没有该场战斗")
    return job


def compressed_replay(job, game):
    return checked(job, "replays", game + ".zip")


def pack_replay(job, game, source):
    """Write a verified replay directly from the new worker's transient data."""
    path = compressed_replay(job, game)
    path.parent.mkdir(exist_ok=True)
    temp = path.with_suffix(".tmp")
    with ZipFile(temp, "x", compression=ZIP_DEFLATED, compresslevel=4) as archive:
        for kind in ("savedgames", "maps"):
            folder = checked(source, kind, game)
            if not folder.is_dir():
                raise ValueError("缺少试验存档或地图")
            for file in folder.rglob("*"):
                if file.is_symlink():
                    raise ValueError("不能压缩含替身的目录")
                if file.is_file():
                    archive.write(file, file.relative_to(source))
    with ZipFile(temp) as archive:
        if archive.testzip() or f"savedgames/{game}/ftherlnd" not in archive.namelist():
            raise ValueError("回放压缩校验失败")
    temp.replace(path)


def copy_replay(job, game, viewer):
    """Only materialize the selected game's two trees in an empty viewer."""
    path = compressed_replay(job, game)
    if path.is_file():
        with ZipFile(path) as archive:
            for member in archive.infolist():
                parts = member.filename.split("/")
                if (len(parts) < 3 or parts[0] not in ("savedgames", "maps") or parts[1] != game
                        or "\\" in member.filename or ":" in member.filename):
                    raise ValueError("压缩回放中的路径无效")
                target = checked(viewer, *parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as src, target.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
    else:
        for kind in ("savedgames", "maps"):
            folder = checked(job, kind, game)
            if not folder.is_dir() or any(p.is_symlink() for p in folder.rglob("*")):
                raise ValueError("历史存档目录缺失或包含替身")
            shutil.copytree(folder, viewer / kind / game)
    arena_maps.expand(viewer / "maps" / game)
    if not (viewer / "savedgames" / game / "ftherlnd").is_file() or not (viewer / "maps" / game).is_dir():
        raise ValueError("找不到试验存档或地图")


def clean_notes(values):
    def trim(key, length):
        text = values.get(key, "")
        if not isinstance(text, str) or len(text) > length:
            raise ValueError(f"档案字段过长，最多 {length} 个字符")
        return text.strip()
    return {"title": trim("title", 80), "tags": trim("tags", 150), "notes": trim("notes", 2500)}


def notes_for(job):
    path = checked(job, "annotations.json")
    values = read_json(path) if path.is_file() else {}
    return {**clean_notes(values), "stars": values.get("stars", [])}


def annotate(output, payload):
    with LOCK:
        job, data, _, rows = manifest(output, payload["entry"])
        notes = notes_for(job)
        if "star" in payload:
            game = payload["star"]
            if not any(row["game"] == game for row in rows):
                raise ValueError("档案中找不到该场次")
            stars = set(notes["stars"])
            (stars.add if payload["enabled"] else stars.discard)(game)
            notes["stars"] = sorted(stars)
        else:
            notes.update(clean_notes(payload))
            if data.get("world") and not notes["title"]:
                raise ValueError("请填写方案名称")
        write_notes(job, notes)
        return notes


def write_notes(job, notes):
    path = checked(job, "annotations.json")
    with tempfile.NamedTemporaryFile(dir=job, mode="w", encoding="utf-8", delete=False) as f:
        json.dump(notes, f, ensure_ascii=False, indent=2)
    Path(f.name).replace(path)


def statistics(rows):
    """Use accepted trials, including partial jobs. Never average per-game ratios."""
    if not rows or "sides" not in rows[0]:
        return None
    n = len(rows)
    wins = sum(r["winner"] == r["player"] for r in rows)
    p = wins / n
    # Wilson score interval for a binomial proportion, two-sided 95%.
    z = 1.95996398454
    mid = (p + z*z / (2*n)) / (1 + z*z/n)
    radius = z * math.sqrt(p * (1-p) / n + z*z / (4*n*n)) / (1 + z*z/n)
    result = {"wins": wins, "rate": p, "interval": [max(0, mid-radius), min(1, mid+radius)]}
    gold = {}
    for side in SIDES:
        parts = [r["sides"][str(r[side])] for r in rows]
        gold[side] = sum(s["gold_loss"] for s in parts)
        result[side] = {field: sum(s[field] for s in parts)/n for field in
                        ("gold_loss", "lost_units", "lost_commanders", "starting_units", "starting_commanders")}
        result[side]["unpriced"] = sum(s.get("unpriced_losses", 0) for s in parts)
    result["net"] = (gold["enemy"] - gold["player"]) / n
    result["ratio"] = gold["enemy"]/gold["player"] if gold["player"] else None
    return result


def describe(output, entry, with_rows=False):
    job, data, source, rows = manifest(output, entry)
    s = data["settings"]
    plan = entry.startswith("Plan")
    names = {}
    for side in SIDES:
        nation = s[side]["nation"]
        label = gamedata.nations().get(nation)
        names[str(nation)] = s.get("nation_names", {}).get(str(nation)) or (label.name if label else str(nation))
    third = s.get("conditions", {}).get("dominion_nation")
    if third in gamedata.nations():
        names[str(third)] = gamedata.nations()[third].name
    turn_file = checked(job, "source", s["turn_name"])
    header = lineage.header_of(turn_file)
    turn = int.from_bytes(header[14:18], "little") if len(header) >= 18 else s.get("source_turn")
    if type(turn) is not int or not 0 <= turn <= 0xffffffff:
        turn = None
    hashes = digest_names(data.get("source_hashes", {}))
    other = s.get("opponent")
    if other:
        hashes.update({"opponent/" + k: v for k, v in digest_names(other["hashes"]).items()})
    def fingerprint(suffix):
        parts = sorted((name, digest) for name, digest in hashes.items() if name.endswith(suffix))
        if len(parts) < 2:
            return parts[0][1] if parts else None
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    if "origin_turn" in s and s.get("lineage"):
        # The staging turn belongs to the arena. Group results under the
        # campaign turn from which this plan was originally built.
        source, header, turn = s["lineage"][-1]["name"], b"", s["origin_turn"]
    chain = lineage.campaign(source, header, chain=s.get("lineage"), fallback=hashes.get(s["turn_name"]) or entry)
    item = dict(id=entry, kind="plan" if plan else s["mode"], game=source,
                campaign=chain[-1]["id"], lineage=chain,
                time=(job / ("plan.json" if plan else "batch_results.json")).stat().st_mtime,
                turn=turn, names=names, attacker=s["attacker"], terrain=s["terrain"], count=s["count"],
                conditions=s.get("conditions", {}), tracks=s.get("tracks", []),
                completed=len(rows), stats=statistics(rows), mods=[mod_name(m) for m in s.get("mods", [])],
                mod_names=[basename(m) for m in s.get("mods", [])], mod_hash=s.get("mod_hash"),
                turn_hash=fingerprint(".trn"), order_hash=fingerprint(".2h"),
                can_run=turn_file.is_file() and checked(job, "mods").is_dir() and s["turn_name"] in hashes,
                parent=s.get("parent"), series=s.get("series"), series_index=s.get("series_index"), **notes_for(job))
    if other:
        item["opponent"] = {k: other[k] for k in ("game", "source_turn", "turn_name", "observer")}
        item["can_run"] &= checked(job, "opponent", other["turn_name"]).is_file()
    item.update(plan_links=s.get("plan_links", {}), original=s.get("original", False),
                parent_revision=s.get("parent_revision"), compressed=s.get("compress", False))
    if item["original"]:
        item["can_run"] &= checked(job, "world.zip").is_file() and checked(job, "world_maps").is_dir()
    if plan and data.get("world"):
        from . import plans, plan_runs
        world = plans.overview(job, data, detail=with_rows)
        item.update(world=world, time=world["time"], turn_hash=data["world"]["hash"], order_hash=None,
                    can_run=not world["editing"] and not data["world"].get("error"))
        if with_rows and item["can_run"]:
            try:
                s = dict(s, **plan_runs.current(job, data))
                item.update(tracks=s["tracks"], conditions=s["conditions"])
            except (OSError, ValueError) as exc:
                item["can_run"] = False
                world["error"] = str(exc)
    if item["kind"] == "prebattle":
        folder = checked(job, "savedgames", rows[0]["game"])
        path = next(folder.glob("*.trn"), None)
        if path:
            signature, trial = lineage.identity(lineage.header_of(path))
            if trial == rows[0]["game"]:
                item["export_signature"] = signature
    for side in SIDES:
        spec = s[side]
        actual = rows[0].get("research", {}).get(str(spec["nation"])) if rows else None
        item[side] = {"nation": spec["nation"], "research": spec.get("research", {}), "actual": actual,
                      "picks": spec["picks"], "inherit": spec.get("inherit")}
    if with_rows:
        item["run_log"] = not plan and checked(job, "batch.log").is_file()
        item["opening"] = next((r["battle"] for r in rows if r.get("opening")), None)
        item["created_from"] = s.get("created_from")
        item["created_from_battle"] = s.get("created_from_battle")
        for row in rows:
            row.pop("opening", None)
            name = row["game"]
            row["packed"] = compressed_replay(job, name).is_file()
            row["save"] = row["packed"] or (checked(job, "savedgames", name, "ftherlnd").is_file()
                                            and checked(job, "maps", name).is_dir())
            row["detail"] = checked(job, "battle_details", name + ".json.gz").is_file()
            row["log"] = checked(job, "host_logs", name + ".log.gz").is_file()
            journal = checked(job, "combat_logs", name + ".json.gz")
            if journal.is_file() and not row.get("combat", {}).get("count"):
                try:
                    row["combat"] = combat_journal.archived_summary(journal, row)
                except (ValueError, OSError, EOFError, KeyError, TypeError, zlib.error) as exc:
                    row["combat"] = {"error": f"无法读取详细战斗日志：{exc}"}
            elif not journal.is_file() and row.get("combat", {}).get("count"):
                row["combat"] = {"error": "本场的详细战斗日志文件已丢失"}
        item["rows"] = rows
    return item


def catalog(output):
    entries = []
    skipped = 0
    for job in directories(output):
        try:
            entries.append(describe(output, job.name))
        except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError, StopIteration):
            skipped += 1
    entries.sort(key=lambda e: e["time"], reverse=True)
    return {"entries": entries, "folders": lineage.index(entries), "skipped": skipped}


def mod_digest(folder, names):
    checksum = hashlib.sha256()
    for name in names:
        path = checked(folder, *mod_name(name).split("/"))
        if not path.is_file():
            raise ValueError(f"快照缺少 Mod · {name}")
        checksum.update(name.encode("utf-8") + b"\0")
        checksum.update(hashlib.sha256(path.read_bytes()).digest())
    return checksum.hexdigest()


def plan_digest(output, entry):
    """Identify the frozen configuration, independent of editable shelf notes."""
    if not ENTRY.fullmatch(entry) or not entry.startswith("Plan"):
        raise ValueError("请选择战术方案")
    return hashlib.sha256(checked(folder_for(output, entry), "plan.json").read_bytes()).hexdigest()


def check_source(job, name, turn_name, digests):
    folder = checked(job, name)
    hashes = digest_names(digests)
    if (turn_name not in hashes or not folder.is_dir()
            or set(hashes) != {p.name for p in folder.iterdir()}):
        raise ValueError(f"{job.name} 缺少完整的存档快照")
    for filename, digest in hashes.items():
        file = checked(folder, filename)
        if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            raise ValueError(f"{job.name} 快照校验失败 · {name}/{filename}")


def snapshot(output, entry, *, for_battle=True):
    """Re-run only a self-contained snapshot, independent of the current live turn."""
    job, data, source, _ = manifest(output, entry)
    settings = data["settings"]
    picks = settings[settings["attacker"]]["picks"]
    if for_battle and picks and all((p.get("selection") or {}).get("commanders") == 0 for p in picks):
        raise ValueError(f"{entry} 未选择进攻指挥官，无法自动结算")
    check_source(job, "source", settings["turn_name"], data["source_hashes"])
    if other := settings.get("opponent"):
        check_source(job, "opponent", other["turn_name"], other["hashes"])
    mods = checked(job, "mods")
    if not mods.is_dir() or any(p.is_symlink() for p in mods.rglob("*")):
        raise ValueError(f"{entry} 的 Mod 目录缺失或包含替身")
    digest = mod_digest(mods, settings["mods"])
    if settings.get("mod_hash", digest) != digest:
        raise ValueError(f"{entry} 的 Mod 文件在保存后发生了变化")
    normalized = [mod_name(name) for name in settings["mods"]]
    if normalized != settings["mods"]:
        settings["mods"] = normalized
        digest = mod_digest(mods, normalized)
    settings["mod_hash"] = digest
    return job, settings, data["source_hashes"], source


def unit_losses(output, entry):
    """Aggregate by type and commander role, preserving missing-report coverage."""
    job, _, _, rows = manifest(output, entry)
    groups = {}
    covered = 0
    for row in rows:
        path = checked(job, "battle_details", row["game"] + ".json.gz")
        if not path.is_file():
            continue
        with gzip.open(path, "rt", encoding="utf-8") as f:
            losses = json.load(f)["losses"]
        covered += 1
        for side in SIDES:
            for unit in losses[str(row[side])]:
                if not unit["before"]:
                    continue
                key = (side, unit["type"], unit["commander"])
                group = groups.setdefault(key, dict(side=side, name=unit["name"], type=unit["type"],
                    commander=unit["commander"], before=0, lost=0, games=0, wiped=0))
                group["before"] += unit["before"]
                group["lost"] += unit["lost"]
                group["games"] += 1
                group["wiped"] += int(unit["lost"] >= unit["before"])
    return {"covered": covered, "units": list(groups.values())}
