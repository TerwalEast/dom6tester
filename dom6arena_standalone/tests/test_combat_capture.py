"""No game or debugger is needed for the journal format and matching tests."""
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import combat_journal
from dom6arena.platforms import combat_capture as capture, combat_probe as probe


START = "  88 vs 6 in lnr 3 (castlemode 2) lsatt0 lsdef0 xvcr-1\n"
VIEWS = "".join(f"  createvcr to{n} lnr3 (own 6/6) def6 att88 cstlmode2 seed123\n"
                for n in (6, 88))
LOG = START + VIEWS
RESULT = dict(winner=88, province=3, seed=123)
RAW = (probe.ROW.pack(-1, -1, 3, 0, b"Battle starting") +
       probe.ROW.pack(0, 29, 4, 1, b"Damage Roll 12"))


class CombatCaptureTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.table = self.root / "combat.table"
        self.dest = self.root / "combat.json.gz"

    def prepare(self, **overrides):
        meta = dict(province=3, winner=88, count=2, round=45, ticks=341000)
        meta.update(overrides)
        self.table.write_bytes(json.dumps(meta).encode() + b"\n" + RAW)

    def finish(self, log=LOG):
        with patch("builtins.print"):
            summary = combat_journal.finish(capture, self.root, self.dest, log, RESULT, 88, 6)
        self.assertFalse(self.table.exists())
        self.assertFalse(self.dest.with_suffix(".tmp").exists())
        self.assertEqual(self.dest.exists(), "error" not in summary)
        return summary

    def test_round_trip_and_valid_id_zero(self):
        self.prepare()
        summary = self.finish()
        self.assertEqual(summary["levels"], [0, 0, 1, 1])
        self.assertFalse(summary["truncated"])
        data = json.loads(gzip.decompress(self.dest.read_bytes()))
        self.assertEqual(data["seed"], RESULT["seed"])
        self.assertEqual(data["rows"], [[-1,-1,3,0,"Battle starting"], [0,29,4,1,"Damage Roll 12"]])

    def test_rollover_is_never_presented_as_complete(self):
        self.prepare()
        (self.root / "combat.overflow").touch()
        self.assertTrue(self.finish()["truncated"])

    def test_wrong_battle_or_missing_view_is_rejected(self):
        for log in (START, START + LOG, LOG.replace("88 vs 6","6 vs 88"),
                    LOG.replace("to88","to6"), LOG.replace("att88","att12"),
                    LOG.replace("seed123","seed987",1), LOG.replace("lnr3","lnr9")):
            with self.subTest(log=log):
                self.prepare()
                self.assertIn("error", self.finish(log))

    def test_reject_stale_or_unreadable_table(self):
        self.assertIn("error", self.finish())
        for overrides in ({"count": 999}, {"winner": 6}, {"province": 4}):
            self.prepare(**overrides)
            self.assertIn("error", self.finish())
        self.table.write_bytes(b"garbled\n")
        self.assertIn("error", self.finish())
        self.prepare()
        (self.root / "combat.error").touch()
        self.assertIn("error", self.finish())

    def test_binary_limits_and_layout(self):
        self.assertEqual(probe.ROW.size, 212)
        for body,count in ((RAW[:-1],2), (RAW,1), (b"",0), (RAW,True),
                           (RAW,50001), (probe.ROW.pack(-1,0,5,0,b"invalid"),1),
                           (probe.ROW.pack(-1,0,1,2,b"flag"),1),
                           (probe.ROW.pack(0,0,1,0,b"x"*200),1)):
            with self.assertRaises(ValueError):
                capture.decode_table(body, count)

    def test_reject_other_builds_before_launch(self):
        engine = self.root / "other"
        engine.write_bytes(b"different game build")
        with patch.object(capture.sys, "platform", "darwin"), patch.object(capture, "DEBUGGER", engine):
            with self.assertRaisesRegex(ValueError, "6.40"):
                capture.host_command([str(engine), "-g", "local", "--nosteam"])

    @patch.object(capture, "verify")
    def test_only_local_host_commands(self, verify):
        for args in (["app"], ["app","-g","game"], ["app","--nosteam","game"]):
            with self.assertRaises(ValueError):
                capture.host_command(args)
        args = ["app","-g","game","--nosteam","-M","mod with spaces.dm"]
        wrapped = capture.host_command(args)
        self.assertEqual(wrapped[-len(args):], args)
        self.assertIn("--no-lldbinit", wrapped)
        verify.assert_called_with("app")


if __name__ == "__main__":
    unittest.main()
