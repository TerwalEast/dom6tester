"""Cross-platform contracts tested without launching a game or a native dialog."""
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from dom6arena.jobs import files as backend
from dom6arena.platforms import base, current, require_capture
from dom6arena.platforms.windows import Windows
from dom6arena import (chronicle, config,
                       desktop_backup, desktop_jobs as jobs, desktop_platform as desktop,
                       platform_paths as paths, portable_paths, runner)


class PlatformPathsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="Dom6 测试 ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in list(os.environ):
            if key.startswith("DOM6_"):
                del os.environ[key]

    @patch.object(sys, "platform", "win32")
    def test_windows_defaults_and_overrides(self):
        os.environ["APPDATA"] = str(self.root)
        self.assertEqual(paths.default_save_root(), self.root / "Dominions6/savedgames")
        self.assertEqual(current().executable, "dominions6.exe")
        self.assertIn("--textonly", current().headless_flags())
        self.assertNotIn("--gfxlevel", current().headless_flags())
        os.environ["DOM6_CONF"] = str(self.root / "配置")
        os.environ["DOM6_APPDATA"] = str(self.root / "用户")
        self.assertEqual(paths.default_save_root(), self.root / "用户/savedgames")
        os.environ["DOM6_SAVE"] = str(self.root / "其他")
        self.assertEqual(paths.default_save_root(), self.root / "其他")
        with patch.object(desktop, "default_engine", return_value=""):
            self.assertFalse(desktop.desktop_settings("")["capabilities"]["combat_capture"])
        with self.assertRaisesRegex(ValueError, "不支持"):
            require_capture()

    def test_directory_or_single_game_with_spaces(self):
        game = self.root / "savedgames/香蕉"
        game.mkdir(parents=True)
        (game / "early.trn").touch()
        os.environ["DOM6_SAVE"] = str(game.parent)
        result = desktop.normalize_paths(dict(root=f'"{game}"', engine="", output=str(self.root / "测试 结果")))
        self.assertEqual((result["root"], result["preferred"]), (str(game.parent), game.name))
        self.assertTrue(result["is_default"])
        self.assertEqual(paths.save_root(self.root), (game.parent, ""))
        with self.assertRaises(ValueError):
            desktop.normalize_paths(dict(output=str(game / "early.trn")))

    def mac_bundle(self, name, executable):
        app = self.root / name
        binary = app / "Contents/MacOS" / executable
        binary.parent.mkdir(parents=True)
        binary.touch(mode=0o755)
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": binary.name}))
        return app, binary

    @patch.object(sys, "platform", "darwin")
    def test_bundle_executable_and_assets(self):
        app, binary = self.mac_bundle("Dominions 6.app", "dom6_mac")
        data = app / "Contents/Resources/data"
        data.mkdir(parents=True)
        self.assertEqual(paths.engine_file(app), binary)
        self.assertEqual(paths.engine_file(self.root), binary)
        self.assertEqual(current().engine_environment(self.root, binary)["DOM6_DATA"], str(data))

    @patch.object(sys, "platform", "darwin")
    def test_tester_launcher_is_never_the_game(self):
        launcher, binary = self.mac_bundle("Dom6Tester.app", "Dom6Tester")
        steam = self.root / "Steam/Dominions6"
        steam.mkdir(parents=True)
        (steam / "dom6_mac").touch(mode=0o755)
        with patch.object(paths, "engine_candidates", return_value=[self.root, steam]):
            self.assertEqual(paths.default_engine(), str(steam / "dom6_mac"))
        for wrong in (launcher, binary, self.root):
            with self.subTest(path=wrong), self.assertRaises(ValueError):
                paths.engine_file(wrong)

        # A real game can also be installed next to the tester.
        app, game = self.mac_bundle("Dominions 6.app", "Dominions6")
        data = app / "Contents/Resources/data"
        data.mkdir(parents=True)
        (data / "res.trs").touch()
        self.assertEqual(paths.engine_file(self.root), game)

    @patch.object(sys, "platform", "win32")
    def test_secondary_library_and_workshop(self):
        steam = self.root / "Steam"
        (steam / "steamapps").mkdir(parents=True)
        other = self.root / "游戏 2"
        (steam / "steamapps/libraryfolders.vdf").write_text(
            '"path" "' + str(other).replace("\\", "\\\\") + '"', encoding="utf-8")
        folder = other / "steamapps/common/Dominions6"
        folder.mkdir(parents=True)
        exe = folder / "dominions6.exe"
        exe.touch()
        with patch.object(Windows, "steam_roots", return_value=[steam]), patch.object(paths, "WORKSPACE", self.root):
            self.assertEqual(paths.default_engine(), str(exe))
            self.assertIn(other / "steamapps/workshop/content/2511500", paths.mod_roots(self.root, exe))
            invalid = folder / "not-an-exe.cmd"
            invalid.touch()
            with self.assertRaises(ValueError):
                paths.engine_file(invalid)

    def test_runtime_scopes_do_not_write_to_installation(self):
        exe = self.root / "install/game"
        current = self.root / "trial"
        exe.parent.mkdir()
        current.mkdir()
        exe.touch()
        original = exe.parent / "log.txt"
        original.write_bytes(b"keep")
        run = config.EngineRun(exe, current, self.root / "data", self.root / "builder")
        before = dict(os.environ)
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with config.isolated_run(run):
                self.assertEqual(config.executable(), exe)
                self.assertEqual(config.log_path(), current / "log.txt")
                self.assertEqual(config.ensure_output_dir(), run.output)
                save = config.save_dir("Test")
                save.mkdir(parents=True)
                (save / "ftherlnd").touch()
                with patch.object(runner.subprocess, "Popen") as start:
                    start.return_value.poll.return_value = 0
                    runner.host_turn("Test")
                    cmd = start.call_args.args[0]
                    opts = start.call_args.kwargs
                    self.assertEqual(cmd[:3], [str(exe), "-g", "Test"])
                    self.assertEqual(cmd.count("--dumpfights"), 1)
                    self.assertEqual(opts["cwd"], str(current))
                    self.assertEqual(opts["env"]["DOM6_SAVE"], str(save.parent))
                self.assertEqual(original.read_bytes(), b"keep")
                self.assertEqual(list(current.iterdir()), [])
                raise RuntimeError("abort")
        with self.assertRaises(RuntimeError):
            config.launch_options()
        self.assertEqual(os.environ, before)

    def test_timeout_never_returns_a_partial_log(self):
        run = config.EngineRun(self.root / "game", self.root, self.root / "data", self.root / "out")
        with config.isolated_run(run), patch.object(runner.subprocess, "Popen") as start:
            config.log_path().write_text("previous host")
            process = start.return_value
            process.wait.side_effect = [subprocess.TimeoutExpired("game", 1), -1]
            process.poll.return_value = None
            with self.assertRaises(subprocess.TimeoutExpired):
                runner.run_engine(["game"], 1)
            process.kill.assert_called_once()
            self.assertEqual(process.wait.call_count, 2)
            self.assertFalse(config.log_path().exists())

    def test_atomic_publish_retries_a_busy_file(self):
        path = self.root / "batch_results.json"
        path.write_text("{}")
        replace = Path.replace
        def busy(temp, target):
            if attempt.call_count == 1:
                self.assertEqual(target.read_text(), "{}")
                raise PermissionError()
            return replace(temp, target)

        with patch.object(Path, "replace", autospec=True, side_effect=busy) as attempt:
            backend.dump(path, {"done": True})
        self.assertEqual(attempt.call_count, 2)
        self.assertTrue(json.loads(path.read_text())["done"])

    def test_both_manifest_syntaxes_and_duplicate_files(self):
        data = b"turn"
        folder = self.root / "source"
        folder.mkdir()
        (folder / "test.trn").write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        for path in [r"D:\用户\game\test.trn", r"\\host\share\test.trn", "/Users/a/test.trn", "test.trn"]:
            chronicle.check_source(self.root, "source", "test.trn", {path: digest})
            table = backend.manifest({"opponent": {"hashes": {path: digest}}}, {path: digest}, {})
            self.assertEqual(table["source_hashes"], {"test.trn": digest})
            self.assertEqual(table["settings"]["opponent"]["hashes"], table["source_hashes"])
        with self.assertRaises(ValueError):
            portable_paths.digest_names({r"C:\test.trn": digest, "/src/test.trn": digest})
        with self.assertRaises(ValueError):
            chronicle.check_source(self.root, "source", "test.trn", {r"C:\test.trn": "changed"})

    def test_mod_references_and_unsafe_paths(self):
        mod = self.root / "mods/example/mod.dm"
        mod.parent.mkdir(parents=True)
        mod.write_bytes(b"example")
        self.assertEqual(list(desktop_backup._required_mods(self.root, [r"example\mod.dm"])), [mod])
        self.assertEqual(portable_paths.mod_name(r"example\mod.dm"), "example/mod.dm")
        for value in ["../x.dm", r"..\x.dm", r"C:\z.dm", "/x.dm", "dir/..", "x:stream.dm", "NUL.dm"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                portable_paths.mod_name(value)
        for bad in ["CON", "nul", "Lpt1", "COM9", "a.", "../test", r"A\B"]:
            with self.subTest(name=bad), self.assertRaises(ValueError):
                desktop_backup.check_destination(self.root, bad)
        self.assertEqual(desktop_backup.check_destination(self.root, "CON_copy1"), self.root / "CON_copy1")

    @patch.object(sys, "platform", "win32")
    def test_picker_missing_tk_and_cancellation(self):
        with patch.object(base.importlib.util, "find_spec", return_value=None):
            self.assertIsNone(desktop.picker_command("root", self.root))
        with patch.object(base.importlib.util, "find_spec", return_value=True), \
                patch.object(desktop.subprocess, "run", return_value=Mock(returncode=0, stdout="")) as launch:
            self.assertEqual(desktop.pick_path("engine", str(self.root)), {"path": None})
            self.assertIn("dom6arena.desktop_platform", launch.call_args.args[0])


class JobTests(unittest.TestCase):
    def test_progress_uses_ids_and_never_replays_old_offsets(self):
        event = json.dumps({"job": str(Path("中文 存档") / "Arena261218_1234abcd"), "group": 1})
        stream = io.StringIO(event + "\n" + "null\n" + '{"message":"已完成"}\n')
        with patch.object(jobs, "Thread"), patch.object(jobs.subprocess, "Popen") as launch:
            child = launch.return_value
            child.stdout = stream
            child.wait.return_value = 0
            job = jobs.Job({"city": "香蕉"}, Path.cwd())
            self.addCleanup(job.path.unlink, missing_ok=True)
            self.assertEqual(launch.call_args.kwargs["encoding"], "utf-8")
            job.read()
            self.assertFalse(job.path.exists())
            result = job.snapshot(0)
            self.assertTrue(result["done"])
            self.assertEqual(result["events"][0], {"entry": "Arena261218_1234abcd", "group": 1})
            self.assertEqual(job.snapshot(result["offset"])["events"], [])
            self.assertEqual(job.snapshot(2)["events"][0], {"message": "已完成"})
            with self.assertRaises(ValueError):
                job.snapshot(-1)

    @patch.object(sys, "platform", "win32")
    @patch.dict(os.environ, SystemRoot=r"C:\Windows")
    def test_stop_only_our_own_process_tree(self):
        process = Mock(pid=728)
        process.poll.return_value = None
        with patch.object(jobs.subprocess, "run", return_value=Mock(returncode=0)) as run:
            jobs.stop_process(process, group=True)
            self.assertEqual(run.call_args.args[0][1:], ["/PID", "728", "/T", "/F"])
            process.poll.return_value = 0
            jobs.stop_process(process, group=True)
            run.assert_called_once()
