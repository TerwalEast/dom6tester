"""Read the locally packaged Inspector data, independent of the engine tables."""
from collections import Counter
from contextlib import closing
from functools import lru_cache
import base64
import csv
import io
import json
import re
import sqlite3
import zlib

from .armory import Armory
from .config import DATA_DIR

DATABASE = DATA_DIR / "inspector" / "library.sqlite3"
PATHS = "FAWESDNGBH"
IMAGE_KINDS = ("sprite", "item", "gem", "path")
NON_TRAITS = frozenset((
    "id name rt basecost rcost ressize rpcost holycost size hp prot mr mor str att def prec enc "
    "mapmove ap leader magicleader undeadleader startage maxage hand bow head body foot misc "
    "nametype fixedname unmountedspr drawsize speciallook startdom pathcost"
).split())


def trait_keys(raw):
    """Only include ability keys in the search index, not full template records."""
    keys = [key for key, value in raw.items()
            if len(key) > 1 and key not in NON_TRAITS and value not in (None, "")
            and (value not in ("0", 0) or key in {"eyes", "coldrec", "heatrec"})
            and not (key[-1].isdigit() and key.startswith(("wpn", "armor", "rand", "mask", "nbr", "link", "realm")))]
    if int(raw.get("mor") or 0) == 50 and "mindless" not in keys:
        keys.append("mindless")
    return keys


@lru_cache(maxsize=1)
def additions():
    root = DATABASE.parent
    try:
        patch = json.loads((root / "game.json").read_text(encoding="utf-8"))
        source = json.loads((root / "source.json").read_text(encoding="utf-8"))
        if patch["base"] == source["revision"]:
            return patch
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {}


def random_picks(raw):
    """Inspector stores independent rolls (nbr) separately from linked levels."""
    groups = []
    for key in sorted(raw):
        if not key.startswith("mask") or not key[4:].isdigit():
            continue
        suffix = key[4:]
        mask = int(raw[key] or 0)
        paths = "".join(p for i, p in enumerate(PATHS) if mask & (128 << i))
        chance, rolls, levels = (int(raw.get(k + suffix) or 0) for k in ("rand", "nbr", "link"))
        if paths and 0 < chance <= 100 and rolls > 0 and levels > 0:
            groups.append(dict(paths=paths, chance=chance, rolls=rolls, levels=levels))
    return groups


def path_odds(fixed, groups):
    """Marginal final level probabilities per path, before equipment or boosts."""
    result = {}
    for path in PATHS:
        applicable = [group for group in groups if path in group["paths"]]
        if not applicable:
            continue
        dist = {fixed.get(path, 0): 1.0}
        for group in applicable:
            probability = group["chance"] / (100 * len(group["paths"]))
            for _ in range(group["rolls"]):
                step = {}
                for level, weight in dist.items():
                    if probability < 1:
                        step[level] = step.get(level, 0) + weight * (1 - probability)
                    new = level + group["levels"]
                    step[new] = step.get(new, 0) + weight * probability
                dist = step
        result[path] = dict(sorted(dist.items()))
    return result


@lru_cache(maxsize=1)
def armory():
    with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        return Armory(db)


def _unit_detail(data):
    extra = unit_traits().get(data["id"], {})
    data = dict(data, combat=armory().unit(data["raw"]), recruitment=extra.get("recruitment"))
    if data["raw"].get("startitem"):
        data["startingItem"] = armory().starting_items.get(data["raw"]["startitem"])
    picks = random_picks(data["raw"])
    if picks:
        data = dict(data, picks=picks, odds=path_odds(data["paths"], picks))
    return json.dumps(data, ensure_ascii=False).encode()


@lru_cache(maxsize=1)
def unit_traits():
    """Small shared index for the existing offline pack, including local corrections."""
    templates = {}

    try:
        with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            for detail, in db.execute("SELECT detail FROM book WHERE kind='unit'"):
                u = json.loads(detail)
                templates[u["id"]] = u
        for u in additions().get("unit", {}).values():
            templates[u["id"]] = u
        gear = armory()
        result = {}
        for n, u in templates.items():
            raw = u["raw"]
            result[n] = dict(name=u["name"], gear=u["gear"], picks=random_picks(raw),
                             recruitment=gear.recruitment(u, templates), fields=trait_keys(raw))
    except (sqlite3.Error, ValueError, KeyError):
        return {}
    return result


@lru_cache(maxsize=1)
def items():
    """A missing optional catalogue must not prevent reading a save."""
    try:
        with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            row = db.execute("SELECT content FROM source WHERE path='gamedata/BaseI.csv'").fetchone()
            if not row:
                return {}
            data = zlib.decompress(row[0]).decode("utf-8-sig")
        return {int(r["id"]): (r["name"], r["type"])
                for r in csv.DictReader(io.StringIO(data), delimiter="\t")}
    except (sqlite3.Error, ValueError, KeyError, csv.Error, zlib.error):
        return {}


@lru_cache(maxsize=1)
def item_descriptions():
    # Inspector keys item prose by filename. Different items can share a name.
    files = {n: re.sub("[^a-zA-Z0-9-]", "", name) + ".txt"
             for n, (name, _) in items().items()}
    counts = Counter(files.values())
    unique = {name: n for n, name in files.items() if counts[name] == 1}
    notes = {}
    try:
        with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            for path, raw in db.execute("SELECT path, content FROM source WHERE path LIKE 'gamedata/itemdescr/%'"):
                n = unique.get(path.rsplit("/", 1)[-1])
                if n is not None:
                    notes[n] = zlib.decompress(raw).decode("utf-8-sig").strip()
    except (sqlite3.Error, ValueError, zlib.error):
        return {}
    return notes


def catalogue(content, patch):
    data = json.loads(content)
    if patch.get("base") == data["revision"]:
        for kind in ("unit", "spell"):
            fields = data[kind][0].keys()
            edits = patch[kind]
            data[kind] = [v for v in data[kind] if str(v["id"]) not in edits]
            data[kind].extend({k: row[k] for k in fields} for row in edits.values())
        data["supplement"] = True
    traits = unit_traits()
    data["relic"] = armory().catalogue
    for unit in data["unit"]:
        extra = traits.get(unit["id"])
        if extra:
            unit["fields"] = extra["fields"]
            if extra["recruitment"]:
                unit["recruitment"] = extra["recruitment"]
            if extra["picks"]:
                unit["picks"] = extra["picks"]
    return json.dumps(data, ensure_ascii=False, separators=(",",":")).encode()


@lru_cache(maxsize=256)
def lookup(kind, number=0, frame="1"):
    if kind not in ("index", "unit", "spell", "relic", *IMAGE_KINDS) or not 0 <= number < 100000:
        raise ValueError("无效的图鉴条目")
    if frame not in ("1", "2", "rider_1", "rider_2"):
        raise ValueError("无效的图鉴图像")
    if kind == "relic":
        record = armory().item(number)
        record["description"] = item_descriptions().get(number, "")
        return json.dumps(record, ensure_ascii=False).encode()
    patch = additions()
    local = patch.get("unit" if kind=="sprite" else kind, {}).get(str(number))
    if local:
        if kind == "unit":
            return _unit_detail(local)
        if kind != "sprite":
            return json.dumps(local, ensure_ascii=False).encode()
        if frame not in local["frames"]:
            raise ValueError("此姿态没有图像")
        image = patch["images"].get(f"{number}_{frame}")
        if image:
            return base64.b64decode(image, validate=True)
        number = local.get("sprite_from", number)
    try:
        with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            if kind in IMAGE_KINDS:
                if kind == "sprite":
                    image = f"images/sprites/{number:04}_{frame}.png"
                elif kind == "item":
                    image = f"images/items/item{number}.png"
                else:
                    if number >= len(PATHS) or (kind == "gem" and PATHS[number] == "H"):
                        raise ValueError("无效的魔法道")
                    image = f"images/magicicons/{kind.title()}_{PATHS[number]}.png"
                row = db.execute("SELECT content FROM source WHERE path=?", (image,)).fetchone()
            elif kind == "index":
                row = db.execute("SELECT content FROM catalogue WHERE id=1").fetchone()
            else:
                row = db.execute("SELECT detail FROM book WHERE kind=? AND number=?",
                                 (kind, number)).fetchone()
    except sqlite3.Error as exc:
        raise ValueError("本地图鉴不可用，请检查 data/inspector") from exc
    if not row:
        raise ValueError("当前图鉴没有这个条目")
    if kind=="index":
        return catalogue(row[0], patch)
    if kind == "unit":
        return _unit_detail(json.loads(row[0]))
    return row[0] if isinstance(row[0], bytes) else row[0].encode("utf-8")
