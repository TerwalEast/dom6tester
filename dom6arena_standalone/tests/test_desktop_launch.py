"""Interactive launches and unattended engine jobs use different modes."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from dom6arena.jobs import viewer as viewer_app
from dom6arena.platforms import base, combat_capture, current
from dom6arena import desktop_web as web


class EngineLaunchTests(unittest.TestCase):
    @patch.object(combat_capture, "verify")
    def test_unattended_game_and_host_flags(self, verify):
        host = ["engine", "-g", "test", "-d", *current().headless_flags()]
        captured = combat_capture.host_command(host)
        for command in (current().headless_flags(), host, captured[captured.index("--") + 1:]):
            with self.subTest(command=command):
                self.assertEqual(command.count("--textonly"), 1)
                self.assertNotIn("--window", command)
                self.assertNotIn("--res", command)
                if sys.platform == "darwin":
                    self.assertEqual(command[command.index("--gfxlevel") + 1], "10")
                    self.assertIn("--dbgfile", command)
                    self.assertIn("--nosound", command)

    @patch.object(viewer_app.chronicle, "copy_replay")
    @patch.object(viewer_app.subprocess, "Popen")
    def test_open_save_keeps_a_visible_game_window(self, launch, copy_replay):
        with tempfile.TemporaryDirectory() as folder:
            job = Path(folder)
            (job / "mods").mkdir()
            viewer = job / "viewer"
            viewer.mkdir()

            def loaded(*args):
                (viewer / "run" / "log.txt").write_text("playturn: TestGame")

            copy_replay.side_effect = loaded
            launch.return_value.poll.return_value = None
            with patch.object(viewer_app.tempfile, "mkdtemp", return_value=str(viewer)):
                viewer_app.open_save(job, "TestGame", job / "engine")
            command = launch.call_args.args[0]
            self.assertIn("--window", command)
            self.assertNotIn("--textonly", command)
            self.assertNotIn("--gfxlevel", command)
            self.assertEqual(command[-1], "TestGame")


class BrowserLaunchTests(unittest.TestCase):
    url = "http://127.0.0.1:12345/test/"

    @patch.object(web, "Thread")
    @patch.object(web, "monotonic", return_value=100)
    def test_last_disconnect_waits_for_reload_and_running_work(self, clock, thread):
        with patch.object(web.ThreadingHTTPServer, "__init__", return_value=None):
            server = web.DesktopServer("")
        server.server_port = 12345
        server.service_actions()  # No page has opened yet.
        page = Mock(server=server, headers={"Accept": "text/event-stream"})
        page.wfile.write.side_effect = BrokenPipeError
        web.Handler.watch_window(page)
        server.service_actions()
        clock.return_value += server.disconnect_grace + 1
        with server.operation():
            server.service_actions()
        server.job = Mock(done=False)
        server.service_actions()
        thread.assert_not_called()
        server.job.done = True
        server.service_actions()
        thread.assert_called_once_with(target=server.shutdown, daemon=True)
        thread.return_value.start.assert_called_once_with()

    @patch.object(sys, "platform", "darwin")
    @patch.object(base.webbrowser, "open")
    @patch.object(subprocess, "run")
    def test_safari_only_even_when_open_fails(self, run, default_browser):
        for failure in (None, OSError(), subprocess.CalledProcessError(1, "open"),
                        subprocess.TimeoutExpired("open", 15)):
            with self.subTest(failure=failure), patch("builtins.print") as message:
                run.reset_mock()
                run.side_effect = failure
                web.open_frontend(self.url)
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0], ["/usr/bin/open", "-b", "com.apple.Safari", self.url])
                self.assertTrue(run.call_args.kwargs["check"])
                self.assertEqual(message.called, failure is not None)
                default_browser.assert_not_called()

    @patch.object(sys, "platform", "linux")
    @patch.object(base.webbrowser, "open")
    def test_other_platforms_keep_default_browser(self, default_browser):
        web.open_frontend(self.url)
        default_browser.assert_called_once_with(self.url)

    @patch.object(web, "DesktopServer")
    @patch.object(web, "Thread")
    def test_single_launch_and_no_browser(self, thread, server):
        instance = server.return_value.__enter__.return_value
        instance.origin = "http://127.0.0.1:12345"
        instance.token = "test"
        instance.job = None
        for flags in ([], ["--no-browser"]):
            with self.subTest(flags=flags), patch.object(sys, "argv", ["desktop_web", *flags]), \
                    patch("builtins.print"):
                thread.reset_mock()
                web.main()
                if flags:
                    thread.assert_not_called()
                else:
                    thread.assert_called_once_with(target=web.open_frontend, args=(self.url,), daemon=True)
                    thread.return_value.start.assert_called_once_with()
        self.assertEqual(instance.serve_forever.call_count, 2)
