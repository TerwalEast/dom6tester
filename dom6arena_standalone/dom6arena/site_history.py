"""Local, observer-specific history of magic sites in battle-start snapshots."""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
import sqlite3
import struct
from threading import Lock

from . import battlefield, chronicle, map_landmarks, trn_parse


DATABASE = "battle_sites.sqlite3"
_IMPORT = Lock()


def observations(raw):
    """One row per validated battle, including empty snapshots and repeated sites."""
    rows = []
    for start, end in trn_parse.vcr_ranges(raw):
        if start + 64 > end:
            continue
        # Follow-up battles can carry the province only in the secondary field.
        province = (struct.unpack_from("<I", raw, start + 11)[0]
                    or struct.unpack_from("<I", raw, start + 39)[0])
        if not 0 < province <= 65535:
            continue
        # _records checks the embedded province number at +60 and the land marker.
        for body, name, _ in battlefield._records(raw, province, (), replay=start):
            if body + 56 > end:
                continue
            slots = struct.unpack_from("<12H", raw, body)
            rows.append([province, battlefield._land_name(name),
                         [s for s in slots if s not in (0, 65535)]])
    return rows


@contextmanager
def _open(output):
    output.mkdir(parents=True, exist_ok=True)
    path = chronicle.checked(output, DATABASE)
    with closing(sqlite3.connect(path)) as db:
        # A rehost can change a turn already stored in an immutable backup.
        # Index both versions, keeping the live version for later turns.
        db.execute("""CREATE TABLE IF NOT EXISTS site_reports (
            digest TEXT PRIMARY KEY, battles TEXT NOT NULL) WITHOUT ROWID""")
        db.execute("""CREATE TABLE IF NOT EXISTS site_turns (
            campaign TEXT NOT NULL, nation INTEGER NOT NULL, turn INTEGER NOT NULL,
            digest TEXT REFERENCES site_reports(digest),
            PRIMARY KEY (campaign, nation, turn)) WITHOUT ROWID""")
        yield db


def _store(db, key, digest, raw, *, archived):
    # A NULL digest marks a backup without this nation's view. An empty
    # list, in contrast, records a file with no usable replays.
    if digest and not db.execute("SELECT 1 FROM site_reports WHERE digest=?", (digest,)).fetchone():
        payload = json.dumps(observations(raw), separators=(",", ":"), ensure_ascii=False)
        db.execute("INSERT OR IGNORE INTO site_reports VALUES (?,?)", (digest, payload))
    db.execute("""INSERT INTO site_turns VALUES (?,?,?,?)
                  ON CONFLICT(campaign,nation,turn) DO UPDATE SET digest=excluded.digest
                  WHERE (NOT ? OR site_turns.digest IS NULL) AND site_turns.digest IS NOT excluded.digest""",
               (*key, digest, archived))


def _combine(info, rows, available):
    turns, seen, provinces = [], set(), {}
    sites = {s for p in info.get("provinces", {}).values() for s in p.get("sites", ())}
    battles = 0
    for number, entries in rows:
        seen.add(number)
        if entries is None:
            continue
        turns.append(number)
        for province, name, ids in entries:
            battles += 1
            if ids or province in provinces:
                entry = provinces.setdefault(province, dict(reports=[]))
                entry["name"] = name
                entry["reports"].append([number, ids])
                sites.update(ids)
    catalogue = map_landmarks.sites() if sites else {}
    return dict(turns=turns, battles=battles, provinces=provinces,
                sites={s: {k: catalogue[s][k] for k in ("name", "path", "level", "map_tile")
                           if k in catalogue[s]}
                       for s in sites if s in catalogue},
                pending=len(set(available) - seen))


def current(info, raw):
    """Keep the map functional with a read-only output path or damaged index."""
    return _combine(info, [(info["turn"], observations(raw))], ())


def _summary(db, key, info, available=()):
    rows = db.execute("""SELECT turn, battles FROM site_turns t LEFT JOIN site_reports r
                         ON r.digest=CASE WHEN turn=? THEN ? ELSE t.digest END
                         WHERE campaign=? AND nation=? AND turn<=? ORDER BY turn""",
                      (info["turn"], info["turn_hash"], *key))
    return _combine(info, ((n, json.loads(payload) if payload is not None else None)
                           for n, payload in rows), available)


def capture(output, campaign, info, raw, available):
    """Called with the already verified observer bytes, never a merged army view."""
    key = (campaign, info["nation"], info["turn"])
    with _open(output) as db:
        saved = db.execute("SELECT digest FROM site_turns WHERE campaign=? AND nation=? AND turn=?",
                           key).fetchone()
        if saved != (info["turn_hash"],):
            with db:
                db.execute("BEGIN IMMEDIATE")
                _store(db, key, info["turn_hash"], raw, archived=bool(info.get("snapshot")))
        return _summary(db, key, info, available)


def backfill(output, campaign, info, numbers, read):
    """Import missing past turns off the map-loading path. A live capture wins races."""
    key = (campaign, info["nation"], info["turn"])
    with _IMPORT, _open(output) as db:
        seen = {n for n, in db.execute(
            "SELECT turn FROM site_turns WHERE campaign=? AND nation=? AND turn<?", key)}
        failed = []
        for number in sorted(set(numbers) - seen):
            if not 0 < number < key[2]:
                continue
            try:
                digest, raw = read(number)
                with db:
                    _store(db, (*key[:2], number), digest, raw, archived=True)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, struct.error):
                # Do not mark unreadable files as indexed. Retry on the next opening.
                failed.append(number)
                continue
        return dict(_summary(db, key, info), failed=failed)
