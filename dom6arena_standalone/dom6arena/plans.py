"""Persistent, writable arena worlds. A branch keeps the internal game name:
map filenames, turn headers and order files all refer to that name."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
from pathlib import Path
import shutil
import tempfile
from threading import RLock
import time
from zipfile import ZIP_DEFLATED, ZipFile, BadZipFile

from . import arena_maps, chronicle, lineage, prebattle_orders, research, savecrc
from .jobs.files import dump, portable_settings
from .portable_paths import digest_names

LOCK = RLock()
FORMAT = 1
checked = chronicle.checked


def root(output):
    return checked(output, "plans")


def directory(output, entry):
    if not isinstance(entry, str) or not entry.startswith("Plan") or not chronicle.ENTRY.fullmatch(entry):
        raise ValueError("战术方案编号无效")
    return checked(root(output), entry)


def record(folder):
    data = chronicle.read_json(checked(folder, "plan.json"))
    world = data.get("world", {})
    if world.get("format") != FORMAT or not lineage.TRIAL.fullmatch(world.get("game", "")):
        raise ValueError("请先将旧快照转为可编辑的战术方案")
    return data


def save_folder(folder, data):
    return checked(folder, "savedgames", data["world"]["game"])


def plain_files(root, *, include_metadata=False):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("方案目录缺失或包含替身")
    for file in sorted(root.rglob("*")):
        if file.is_symlink() or not (file.is_dir() or file.is_file()):
            raise ValueError("方案中不能包含替身或特殊文件")
        if file.is_file() and (include_metadata or file.name != ".DS_Store"):
            yield file


def copy_files(src, dst):
    dst.mkdir(parents=True)
    for file in plain_files(src):
        target = dst / file.relative_to(src)
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(file, target)


def view_files(save):
    header = lineage.header_of(checked(save, "ftherlnd"))
    if len(header) < 38:
        raise ValueError("战术方案缺少世界存档")
    views = {}
    for path in sorted(save.glob("*.trn")):
        if path.is_symlink():
            raise ValueError("方案回合文件不能使用替身")
        raw = path.read_bytes()
        if raw[14:26] != header[14:26] or savecrc.fix(raw) != raw:
            raise ValueError(f"{path.name} 与当前方案不同步，请完成游戏内保存后再刷新")
        nation = research.file_nation(raw)
        if nation in views:
            raise ValueError("方案包含同一国家的重复回合文件")
        views[nation] = path
    if not views:
        raise ValueError("方案没有可用的国家回合文件")
    return int.from_bytes(header[14:18], "little"), views


def fingerprint(save):
    result = hashlib.sha256()
    for file in plain_files(save):
        if file.name == "ftherlnd" or file.suffix.lower() in (".trn", ".2h", ".d6m", ".map"):
            result.update(file.relative_to(save).as_posix().encode() + b"\0")
            result.update(hashlib.sha256(file.read_bytes()).digest())
    return result.hexdigest()


def pack_world(save, target):
    before = fingerprint(save)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / "world.zip"
        with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=4) as z:
            for file in plain_files(save):
                z.write(file, file.relative_to(save))
        with ZipFile(archive) as z:
            if z.testzip() or "ftherlnd" not in z.namelist() or fingerprint(save) != before:
                raise ValueError("游戏正在写入方案，请稍候再试")
        archive.replace(target)
    return before


def unpack_world(archive, target):
    if archive.is_symlink() or not archive.is_file():
        raise ValueError("方案版本已缺失")
    target.mkdir(parents=True)
    try:
        with ZipFile(archive) as z:
            for member in z.infolist():
                dest = checked(target, *member.filename.split("/"))
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(member) as src, dest.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
    except BadZipFile as exc:
        raise ValueError("方案版本损坏") from exc
    view_files(target)


def versions(folder):
    path = checked(folder, "versions.json")
    return chronicle.read_json(path) if path.is_file() else []


def version_file(folder, number):
    if type(number) is not int or number < 1 or number > 999999:
        raise ValueError("方案版本编号无效")
    return checked(folder, "versions", f"{number:06}.zip")


def require_idle(folder):
    from .plan_editor import editing
    if editing(folder):
        raise ValueError("方案正在游戏中编辑，请先保存并退出游戏窗口")


def freeze(folder, data, expected=None):
    """Save only states used by a trial or a fork. Re-use unchanged revisions."""
    with LOCK:
        require_idle(folder)
        save = save_folder(folder, data)
        key = fingerprint(save)
        if expected and key != expected:
            raise ValueError("方案自载入后已变更，请刷新方案再测试")
        records = versions(folder)
        for v in records:
            if v["hash"] == key and version_file(folder, v["number"]).is_file():
                return v
        turn, _ = view_files(save)
        n = len(records)+1
        file = version_file(folder, n)
        if key != pack_world(save, file):
            raise ValueError("方案正在变化，请刷新后重试")
        row = dict(number=n, hash=key, time=time.time(), turn=turn)
        dump(folder / "versions.json", [*records, row])
        return row


def overview(folder, data, *, detail=False):
    from .plan_editor import editing
    busy = editing(folder)
    world = data["world"]
    records = versions(folder)
    cfg = data["settings"]
    campaign = cfg["lineage"][-1]["name"] if cfg.get("lineage") else next(iter(data["battles"]))
    names = cfg.get("nation_names", {})
    row = dict(id=folder.name, title=chronicle.notes_for(folder)["title"] or folder.name,
               campaign=campaign, source_turn=cfg.get("origin_turn", cfg.get("source_turn")),
               versus=" × ".join(names.get(str(cfg[k]["nation"]), str(cfg[k]["nation"])) for k in chronicle.SIDES),
               files=world["files"], turn=world["turn"], time=world["updated"],
               editing=busy, undo=checked(folder, "undo.zip").is_file(),
               revision=next((r["number"] for r in records if r["hash"]==world.get("hash")), None),
               versions=len(records), parent=data["settings"].get("parent"))
    if detail:
        row["history"] = records
        row["error"] = world.get("error")
    return row


def catalog(output):
    rows = []
    base = root(output)
    if base.is_dir():
        for folder in base.iterdir():
            if (not folder.name.startswith("Plan") or not chronicle.ENTRY.fullmatch(folder.name)
                    or folder.is_symlink() or not folder.is_dir()):
                continue
            try:
                rows.append(overview(folder, record(folder)))
            except (ValueError, OSError, TypeError, KeyError, StopIteration):
                continue
    return sorted(rows, key=lambda x: x["time"], reverse=True)


def update_world(folder, data, *, initial=False):
    save = save_folder(folder, data)
    world = data["world"]
    turn, views = view_files(save)
    player = data["settings"]["player"]["nation"]
    enemy = data["settings"]["enemy"]["nation"]
    chosen = player or enemy
    files = [p.name for n,p in sorted(views.items(), key=lambda v: v[0] != chosen)]
    key = fingerprint(save)
    if initial or key != world.get("hash") or world.get("error"):
        world.update(turn=turn, files=files, hash=key, updated=time.time())
        world.pop("error", None)
        dump(folder / "plan.json", data)
    return key


@contextmanager
def _create(output, *, entry=None):
    base = root(output)
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".creating-", dir=base) as tmp:
        folder = Path(tempfile.mkdtemp(prefix="Plan"+time.strftime("%y%m%d")+"_", dir=tmp))
        dest = directory(output, entry or folder.name)
        yield folder, dest
        if dest.exists():
            raise ValueError("同一编号的方案已经存在")
        folder.rename(dest)


def _save(folder, data, notes):
    notes = chronicle.clean_notes(notes)
    if not notes["title"]:
        raise ValueError("请给方案命名")
    chronicle.write_notes(folder, notes)
    update_world(folder, data, initial=True)


def _retain_source(job, result, source):
    """Older manifests rely on a source turn which is not part of a playable world."""
    settings = result["settings"]
    if settings.get("lineage") and settings.get("source_turn") is not None:
        return
    name = settings["turn_name"]
    header = lineage.header_of(checked(job, "source", name))
    if not settings.get("lineage"):
        hashes = digest_names(result.get("source_hashes", {}))
        settings["lineage"] = lineage.campaign(source, header, fallback=hashes.get(name) or job.name)
    if settings.get("source_turn") is None and len(header) >= 18:
        settings["source_turn"] = int.from_bytes(header[14:18], "little")


def import_job(output, job, notes, *, entry=None):
    """Publish the fully built game atomically, without retaining its temporary job."""
    result = chronicle.read_json(checked(job, "batch_results.json"))
    source, rows = next(iter(result["battles"].items()))
    settings = result["settings"]
    if settings["mode"] != "prebattle" or len(rows) != 1 or rows[0].get("mode") != "prebattle":
        raise ValueError("只能从完整的战前存档创建方案")
    row = rows[0]
    game = row["game"]
    if not lineage.TRIAL.fullmatch(game) or game.rsplit("_",1)[0] != job.name:
        raise ValueError("战前原档与任务编号不匹配")
    _retain_source(job, result, source)
    with LOCK, _create(output, entry=entry) as (folder, dest):
        for name in ("savedgames","maps"):
            copy_files(checked(job, name, game), folder / name / game)
        copy_files(checked(job, "mods"), folder / "mods")
        maps = folder / "maps" / game
        if not (maps / arena_maps.MARKER).exists():
            arena_maps.compact(maps)
        if not (maps / (game + ".map")).is_file() or not arena_maps.resolve(maps / (game + ".d6m")).is_file():
            raise ValueError("方案的竞技场地图不完整")
        save = folder / "savedgames" / game
        prebattle_orders.ensure_prebattle(save, row)
        if entry:
            # Legacy conversion may have used this very plan to generate the world.
            settings.pop("parent", None)
        for k in ("plan_notes","plan_digest","series","series_index","engine","original"):
            settings.pop(k,None)
        data = dict(settings=portable_settings(settings), source_hashes=digest_names(result.get("source_hashes", {})),
                    battles={source: []}, world=dict(format=FORMAT, game=game, created=time.time(),
                    deployment=row.get("deployment",{}), initial_turn=row["turn"],
                    standby=row.get("standby_nation")))
        _save(folder, data, notes)
    return dest.name


def import_opening(output, job, notes):
    """Restore an actual pre-host state, even after replay trimming or a parent deletion."""
    _, data, source, rows = chronicle.manifest(output, job.name)
    cfg = data["settings"]
    original = cfg.pop("original", False)
    row = next((r for r in rows if r.get("opening")), {})
    world = cfg.pop("arena_world", {}) if original else row.get("opening", {})
    game = world.get("game", "")
    if (not lineage.TRIAL.fullmatch(game) or cfg["mode"] != "auto"
            or not original and row.get("game") != game):
        raise ValueError("此测试没有可用的战前世界快照")
    _retain_source(job, data, source)
    with LOCK, _create(output) as (stage, dest):
        save = stage / "savedgames" / game
        unpack_world(checked(job, "world.zip"), save)
        if fingerprint(save) != world["hash"]:
            raise ValueError("战前快照与测试时的状态不一致")
        if not original:
            prebattle_orders.ensure_prebattle(save, dict(row, turn=world["initial_turn"]))
            cfg["created_from_battle"] = row["battle"]
        maps = stage / "maps" / game
        copy_files(checked(job, "world_maps", game), maps)
        if not arena_maps.resolve(maps / (game + ".d6m")).is_file() or not (maps / (game+".map")).is_file():
            raise ValueError("战前快照的竞技场地图不完整")
        copy_files(checked(job, "mods"), stage / "mods")
        if cfg.get("mod_hash") and cfg["mod_hash"] != chronicle.mod_digest(stage / "mods", cfg["mods"]):
            raise ValueError("测试时使用的 Mod 文件已改变")
        world["created"] = time.time()
        for k in ("engine", "series", "series_index"):
            cfg.pop(k, None)
        parent = cfg.get("plan_links", {}).get("player", {}).get("id")
        cfg.update(parent=parent, created_from=job.name, count=1, capture=False, mode="prebattle")
        fresh = dict(settings=cfg, source_hashes=data["source_hashes"], battles={source: []}, world=world)
        _save(stage, fresh, notes)
    return dest.name


def branch(output, entry, notes, number=None):
    with LOCK:
        folder = directory(output, entry)
        data = record(folder)
        require_idle(folder)
        if number is None:
            number = freeze(folder, data)["number"]
        elif not any(number == row["number"] for row in versions(folder)):
            raise ValueError("没有此历史版本")
        with _create(output) as (stage, dest):
            save = save_folder(stage, data)
            unpack_world(version_file(folder, number), save)
            revision = next(r for r in versions(folder) if r["number"] == number)
            if fingerprint(save) != revision["hash"]:
                raise ValueError("方案版本与留存记录不一致，无法派生")
            copy_files(checked(folder, "maps"), stage / "maps")
            copy_files(checked(folder, "mods"), stage / "mods")
            data["world"]["created"] = time.time()
            link = dict(id=entry, revision=number, title=chronicle.notes_for(folder)["title"],
                        turn=revision["turn"], hash=revision["hash"])
            data["settings"].pop("created_from", None)
            data["settings"].pop("created_from_battle", None)
            data["settings"].update(parent=entry, parent_revision=number, plan_links={"player": link})
            _save(stage, data, notes)
        return dest.name
