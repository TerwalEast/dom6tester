"""The Mac launcher must never fall back to a second browser."""
import subprocess
import unittest
from unittest.mock import patch

from dom6arena import desktop_web as web


class BrowserLaunchTests(unittest.TestCase):
    url = "http://127.0.0.1:12345/test/"

    @patch.object(web.sys, "platform", "darwin")
    @patch.object(web.webbrowser, "open")
    @patch.object(web.subprocess, "run")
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

    @patch.object(web.sys, "platform", "linux")
    @patch.object(web.webbrowser, "open")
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
            with self.subTest(flags=flags), patch.object(web.sys, "argv", ["desktop_web", *flags]), \
                    patch("builtins.print"):
                thread.reset_mock()
                web.main()
                if flags:
                    thread.assert_not_called()
                else:
                    thread.assert_called_once_with(target=web.open_frontend, args=(self.url,), daemon=True)
                    thread.return_value.start.assert_called_once_with()
        self.assertEqual(instance.serve_forever.call_count, 2)
