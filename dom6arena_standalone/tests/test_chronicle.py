"""The archive is testable without an installed game or a real campaign."""
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from dom6arena import chronicle as archive
from dom6arena.jobs import batch as backend


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.job = self.root / "Arena261215_abcdefgh"
        self.entry = self.job.name
        self.manifest = self.job / "batch_results.json"
        self.game = self.entry + "_001"
        self.job.mkdir()
        self.data = self.make_snapshot(self.job)
        self.rows = [self.row(2, 6, 10, 60), self.row(1, 88, 30, 20)]
        self.data["battles"]["Bananas"] = self.rows
        self.write()

    def make_snapshot(self, job):
        (job / "source").mkdir()
        (job / "mods").mkdir()
        (job / "mods" / "debug.dm").write_bytes(b"mod")
        turn = b"T" * 14 + (37).to_bytes(4, "little")
        hashes = {}
        for name, content in [("a.trn", turn), ("a.2h", b"orders")]:
            (job / "source" / name).write_bytes(content)
            hashes["/original/" + name] = hashlib.sha256(content).hexdigest()
        settings = dict(mode="auto", attacker="player", terrain="plains", count=30, turn_name="a.trn",
                        player=dict(nation=88, picks=[]), enemy=dict(nation=6, picks=[]),
                        engine="/old/executable", mods=["debug.dm"])
        return dict(source_hashes=hashes, settings=settings, battles={"Bananas": []})

    def write(self):
        self.manifest.write_text(json.dumps(self.data))

    def test_optional_combat_log_is_per_trial(self):
        self.rows[1]["combat"] = {"count": 7, "truncated": False}
        self.write()
        rows = archive.describe(self.root, self.entry, True)["rows"]
        self.assertIn("error", rows[0]["combat"])
        self.assertNotIn("combat", rows[1])
        folder = self.job / "combat_logs"
        folder.mkdir()
        (folder / f"{self.game}.json.gz").write_bytes(gzip.compress(b"{}"))
        rows = archive.describe(self.root, self.entry, True)["rows"]
        self.assertEqual(rows[0]["combat"]["count"], 7)
        self.assertNotIn("combat", rows[1])

    def row(self, i, winner, player, enemy):
        def side(gold):
            return dict(starting_units=40, starting_commanders=3, lost_units=i,
                        lost_commanders=i-1, gold_loss=gold, unpriced_losses=1)
        return dict(battle=i, attempt=i, game=f"{self.entry}_{i:03d}", winner=winner, player=88, enemy=6,
                    sides={"88": side(player), "6": side(enemy)})

    def test_distinct_opponent_snapshot_with_same_filename(self):
        folder = self.job / "opponent"
        folder.mkdir()
        other = folder / "a.trn"
        other.write_bytes(b"different game")
        digest = hashlib.sha256(other.read_bytes()).hexdigest()
        original = archive.describe(self.root, self.entry)["turn_hash"]
        self.data["settings"]["opponent"] = dict(game="Test1", source_turn=7, observer=6,
            turn_name="a.trn", hashes={"/elsewhere/a.trn": digest})
        self.data["settings"]["enemy"]["inherit"] = {"xp": False}
        self.write()
        item = archive.describe(self.root, self.entry)
        self.assertNotEqual(item["turn_hash"], original)
        self.assertEqual(item["opponent"]["game"], "Test1")
        self.assertEqual(item["enemy"]["inherit"], {"xp": False})
        self.assertTrue(item["can_run"])
        self.assertEqual(archive.snapshot(self.root, self.entry)[1]["opponent"]["source_turn"], 7)
        other.write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "opponent/a.trn"):
            archive.snapshot(self.root, self.entry)

    def test_retest_preserves_only_explicit_field_conditions(self):
        self.assertEqual(archive.describe(self.root, self.entry)["conditions"], {})
        specified = {"dominion": 0, "cold": -5, "pd": 0, "poptype": 36}
        self.data["settings"]["conditions"] = specified
        self.rows[0]["conditions"] = {**specified, "drain": 2}
        self.write()
        item = archive.describe(self.root, self.entry, with_rows=True)
        self.assertEqual(item["conditions"], specified)
        self.assertEqual(item["rows"][1]["conditions"]["drain"], 2)
        self.assertEqual(archive.snapshot(self.root, self.entry)[1]["conditions"], specified)

    def test_partial_statistics_and_missing_save(self):
        (self.root / "Arena261215_unfin123").mkdir()
        catalog = archive.catalog(self.root)
        self.assertEqual(catalog["skipped"], 1)
        item, = catalog["entries"]
        self.assertEqual((item["completed"], item["count"], item["turn"]), (2, 30, 37))
        self.assertNotIn("rows", item)
        stats = item["stats"]
        self.assertEqual(stats["rate"], .5)
        self.assertAlmostEqual(stats["interval"][0], .09453, places=4)
        self.assertEqual(stats["net"], 20)
        self.assertEqual(stats["ratio"], 2)
        self.assertEqual(stats["player"]["lost_commanders"], .5)
        self.assertEqual(stats["player"]["unpriced"], 2)
        first = archive.describe(self.root, self.entry, True)["rows"][0]
        self.assertEqual(first["game"], self.game)
        self.assertFalse(first["save"] or first["detail"] or first["log"])
        self.assertIsNone(archive.statistics([self.row(1, 88, 0, 20)])["ratio"])
        self.assertIsNone(archive.statistics([{"mode": "prebattle"}]))

    def test_metadata_and_favorites_do_not_modify_manifest(self):
        original = self.manifest.read_bytes()
        archive.annotate(self.root, dict(entry=self.entry, star=self.game, enabled=True))
        archive.annotate(self.root, dict(entry=self.entry, title="  方案甲  ", tags="试验", notes="下雨"))
        updated = archive.describe(self.root, self.entry)
        self.assertEqual((updated["title"], updated["stars"]), ("方案甲", [self.game]))
        self.assertEqual(self.manifest.read_bytes(), original)
        archive.annotate(self.root, dict(entry=self.entry, star=self.game, enabled=False))
        self.assertFalse(archive.notes_for(self.job)["stars"])
        with self.assertRaises(ValueError):
            archive.annotate(self.root, dict(entry=self.entry, star="another_game", enabled=True))

    def test_snapshot_rejects_changed_commands_and_mod(self):
        archive.snapshot(self.root, self.entry)
        settings = self.data["settings"]
        settings["mod_hash"] = archive.mod_digest(self.job / "mods", settings["mods"])
        self.write()
        (self.job / "mods" / "debug.dm").write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "Mod"):
            archive.snapshot(self.root, self.entry)
        (self.job / "source" / "a.2h").write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "a.2h"):
            archive.snapshot(self.root, self.entry)

    def test_membership_and_path_guards(self):
        with self.assertRaises(ValueError):
            archive.game_folder(self.root, self.entry, self.entry + "_012")
        with self.assertRaises(ValueError):
            archive.describe(self.root, "../" + self.entry)
        (self.job / "annotations.json").symlink_to(self.manifest)
        with self.assertRaises(ValueError):
            archive.annotate(self.root, dict(entry=self.entry, title="changed"))
        (self.job / "source" / "link").symlink_to(self.manifest)
        with self.assertRaises(ValueError):
            archive.snapshot(self.root, self.entry)

    def test_aggregate_by_role_and_report_coverage(self):
        folder = self.job / "battle_details"
        folder.mkdir()
        unit = dict(name="Myrmecoleon", type=2790, commander=True, before=1, lost=1)
        with gzip.open(folder / (self.game + ".json.gz"), "wt") as f:
            json.dump({"losses": {"6": [unit, dict(unit, commander=False, lost=0)], "88": []}}, f)
        losses = archive.unit_losses(self.root, self.entry)
        self.assertEqual(losses["covered"], 1)
        self.assertEqual({r["commander"]: r["wiped"] for r in losses["units"]}, {True: 1, False: 0})

    @patch.object(backend, "emit")
    @patch.object(backend, "trials")
    def test_series_uses_isolated_sources_and_current_executable(self, trials, emit):
        plan = self.root / "Plan261215_1234abcd"
        plan.mkdir()
        data = self.make_snapshot(plan)
        data["settings"]["mode"] = "prebattle"
        (plan / "plan.json").write_text(json.dumps(data))
        archive.write_notes(plan, {"title": "甲", "tags": "水", "notes": ""})
        payload = dict(entries=[self.entry, plan.name], count=3, engine="/current/game", compress=True)
        backend.series(payload, self.root)
        self.assertEqual(trials.call_count, 2)
        first_job = trials.call_args_list[0].args[0]
        self.assertEqual([call.args[1]["series"] for call in trials.call_args_list], [first_job.name] * 2)
        self.assertEqual([call.args[1]["series_index"] for call in trials.call_args_list], [1, 2])
        for call, entry in zip(trials.call_args_list, payload["entries"]):
            job, req, hashes, source = call.args
            self.assertEqual((req["engine"], req["mode"], req["parent"], req["count"]),
                             ("/current/game", "auto", entry, 3))
            self.assertTrue(req["compress"])
            self.assertEqual(source, "Bananas")
            self.assertEqual(hashes, data["source_hashes"])
            self.assertEqual((job / "mods/debug.dm").read_bytes(), b"mod")
            (job / "source/a.2h").write_bytes(b"new")
            self.assertEqual((self.root / entry / "source/a.2h").read_bytes(), b"orders")
        self.assertEqual(archive.notes_for(job)["title"], "甲")
        trials.reset_mock()
        (plan / "source/a.2h").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            backend.series(payload, self.root)
        trials.assert_not_called()
        for count in (0, 501, True, 1.5):
            with self.assertRaises(ValueError):
                backend.series(dict(payload, count=count), self.root)

    @patch.object(backend, "emit")
    @patch.object(backend, "trials")
    def test_preparing_a_plan_never_hosts_a_battle(self, trials, emit):
        plan = self.root / "Plan261215_abcd1234"
        plan.mkdir()
        data = self.make_snapshot(plan)
        data["settings"]["player"]["picks"] = [{"selection": {"commanders": 0}}]
        (plan / "plan.json").write_text(json.dumps(data))
        archive.write_notes(plan, dict(title="原方案", tags="森林", notes=""))
        payload = dict(entries=[plan.name], count=1, prebattle=True, engine="/current/game", compress=True)
        backend.series(payload, self.root)
        trials.assert_called_once()
        job, req, hashes, source = trials.call_args.args
        self.assertEqual((req["mode"], req["count"], req["compress"]), ("prebattle", 1, False))
        self.assertEqual(req["parent"], plan.name)
        self.assertEqual(req["plan_digest"], archive.plan_digest(self.root, plan.name))
        self.assertEqual(archive.notes_for(job)["title"], "原方案 · 战前")
        self.assertEqual((job / "source/a.2h").read_bytes(), b"orders")
        self.assertEqual(json.loads((plan / "plan.json").read_text()), data)
        for overlay in (dict(count=2), dict(entries=[self.entry]), dict(prebattle=False)):
            with self.assertRaises(ValueError):
                backend.series(dict(payload, **overlay), self.root)
        trials.assert_called_once()

    def test_all_commanders_excluded_from_prebattle_plan(self):
        self.data["settings"]["player"]["picks"] = [{"selection": {"commanders": 0}}]
        self.write()
        with self.assertRaisesRegex(ValueError, "进攻指挥官"):
            archive.snapshot(self.root, self.entry)

    def test_compressed_replay_roundtrip_and_path_validation(self):
        source = self.root / "work"
        for kind, file in (("savedgames", "ftherlnd"), ("maps", "map.d6m")):
            folder = source / kind / self.game
            folder.mkdir(parents=True)
            (folder / file).write_bytes(b"original file")
        archive.pack_replay(self.job, self.game, source)
        self.assertTrue(archive.describe(self.root, self.entry, True)["rows"][0]["packed"])
        for dest in ("viewer1", "viewer2"):
            viewer = self.root / dest
            archive.copy_replay(self.job, self.game, viewer)
            for f in source.rglob("*"):
                if f.is_file():
                    self.assertEqual(f.read_bytes(), (viewer / f.relative_to(source)).read_bytes())
        with ZipFile(archive.compressed_replay(self.job, self.game), "w") as z:
            z.writestr("maps/" + self.game + "/../../../outside", b"injected")
        with self.assertRaises(ValueError):
            archive.copy_replay(self.job, self.game, self.root / "bad")
        self.assertFalse((self.root / "outside").exists())


if __name__ == "__main__":
    unittest.main()
