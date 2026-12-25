"""Scheduler diagnostics without an installed game."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dom6arena.jobs import batch, progress


class BatchProgressTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.job = self.root / "Arena261223_abcdefgh"
        self.job.mkdir()
        self.request = dict(count=1, mode="auto", attacker="player", player={"nation": 61},
                            enemy={"nation": 0}, source_turn=2, turn_name="test.trn", terrain="forest")
        self.events = []
        emitting = patch.object(progress, "emit", side_effect=lambda **event: self.events.append(event))
        emitting.start()
        self.addCleanup(emitting.stop)

    def run_trials(self, worker):
        with patch.object(batch, "run_worker", side_effect=worker), patch.object(batch, "publish"):
            batch.trials(self.job, self.request, {}, "Example")

    def log(self):
        return (self.job / "batch.log").read_text(encoding="utf-8")

    def test_fatal_first_attempt_has_diagnostics_without_result(self):
        attempts = []
        self.request["engine"] = str(self.root / "dom6_mac")

        def rejected(job, number, handle):
            attempts.append(number)
            handle.write(b"Traceback ...\nRuntimeError: Game Victory: 61 (hostack 3)\n")
            return 1

        with self.assertRaisesRegex(progress.BatchFailed, "Game Victory"):
            self.run_trials(rejected)
        self.assertEqual(attempts, [1])
        self.assertFalse((self.job / "batch_results.json").exists())
        self.assertTrue(self.events[-1]["failed"])
        self.assertIn("attempt-001.log", self.events[-1]["error"])
        self.assertIn("存档快照已就绪", self.log())
        self.assertIn("引擎 dom6_mac", self.log())
        self.assertNotIn(str(self.root), self.log())
        self.assertIn("Game Victory: 61", self.log())
        self.assertNotIn("准备补跑", self.log())
        self.assertNotIn("Traceback", self.log())
        self.assertIn("Traceback", (self.job / "attempt-001.log").read_text())

    def test_retry_then_success_includes_stage_and_result(self):
        def worker(job, number, handle):
            folder = job / "work" / f"{job.name}_{number:03d}"
            folder.mkdir(parents=True)
            (folder / "stages.log").write_text("0.01s · 正在结算准备回合\n", encoding="utf-8")
            if number == 1:
                handle.write("ValueError: 回放的进攻名单与编队不一致\n".encode())
                return 1
            side = dict(starting_units=1, starting_commanders=1, lost_units=0,
                        lost_commanders=0, gold_loss=0, unpriced_losses=0)
            row = dict(game=folder.name, seed=192, player=61, enemy=0, winner=0, host_seconds=0.5,
                       sides={61: side, 0: dict(side, starting_units=85)})
            (folder / "result.json").write_text(json.dumps(row))
            return 0

        self.run_trials(worker)
        self.assertEqual(sum(bool(e.get("retry")) for e in self.events), 1)
        self.assertEqual(sum(bool(e.get("result")) for e in self.events), 1)
        self.assertTrue(self.events[-1]["done"])
        self.assertEqual(self.log().splitlines(), [e["log"] for e in self.events])
        self.assertIn("正在结算准备回合", self.log())
        self.assertIn("名单与编队", self.log())
        self.assertIn("种子 192", self.log())
        self.assertIn("胜方 0", self.log())
        self.assertIn("补跑 1 次", self.log())
        manifest = json.loads((self.job / "batch_results.json").read_text())
        self.assertEqual(manifest["battles"]["Example"][0]["attempt"], 2)
        self.assertEqual(manifest["summary"]["wins"], {"0": 1})

    def test_retry_limit_has_no_spurious_final_retry(self):
        def worker(job, number, handle):
            handle.write(b"RuntimeError: was not reached by the com chain\n")
            return 1

        with self.assertRaisesRegex(progress.BatchFailed, "补跑上限"):
            self.run_trials(worker)
        self.assertEqual(len(list(self.job.glob("attempt-*.log"))), 12)
        self.assertEqual(self.log().count("准备补跑"), 11)
        self.assertNotIn("准备补跑", self.events[-1]["message"])

    def test_stage_reader_does_not_split_multibyte_characters(self):
        path = self.job / "work" / f"{self.job.name}_001" / "stages.log"
        path.parent.mkdir(parents=True)
        first = "开始\n".encode()
        second = "结算完毕\n".encode()
        path.write_bytes(first + second[:2])
        offset, rows = progress.read_stages(self.job, 1, 0)
        self.assertEqual(rows, ["开始"])
        with path.open("ab") as handle:
            handle.write(second[2:])
        end, rows = progress.read_stages(self.job, 1, offset)
        self.assertEqual(rows, ["结算完毕"])
        self.assertEqual(progress.read_stages(self.job, 1, end), (end, []))

    def test_cancellation_only_writes_existing_log_under_output(self):
        progress.record_cancellation(self.root, self.job)
        self.assertFalse((self.job / "batch.log").exists())
        (self.job / "batch.log").write_text("ready\n")
        progress.record_cancellation(self.root.parent, self.job)
        self.assertEqual(self.log(), "ready\n")
        progress.record_cancellation(self.root, self.job)
        self.assertIn("已取消", self.log())
