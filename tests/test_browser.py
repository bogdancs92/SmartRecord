"""Unit tests for the browser modes: which browser is chosen, how a link becomes a web page, how a window is opened and
closed, and what a recording session does with it. Run: python -m unittest discover -s tests -t ."""
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import psutil

from smartrecord import browser, config, links, scheduler, winutil
from tests import test_logic

CFG = dict(config.DEFAULT_CONFIG)


class ChoiceTests(unittest.TestCase):
    def test_the_setting_is_default_unless_it_says_otherwise(self):
        self.assertEqual(config.DEFAULT_CONFIG["meeting_browser"], "default")
        self.assertEqual(browser.mode({}), "default")
        self.assertEqual(browser.mode({"meeting_browser": " Chrome "}), "chrome")
        self.assertEqual(browser.mode({"meeting_browser": "INAPP"}), "inapp")
        with self.assertLogs("smartrecord.browser", "WARNING"):
            self.assertEqual(browser.mode({"meeting_browser": "firefox"}), "default")

    def test_the_setting_can_be_changed_for_one_run(self):
        self.assertEqual(config.apply_overrides(dict(CFG), ["meeting_browser=chrome"])["meeting_browser"], "chrome")

    def test_default_needs_nothing(self):
        self.assertEqual(browser.choose({"meeting_browser": "default"}), ("", ""))

    def test_chrome_is_used_when_it_is_installed(self):
        with mock.patch.object(browser, "find_chrome", return_value="C:\\chrome.exe"):
            self.assertEqual(browser.choose({"meeting_browser": "chrome"}), ("chrome", ""))

    def test_a_missing_chrome_falls_back_to_the_usual_way_and_says_so(self):
        with mock.patch.object(browser, "find_chrome", return_value=None):
            kind, note = browser.choose({"meeting_browser": "chrome"})
        self.assertEqual(kind, "")
        self.assertIn("Chrome was not found", note)

    def test_the_own_browser_needs_pywebview_and_webview2(self):
        with mock.patch.object(browser.importlib.util, "find_spec", return_value=None):
            self.assertIn("pywebview", browser.inapp_problem())
        with mock.patch.object(browser.importlib.util, "find_spec", return_value=object()), \
                mock.patch.object(browser, "webview2_version", return_value=""):
            self.assertIn("WebView2", browser.inapp_problem())
        with mock.patch.object(browser.importlib.util, "find_spec", return_value=object()), \
                mock.patch.object(browser, "webview2_version", return_value="158.0.4370.61"):
            self.assertEqual(browser.inapp_problem(), "")

    def test_the_own_browser_that_cannot_run_falls_back_and_says_why(self):
        with mock.patch.object(browser, "inapp_problem", return_value="the pywebview package is missing"):
            kind, note = browser.choose({"meeting_browser": "inapp"})
        self.assertEqual(kind, "")
        self.assertIn("pywebview", note)

    def test_the_settings_window_offers_exactly_the_modes_that_exist(self):
        from smartrecord import gui

        self.assertEqual([value for value, _label, _detail in gui.BROWSER_CHOICES], list(browser.MODES))

    def test_the_settings_window_says_what_cannot_be_used_here(self):
        from smartrecord import gui

        with mock.patch.object(browser, "find_chrome", return_value=None), \
                mock.patch.object(browser, "inapp_problem", return_value="WebView2 is missing"):
            text = gui.SettingsWindow._unusable_here()
        self.assertIn("Chrome was not found", text)
        self.assertIn("WebView2 is missing", text)
        with mock.patch.object(browser, "find_chrome", return_value="C:\\chrome.exe"), \
                mock.patch.object(browser, "inapp_problem", return_value=""):
            self.assertEqual(gui.SettingsWindow._unusable_here(), "")


class LinkTests(unittest.TestCase):
    """In a browser window a Zoom link goes straight to Zoom's web client; every other link opens as it is."""

    def resolve(self, link, kind="chrome", zoom_app_installed=True, **settings):
        with mock.patch.object(browser, "find_chrome", return_value="C:\\chrome.exe"), \
                mock.patch.object(browser, "inapp_problem", return_value=""), \
                mock.patch.object(links, "protocol_registered", return_value=zoom_app_installed):
            return links.resolve(link, {**CFG, "meeting_browser": kind, **settings})

    def test_a_zoom_link_opens_the_web_client_whether_or_not_the_zoom_app_is_installed(self):
        for installed in (True, False):
            with self.subTest(zoom_app_installed=installed):
                target = self.resolve("https://us02web.zoom.us/j/81234567890?pwd=AbCdEf.1&from=addon",
                                      zoom_app_installed=installed)
                self.assertEqual(target.uri, "https://us02web.zoom.us/wc/join/81234567890?pwd=AbCdEf.1")
                self.assertEqual((target.platform, target.browser), ("browser", "chrome"))
                self.assertEqual(target.close_apps, [])  # never close the user's own programs by name
                self.assertIsNone(target.meeting_window_class)

    def test_zoom_links_of_every_kind(self):
        self.assertEqual(self.resolve("https://zoom.us/w/98765432101?tk=TOKEN&pwd=PW").uri,
                         "https://zoom.us/wc/join/98765432101?pwd=PW&tk=TOKEN")
        self.assertEqual(self.resolve("https://zoom.us/wc/123456789/join?pwd=x").uri,
                         "https://zoom.us/wc/join/123456789?pwd=x")
        self.assertEqual(self.resolve("zoom.us/j/123456789").uri, "https://zoom.us/wc/join/123456789")
        self.assertEqual(self.resolve("zoommtg://zoom.us/join?action=join&confno=123456789&pwd=PW").uri,
                         "https://zoom.us/wc/join/123456789?pwd=PW")

    def test_the_display_name_goes_along(self):
        target = self.resolve("https://zoom.us/j/123456789", display_name="Jean Dupont")
        self.assertIn("uname=Jean%20Dupont", target.uri)

    def test_other_links_open_as_they_are(self):
        for link in ("https://meet.google.com/abc-defg-hij", "https://zoom.us/my/someone",
                     "https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc%40thread.v2/0?context=%7b%7d"):
            with self.subTest(link=link):
                target = self.resolve(link)
                self.assertEqual((target.platform, target.uri), ("browser", link))  # Teams stays https, not msteams:

    def test_each_window_listens_to_its_own_sound(self):
        self.assertEqual(self.resolve("https://meet.google.com/a-b-c", kind="chrome").apps, {"chrome.exe"})
        self.assertEqual(self.resolve("https://meet.google.com/a-b-c", kind="inapp").apps, {"msedgewebview2.exe"})

    def test_a_browser_that_cannot_be_used_leaves_the_usual_behaviour_with_a_note(self):
        with mock.patch.object(browser, "find_chrome", return_value=None), \
                mock.patch.object(links, "protocol_registered", return_value=True):
            target = links.resolve("https://zoom.us/j/123456789", {**CFG, "meeting_browser": "chrome"})
        self.assertEqual((target.platform, target.browser), ("zoom", ""))
        self.assertTrue(target.uri.startswith("zoommtg://"))
        self.assertIn("Chrome was not found", target.note)

    def test_the_default_mode_is_unchanged(self):
        with mock.patch.object(links, "protocol_registered", return_value=True):
            target = links.resolve("https://zoom.us/j/123456789", dict(CFG))
        self.assertEqual((target.platform, target.browser), ("zoom", ""))


class OpenWindowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for patcher in (mock.patch.object(browser, "profile_dir", lambda kind: self.root / kind),
                        mock.patch.object(browser, "_stop_leftovers"),
                        mock.patch.object(browser, "find_chrome", return_value="C:\\Chrome\\chrome.exe")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_chrome_opens_full_screen_as_a_new_user_in_a_fresh_profile(self):
        (self.root / "chrome").mkdir()
        (self.root / "chrome" / "Cookies").write_text("the last meeting's sign-in")
        with mock.patch.object(browser.subprocess, "Popen") as popen:
            window = browser.open_window("chrome", "https://zoom.us/wc/join/123456789")
        command = popen.call_args.args[0]
        self.assertEqual(command[0], "C:\\Chrome\\chrome.exe")
        self.assertIn("--kiosk", command)  # no tabs, no address bar, no title bar
        self.assertIn(f"--user-data-dir={self.root / 'chrome'}", command)  # its own profile: not the user's Chrome
        self.assertIn("--no-first-run", command)
        self.assertEqual(command[-1], "https://zoom.us/wc/join/123456789")
        self.assertEqual(window.kind, "chrome")
        self.assertTrue((self.root / "chrome").is_dir())
        self.assertFalse((self.root / "chrome" / "Cookies").exists())  # a new user: nothing is left of the last one

    def test_the_own_browser_is_a_program_of_its_own(self):
        with mock.patch.object(browser.subprocess, "Popen") as popen:
            browser.open_window("inapp", "https://meet.google.com/abc-defg-hij")
        command = popen.call_args.args[0]
        self.assertEqual(command, scheduler.command_line("browse", "https://meet.google.com/abc-defg-hij",
                                                         "--profile", str(self.root / "inapp")))

    def test_it_says_why_a_window_could_not_open(self):
        with mock.patch.object(browser, "find_chrome", return_value=None), self.assertRaises(browser.BrowserError):
            browser.open_window("chrome", "https://x.example")
        with mock.patch.object(browser.subprocess, "Popen", side_effect=OSError("denied")), \
                self.assertRaises(browser.BrowserError):
            browser.open_window("chrome", "https://x.example")
        with self.assertRaises(browser.BrowserError):
            browser.open_window("netscape", "https://x.example")

    def test_closing_closes_that_program_only_and_deletes_its_profile(self):
        process = mock.Mock(pid=4242)
        window = browser.BrowserWindow("chrome", process, self.root / "chrome")
        (self.root / "chrome").mkdir()
        (self.root / "chrome" / "Cookies").write_text("x")
        with mock.patch.object(winutil, "close_program") as close_program:
            window.close()
        close_program.assert_called_once_with(4242)
        self.assertFalse((self.root / "chrome").exists())

    def test_running_follows_the_process(self):
        process = mock.Mock()
        window = browser.BrowserWindow("chrome", process, self.root / "chrome")
        process.poll.return_value = None
        self.assertTrue(window.running())
        process.poll.return_value = 0
        self.assertFalse(window.running())


class LeftoverTests(unittest.TestCase):
    """A window an earlier session left open is closed before a new one opens: the new one would join it and vanish.
    Nothing but our own browser windows may ever be closed that way."""

    profile = Path("C:/SmartRecord/browser/chrome")

    @staticmethod
    def process(pid, name, *args):
        return SimpleNamespace(pid=pid, name=lambda: name, cmdline=lambda: [name, *args])

    def test_only_a_browser_started_on_this_profile_counts(self):
        mine = self.process(1, "chrome.exe", f"--user-data-dir={self.profile}", "--kiosk")
        sub_folder = self.process(2, "msedgewebview2.exe", f"--user-data-dir={self.profile}\\EBWebView")
        users_chrome = self.process(3, "chrome.exe", "--user-data-dir=C:\\Users\\me\\AppData\\Local\\Google\\Chrome")
        users_default = self.process(4, "chrome.exe")
        explorer = self.process(5, "explorer.exe", str(self.profile))  # a folder window: never touch it
        own_window = self.process(6, "pythonw.exe", "-m", "smartrecord", "browse", "https://x", "--profile",
                                  str(self.profile))
        results = {p.pid: browser._uses(p, self.profile) for p in (mine, sub_folder, users_chrome, users_default,
                                                                    explorer, own_window)}
        self.assertEqual(results, {1: True, 2: True, 3: False, 4: False, 5: False, 6: True})

    def test_leftovers_are_closed_and_nothing_else(self):
        processes = [self.process(1, "chrome.exe", f"--user-data-dir={self.profile}"),
                     self.process(3, "chrome.exe", "--user-data-dir=C:\\Users\\me\\Chrome"),
                     self.process(5, "explorer.exe", str(self.profile))]
        with mock.patch.object(browser.psutil, "process_iter", return_value=processes), \
                mock.patch.object(winutil, "close_program") as close_program:
            browser._stop_leftovers(self.profile)
        self.assertEqual([call.args[0] for call in close_program.call_args_list], [1])


class CloseProgramTests(unittest.TestCase):
    def test_a_program_is_closed_with_what_it_started_and_nothing_else(self):
        # a program that starts another one, like a browser does; neither has a window, so closing has to force them
        code = ("import subprocess, sys, time\n"
                "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "time.sleep(60)\n")
        program = subprocess.Popen([sys.executable, "-c", code], creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(lambda: program.poll() is None and program.kill())
        family = []
        deadline = time.monotonic() + 15
        while len(family) < 2 and time.monotonic() < deadline:
            family = [psutil.Process(program.pid), *psutil.Process(program.pid).children(recursive=True)]
            time.sleep(0.1)
        self.assertGreaterEqual(len(family), 2)
        winutil.close_program(program.pid, wait_seconds=0.5)
        self.assertEqual([p.pid for p in family if p.is_running()], [])
        self.assertTrue(psutil.Process().is_running())  # this program is untouched

    def test_a_program_that_is_gone_is_fine(self):
        winutil.close_program(2 ** 22 - 4)  # no such process
        self.assertEqual(winutil.windows_of(set()), [])
        self.assertFalse(winutil.bring_to_front(set()))


class FakeWindow:
    """Stands in for browser.BrowserWindow in a session: it records what the session does with it."""

    def __init__(self, gone_after=None, shows_after=0):
        self.gone_after, self.shows_after = gone_after, shows_after  # in checks by the session (about 0.1 s each)
        self.checks = self.front_calls = self.closed = 0

    def running(self):
        self.checks += 1
        return self.gone_after is None or self.checks <= self.gone_after

    def bring_to_front(self):
        self.front_calls += 1
        return self.front_calls > self.shows_after

    def close(self):
        self.closed += 1


class SessionTests(unittest.TestCase):
    @staticmethod
    def target(kind="chrome"):
        return SimpleNamespace(note="", platform="browser", uri="https://zoom.us/wc/join/123456789",
                               apps={"chrome.exe"}, close_apps=[], meeting_window_class=None, browser=kind)

    def run_session(self, segments, window=None, open_window=None):
        window = window or FakeWindow()
        opener = open_window or mock.Mock(return_value=window)
        result = test_logic.SilenceEndsSessionTests.run_session(segments, target=self.target(), open_window=opener)
        return result, window, opener

    def test_the_meeting_opens_in_the_browser_window_and_the_window_closes_with_the_session(self):
        result, window, opener = self.run_session([(10, 0.5), (70, 0.0)])  # talk, then the silence limit
        opener.assert_called_once_with("chrome", "https://zoom.us/wc/join/123456789")
        result.open_uri.assert_not_called()  # not also opened the usual way
        result.close_apps.assert_not_called()  # never closes programs by name
        self.assertEqual((result.code, len(result.saved)), (0, 1))
        self.assertEqual(window.closed, 1)  # also when the silence limit ended it: a full-screen window has no buttons

    def test_the_window_is_put_on_top_until_it_has_appeared(self):
        _result, window, _opener = self.run_session([(10, 0.5), (70, 0.0)], FakeWindow(shows_after=3))
        self.assertEqual(window.front_calls, 4)  # three times too early, then it was there: no more tries

    def test_a_window_closed_by_hand_ends_the_session_and_the_recording_is_kept(self):
        # it is closed 120 s in (1200 checks of 0.1 s) while people are still talking
        result, window, _opener = self.run_session([(100000, 0.5)], FakeWindow(gone_after=1200))
        self.assertEqual((result.code, len(result.saved)), (0, 1))
        self.assertAlmostEqual(result.ended_at, 120, delta=2)
        self.assertEqual(window.closed, 1)

    def test_a_window_that_never_starts_ends_the_session_at_once_and_says_so(self):
        with self.assertLogs("smartrecord.session", "INFO") as logs:
            result, _window, _opener = self.run_session([], FakeWindow(gone_after=20))
        self.assertEqual(result.code, 1)
        self.assertLess(result.ended_at, 5)
        self.assertTrue(any("right after it opened" in line for line in logs.output))

    def test_a_window_that_cannot_open_falls_back_to_opening_the_link_the_usual_way(self):
        opener = mock.Mock(side_effect=browser.BrowserError("Google Chrome was not found"))
        with self.assertLogs("smartrecord.session", "WARNING") as logs:
            result, _window, _opener = self.run_session([(10, 0.5), (70, 0.0)], open_window=opener)
        self.assertIn("Chrome was not found", logs.output[0])
        result.open_uri.assert_called_once_with("https://zoom.us/wc/join/123456789")
        self.assertEqual((result.code, len(result.saved)), (0, 1))  # the recording still happens


if __name__ == "__main__":
    unittest.main()
