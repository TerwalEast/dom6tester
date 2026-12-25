"""Synthetic format-641 turns. No game installation or private saves required."""
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dom6arena.arena import god_records, turn_picks
from dom6arena.jobs import inspection, trial, staging, viewer
from dom6arena import desktop_web, lineage, turn_archive, turn_sources
from dom6arena import research, savecrc, site_history, trn_parse


ATLANTIS = (6, 4, 5, 5, 4, 4, 0)
MEKONE = (5, 5, 3, 6, 3, 2, 0)


def record(nation, levels, queue=()):
    spells = struct.pack("<I3H", nation, 244, 245, 65535)
    slots = list(queue) + [-1] * (20 - len(queue))
    return spells + struct.pack("<8H32x20hBBH", *levels, 0, *slots, 2, 1, 65535)


def replay(levels=MEKONE, *, queue=(), version=4, truncated=False):
    header = trn_parse.VCR_MAGIC + struct.pack("<4I", version, 203, 88, 6)
    table = b"".join(record(n, (0,) * 7) for n in range(5))
    table += record(6, levels, queue) + record(70, (1,) * 7) + record(88, ATLANTIS)
    tail = b"" if truncated else research.VECTOR_END
    return header + research.VECTOR_END + table + tail + trn_parse.BCD_HEAD


def turn(*replays, nation=88, levels=ATLANTIS, number=37, game=b"Bananas", queue=()):
    header = research.TURN_MAGIC + struct.pack("<4x5I8x", 641, number, 1, 123, nation)
    name = bytes(x ^ 79 for x in game + b"\0")
    data = header + name + record(nation, levels, queue) + research.VECTOR_END
    return savecrc.fix(data + b"".join(replays) + b"\0\0")


class ResearchSources(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "mid_atlantis.trn"

    def test_school_zero_and_terminator_in_private_and_replay_queues(self):
        raw = turn(replay(queue=(2, 4, 4, 0, 0, -1, 6)), queue=(0, 4, 0))
        profiles = research.available_turn_levels(self.path, raw)
        self.assertEqual(profiles[88]["queue"], ("conj", "enc", "conj"))
        self.assertEqual(profiles[6]["queue"], ("evo", "enc", "enc", "conj", "conj"))
        self.assertEqual(profiles[6]["queue_source"], "replay")
        self.assertEqual(profiles[70]["queue"], ())

    def test_queue_disagreement_does_not_hide_progress(self):
        raw = turn(replay(queue=(2,)), replay(queue=(4,)))
        profiles, conflicts = research.turn_profiles(self.path, raw)
        self.assertFalse(conflicts)
        self.assertTrue(profiles[6]["queue_conflict"])
        self.assertIsNone(profiles[6]["queue"])
        self.assertEqual(profiles[6]["levels"]["evo"], 3)
        self.assertEqual(profiles[6]["points"]["evo"], 0)

    def test_full_invalid_and_empty_queues_are_distinct(self):
        def read(queue):
            return research.find_turn_research(turn(queue=queue)).queue
        self.assertEqual(read((-1,) + (0,) * 19), ())
        self.assertEqual(len(read((0, 1, 2, 3, 4, 5, 6) * 2 + (6,) * 6)), 20)
        for queue in ((-2,), (7,), (0,) * 20, (0, 1, 0, 0, 0)):
            self.assertIsNone(read(queue))

    def test_orders_must_match_nation_turn_and_unique_research_vector(self):
        raw = turn(replay(queue=(4,)), queue=(4,))
        self.path.write_bytes(raw)
        def orders(queue, **kwargs):
            data = turn(queue=queue, **kwargs)
            rec = research.find_turn_research(data)
            return data[:18] + bytes(4) + data[22:rec.start] + data[rec.start+4:-2]

        def read(data):
            self.path.with_suffix(".2h").write_bytes(savecrc.fix(data + bytes(2)))
            return research.available_turn_levels(self.path, raw)[88]

        updated = orders((1, 0, 0, 4, 4))
        profile = read(updated)
        self.assertEqual(profile["queue_source"], "orders")
        self.assertEqual(profile["queue"], ("alt", "conj", "conj", "enc", "enc"))
        self.assertEqual(profile["turn_queue"], ("enc",))
        self.assertEqual(read(orders(()))["queue"], ())
        for bad in (orders((1,), number=36), orders((1,), nation=6), orders((1,), levels=MEKONE),
                    orders((9,)), updated + updated, updated[:-6], raw[:-2]):
            with self.subTest(size=len(bad)):
                original = read(bad)
                self.assertEqual(original["queue_source"], "turn")
                self.assertEqual(original["queue"], ("enc",))

    def test_replay_includes_noncombatants_and_zero_levels(self):
        raw = turn(replay(), replay())
        profiles = research.available_turn_levels(self.path, raw)
        self.assertEqual(set(profiles), {6, 70, 88})
        self.assertEqual(profiles[88]["source"], "turn")
        self.assertEqual(profiles[6]["source"], "replay")
        self.assertEqual(profiles[88]["spells"], [244, 245])
        self.assertNotIn("spells", profiles[6])
        self.assertEqual(profiles[6]["levels"], dict(zip(research.ALIASES, MEKONE)))
        self.assertLess(research.find_turn_research(raw).end, raw.index(trn_parse.VCR_MAGIC))

    def test_prefer_private_file_only_for_matching_game_and_turn(self):
        other = self.path.with_name("early_mekone.trn")
        for options in ({"number": 36}, {"game": b"Another"}, {}):
            with self.subTest(options=options):
                other.write_bytes(turn(nation=6, levels=(6,) * 7, **options))
                profile = research.available_turn_levels(self.path, turn(replay()))[6]
                self.assertEqual(profile["source"], "replay" if options else "turn")
                self.assertEqual(profile["levels"]["blood"], 0 if options else 6)

    def test_conflict_only_excludes_disputed_nation(self):
        raw = turn(replay(), replay((6,) * 7))
        self.assertEqual(set(research.available_turn_levels(self.path, raw)), {70, 88})
        overview = inspection.research_overview(self.path, raw, 88)
        self.assertEqual(overview["participants"], [6, 70, 88])
        self.assertEqual(overview["research_conflicts"], [6])
        self.assertNotIn(6, overview["research"])

    def test_participants_without_replay_stay_visible_with_no_guessed_levels(self):
        designs = [{"nation": n, "god": name} for n, name in
                   [(1, "Special"), (5, ""), (6, "Alpha"), (70, "Beta"), (88, "Gamma")]]
        with patch.object(god_records, "design_array", return_value=(0, 0, designs)):
            overview = inspection.research_overview(self.path, turn(), 88)
        self.assertEqual(overview["participants"], [6, 70, 88])
        self.assertEqual(overview["research_conflicts"], [])
        self.assertEqual(set(overview["research"]), {88})
        self.assertEqual(overview["research"][88]["levels"]["blood"], 0)

    def test_private_record_resolves_replay_conflict(self):
        self.path.with_name("early_mekone.trn").write_bytes(turn(nation=6, levels=(0,) * 7))
        profiles, conflicts = research.turn_profiles(self.path, turn(replay(), replay((6,) * 7)))
        self.assertFalse(conflicts)
        self.assertEqual(profiles[6]["source"], "turn")
        self.assertEqual(sum(profiles[6]["levels"].values()), 0)

    def test_missing_map_keeps_verified_research(self):
        self.path.write_bytes(turn(replay()))
        snapshot = inspection.inspect(self.path)
        self.assertEqual(snapshot["planes"], [])
        self.assertTrue(snapshot["map_error"])
        self.assertEqual(snapshot["participants"], [6, 70, 88])
        self.assertEqual(snapshot["research"][6]["levels"]["cons"], 6)

    def test_observer_orders_never_override_the_other_nation(self):
        self.path.write_bytes(turn(nation=6))
        self.path.with_suffix(".2h").write_bytes(turn(nation=6))
        for nation in (88, 6):
            side = dict(nation=nation, trn=self.path.name)
            _, _, orders = turn_picks.read_side(side, self.path.parent)
            self.assertEqual(orders is not None, nation == 6)
        for name in ("../mid_atlantis.trn", str(self.path), "mid_atlantis.2h"):
            with self.assertRaises(ValueError):
                turn_picks.explicit_trn({"trn": name}, self.path.parent)

    def test_same_province_report_uses_selected_observer(self):
        self.path.write_bytes(turn())
        other = self.path.with_name("early_mekone.trn")
        other.write_bytes(turn(nation=6))
        side = dict(nation=6, trn=other.name, battle_trn=self.path.name)
        pick = dict(nation=6, kind="battle", province=189, copy="defender", phase="after",
                    trn=self.path.name, seq=0, seed=748)
        report = dict(seed=748, attacker=88, defender=6)
        with patch.object(trn_parse, "battle_reports", return_value=[report]) as reports:
            turn_picks._resolve_report(self.path.parent, side, pick, {})
            reports.assert_called_once_with(self.path.read_bytes(), 189)
            self.assertEqual(pick["_report_raw"], self.path.read_bytes())
            self.assertEqual(pick["timing"], {6: "after"})
            with self.assertRaises(ValueError):
                turn_picks._resolve_report(self.path.parent, side, dict(pick, seed=742), {})

    def test_profile_aliases_preserve_zero_and_reject_duplicates(self):
        self.assertEqual(research.normalize_levels({"conj": 6, "blood": 0}), {"conjuration": 6, "blood": 0})
        for data in ({"conj": 2, "conjuration": 4}, {"conj": False}, {"evocation": 10}, {"invalid": 3}):
            with self.assertRaises(ValueError):
                research.normalize_levels(data)

    def test_no_partial_or_unverified_replay_levels(self):
        for fragment in (b"", replay(version=5), replay(truncated=True), replay((10,) * 7)):
            self.assertEqual(set(research.available_turn_levels(self.path, turn(fragment))), {88})
        raw = turn(replay())
        damaged = raw[:-1] + bytes([raw[-1] ^ 1])
        self.assertEqual(research.available_turn_levels(self.path, damaged), {})

    def test_changed_second_order_requires_a_new_roster_before_staging(self):
        self.path.write_bytes(turn())
        other = self.path.with_name("early_mekone.trn")
        other.write_bytes(turn(nation=6))
        orders = other.with_suffix(".2h")
        orders.write_bytes(turn(nation=6))
        _, _, digest = turn_sources.checked_orders(other, other.read_bytes(), [])
        picks = [dict(kind="own", nation=88, trn=self.path.name, order_hash=None),
                 dict(kind="own", nation=6, trn=other.name, order_hash=digest)]
        for changed in (turn(nation=6, levels=MEKONE), b"truncated", None):
            if changed:
                orders.write_bytes(changed)
            else:
                orders.unlink()
            with self.assertRaisesRegex(ValueError, "early_mekone.2h"):
                staging.stage_source(self.path, self.path.parent / "copy", picks)
        self.assertFalse((self.path.parent / "copy").exists())

    def test_multiple_views_pin_both_turns_and_only_matching_orders(self):
        other = self.path.with_name("early_mekone.trn")
        self.path.write_bytes(turn())
        other.write_bytes(turn(nation=6))
        self.path.with_suffix(".2h").write_bytes(turn(number=36))
        other.with_suffix(".2h").write_bytes(turn(nation=6))
        self.path.with_name("other.trn").write_bytes(turn(nation=70))
        picks = [dict(kind="own", nation=88), dict(kind="own", trn=other.name, nation=6)]
        target = self.path.parent / "snapshot"
        with patch.object(staging, "map_assets", return_value=[]):
            hashes = staging.stage_source(self.path, target, picks)
        self.assertEqual(set(hashes), {str(self.path), str(other), str(other.with_suffix(".2h"))})
        self.assertEqual({p.name for p in target.iterdir()}, {Path(f).name for f in hashes})
        picks[1]["turn_hash"] = hashes[str(other)]
        for wrong in (turn(nation=6, number=36), turn(nation=6, game=b"Another"),
                      turn(nation=88), turn(nation=6, levels=MEKONE), turn(nation=6)[:-1]):
            other.write_bytes(wrong)
            with self.assertRaises(ValueError):
                turn_sources.selected_turns(self.path, turn(), picks)
        picks[1]["trn"] = "../early_mekone.trn"
        with self.assertRaises(ValueError):
            turn_sources.selected_turns(self.path, turn(), picks)

    def test_malformed_primary_or_orders(self):
        raw = turn()
        corrupt = raw[:-1] + bytes([raw[-1] ^ 1])
        with self.assertRaisesRegex(ValueError, "校验"):
            turn_sources.selected_turns(self.path, corrupt, [])
        self.path.with_suffix(".2h").write_bytes(corrupt)
        self.assertEqual(turn_sources.paired_orders(self.path, raw), (None, True))

    @patch.object(staging, "map_assets", return_value=[])
    def test_independent_campaigns_with_same_observer_and_distinct_orders(self, _):
        root = self.path.parent.resolve()
        player = root / "Bananas" / self.path.name
        enemy = root / "Test1" / self.path.name
        player.parent.mkdir()
        enemy.parent.mkdir()
        player.write_bytes(turn())
        enemy.write_bytes(turn(number=7, game=b"Test1"))
        private = enemy.with_name("early_mekone.trn")
        private.write_bytes(turn(number=7, game=b"Test1", nation=6))
        player.with_suffix(".2h").write_bytes(turn())
        private.with_suffix(".2h").write_bytes(turn(number=6, game=b"Test1", nation=6))
        def request():
            return dict(turn=str(player), enemy_turn=str(enemy), engine=sys.executable, attacker="player",
                mode="prebattle", count=1, terrain="plains",
                player=dict(nation=88, research={}, picks=[dict(kind="own", nation=88, province=3)]),
                enemy=dict(nation=6, research={}, inherit={"xp": False},
                           picks=[dict(kind="own", nation=6, province=3, trn=private.name)]))
        req = request()
        with patch.object(staging, "source_mods", return_value=[]):
            job, hashes, source = staging.stage_request(req, root / "output", "Plan")
        self.assertEqual(source, "Bananas")
        self.assertEqual(req["opponent"]["source_turn"], 7)
        self.assertNotEqual(hashes[str(player)], req["opponent"]["hashes"][str(enemy)])
        self.assertEqual((job / "source" / player.name).read_bytes(), player.read_bytes())
        self.assertEqual((job / "opponent" / enemy.name).read_bytes(), enemy.read_bytes())
        self.assertTrue((job / "source" / player.with_suffix(".2h").name).exists())
        self.assertFalse((job / "opponent" / private.with_suffix(".2h").name).exists())
        config = trial.arena_parameters(req, "Trial", Path("Source"), req["mods"])
        self.assertEqual(config["player"]["save"], "Source")
        self.assertEqual(config["enemy"]["save"], "Opponent")
        self.assertEqual(config["enemy"]["trn"], private.name)
        self.assertEqual(config["enemy"]["inherit"], dict(xp=False, health=True, hero=True))
        with patch.object(staging, "source_mods", return_value=[]):
            with self.assertRaisesRegex(ValueError, "敌方回合"):
                staging.stage_request(dict(request(), enemy_hash="old"), root / "output", "Plan")
        with patch.object(staging, "source_mods", side_effect=[[], [root / "different.dm"]]):
            with self.assertRaisesRegex(ValueError, "different.dm"):
                staging.stage_request(request(), root / "output", "Plan")
        self.assertEqual(list((root / "output").iterdir()), [job])

    def test_merge_reports_preserves_local_indices_and_prefers_participant(self):
        def report(seed):
            return dict(vcr=0, seed=seed, attacker=88, defender=6,
                        start={88: {1: 2}, 6: {2: 3}}, end={88: {}, 6: {2: 3}})
        reports = {}
        with patch.object(trn_parse, "battle_reports", side_effect=[[report(10)], [report(20), report(10)]]):
            for observer in (88, 6):
                inspection.collect_reports(reports, bytes(40), {42}, {"trn": f"{observer}.trn"}, observer)
        battles = reports["42"]
        self.assertEqual(len(battles), 2)
        first = battles[10, 88, 6]
        self.assertEqual([(p["number"], p["trn"], p["seq"]) for p in first.values()],
                         [(1, "88.trn", 0), (1, "6.trn", 1)])
        self.assertEqual(battles[20, 88, 6]["attacker"]["number"], 2)

class TurnArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.main=Path(tmp.name)/"savedgames"
        self.output=Path(tmp.name)/"output"
        self.path=self.main/"Bananas"/"atl.trn"
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(turn(replay()))

    def collect(self, main=None):
        return turn_archive.collect(self.path,inspection.inspect(self.path),self.output,main or self.main)

    def test_battle_sites_are_incremental_per_observer_and_turn_version(self):
        def battle(*ids):
            header = trn_parse.VCR_MAGIC + struct.pack("<4I", 4, 203, 88, 6)
            land = struct.pack("<I", 203) + bytes(v ^ 79 for v in b"Woods\0Woods\0")
            body = struct.pack("<" + "H"*len(ids), *ids).ljust(54, b"\0") + b"\x63\x01"
            return header.ljust(60, b"\0") + land + body + trn_parse.BCD_HEAD

        self.path.write_bytes(turn(battle(513, 0, 65535, 513)))
        self.path.with_name("mek.trn").write_bytes(turn(battle(685), nation=6))
        with patch.object(site_history, "capture", return_value={}):
            self.collect()  # A backup created before the site index existed.
        key = turn_archive.catalog(self.output)["entries"][0]["id"]
        self.path.write_bytes(turn(battle(1092), number=38))
        self.assertEqual(self.collect()["site_history"]["pending"], 1)
        info = inspection.inspect(self.path)
        history = turn_archive.backfill_sites(self.path, info, self.output)
        reports = history["provinces"][203]["reports"]
        self.assertEqual(reports, [[37, [513, 513]], [38, [1092]]])
        with patch.object(site_history, "observations", side_effect=AssertionError("read twice")):
            self.assertEqual(self.collect()["site_history"]["provinces"][203]["reports"], reports)
        old, _, other = self.inspect_backup(key, "mek.trn")
        view = turn_archive.collect(old, other, self.output, self.main)["site_history"]
        self.assertEqual(view["provinces"][203]["reports"], [[37, [685]]])
        self.path.write_bytes(turn(battle(438)))
        self.assertEqual(self.collect()["site_history"]["turns"], [37])
        old, _, archived = self.inspect_backup(key)
        view = turn_archive.collect(old, archived, self.output, self.main)["site_history"]
        self.assertEqual(view["provinces"][203]["reports"], [[37, [513, 513]]])
        self.path.write_bytes(turn(number=39))
        latest = self.collect()["site_history"]
        self.assertEqual(latest["provinces"][203]["reports"], [[37, [438]], [38, [1092]]])

    def test_archive_is_per_turn_and_immutable_across_nation_views(self):
        folder=self.path.parent
        (folder/"mek.trn").write_bytes(turn(nation=6))
        (folder/"map").mkdir()
        (folder/"map"/"example.map").write_bytes(b"terrain")
        (folder/"atl.2h").write_bytes(b"original orders")
        data=self.collect()
        backup=Path(data["backup"]["path"])
        self.assertTrue(data["backup"]["created"])
        self.assertEqual((backup/"map"/"example.map").read_bytes(),b"terrain")
        (folder/"atl.2h").write_bytes(b"changed orders")
        self.path=folder/"mek.trn"
        self.assertFalse(self.collect()["backup"]["created"])
        self.assertEqual((backup/"atl.2h").read_bytes(),b"original orders")
        self.path.write_bytes(turn(nation=6,number=38))
        result=self.collect()
        self.assertTrue(result["backup"]["created"])
        self.assertEqual([r["turn"] for r in result["history"]],[37])
        self.assertNotIn("spells",result["history"][0]["research"]["88"])
        self.path.write_bytes(turn(nation=6,number=38,game=b"Other"))
        self.assertFalse(self.collect()["history"])

    def inspect_backup(self, key, name="atl.trn"):
        args = dict(output=[str(self.output)], snapshot=[key], turn=[name],
                    game=["Bananas"], root=[str(self.main)])
        with patch.object(desktop_web, "call", side_effect=lambda _, path, **kw: inspection.inspect(path)):
            return desktop_web.inspect_source(args)

    def test_archive_view_ignores_matching_live_filename_and_rejects_stale_turns(self):
        folder = self.path.parent
        (folder / "mek.trn").write_bytes(turn(nation=6))
        (folder / "old.trn").write_bytes(turn(number=36, nation=12))
        self.collect()
        entry, = turn_archive.catalog(self.output)["entries"]
        self.assertEqual(entry["file"], "atl.trn")
        (folder / "mek.trn").write_bytes(turn(nation=6, number=38))
        path, _, info = self.inspect_backup(entry["id"], "mek.trn")
        self.assertNotEqual(path.parent, folder)
        self.assertEqual((info["game"], info["turn"], info["nation"]), ("Bananas", 37, 6))
        self.assertEqual(info["files"], ["atl.trn", "mek.trn"])
        # Even a user-defined save root that points at a snapshot cannot re-archive it.
        result = turn_archive.collect(path, info, self.output, path.parent.parent)
        self.assertEqual(result["snapshot"], entry["id"])
        self.assertNotIn("backup", result)
        for invalid in ("old.trn", "../atl.trn", "no.trn", "atl.2h"):
            with self.assertRaises(ValueError):
                self.inspect_backup(entry["id"], invalid)
        with patch.object(desktop_web, "call", return_value={"turn_hash":"changed"}):
            with self.assertRaisesRegex(ValueError, "发生变化"):
                desktop_web.inspect_source(dict(output=[str(self.output)], snapshot=[entry["id"]], turn=["atl.trn"]))

    @patch.object(staging, "source_mods", return_value=[])
    @patch.object(staging, "map_assets", return_value=[])
    def test_two_snapshots_same_game_and_observer_freeze_distinct_turns(self, *_):
        for number in (37, 38):
            self.path.write_bytes(turn(replay(), number=number))
            self.path.with_suffix(".2h").write_bytes(turn(number=number))
            self.collect()
        self.path.write_bytes(turn(number=39))
        self.path.with_suffix(".2h").write_bytes(turn(number=39))
        root = self.output / "turn_backups"
        files = turn_archive.check_files(root)
        keys = {r["turn"]:r["id"] for r in turn_archive.catalog(self.output)["entries"]}
        newer, _, player = self.inspect_backup(keys[38])
        older, _, enemy = self.inspect_backup(keys[37])
        self.assertEqual(newer.name, older.name)
        self.assertNotEqual(newer, older)
        request = dict(turn=str(newer), turn_hash=player["turn_hash"], enemy_turn=str(older),
            enemy_hash=enemy["turn_hash"], engine=sys.executable, attacker="player", count=2,
            mode="auto", terrain="plains",
            player=dict(nation=88, picks=[dict(province=222, nation=88, kind="own")]),
            enemy=dict(nation=6, picks=[dict(province=203, nation=6, kind="battle", phase="before")]))
        job, _, source = staging.stage_request(request, self.output, "Plan")
        self.assertEqual(source, "Bananas")
        self.assertEqual((request["source_turn"], request["opponent"]["source_turn"]), (38,37))
        self.assertEqual(request["lineage"], request["opponent"]["lineage"])
        self.assertEqual((job / "source" / newer.name).read_bytes(), turn(replay(), number=38))
        self.assertEqual((job / "source" / "atl.2h").read_bytes(), turn(number=38))
        self.assertEqual((job / "opponent" / older.name).read_bytes(), turn(replay(), number=37))
        self.assertEqual((job / "opponent" / "atl.2h").read_bytes(), turn(number=37))
        self.assertEqual(files, turn_archive.check_files(root))
        self.assertEqual(self.path.read_bytes(), turn(number=39))

    def test_restore_full_turn_as_new_branch_and_skip_further_backups(self):
        folder = self.path.parent
        (folder / "aaa.trn").write_bytes(turn(game=b"Unrelated"))
        (folder / "old.trn").write_bytes(turn(nation=12, number=36))
        (folder / "mek.trn").write_bytes(turn(nation=6))
        (folder / "atl.2h").write_bytes(b"original orders")
        (folder / "game.map").write_bytes(b"terrain")
        source = Path(self.collect()["backup"]["path"])
        original = turn_archive.check_files(source)
        entry, = turn_archive.catalog(self.output)["entries"]
        self.assertEqual((entry["game"], entry["turn"]), ("Bananas", 37))
        key = entry["id"]
        views = turn_archive.detail(self.output, key)["views"]
        self.assertEqual([v["nation"] for v in views], [88, 6])
        report, = views[0]["reports"]
        self.assertEqual((report["province"], report["attacker"]["nation"], report["defender"]["nation"]),
                         (203, 6, 88))
        self.assertFalse(views[1]["reports"])
        result = turn_archive.copy_to_main(self.output, key, self.main, "Past")
        restored = self.main / "Past"
        self.assertEqual(result["path"], str(restored))
        for path in source.iterdir():
            self.assertEqual((restored / path.name).read_bytes(), path.read_bytes())
        chain = lineage.from_save(restored, self.path.read_bytes())
        self.assertEqual(chain[0]["id"], entry["campaign"])
        self.assertEqual(chain[1]["from_turn"], 37)
        for name in ("Bananas", "Past", "../Other"):
            with self.assertRaises(ValueError):
                turn_archive.copy_to_main(self.output, key, self.main, name)
        restored.rename(self.main / "Renamed")
        self.path = self.main / "Renamed" / "mek.trn"
        for number in (37, 38):
            self.path.write_bytes(turn(nation=6, number=number))
            info = self.collect()
            self.assertTrue(info["turn_copy"])
            self.assertNotIn("backup", info)
        self.assertEqual(turn_archive.check_files(source), original)
        self.assertEqual(len(turn_archive.catalog(self.output)["entries"]), 1)
        self.path.write_bytes(turn(nation=6, game=b"NewGame"))
        self.assertTrue(self.collect()["backup"]["created"])

    @patch.object(staging, "stage_turn_mods")
    @patch.object(inspection, "map_assets", return_value=[])
    def test_temporary_view_exposes_only_selected_observer(self, *_):
        folder = self.path.parent
        (folder / "mek.trn").write_bytes(turn(nation=6))
        (folder / "mek.2h").write_bytes(turn(nation=6))
        (folder / "ftherlnd").write_bytes(b"host")
        source = Path(self.collect()["backup"]["path"])
        key = turn_archive.catalog(self.output)["entries"][0]["id"]
        private = self.main.parent / "viewer"
        with self.assertRaises(ValueError):
            viewer.prepare_turn_viewer(self.output, key, "../atl.trn", private, Path(sys.executable))
        run, game = viewer.prepare_turn_viewer(self.output, key, "mek.trn", private, Path(sys.executable))
        self.assertTrue(run.is_dir())
        save = private / "savedgames" / game
        self.assertEqual({p.name for p in save.iterdir()}, {"mek.trn", "lastnation", "mek.2h"})
        self.assertEqual(int.from_bytes((save / "lastnation").read_bytes(), "little"), 6)
        (save / "mek.2h").write_bytes(b"edited")
        self.assertEqual((source / "mek.2h").read_bytes(), turn(nation=6))

    def test_viewer_preserves_workshop_folder_and_prefers_exact_mod(self):
        root = self.main.parent
        local = root / "mods" / "Local"
        workshop = root / "mods" / "3817922078"
        local.mkdir(parents=True)
        workshop.mkdir()
        (local / "Campaign.dm").write_bytes(b"other")
        (workshop / "Campaign.dm").write_bytes(b"workshop")
        (workshop / "banner.png").write_bytes(b"art")
        (local / "Other.dm").write_bytes(b"local")
        (root / "mods" / "Patch.dm").write_bytes(b"root")
        def record(name, folder):
            return bytes(b ^ 79 for b in (name + ".dm\0" + folder + "\0").encode())
        raw = record("Campaign", "3817922078") + record("Other", "Local") + record("Patch", ".")
        dest = root / "viewer"
        index = {"Campaign.dm": [local / "Campaign.dm", workshop / "Campaign.dm"],
                 "Other.dm": [local / "Other.dm"], "Patch.dm": [root / "mods" / "Patch.dm"]}
        with patch.object(staging, "mod_index", return_value=index):
            staging.stage_turn_mods(raw, root, dest, None)
            self.assertEqual((dest / "3817922078" / "Campaign.dm").read_bytes(), b"workshop")
            self.assertEqual((dest / "3817922078" / "banner.png").read_bytes(), b"art")
            self.assertTrue((dest / "Local" / "Other.dm").exists())
            self.assertTrue((dest / "Patch.dm").exists())
            self.assertFalse((dest / "Debug6_normal_research.dm").exists())
            with self.assertRaises(ValueError):
                staging.stage_turn_mods(record("Other", "../Elsewhere"), root, root / "invalid", None)
            with self.assertRaisesRegex(ValueError, "Missing.dm"):
                staging.stage_turn_mods(record("Missing", "."), root, root / "missing", None)

    def test_playturn_before_mod_confirmation_is_not_ready(self):
        log = "playturn: Bananas\ngot turn info from trn file\nConfirmGameInfoMods 1\n"
        self.assertFalse(viewer.turn_loaded(log, "Bananas"))
        log += "EnableGameInfoMods 1\nmodechange: mode 5, oldmode 4\n"
        self.assertTrue(viewer.turn_loaded(log, "Bananas"))
        self.assertFalse(viewer.turn_loaded(log, "Other"))

    def test_corrupt_entries_and_links_cannot_be_restored(self):
        source = Path(self.collect()["backup"]["path"])
        key = turn_archive.catalog(self.output)["entries"][0]["id"]
        with self.assertRaises(ValueError):
            turn_archive.detail(self.output, "../" + key)
        (source / "bad.map").symlink_to(self.path)
        with self.assertRaisesRegex(ValueError, "链接"):
            turn_archive.copy_to_main(self.output, key, self.main, "Unsafe")
        self.assertFalse((self.main / "Unsafe").exists())
        (source / "atl.trn").write_bytes(turn())
        with self.assertRaisesRegex(ValueError, "校验"):
            turn_archive.detail(self.output, key)
        (source.parent / "snapshot.json").write_text("{}", encoding="utf-8")
        self.assertEqual(turn_archive.catalog(self.output)["skipped"], 1)
        self.assertFalse(turn_archive.catalog(self.output)["entries"])
        self.assertEqual(trn_parse.battle_reports(trn_parse.VCR_MAGIC, None), [])

    def test_custom_directory_and_symlinks_do_not_copy(self):
        self.assertNotIn("backup",self.collect(self.output))
        (self.path.parent/"link").symlink_to(self.path)
        self.assertIn("backup_error",self.collect())
        self.assertFalse(list(self.output.glob("turn_backups/*/Turn_*")))

    def test_simultaneous_requests_publish_one_complete_copy(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda _: self.collect(),range(2)))
        self.assertEqual(sum(x["backup"]["created"] for x in results),1)
        self.assertEqual(results[0]["backup"]["path"],results[1]["backup"]["path"])

    def test_points_in_private_and_conflicting_replays(self):
        raw=turn(replay(),replay())
        origin=research.find_turn_research(raw)
        first=raw.index(record(6,MEKONE))
        data=bytearray(raw)
        struct.pack_into("<i",data,origin.levels_start+16+4*4,888)
        struct.pack_into("<i",data,first+10+16+2*4,348)
        result=research.available_turn_levels(self.path,savecrc.fix(bytes(data)))
        self.assertEqual(result[88]["points"]["enc"],888)
        self.assertNotIn("evo",result[6]["points"])
        self.assertEqual(result[6]["points"]["blood"],0)
        self.assertEqual(result[6]["levels"]["evo"],3)

    def test_difficulty_requires_a_known_header(self):
        self.assertIsNone(research.difficulty(turn()))
        header=turn()[:46]
        for diff in range(5):
            self.assertEqual(research.difficulty(header+b"\x00\x02\x31\x00\x00\x02\x01\x00"+bytes(4)+bytes([diff,255])),diff)
