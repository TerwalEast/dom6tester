"""Starting capitals, magic sites and Thrones of Ascension."""
from __future__ import annotations

from collections import defaultdict
import csv
from functools import lru_cache
import struct

from . import gamedata, game_snapshot
from .config import DATA_DIR


SITE_SIZE = 312
SITE_ANCHORS = {1: "The Smouldercone", 13: "The House of Fiery Justice", 192: "The Royal Academy"}
SITE_PATHS = "FAWESDNGBH"
CATALOGUE = DATA_DIR / "thrones.csv"


def _site_rows(data):
    """Identify the local site table by independent rows across desktop builds."""
    from . import inspector_game

    base = inspector_game.locate(data, SITE_SIZE, SITE_ANCHORS)
    for site in range(1, min(4096, (len(data) - base) // SITE_SIZE)):
        pos = base + site * SITE_SIZE
        name = data[pos:pos + 40].split(b"\0", 1)[0]
        if name == b"end":
            return
        if name:
            yield site, name.decode("utf-8", "replace"), data[pos:pos + SITE_SIZE]
    raise ValueError("未找到魔法地点表的结尾")


def site_table(data):
    result = {}
    for site, name, row in _site_rows(data):
        look, path, level, rarity = struct.unpack_from("<4h", row, 40)
        if path == -1:  # Reserved slots, including the repeated "The Empty Slot".
            continue
        if not (0 <= path < len(SITE_PATHS) and 0 <= level <= 9 and -1 <= look < 1000):
            raise ValueError(f"魔法地点 #{site} 的道系、等级或图组异常")
        # Effects can repeat (two gem incomes, several recruits, etc.).
        effects = [[k, v] for k, v in struct.iter_unpack("<qq", row[48:304]) if k]
        loc, = struct.unpack_from("<Q", row, 304)
        result[site] = dict(name=name, path=SITE_PATHS[path], level=level, rarity=rarity,
                            look=look, loc=loc, effects=effects, nations=[])
    return result


def site_book(data):
    from . import inspector_game

    table = site_table(data)
    for nation, row in inspector_game.nation_records(data):
        # Two parallel arrays. Attribute 52 can occur several times per nation.
        keys = struct.unpack_from("<200i", row, 176)
        values = struct.unpack_from("<200q", row, 976)
        for key, site in zip(keys, values):
            if key == 52:
                if site not in table:
                    raise ValueError(f"国家 #{nation} 的开局地点 #{site} 无效")
                table[site]["nations"].append(nation)
    return table


def site_sprite(row):
    # The game reads look as an unsigned short. Default (-1) uses frames
    # 0..3 by search level within the path's group. Group zero is empty.
    look = row["look"]
    frame = look if 0 <= look < 100 else min(3, max(0, row["level"]))
    return 1000 * (SITE_PATHS.index(row["path"]) + 1) + frame


@lru_cache(maxsize=1)
def sites():
    """Older portable snapshots only contain the throne subset."""
    table = game_snapshot.document("sites")
    if table:
        return {int(n): row for n, row in table.items()}
    try:
        with (DATA_DIR / "sites.csv").open(encoding="utf-8", newline="") as stream:
            return {int(r["id"]): dict(name=r["name"], path=r["path"], level=int(r["level"]),
                                       rarity=int(r["rarity"]), loc=int(r["loc"]), look=int(r["look"]),
                                       nations=list(map(int, r["nations"].split())),
                                       effects=[list(map(int, pair.split("="))) for pair in r["effects"].split()])
                    for r in csv.DictReader(stream, delimiter="\t")}
    except (OSError, KeyError, TypeError, ValueError, csv.Error):
        return {}


def throne_table(data):
    result = {site: dict(id=site, name=r["name"], level=r["rarity"] - 10)
              for site, r in site_table(data).items()
              if r["rarity"] in (11, 12, 13) and "Throne" in r["name"]}
    if not result:
        raise ValueError("无法识别王座数据表")
    return result


@lru_cache(maxsize=1)
def thrones():
    table = game_snapshot.document("thrones")
    if table:
        return {int(n): row for n, row in table.items()}
    entries = {n: dict(id=n) for n in range(1332, 1406)}
    try:
        with CATALOGUE.open(encoding="utf-8", newline="") as stream:
            rows = csv.DictReader(stream, delimiter="\t")
            entries.update({int(r["id"]): dict(id=int(r["id"]), name=r["name"], level=int(r["level"]))
                            for r in rows if r["name"] and r["level"] in ("1", "2", "3")})
    except (OSError, KeyError, TypeError, ValueError, csv.Error):
        # Retain known site IDs if the portable snapshot is unavailable.
        pass
    return entries


def attach(provinces, locations, participants):
    """Annotate geography without changing ownership, fog, armies or field data."""
    aliases = defaultdict(set)
    for number in participants:
        nation = gamedata.nations().get(number)
        if not nation or nation.era not in (1, 2, 3):
            continue
        era = ("", "EA", "MA", "LA")[nation.era]
        for name in (nation.name, f"{era} {nation.name}"):
            aliases[name.casefold()].add(number)

    catalogue = thrones()
    capitals = defaultdict(list)
    for num, (name, original, sites, points, claimant) in locations.items():
        record = provinces.get(str(num))
        if record is None:
            continue
        if record.get("hidden"):
            # Used only in the opt-in map view. Other views read 'name'.
            record["map_name"] = name
        elif known := [s for s in sites if s not in (0, 65535)]:
            record["sites"] = known
        candidates = aliases.get(name.casefold(), ())
        if (len(candidates) == 1 and name != original and original
                and original.isprintable() and "\ufffd" not in original):
            capitals[next(iter(candidates))].append((record, name, original))
        throne = next((catalogue[s] for s in sites if s in catalogue), None)
        if throne:
            # Keep view-specific state off the shared static site definition.
            mark = record["throne"] = throne.copy()
            if points in (1, 2, 3) and points == mark.get("level", points):
                mark["level"] = points
                if claimant == 0 or claimant in participants:
                    mark["claimant"] = claimant

    # A scenario can name a second province after a country. When ambiguous
    # leave both unmarked, even if one happens to have a friendly castle.
    for nation, choices in capitals.items():
        if len(choices) == 1:
            record, name, original = choices[0]
            record["capital"] = dict(nation=nation, name=name, original=original)
