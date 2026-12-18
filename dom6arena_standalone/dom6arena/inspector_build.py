"""Build the offline library from a pinned Dom6 Inspector source ZIP.

    python3 -B -m dom6arena.inspector_build /path/to/dom6inspector.zip

No upstream JS is run. Keep the original tables, text, images and licence
alongside the lookup records. This does not touch the arena CSV exports.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
from zipfile import ZipFile
import zlib

from . import gamedata, recruitment_cost
from .inspector import DATABASE

REVISION = "68904be9da4a683e93ceff6ae457d430be2e43dd"
SOURCE = "https://github.com/larzm42/dom6inspector"
VERSION = "6.37"
PATHS = "FAWESDNGBH"
# Only effects whose argument directly names a monster. Enchantment numbers
# and negative random/terrain summon codes are not unit identifiers.
DIRECT_SUMMON = {"1", "21", "37", "38", "43", "50", "89", "93", "119", "137"}


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def spell_filename(name):
    return re.sub("[^a-zA-Z0-9-]", "", name) + ".txt"


def compile_data(z, db):
    root = f"dom6inspector-{REVISION}/"
    if z.comment != REVISION.encode() or root + "LICENSE" not in z.namelist():
        raise ValueError("Inspector ZIP 版本不匹配，请使用 " + REVISION)
    db.executescript("""
        CREATE TABLE source(path TEXT PRIMARY KEY, content BLOB NOT NULL);
        CREATE TABLE book(kind TEXT, number INTEGER, detail TEXT, PRIMARY KEY(kind, number));
        CREATE TABLE catalogue(id INTEGER PRIMARY KEY, content TEXT);
    """)
    assets = set()
    for f in z.infolist():
        if f.is_dir() or not f.filename.startswith(root):
            continue
        path = f.filename[len(root):]
        if not (path.startswith(("gamedata/", "images/")) or path in ("LICENSE", "README.md")):
            continue
        raw = z.read(f)
        if path.endswith(".png"):
            if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError(path)
        else:
            raw = zlib.compress(raw)
        db.execute("INSERT INTO source VALUES (?,?)", (path, raw))
        assets.add(path)

    def text(path):
        return z.read(root + path).decode("utf-8-sig").strip() if path in assets else ""

    def rows(table):
        file = text("gamedata/" + table + ".csv")
        if not file:
            raise ValueError("Missing table " + table)
        return csv.DictReader(io.StringIO(file), delimiter="\t")

    def table(name, key="id"):
        return {r[key]: r for r in rows(name)}

    def names(name, key="id"):
        return {n: r["name"] for n, r in table(name, key).items()}

    def put(kind, brief, **extra):
        db.execute("INSERT INTO book VALUES (?,?,?)",
                   (kind, brief["id"], encode({**brief, **extra})))
        index[kind].append(brief)

    nations = {k: ("", "EA ", "MA ", "LA ")[int(v["era"] or 0)] + v["name"]
               for k, v in table("nations").items() if v["era"] in ("1", "2", "3")}
    index = dict(unit=[], spell=[], nations=nations, version=VERSION, revision=REVISION)
    units = table("BaseU")
    schools = table("spells")
    effects = table("effects_spells", "record_id")
    effect_names = names("effects_info", "number")
    summoned = defaultdict(list)
    restrictions = defaultdict(list)
    for row in rows("attributes_by_spell"):
        if row["attribute"] == "278" and row["raw_value"] in nations:
            restrictions[row["spell_number"]].append(int(row["raw_value"]))
    for num, r in schools.items():
        effect = effects[r["effect_record_id"]]
        path = {}
        for k in ("1", "2"):
            i = int(r["path" + k])
            if 0 <= i < len(PATHS):
                path[PATHS[i]] = int(r["pathlevel" + k])
        brief = dict(id=int(num), name=r["name"], school=int(r["school"]),
                     level=int(r["researchlevel"]), paths=path, ritual=effect["ritual"] == "1",
                     nations=restrictions[num])
        target = effect["raw_argument"]
        summons = []
        if effect["effect_number"] in DIRECT_SUMMON and target in units:
            summons.append(int(target))
            summoned[target].append(int(num))
        def prose(prefix):
            return text("gamedata/spelldescr/" + spell_filename(prefix + r["name"]))
        put("spell", brief, description=prose(""), notes=prose("details"),
            effect=effect_names.get(effect["effect_number"], ""), summons=summons,
            raw={**r, **effect})

    weapons = names("weapons")
    armour = names("armors")
    recruits = defaultdict(set)
    leaders = set()
    for place in ("fort", "nonfort", "coast"):
        for role in ("leader", "troop"):
            for row in rows(place + "_" + role + "_types_by_nation"):
                key = row["monster_number"]
                if row["nation_number"] in nations:
                    recruits[key].add(int(row["nation_number"]))
                if role == "leader":
                    leaders.add(key)
    for num, r in units.items():
        uid = int(num)
        frames = [frame for frame in ("1", "2", "rider_1", "rider_2")
                  if f"images/sprites/{uid:04}_{frame}.png" in assets]
        paths = {key: int(r[key]) for key in PATHS if r.get(key) and int(r[key]) > 0}
        brief = dict(id=uid, name=r["name"], paths=paths, nations=sorted(recruits[num]),
                     hp=int(r["hp"] or 0), size=int(r["size"] or 0), sprite="1" in frames,
                     sacred=r.get("holy") == "1", god=int(r.get("startdom") or 0) > 0,
                     leader=num in leaders, summoned=bool(summoned[num]))
        local = gamedata.units().get(uid)
        prices = {}
        if local and local.name == r["name"]:
            for role, allowed in (("commander", gamedata.commander_units()), ("troop", gamedata.troop_units())):
                if uid in allowed:
                    price, basis = recruitment_cost.gold_price(uid, role == "commander")
                    if price is not None:
                        prices[role] = [price, basis]
        gear = [names[r[key]] for names, prefix, n in [(weapons, "wpn", 7), (armour, "armor", 4)]
                for i in range(1, n+1) if r.get(key := prefix + str(i)) in names]
        put("unit", brief, description=text(f"gamedata/unitdescr/{uid:04}.txt"), frames=frames,
            gear=gear, prices=prices, summonedBy=summoned[num], raw={k: v for k, v in r.items() if k and v})
    db.execute("INSERT INTO catalogue VALUES (1, ?)", (encode(index),))
    return dict(unit=len(units), spell=len(schools), pictures=sum(k.endswith(".png") for k in assets),
                sources=len(assets))


def build(archive, target=DATABASE):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp, ZipFile(archive) as z:
        output = Path(tmp) / target.name
        db = sqlite3.connect(output)
        try:
            db.execute("PRAGMA page_size=1024")
            with db:
                stats = compile_data(z, db)
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("Inspector 索引校验失败")
        finally:
            db.close()
        source = f"{SOURCE}/archive/{REVISION}.zip"
        notice = dict(source=source, revision=REVISION, version=VERSION,
                      sha256=hashlib.sha256(archive.read_bytes()).hexdigest(), **stats)
        for filename, value in [("LICENSE", z.read(f"dom6inspector-{REVISION}/LICENSE")),
                                ("source.json", (json.dumps(notice, indent=2)+"\n").encode())]:
            (target.parent / filename).write_bytes(value)
        output.replace(target)
        return notice


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    print(build(cli.parse_args().archive))
