"""Synthetic format-641 turns. No game installation or private saves required."""
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dom6arena import desktop_backend, research, savecrc, trn_parse


ATLANTIS = (6, 4, 5, 5, 4, 4, 0)
MEKONE = (5, 5, 3, 6, 3, 2, 0)


def record(nation, levels):
    spells = struct.pack("<I3H", nation, 244, 245, 65535)
    return spells + struct.pack("<8H72xBBH", *levels, 0, 2, 1, 65535)


def replay(levels=MEKONE, *, version=4, truncated=False):
    header = trn_parse.VCR_MAGIC + struct.pack("<4I", version, 203, 88, 6)
    table = b"".join(record(n, (0,) * 7) for n in range(5))
    table += record(6, levels) + record(70, (1,) * 7) + record(88, ATLANTIS)
    tail = b"" if truncated else research.VECTOR_END
    return header + research.VECTOR_END + table + tail + trn_parse.BCD_HEAD


def turn(*replays, nation=88, levels=ATLANTIS, number=37, game=b"Bananas"):
    header = research.TURN_MAGIC + struct.pack("<4x5I8x", 641, number, 1, 123, nation)
    name = bytes(x ^ 79 for x in game + b"\0")
    data = header + name + record(nation, levels) + research.VECTOR_END
    return savecrc.fix(data + b"".join(replays) + b"\0\0")


class ResearchSources(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "mid_atlantis.trn"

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
        overview = desktop_backend.research_overview(self.path, raw, 88)
        self.assertEqual(overview["participants"], [6, 70, 88])
        self.assertEqual(overview["research_conflicts"], [6])
        self.assertNotIn(6, overview["research"])

    def test_participants_without_replay_stay_visible_with_no_guessed_levels(self):
        designs = [{"nation": n, "god": name} for n, name in
                   [(1, "Special"), (5, ""), (6, "Alpha"), (70, "Beta"), (88, "Gamma")]]
        with patch.object(desktop_backend.arena_build, "_design_array", return_value=(0, 0, designs)):
            overview = desktop_backend.research_overview(self.path, turn(), 88)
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
        snapshot = desktop_backend.inspect(self.path)
        self.assertEqual(snapshot["planes"], [])
        self.assertTrue(snapshot["map_error"])
        self.assertEqual(snapshot["participants"], [6, 70, 88])
        self.assertEqual(snapshot["research"][6]["levels"]["cons"], 6)

    def test_no_partial_or_unverified_replay_levels(self):
        for fragment in (b"", replay(version=5), replay(truncated=True), replay((10,) * 7)):
            self.assertEqual(set(research.available_turn_levels(self.path, turn(fragment))), {88})
        raw = turn(replay())
        damaged = raw[:-1] + bytes([raw[-1] ^ 1])
        self.assertEqual(research.available_turn_levels(self.path, damaged), {})

    def test_multiple_views_pin_both_turns_and_only_matching_orders(self):
        other = self.path.with_name("early_mekone.trn")
        self.path.write_bytes(turn())
        other.write_bytes(turn(nation=6))
        self.path.with_suffix(".2h").write_bytes(turn(number=36))
        other.with_suffix(".2h").write_bytes(turn(nation=6))
        self.path.with_name("other.trn").write_bytes(turn(nation=70))
        picks = [dict(kind="own", nation=88), dict(kind="own", trn=other.name, nation=6)]
        target = self.path.parent / "snapshot"
        with patch.object(desktop_backend, "map_assets", return_value=[]):
            hashes = desktop_backend.stage_source(self.path, target, picks)
        self.assertEqual(set(hashes), {str(self.path), str(other), str(other.with_suffix(".2h"))})
        self.assertEqual({p.name for p in target.iterdir()}, {Path(f).name for f in hashes})
        picks[1]["turn_hash"] = hashes[str(other)]
        for wrong in (turn(nation=6, number=36), turn(nation=6, game=b"Another"),
                      turn(nation=88), turn(nation=6, levels=MEKONE), turn(nation=6)[:-1]):
            other.write_bytes(wrong)
            with self.assertRaises(ValueError):
                desktop_backend.selected_turns(self.path, turn(), picks)
        picks[1]["trn"] = "../early_mekone.trn"
        with self.assertRaises(ValueError):
            desktop_backend.selected_turns(self.path, turn(), picks)

    def test_malformed_primary_or_orders(self):
        raw = turn()
        corrupt = raw[:-1] + bytes([raw[-1] ^ 1])
        with self.assertRaisesRegex(ValueError, "校验"):
            desktop_backend.selected_turns(self.path, corrupt, [])
        self.path.with_suffix(".2h").write_bytes(corrupt)
        self.assertEqual(desktop_backend.paired_orders(self.path, raw), (None, True))

    @patch.object(desktop_backend, "map_assets", return_value=[])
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
        with patch.object(desktop_backend, "source_mods", return_value=[]):
            job, hashes, source = desktop_backend.stage_request(req, root / "output", "Plan")
        self.assertEqual(source, "Bananas")
        self.assertEqual(req["opponent"]["source_turn"], 7)
        self.assertNotEqual(hashes[str(player)], req["opponent"]["hashes"][str(enemy)])
        self.assertEqual((job / "source" / player.name).read_bytes(), player.read_bytes())
        self.assertEqual((job / "opponent" / enemy.name).read_bytes(), enemy.read_bytes())
        self.assertTrue((job / "source" / player.with_suffix(".2h").name).exists())
        self.assertFalse((job / "opponent" / private.with_suffix(".2h").name).exists())
        config = desktop_backend.arena_parameters(req, "Trial", Path("Source"), job, req["mods"])
        self.assertEqual(config["player"]["save"], "Source")
        self.assertEqual(config["enemy"]["save"], "Opponent")
        self.assertEqual(config["enemy"]["trn"], private.name)
        self.assertEqual(config["enemy"]["inherit"], dict(xp=False, health=True, hero=True))
        with patch.object(desktop_backend, "source_mods", return_value=[]):
            with self.assertRaisesRegex(ValueError, "敌方回合"):
                desktop_backend.stage_request(dict(request(), enemy_hash="old"), root / "output", "Plan")
        with patch.object(desktop_backend, "source_mods", side_effect=[[], [root / "different.dm"]]):
            with self.assertRaisesRegex(ValueError, "different.dm"):
                desktop_backend.stage_request(request(), root / "output", "Plan")

    def test_merge_reports_preserves_local_indices_and_prefers_participant(self):
        def report(seed):
            return dict(vcr=0, seed=seed, attacker=88, defender=6,
                        start={88: {1: 2}, 6: {2: 3}}, end={88: {}, 6: {2: 3}})
        reports = {}
        with patch.object(trn_parse, "battle_reports", side_effect=[[report(10)], [report(20), report(10)]]):
            for observer in (88, 6):
                desktop_backend.collect_reports(reports, bytes(40), {42}, {"trn": f"{observer}.trn"}, observer)
        battles = reports["42"]
        self.assertEqual(len(battles), 2)
        first = battles[10, 88, 6]
        self.assertEqual([(p["number"], p["trn"], p["seq"]) for p in first.values()],
                         [(1, "88.trn", 0), (1, "6.trn", 1)])
        self.assertEqual(battles[20, 88, 6]["attacker"]["number"], 2)
