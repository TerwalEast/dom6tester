"""Exercise the Windows boundary without an engine install or a debugger."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from dom6arena import battlelog, combat_journal, config, desktop_platform, newgame, platforms, runner
from dom6arena.jobs import batch
from dom6arena.platforms.base import CapturedBattle
from dom6arena.platforms.windows import Windows


@patch.object(sys, "platform", "win32")
class WindowsContract(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="中文 路径 ")
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.run = config.EngineRun(root / "游戏/dominions6.exe", root / "run", root / "data", root / "out")
        for folder in (self.run.engine.parent, self.run.cwd, self.run.output):
            folder.mkdir()
        self.run.engine.touch()

    def test_newgame_host_and_viewer_share_isolated_paths(self):
        host = platforms.current()
        self.assertIsInstance(host, Windows)
        player = SimpleNamespace(file_name_base="mid_atlantis")
        opponent = SimpleNamespace(file_name_base="early_mekone")
        sides = []
        for nation in (player, opponent):
            path = self.run.output / (nation.file_name_base + ".2h")
            path.write_bytes(b"placeholder")
            sides.append((nation, path))

        def simulate(command, **kwargs):
            self.assertEqual(command[0], str(self.run.engine))
            self.assertEqual(kwargs["cwd"], str(self.run.cwd))
            self.assertEqual(kwargs["creationflags"], 0x08000000)
            self.assertEqual(kwargs["env"]["DOM6_SAVE"], str(config.saved_games_dir()))
            self.assertEqual(kwargs["env"]["DOM6_CONF"], str(self.run.data))
            self.assertEqual(kwargs["env"]["DOM6_DATA"], str(self.run.engine.parent / "data"))
            self.assertEqual(command.count("--textonly"), 1)
            self.assertNotIn("--gfxlevel", command)
            self.assertNotIn("--window", command)
            (config.save_dir("Trial") / "ftherlnd").touch()
            return Mock()

        with config.isolated_run(self.run), patch.object(subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True), \
                patch.object(subprocess, "Popen", side_effect=simulate) as launch:
            newgame.create("Trial", 2, sides)
            runner.host_turn("Trial")
            self.assertEqual([args.args[0][1] for args in launch.call_args_list], ["--newgame", "-g"])
            options = host.launch_options(self.run.engine, self.run.cwd, self.run.data, viewer=True)
            self.assertNotIn("creationflags", options)
            self.assertEqual(options["env"], config.launch_options()["env"])
        self.assertEqual(list(self.run.engine.parent.iterdir()), [self.run.engine])

    def test_unavailable_capture_refused_before_creating_batches(self):
        with patch.object(batch.chronicle, "snapshot") as snapshot:
            with self.assertRaisesRegex(ValueError, "不支持"):
                batch.series(dict(entries=["plan"], count=1, capture=True,
                                  engine=str(self.run.engine)), self.run.output)
            snapshot.assert_not_called()
        self.assertEqual(list(self.run.output.iterdir()), [])

    def test_single_provider_enables_ui_host_and_portable_archive(self):
        provider = Mock(spec=platforms.Capture)
        provider.host_command.side_effect = lambda command: ["collector", *command]
        provider.read.return_value = CapturedBattle("fixture", 3, 88, 10, 1234, [[0, 7, 3, 0, "Damage Roll 8"]])
        log = ("88 vs 6 in lnr 3 (castlemode 2)\nbattle winner 88, afterbatticks 1234\n"
               "createvcr to6 lnr3 (own 6/6) def6 att88 cstlmode2 seed123\n"
               "createvcr to88 lnr3 (own 6/6) def6 att88 cstlmode2 seed123\nhostack 1\n")
        destination = self.run.output / "combat.json.gz"
        with patch.object(Windows, "capture", return_value=provider), config.isolated_run(self.run), \
                patch.object(desktop_platform, "default_engine", return_value=str(self.run.engine)), \
                patch.object(runner, "run_engine", return_value=log) as execute:
            settings = desktop_platform.desktop_settings("")
            self.assertTrue(settings["capabilities"]["combat_capture"])
            self.assertNotIn("LLDB", settings["capabilities"]["capture_hint"])
            config.save_dir("Trial").mkdir(parents=True)
            (config.save_dir("Trial") / "ftherlnd").touch()
            capture = platforms.require_capture()
            text, _ = runner.host_turn("Trial", capture=capture)
            self.assertEqual(execute.call_args.args[0][:2], ["collector", str(self.run.engine)])
            result = dict(winner=battlelog.outcome(text, 88, 6, 3), seed=123, province=3)
            summary = combat_journal.finish(capture, self.run.cwd, destination, text, result, 88, 6)
        provider.read.assert_called_once_with(self.run.cwd)
        self.assertEqual(summary["levels"], [0, 0, 1, 0])
        saved = json.loads(gzip.decompress(destination.read_bytes()))
        self.assertEqual((saved["format"], saved["seed"], saved["engine"]), (1, 123, "fixture"))

    def test_windows_subprocess_loads_no_macos_or_debugger_code(self):
        source = """
import sys
from types import SimpleNamespace
from dom6arena import platforms
platforms.sys = SimpleNamespace(platform='win32')
from dom6arena import desktop_platform
from dom6arena.jobs import batch, inspection, trial, viewer
assert platforms.current().capture() is None
assert not any('dom6arena.platforms.' + m in sys.modules
               for m in ('macos', 'combat_capture', 'combat_probe'))
"""
        subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", source], check=True,
                       cwd=Path(__file__).resolve().parents[1])


class TrialIsolation(unittest.TestCase):
    def test_no_game_io_outside_worker_and_no_path_components(self):
        with self.assertRaises(RuntimeError):
            config.save_dir("Trial")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run = config.EngineRun(root / "engine", root, root / "data", root / "out")
            with config.isolated_run(run):
                for name in ("..", "../main", r"..\main", "CON", "C:save", "save/dir"):
                    with self.subTest(name=name), self.assertRaises(ValueError):
                        config.save_dir(name)
            self.assertEqual(list(root.iterdir()), [])

    def test_battle_blocks_do_not_share_winner_or_seed(self):
        start = "88 vs 6 in lnr 3 (castlemode 2)\n"
        other = "88 vs 6 in lnr 5 (castlemode 2)\nbattle winner 6, afterbatticks 100\n"
        log = start + other + "createvcr to6 lnr5 (own 6/6) def6 att88 cstlmode2 seed999\n"
        first, second = battlelog.battles(log)
        self.assertFalse(first.has_replay(999))
        self.assertTrue(second.has_replay(999))
        self.assertEqual(battlelog.outcome(log, 88, 6, 5), 6)
        for text in (start, log, other + other):
            with self.assertRaises(ValueError):
                battlelog.outcome(text, 88, 6, 3 if text.startswith(start) else 5)
