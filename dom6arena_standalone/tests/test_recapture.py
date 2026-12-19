"""Offline replay acceptance and archive isolation, without a game installation."""
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from dom6arena import battle_views, chronicle, combat_journal
from dom6arena.jobs import recapture
from dom6arena.platforms import combat_capture, base


CHECKS = """initbattle END lnr3 (check=451) size 100x50
battle winner 88, afterbatticks 150000
afterbattime finished, winner 88
- Battle Aftermath (check=-300) -
"""
ORIGINAL = ("88 vs 6 in lnr 3 (castlemode 2)\n" + CHECKS +
            "".join(f"createvcr to{n} lnr3 (own 6/6) def6 att88 cstlmode2 seed744\n" for n in (88, 6)))
PLAY = "Playvcr lnr3 def6 att88 incstle2 seed744 checksums304\n" + CHECKS
ROW = dict(mode="auto", province=3, seed=744, winner=88, player=6, enemy=88, turn=3)
TABLE = base.CapturedBattle("verified", 3, 88, 20, 14111, [[0, 1, 4, 0, "Attack roll 10"]])


class ReplayTests(unittest.TestCase):
    @patch.object(combat_capture, "verify")
    def test_local_viewer_does_not_host_another_turn(self, verify):
        command = combat_capture.replay_command("engine", "Arena123456_abcdef12_002")
        verify.assert_called_once_with("engine")
        args = command[command.index("--") + 1:]
        self.assertIn("--window", args)
        self.assertIn("--nosteam", args)
        self.assertFalse({"--textonly", "--vcrtest", "-g", "--host"}.intersection(args))

    @patch.object(combat_capture.os, "kill")
    @patch.object(combat_capture.subprocess, "run")
    @patch.object(combat_capture.time, "sleep")
    def test_cleanup_checks_the_exact_game_not_just_a_pid(self, sleep, ps, kill):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            command = ["lldb", "--", "/Engine/Game", "--window", "Arena123456_abcdef12_002"]
            (run / "viewer.pid").write_text("1234")
            another = Mock(returncode=0, stdout="/Engine/Game --window Arena123456_abcdef12_001")
            actual = Mock(returncode=0, stdout=" ".join(command[2:]) + "\n")
            ps.side_effect = [another, actual, another]
            combat_capture.close_replay(run,command)
            kill.assert_not_called()
            combat_capture.close_replay(run,command)
            kill.assert_called_once_with(1234, combat_capture.signal.SIGTERM)

    def test_reject_another_seed_field_army_winner_checksum_or_extra_battle(self):
        recapture.check_playback(ORIGINAL, PLAY, ROW, 88, 6)
        for old, new in (("seed744","seed745"), ("def6","def5"), ("att88","att6"), ("lnr3","lnr4"),
                         ("winner 88,", "winner 6,"), ("-300","-301"), ("451","444"),
                         ("Battle Aftermath", "missing")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                recapture.check_playback(ORIGINAL, PLAY.replace(old,new), ROW, 88, 6)
        for invalid in ("", PLAY + PLAY):
            with self.assertRaises(ValueError):
                recapture.check_playback(ORIGINAL, invalid, ROW, 88, 6)

    def test_select_only_requested_battle_from_multi_battle_host(self):
        other = ORIGINAL.replace("lnr 3","lnr 4").replace("lnr3","lnr4").replace("744","432")
        found = combat_journal.replay_block(other + ORIGINAL, ROW)
        self.assertEqual(found.text, ORIGINAL)
        self.assertEqual(found.offset, len(other))
        with self.assertRaises(ValueError):
            combat_journal.replay_block(ORIGINAL + ORIGINAL, ROW)

    @patch.object(recapture, "emit")
    @patch.object(recapture.subprocess, "Popen")
    @patch.object(recapture.platforms, "current")
    def test_playback_closes_its_own_viewer_on_finish_and_timeout(self, current, launch, emit):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            provider = Mock()
            host = current.return_value
            host.launch_options.return_value = {}
            host.engine_log.return_value = run / "log.txt"
            host.engine_log.return_value.write_text(PLAY, encoding="utf-8")
            process = launch.return_value
            process.poll.return_value = None
            args = (provider, Path("game"), run.parent, run, "Test", 3)
            with self.assertRaisesRegex(ValueError, "超时"):
                recapture.play(*args, timeout=0)
            host.stop.assert_called_once_with(process, group=True)
            host.stop.reset_mock()
            (run / "combat.table").touch()
            self.assertEqual(recapture.play(*args), PLAY)
            host.stop.assert_called_once_with(process, group=True)

    def fixture(self, packed):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        output = Path(temp.name)
        entry = "Arena123456_abcdef12"
        job = output / entry
        game = entry + "_005"
        for folder in ("mods", "host_logs", "battle_details", "source"):
            (job / folder).mkdir(parents=True)
        archive = job / "batch_results.json"
        rows = [dict(ROW, game=entry+"_002", attempt=2, seed=743),
                dict(ROW, game=game, attempt=5, combat={"error":"previous attempt failed"})]
        settings = dict(mode="auto", attacker="enemy", terrain="plains", turn_name="test.trn", count=2,
                        player=dict(nation=6,picks=[]), enemy=dict(nation=88,picks=[]))
        archive.write_text(json.dumps(dict(settings=settings, battles={"test":rows})),encoding="utf-8")
        source = output / "raw" if packed else job
        (source / "maps" / game).mkdir(parents=True)
        (source / "maps" / game / "map.map").write_bytes(b"map")
        folder = source / "savedgames" / game
        folder.mkdir(parents=True)
        (folder / "ftherlnd").write_bytes(b"immutable")
        if packed:
            chronicle.pack_replay(job,game,source)
        (job / "battle_details" / (game + ".json.gz")).write_bytes(gzip.compress(b'{"log_matched":true}'))
        (job / "host_logs" / (game + ".log.gz")).write_bytes(gzip.compress(ORIGINAL.encode()))
        return job, dict(entry=entry,game=game,engine="game")

    @patch.object(recapture, "emit")
    @patch.object(recapture, "engine_file", return_value="game")
    @patch.object(recapture.platforms, "require_capture")
    @patch.object(recapture, "check_turns", return_value=88)
    def test_augment_only_the_selected_game_and_reopen_without_debugger(self, turns, provider, engine, emit):
        for packed in (False, True):
            job, req = self.fixture(packed)
            def snapshot():
                return {p:p.read_bytes() for p in job.rglob("*") if p.is_file()}
            original = snapshot()
            provider.return_value.read.return_value = TABLE
            def play(_, engine, viewer, run, game, province):
                self.assertEqual(game, req["game"])
                (viewer / "savedgames" / game / "ftherlnd").write_bytes(b"viewer changed its copy")
                return PLAY
            with patch.object(recapture, "play", play):
                summary = recapture.recapture(job.parent, req)
            journal = job / "combat_logs" / (req["game"] + ".json.gz")
            after = snapshot()
            after.pop(journal)
            self.assertEqual(after, original)
            self.assertTrue(summary["replay"])
            self.assertEqual(summary["count"],1)
            archived = chronicle.describe(job.parent, job.name, True)
            self.assertNotIn("combat", archived["rows"][0])
            self.assertEqual(archived["rows"][1]["combat"],summary)
            self.assertEqual(json.loads(battle_views.battle_view(job, req["game"], "combat-log"))["rows"],TABLE.rows)
            with self.assertRaises(FileExistsError):
                recapture.publish(journal, b"bad")
            with patch.object(recapture.platforms,"require_capture",side_effect=AssertionError):
                self.assertEqual(recapture.recapture(job.parent,req), summary)
            with self.assertRaises(ValueError):
                combat_journal.archived_summary(journal, dict(ROW,seed=743))
            self.assertFalse(turns.call_args.args[0].exists())

    @patch.object(recapture, "emit")
    @patch.object(recapture, "engine_file", return_value="game")
    @patch.object(recapture.platforms, "require_capture")
    @patch.object(recapture, "check_turns", return_value=88)
    def test_failed_playback_never_publishes(self, turns, provider, engine, emit):
        job, req = self.fixture(True)
        for output in ("", PLAY.replace("744", "743")):
            with patch.object(recapture, "play", return_value=output), self.assertRaises(ValueError):
                recapture.recapture(job.parent, req)
        self.assertFalse((job / "combat_logs").exists())
        provider.return_value.read.assert_not_called()
