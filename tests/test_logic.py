"""Unit tests for the pure logic (links, dates, Task Scheduler XML). Run: python -m unittest -v"""
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from unittest import mock

from smartrecord import config, links, scheduler, tray
from smartrecord.config import Meeting

CFG = dict(config.DEFAULT_CONFIG)
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class LinkTests(unittest.TestCase):
    def resolve(self, link, installed=True, **settings):
        with mock.patch.object(links, "protocol_registered", return_value=installed):
            return links.resolve(link, {**CFG, **settings})

    def test_zoom_link_opens_the_desktop_app(self):
        target = self.resolve("https://us02web.zoom.us/j/81234567890?pwd=AbCdEf.1&from=addon")
        self.assertEqual(target.platform, "zoom")
        self.assertEqual(target.uri, "zoommtg://us02web.zoom.us/join?action=join&confno=81234567890&pwd=AbCdEf.1")
        self.assertEqual(target.apps, {"zoom.exe"})
        self.assertEqual(target.close_apps, ["zoom.exe"])
        self.assertEqual(target.meeting_window_class, "ZPContentViewWndClass")

    def test_display_name_is_passed_to_zoom(self):
        target = self.resolve("https://zoom.us/j/123456789", display_name="Jean Dupont")
        self.assertIn("uname=Jean%20Dupont", target.uri)

    def test_webinar_and_web_client_links(self):
        self.assertIn("confno=98765432101&pwd=PW&tk=TOKEN",
                      self.resolve("https://zoom.us/w/98765432101?tk=TOKEN&pwd=PW").uri)
        self.assertIn("confno=123456789", self.resolve("https://zoom.us/wc/join/123456789").uri)
        self.assertIn("confno=123456789", self.resolve("https://zoom.us/wc/123456789/join?pwd=x").uri)

    def test_link_pasted_without_https(self):
        self.assertEqual(self.resolve("zoom.us/j/123456789").platform, "zoom")

    def test_zoom_without_the_app_opens_in_browser(self):
        target = self.resolve("https://zoom.us/j/123456789", installed=False)
        self.assertEqual((target.platform, target.apps), ("browser", None))
        self.assertIn("not installed", target.note)

    def test_personal_zoom_link_opens_in_browser(self):
        self.assertEqual(self.resolve("https://zoom.us/my/someone").platform, "browser")

    def test_teams_link_opens_the_teams_app(self):
        link = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc%40thread.v2/0?context=%7b%22Tid%22%7d"
        target = self.resolve(link)
        self.assertEqual(target.uri, "msteams:/l/meetup-join/19%3ameeting_abc%40thread.v2/0?context=%7b%22Tid%22%7d")
        self.assertIsNone(target.apps)

    def test_other_links_open_in_browser_and_listen_to_any_app(self):
        target = self.resolve("https://meet.google.com/abc-defg-hij")
        self.assertEqual((target.platform, target.apps), ("browser", None))

    def test_empty_link_is_rejected(self):
        with self.assertRaises(ValueError):
            self.resolve("   ")

    def test_redact_hides_passcodes(self):
        redacted = links.redact("zoommtg://zoom.us/join?action=join&confno=1&pwd=SECRET&tk=TOK")
        self.assertNotIn("SECRET", redacted)
        self.assertNotIn("TOK", redacted)


class ScheduleTests(unittest.TestCase):
    @staticmethod
    def meeting(start, repeat):
        return Meeting("weekly-sync-abc123", "Weekly sync", "https://zoom.us/j/123456789", start, repeat)

    def test_parse_when(self):
        now = datetime(2026, 12, 7, 13, 0)
        self.assertEqual(scheduler.parse_when("2026-12-08 14:00", now), datetime(2026, 12, 8, 14, 0))
        self.assertEqual(scheduler.parse_when("2026-12-08T14:00", now), datetime(2026, 12, 8, 14, 0))
        self.assertEqual(scheduler.parse_when("08/12/2026 14:00", now), datetime(2026, 12, 8, 14, 0))
        self.assertEqual(scheduler.parse_when("14:30", now), datetime(2026, 12, 7, 14, 30))
        self.assertEqual(scheduler.parse_when("09:00", now), datetime(2026, 12, 8, 9, 0))
        with self.assertRaises(ValueError):
            scheduler.parse_when("tomorrow")

    def test_next_start(self):
        wednesday_noon = datetime(2026, 12, 9, 12, 0)
        cases = [
            ("2026-12-08T10:00", "once", None),
            ("2026-12-10T10:00", "once", datetime(2026, 12, 10, 10, 0)),
            ("2026-12-01T10:00", "daily", datetime(2026, 12, 10, 10, 0)),
            ("2026-12-07T10:00", "weekly", datetime(2026, 12, 14, 10, 0)),
            ("2026-11-30T10:00", "biweekly", datetime(2026, 12, 14, 10, 0)),
            ("2026-12-01T13:00", "weekdays", datetime(2026, 12, 9, 13, 0)),
        ]
        for start, repeat, expected in cases:
            with self.subTest(repeat=repeat, start=start):
                self.assertEqual(scheduler.next_start(self.meeting(start, repeat), wednesday_noon), expected)
        friday_afternoon = datetime(2026, 12, 11, 14, 0)
        self.assertEqual(scheduler.next_start(self.meeting("2026-12-01T13:00", "weekdays"), friday_afternoon),
                         datetime(2026, 12, 14, 13, 0))

    def task(self, start, repeat, early=2):
        xml = scheduler.build_task_xml(self.meeting(start, repeat), early)
        return ET.fromstring(xml.split("?>", 1)[1])  # drop the UTF-16 declaration for parsing

    def test_weekly_task_joins_early(self):
        root = self.task("2026-12-07T10:00", "weekly")  # a Monday
        self.assertEqual(root.find(".//t:StartBoundary", NS).text, "2026-12-07T09:58:00")
        days = [d.tag.split("}")[1] for d in root.find(".//t:DaysOfWeek", NS)]
        self.assertEqual(days, ["Monday"])
        self.assertEqual(root.find(".//t:WeeksInterval", NS).text, "1")
        self.assertEqual(root.find(".//t:WakeToRun", NS).text, "true")
        self.assertEqual(root.find(".//t:Arguments", NS).text, "-m smartrecord join weekly-sync-abc123")

    def test_joining_early_across_midnight_moves_the_day(self):
        root = self.task("2026-12-07T00:01", "weekdays")  # Monday 00:01 -> Sunday 23:59
        self.assertEqual(root.find(".//t:StartBoundary", NS).text, "2026-12-06T23:59:00")
        days = [d.tag.split("}")[1] for d in root.find(".//t:DaysOfWeek", NS)]
        self.assertEqual(days, ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday"])

    def test_once_daily_biweekly_triggers(self):
        self.assertIsNotNone(self.task("2026-12-08T14:00", "once").find(".//t:TimeTrigger", NS))
        self.assertEqual(self.task("2026-12-08T14:00", "daily").find(".//t:DaysInterval", NS).text, "1")
        self.assertEqual(self.task("2026-12-08T14:00", "biweekly").find(".//t:WeeksInterval", NS).text, "2")


class PackagedProgramTests(unittest.TestCase):
    """The installed exe starts itself (not python) and notices when its Task Scheduler entries are stale."""

    @staticmethod
    def meeting():
        return Meeting("weekly-sync-abc123", "Weekly sync", "https://zoom.us/j/123456789", "2026-12-07T10:00", "weekly")

    @staticmethod
    def schtasks(returncode=0, stdout=""):
        return mock.patch.object(scheduler, "_schtasks",
                                 return_value=mock.Mock(returncode=returncode, stdout=stdout, stderr=""))

    def test_tasks_start_the_windowed_exe_even_when_run_from_the_console_exe(self):
        with tempfile.TemporaryDirectory() as folder:
            gui, cli = Path(folder, "SmartRecord.exe"), Path(folder, "SmartRecord-cli.exe")
            gui.touch()
            cli.touch()
            with mock.patch.object(config, "FROZEN", True), mock.patch.object(config, "PROGRAM_DIR", Path(folder)), \
                    mock.patch.object(sys, "executable", str(cli)):
                self.assertEqual(scheduler.program_command(), (str(gui), []))
                self.assertEqual(scheduler.command_line("join", "x"), [str(gui), "join", "x"])
                root = ET.fromstring(scheduler.build_task_xml(self.meeting(), 2).split("?>", 1)[1])
        self.assertEqual(root.find(".//t:Command", NS).text, str(gui))
        self.assertEqual(root.find(".//t:Arguments", NS).text, "join weekly-sync-abc123")
        self.assertEqual(root.find(".//t:WorkingDirectory", NS).text, folder)

    def test_from_the_sources_tasks_run_python_with_the_module(self):
        with mock.patch.object(config, "FROZEN", False):
            command = scheduler.command_line("join", "x")
        self.assertEqual(command[1:], ["-m", "smartrecord", "join", "x"])

    def test_installed_ids_lists_only_smartrecord_tasks(self):
        listing = ('"\\SmartRecord\\weekly-sync-abc123","2026-12-08 09:58:00","Ready"\n'
                   '"\\Microsoft\\Windows\\Defrag\\ScheduledDefrag","N/A","Ready"\n'
                   '"\\SmartRecord\\daily-1f2e3d","N/A","Ready"\n')
        with self.schtasks(stdout=listing):
            self.assertEqual(scheduler.installed_ids(), ["daily-1f2e3d", "weekly-sync-abc123"])

    def test_needs_install_when_task_is_missing_or_starts_another_program(self):
        def registered(command):
            return f"<Task><Actions><Exec><Command>{command}</Command></Exec></Actions></Task>"

        program = r"C:\Apps\A&B\SmartRecord.exe"  # & must survive the XML escaping
        with mock.patch.object(scheduler, "program_command", return_value=(program, [])):
            with self.schtasks(returncode=1):
                self.assertTrue(scheduler.needs_install(self.meeting()))
            with self.schtasks(stdout=registered(r"C:\Apps\A&amp;B\SmartRecord.exe")):
                self.assertFalse(scheduler.needs_install(self.meeting()))
            with self.schtasks(stdout=registered(r"c:\apps\a&amp;b\smartrecord.EXE")):  # Windows paths ignore case
                self.assertFalse(scheduler.needs_install(self.meeting()))
            with self.schtasks(stdout=registered(r"C:\Old place\SmartRecord.exe")):
                self.assertTrue(scheduler.needs_install(self.meeting()))

    def test_uninstall_leaves_the_tasks_of_another_copy_alone(self):
        class FakeTaskScheduler:
            """Just enough of schtasks: `tasks` maps a task name to the program it starts."""

            def __init__(self, tasks):
                self.tasks, self.deleted = dict(tasks), []

            def __call__(self, *args):
                name = args[args.index("/TN") + 1] if "/TN" in args else None
                if args[0] == "/Query" and "/XML" in args:
                    if name not in self.tasks:
                        return mock.Mock(returncode=1, stdout="", stderr="")
                    xml = f"<Task><Exec><Command>{self.tasks[name]}</Command></Exec></Task>"
                    return mock.Mock(returncode=0, stdout=xml)
                if args[0] == "/Query":  # the CSV list of every task
                    return mock.Mock(returncode=0, stdout="".join(f'"{n}","N/A","Ready"\n' for n in self.tasks))
                self.deleted.append(name)  # /Delete
                self.tasks.pop(name, None)
                return mock.Mock(returncode=0, stdout="")

        mine, sources = r"C:\Apps\SmartRecord\SmartRecord.exe", r"C:\Project\.venv\Scripts\pythonw.exe"
        fake = FakeTaskScheduler({"\\SmartRecord\\installed-1": mine, "\\SmartRecord\\from-sources-1": sources})
        with mock.patch.object(scheduler, "_schtasks", fake), \
                mock.patch.object(scheduler, "program_command", return_value=(mine, [])):
            self.assertEqual(scheduler.uninstall_all(), ["installed-1"])
        self.assertEqual(list(fake.tasks), ["\\SmartRecord\\from-sources-1"])  # the sources' meeting survives
        self.assertNotIn("\\SmartRecord", fake.deleted)  # and so does the folder that holds it

        fake = FakeTaskScheduler({"\\SmartRecord\\installed-1": mine})  # nothing else left: the folder goes too
        with mock.patch.object(scheduler, "_schtasks", fake), \
                mock.patch.object(scheduler, "program_command", return_value=(mine, [])):
            scheduler.uninstall_all()
        self.assertEqual(fake.deleted, ["\\SmartRecord\\installed-1", "\\SmartRecord"])


class SilenceIntervalTests(unittest.TestCase):
    """"Stop after N minutes without sound": typed in the window, kept per meeting, used when it runs."""

    @staticmethod
    def meeting(minutes=None):
        return Meeting("sync-abc123", "Sync", "https://zoom.us/j/123456789", "2026-12-08T10:00", "once", minutes)

    def test_minutes_typed_by_a_person(self):
        self.assertEqual(config.parse_minutes("5"), 5.0)
        self.assertEqual(config.parse_minutes(" 0,5 "), 0.5)  # decimal comma (French keyboards)
        for wrong in ("", "abc", "0.4", "-3", "181", "nan", "inf"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                config.parse_minutes(wrong)

    def test_a_meeting_replaces_the_general_value_only_when_it_has_its_own(self):
        self.assertIs(config.for_meeting(CFG, self.meeting()), CFG)
        own = config.for_meeting(CFG, self.meeting(1.0))
        self.assertEqual(own["split_after_silence_minutes"], 1.0)
        self.assertEqual(CFG["split_after_silence_minutes"], 5)  # the general settings are not modified

    def test_the_list_file_keeps_the_value_and_reads_older_or_newer_files(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, "meeting-list.json")
            path.write_text(  # "old" was saved before this setting existed; "new" by a later version
                '{"computers": ["PC-A"], "meetings": ['
                '{"id": "old", "title": "T", "link": "l", "start": "2026-12-08T10:00"},'
                '{"id": "new", "title": "T", "link": "l", "start": "2026-12-08T10:00", "repeat": "daily",'
                ' "split_after_silence_minutes": 2.5, "something_from_the_future": true}]}', encoding="utf-8")
            listing = config.read_list(path)
            old, new = listing.get("old"), listing.get("new")
            self.assertEqual((old.split_after_silence_minutes, old.repeat), (None, "once"))
            self.assertEqual((new.split_after_silence_minutes, new.repeat), (2.5, "daily"))
            config.update_list(path, lambda current: setattr(current.get("old"), "title", "Changed"))
            again = config.read_list(path)
            self.assertEqual(again.get("new").split_after_silence_minutes, 2.5)  # kept by the save
            self.assertEqual(again.get("old").title, "Changed")

    def test_add_meeting_stores_the_value(self):
        with tempfile.TemporaryDirectory() as root, \
                mock.patch.object(scheduler, "install"), \
                mock.patch.object(config, "LOCAL_FILE", Path(root, "local.json")), \
                mock.patch.object(config, "computer_name", return_value="PC-A"):
            path = Path(root, "meeting-list.json")
            cfg = {**CFG, "meeting_file": str(path)}
            meeting = scheduler.add_meeting("https://zoom.us/j/123456789", "Talk", datetime(2099, 1, 1, 10, 0),
                                            "once", "", cfg, 2.0)
            default = scheduler.add_meeting("https://zoom.us/j/123456789", "Talk", datetime(2099, 1, 1, 10, 0),
                                            "once", "", cfg)
            stored = config.read_list(path)
        self.assertEqual(stored.get(meeting.id).split_after_silence_minutes, 2.0)
        self.assertIsNone(stored.get(default.id).split_after_silence_minutes)

    def test_the_session_waits_at_least_as_long_as_the_stop_interval(self):
        from smartrecord.session import silence_limits

        self.assertEqual(silence_limits(CFG), (300, 1800))
        self.assertEqual(silence_limits({**CFG, "split_after_silence_minutes": 1}), (60, 1800))
        self.assertEqual(silence_limits({**CFG, "split_after_silence_minutes": 45}), (2700, 2700))

    def test_commands_hand_the_value_to_the_session(self):
        from types import SimpleNamespace

        from smartrecord import cli

        def started_with(command, args, meeting=None):
            with mock.patch("smartrecord.session.Session") as session, mock.patch.object(cli, "setup_logging"), \
                    mock.patch.object(config, "find_for_join", return_value=(meeting, "")), \
                    mock.patch("smartrecord.alert.play"):  # tests do not play the beeps
                command(SimpleNamespace(**args), dict(CFG))
            return session.call_args.args[0]["split_after_silence_minutes"]

        self.assertEqual(started_with(cli.cmd_join, {"id": "x"}, self.meeting(1.0)), 1.0)
        self.assertEqual(started_with(cli.cmd_join, {"id": "x"}, self.meeting()), 5)
        record = {"link": "https://www.youtube.com/watch?v=x", "title": "", "app": None}
        self.assertEqual(started_with(cli.cmd_record, {**record, "silence": 2.0}), 2.0)
        self.assertEqual(started_with(cli.cmd_record, {**record, "silence": None}), 5)

    def test_the_command_line_checks_the_value(self):
        from smartrecord import cli

        self.assertEqual(cli.build_parser().parse_args(["record", "x", "--silence", "1,5"]).silence, 1.5)
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(["add", "x", "--at", "14:00", "--silence", "0"])


class SilenceEndsSessionTests(unittest.TestCase):
    """"Stop after N minutes without sound": the file is saved and the session ends, without waiting for sound."""

    @staticmethod
    def run_session(segments, minutes=1.0, target=None, open_window=None, settings=None):
        """Runs a whole session on a fake clock. `segments` lists (seconds, sound level) in order, then silence.
        `open_window` replaces browser.open_window, for a meeting that opens in a browser window of its own.
        `settings` are added to the session's settings (config.json)."""
        from types import SimpleNamespace

        from smartrecord import session as session_module

        clock = SimpleNamespace(now=0.0)  # seconds since the session started

        def level_at(t):
            start = 0.0
            for seconds, level in segments:
                if t < start + seconds:
                    return level
                start += seconds
            return 0.0

        listened_to = []  # the apps the session asked the meter about (None = any app)

        class FakeMeter:
            def level(self, apps):  # (peak, device index, whether the app was found)
                listened_to.append(apps)
                return level_at(clock.now), 0, True

            def device_id(self, index):
                return None

        recordings = []

        class FakeRecording:
            def __init__(self, ffmpeg, output, cfg, device_id=None):
                self.output, self.stopped_at = output, None
                recordings.append(self)

            def start(self):
                pass

            def video_running(self):
                return True

            def stop(self, keep_until=None):
                self.stopped_at = clock.now
                return self.output  # never written to disk: the session only counts the files it keeps

        def sleep(seconds):
            clock.now += seconds

        fake_time = SimpleNamespace(monotonic=lambda: clock.now, time=lambda: 1e6 + clock.now, sleep=sleep)
        cfg = {**CFG, "split_after_silence_minutes": minutes, "max_hours": 1, "leave_meeting_when_done": True,
               **(settings or {})}
        close_apps, open_uri, open_window = mock.Mock(), mock.Mock(), open_window or mock.Mock()
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(session_module.browser, "open_window", open_window), \
                mock.patch.object(session_module, "time", fake_time), \
                mock.patch.object(session_module, "SessionMeter", FakeMeter), \
                mock.patch.object(session_module, "Recording", FakeRecording), \
                mock.patch.object(session_module, "find_ffmpeg", return_value="ffmpeg"), \
                mock.patch.object(config, "recordings_dir", return_value=Path(folder)), \
                mock.patch.object(session_module.Session, "_status"), \
                mock.patch.object(session_module.links, "resolve", return_value=target), \
                mock.patch.object(session_module.winutil, "open_uri", open_uri), \
                mock.patch.object(session_module.winutil, "window_exists", return_value=False), \
                mock.patch.object(session_module.winutil, "close_apps", close_apps):
            session = session_module.Session(cfg, "Sync", "https://zoom.us/j/123456789" if target else None)
            lock = mock.Mock()
            lock.stop_requested.return_value = False
            code = session._run(lock)
        return SimpleNamespace(code=code, recordings=recordings, saved=session.saved, ended_at=clock.now,
                               close_apps=close_apps, open_uri=open_uri, open_window=open_window,
                               listened_to=listened_to)

    @staticmethod
    def zoom():
        from types import SimpleNamespace

        return SimpleNamespace(note="", platform="zoom", uri="zoommtg://zoom.us/join?confno=123456789",
                               apps={"zoom.exe"}, close_apps=["zoom.exe"], meeting_window_class="ZPContentViewWndClass",
                               browser="")

    def test_the_session_ends_when_the_silence_limit_passes(self):
        # 10 s of talk, one minute of silence, then talk again: that talk is not recorded
        result = self.run_session([(10, 0.5), (70, 0.0), (10, 0.5)])
        self.assertEqual(result.code, 0)
        self.assertEqual(len(result.recordings), 1)  # no "part 2"
        self.assertEqual(result.saved, [result.recordings[0].output])
        self.assertAlmostEqual(result.recordings[0].stopped_at, 70, delta=1)
        self.assertAlmostEqual(result.ended_at, 70, delta=1)  # it did not wait for the talk after the silence

    def test_a_file_too_short_to_keep_does_not_end_the_session(self):
        # a 1 s chime, a minute of silence (its file is deleted), the real talk, then the silence limit
        result = self.run_session([(1, 0.5), (61, 0.0), (10, 0.5), (61, 0.0)])
        self.assertEqual(result.code, 0)
        self.assertEqual(len(result.recordings), 2)
        self.assertEqual(result.saved, [result.recordings[1].output])  # only the real talk is kept
        self.assertAlmostEqual(result.ended_at, 132, delta=3)

    def test_the_meeting_is_not_left_when_the_silence_limit_ends_the_session(self):
        result = self.run_session([(10, 0.5), (70, 0.0)], target=self.zoom())
        self.assertEqual(result.code, 0)
        result.close_apps.assert_not_called()  # a pause can be in the middle of the meeting: you stay in it

    def test_without_a_saved_file_the_long_silence_still_leaves_the_meeting(self):
        result = self.run_session([(1, 0.5)], target=self.zoom())  # only a chime: nothing is kept
        self.assertEqual(result.code, 1)
        result.close_apps.assert_called_once_with(["zoom.exe"])

    def test_a_session_without_a_link_opens_nothing_and_listens_to_every_app(self):
        # "Join & record now" with no link: the conference is already open, in the user's own browser or app
        for setting in ("default", "chrome", "inapp"):
            with self.subTest(meeting_browser=setting):
                result = self.run_session([(10, 0.5), (70, 0.0)], settings={"meeting_browser": setting})
                self.assertEqual(result.code, 0)  # recorded and saved
                self.assertEqual(len(result.saved), 1)
                result.open_uri.assert_not_called()
                result.open_window.assert_not_called()
                self.assertEqual(set(result.listened_to), {None})  # every app, not those of a browser setting


class UploadWhenDoneTests(unittest.TestCase):
    """The "Upload to YouTube when the recording is saved" box: the session uploads what it saved."""

    def run_session(self, upload):
        from smartrecord import session, youtube

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name, "Weekly.mp4")
        path.write_bytes(b"video")
        s = session.Session({}, "Weekly", upload=upload)
        s.saved = [path]
        token = mock.Mock(connected=True, channel_title="Channel", channel_id="UC1")
        with mock.patch.object(youtube, "load_token", return_value=token), \
                mock.patch.object(youtube, "upload", return_value={"id": "abc"}) as upload_call, \
                mock.patch.object(config, "load_config", return_value={}):
            s._upload_when_done()
        return upload_call

    def test_the_saved_recording_is_uploaded_when_the_box_is_checked(self):
        self.assertEqual(self.run_session(upload=True).call_count, 1)

    def test_nothing_is_uploaded_when_the_box_is_not_checked(self):
        self.assertEqual(self.run_session(upload=False).call_count, 0)


class JoinAndRecordNowTests(unittest.TestCase):
    """The "Join & record now" button; with the Link field empty it records the conference that is already open."""

    @staticmethod
    def press(link, title="", silence=5.0, default_silence=5.0, upload=True):
        """Presses the button with these form values; returns what it started and what it showed."""
        from types import SimpleNamespace

        from smartrecord import gui

        def in_background(job, then=None, on_error=None):
            job()
            if then is not None:
                then(None)

        window = SimpleNamespace(
            link_var=mock.Mock(**{"get.return_value": f"  {link}  "}),  # spaces around the link are not part of it
            title_var=mock.Mock(**{"get.return_value": title}), _silence_minutes=lambda: silence,
            _default_silence=lambda: default_silence, cfg={}, in_background=in_background,
            _news=mock.Mock(), refresh=mock.Mock(),
            _warn_about=mock.Mock(), status_var=mock.Mock(), iconify=mock.Mock(),
            upload_var=mock.Mock(**{"get.return_value": upload}))
        window._after_adhoc = lambda meeting: gui.App._after_adhoc(window, meeting)
        with mock.patch.object(gui, "launch") as launch, \
                mock.patch.object(gui.scheduler, "add_adhoc") as add_adhoc, \
                mock.patch.object(gui.messagebox, "showwarning") as warned:
            gui.App.record_link_now(window)
        return SimpleNamespace(launch=launch, warned=warned, window=window, add_adhoc=add_adhoc)

    def test_a_link_is_joined_and_recorded(self):
        result = self.press("https://zoom.us/j/123456789", "Weekly")
        meeting = result.add_adhoc.call_args.args[0]
        result.launch.assert_called_once_with("record", "https://zoom.us/j/123456789", "--title", "Weekly",
                                              "--silence", "5", "--meeting-id", meeting.id, "--upload")
        result.add_adhoc.assert_called_once_with(meeting, {})  # its row: the recording can be uploaded from it
        result.window._warn_about.assert_called_once_with("https://zoom.us/j/123456789")
        result.window.iconify.assert_not_called()  # the meeting opens in front of this window by itself
        result.window.refresh.assert_called_once_with()

    def test_a_link_without_a_title_is_called_meeting(self):
        self.assertEqual(self.press("https://zoom.us/j/123456789").launch.call_args.args[3], "Meeting")

    def test_without_a_link_the_open_conference_is_recorded(self):
        result = self.press("", silence=2.5)
        meeting = result.add_adhoc.call_args.args[0]
        result.launch.assert_called_once_with("record", "--title", "Recording", "--silence", "2.5",
                                              "--meeting-id", meeting.id, "--upload")
        result.warned.assert_not_called()  # nothing asks for a link or blocks
        result.window._warn_about.assert_not_called()  # there is no link to check
        result.window.iconify.assert_called_once_with()  # out of the way: the video shows the screen

    def test_without_a_link_the_title_typed_is_kept(self):
        self.assertEqual(self.press("", "Board call").launch.call_args.args[2], "Board call")

    def test_a_wrong_stop_value_still_starts_nothing(self):
        result = self.press("", silence=None)  # _silence_minutes already told the user what is wrong
        result.launch.assert_not_called()
        result.window.iconify.assert_not_called()

    def test_the_command_started_is_one_the_program_understands(self):
        from smartrecord import cli

        for link in ("", "https://zoom.us/j/123456789"):
            parsed = cli.build_parser().parse_args(list(self.press(link, "x").launch.call_args.args))
            self.assertEqual((parsed.command, parsed.link, parsed.title, parsed.silence),
                             ("record", link or None, "x", 5.0))


class RemoveSelectedTests(unittest.TestCase):
    """Removing an uploaded line also offers to delete the recording file that is no longer needed here."""

    def press(self, uploaded="https://youtu.be/abc", answers=(True, True)):
        from types import SimpleNamespace

        from smartrecord import gui

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name, "2026-12-08 14-02 Weekly sync.mp4")
        path.write_bytes(b"video")
        meeting = Meeting("m-1", "Weekly sync", "", "2026-12-08T14:00", "once", youtube_url=uploaded)
        entry = SimpleNamespace(path=str(path), youtube_url=uploaded, exists=lambda: True)

        def in_background(job, then=None, on_error=None):
            result = job()
            if then is not None:
                then(result)

        window = SimpleNamespace(
            _selected=lambda: meeting, _recordings={meeting.id: entry}, cfg={}, refresh=mock.Mock(),
            _show_error=mock.Mock(), in_background=in_background)
        window._remove = lambda chosen, file: gui.App._remove(window, chosen, file)
        window._after_remove = lambda problem: gui.App._after_remove(window, problem)
        with mock.patch.object(gui.scheduler, "remove_meeting") as remove, \
                mock.patch.object(gui.messagebox, "askyesno", side_effect=answers) as ask, \
                mock.patch.object(gui.messagebox, "showwarning") as warned:
            gui.App.remove_selected(window)
        return SimpleNamespace(ask=ask, remove=remove, warned=warned, path=path, window=window)

    def test_an_uploaded_line_offers_to_delete_the_file_and_does_it(self):
        result = self.press()
        self.assertEqual(result.ask.call_count, 2)
        self.assertIn(result.path.name, result.ask.call_args.args[1])  # the second question names the file
        self.assertFalse(result.path.exists())
        result.remove.assert_called_once_with("m-1", {})
        result.window.refresh.assert_called_once_with()

    def test_a_line_that_was_not_uploaded_keeps_its_file_without_asking(self):
        result = self.press(uploaded="")
        self.assertEqual(result.ask.call_count, 1)
        self.assertTrue(result.path.exists())

    def test_declining_the_deletion_keeps_the_file(self):
        result = self.press(answers=(True, False))
        self.assertEqual(result.ask.call_count, 2)
        self.assertTrue(result.path.exists())


class WhenDoneTests(unittest.TestCase):
    """What the computer does once a recording is saved: the choice of the window's box, kept in a file."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(mock.patch.object(config, "WHEN_DONE_FILE", Path(folder.name, "when_done.json")))

    def test_the_choice_is_read_from_the_file_and_is_nothing_when_missing_or_wrong(self):
        self.assertEqual(config.read_when_done(), "nothing")  # no file yet
        config.write_when_done("sleep")
        self.assertEqual(config.read_when_done(), "sleep")
        for text in ("this is not json", '{"when_done": "format c:"}', "[1, 2]"):
            config.WHEN_DONE_FILE.write_text(text, encoding="utf-8")
            self.assertEqual(config.read_when_done(), "nothing", text)

    def test_a_saved_recording_does_what_the_file_says_once_and_then_clears_it(self):
        from smartrecord import winutil
        from smartrecord.session import Session

        config.write_when_done("hibernate")
        session = Session(CFG, "Sync")
        session.saved = [Path("Sync.mp4")]
        with mock.patch.object(winutil, "power_off") as power_off:
            session._power_off_when_done()
            session._power_off_when_done()  # the first one cleared the choice: nothing more happens
        power_off.assert_called_once_with("hibernate")
        self.assertEqual(config.read_when_done(), "nothing")

    def test_without_a_saved_recording_the_choice_waits_for_the_next_one(self):
        from smartrecord import winutil
        from smartrecord.session import Session

        config.write_when_done("sleep")
        with mock.patch.object(winutil, "power_off") as power_off:
            Session(CFG, "Sync")._power_off_when_done()  # nothing was saved
        power_off.assert_not_called()
        self.assertEqual(config.read_when_done(), "sleep")

    def test_a_choice_that_cannot_be_cleared_does_nothing(self):
        from smartrecord import winutil
        from smartrecord.session import Session

        config.write_when_done("shut down")
        session = Session(CFG, "Sync")
        session.saved = [Path("Sync.mp4")]
        with mock.patch.object(config, "write_when_done", side_effect=OSError("disk full")), \
                mock.patch.object(winutil, "power_off") as power_off:
            session._power_off_when_done()
        power_off.assert_not_called()  # otherwise every later recording would do it again

    def test_power_off_does_nothing_unless_it_is_a_power_action(self):
        from smartrecord import winutil

        with mock.patch.object(winutil.subprocess, "run") as run:
            for action in ("nothing", "", "format c:"):
                winutil.power_off(action)
        run.assert_not_called()


class FakeIcon:
    """Records what a session does to its notification-area icon."""

    def __init__(self):
        self.calls = []

    def show(self, kind, since=None):
        self.calls.append(kind)

    def close(self):
        self.calls.append("closed")


class TrayIconTests(unittest.TestCase):
    """The icon next to the clock: what it says, how it looks, what a double click does, and that it can
    never get in the way of a recording."""

    def test_the_hint_says_what_is_happening(self):
        recording = tray.tooltip(tray.RECORDING, "Weekly sync", since=1000, now=1000 + 12 * 60 + 5)
        self.assertIn("recording in progress", recording)
        self.assertIn("Weekly sync - 12 min", recording)
        self.assertIn("Double-click", recording)
        self.assertIn("waiting for sound", tray.tooltip(tray.WAITING, "Weekly sync", 0, 0))
        self.assertIn("saving", tray.tooltip(tray.SAVING, "Weekly sync", 0, 0))

    def test_the_time_recorded_so_far(self):
        for seconds, expected in ((-3, "under 1 min"), (5, "under 1 min"), (60, "1 min"), (3599, "59 min"),
                                  (3600, "1 h 00 min"), (5400, "1 h 30 min")):
            with self.subTest(seconds=seconds):
                self.assertIn(f"T - {expected}", tray.tooltip(tray.RECORDING, "T", 0, seconds))

    def test_the_hint_always_fits_what_windows_displays(self):
        for kind in (tray.WAITING, tray.RECORDING, tray.SAVING):
            with self.subTest(kind=kind):
                text = tray.tooltip(kind, "A very long meeting title " * 12, 0, 10 ** 6)
                self.assertLessEqual(len(text), 127)
                self.assertIn("…", text)  # the title is shortened, not the rest

    def test_icons_have_the_right_size_and_transparent_corners(self):
        for size in (16, 20, 24, 32):
            for kind in (tray.WAITING, tray.RECORDING, tray.IDLE):
                with self.subTest(size=size, kind=kind):
                    pixels = tray.render(kind, size)
                    self.assertEqual(len(pixels), size * size * 4)
                    self.assertEqual(pixels[3], 0)  # top left corner: transparent
                    centre = (size // 2 * size + size // 2) * 4
                    blue, green, red, alpha = pixels[centre:centre + 4]
                    self.assertEqual(alpha, 255)
                    if kind == tray.RECORDING:  # a red dot...
                        self.assertTrue(red > 200 and green < 80 and blue < 80)
                    elif kind == tray.IDLE:  # ...a green one (nothing is recorded)...
                        self.assertTrue(green > 180 and red < 80 and blue < 140)
                    else:  # ...or a hollow ring: the dark background in the middle
                        self.assertLess(max(red, green, blue), 60)

    def test_the_icon_file_is_the_green_icon(self):
        """smartrecord.ico (Explorer, the Start menu, the installer, the window when idle) is the idle icon, as drawn
        by tray.render: when the drawing or its colours change, packaging/make_icon.py makes the file again."""
        import struct

        data = Path(tray.__file__).with_name("smartrecord.ico").read_bytes()
        count = struct.unpack_from("<H", data, 4)[0]
        self.assertEqual(count, 7)  # 16, 24, 32, 48, 64, 128 and 256 pixels
        for index in range(count):
            width, _height, _colours, _reserved, _planes, _bits, length, offset = struct.unpack_from(
                "<BBBBHHII", data, 6 + 16 * index)
            size, image = width or 256, data[offset:offset + length]
            with self.subTest(size=size):
                if size == 256:  # a PNG
                    self.assertEqual(image[:8], b"\x89PNG\r\n\x1a\n")
                    self.assertEqual(struct.unpack_from(">II", image, 16), (256, 256))
                    continue
                pixels, stride = tray.render(tray.IDLE, size), size * 4
                rows = [pixels[start:start + stride] for start in range(0, len(pixels), stride)]
                self.assertEqual(image[40:40 + len(pixels)], b"".join(reversed(rows)),  # a bitmap is bottom-up
                                 "smartrecord.ico is out of date: run python packaging/make_icon.py")

    def test_the_structure_given_to_windows_has_the_documented_size(self):
        import ctypes

        self.assertEqual(ctypes.sizeof(tray.NOTIFYICONDATAW), 976 if ctypes.sizeof(ctypes.c_void_p) == 8 else 956)

    def test_the_window_is_found_by_its_title(self):
        from smartrecord import __version__

        self.assertTrue(tray.WINDOW_TITLE.fullmatch(f"SmartRecord {__version__}"))  # what the window is called
        self.assertTrue(tray.WINDOW_TITLE.fullmatch("SmartRecord 0.9.12"))  # a window left open by another version
        for other in ("SmartRecord", "SmartRecord - setup check", "My SmartRecord 1.2.0", "SmartRecord 1.2.0 (copy)"):
            with self.subTest(title=other):
                self.assertIsNone(tray.WINDOW_TITLE.fullmatch(other))

    def test_double_click_opens_the_window_once(self):
        opening = mock.Mock()
        opening.poll.return_value = None  # still running
        with mock.patch.object(tray, "find_window", return_value=None), mock.patch.object(tray, "_u32"), \
                mock.patch.object(tray, "_window_process", None), \
                mock.patch.object(scheduler, "launch", return_value=opening) as launch:
            tray.open_window()
            tray.open_window()  # a second double click while the window is still opening
            launch.assert_called_once_with()  # no arguments: the window
            opening.poll.return_value = 0  # closed since
            tray.open_window()
            self.assertEqual(launch.call_count, 2)

    def test_double_click_brings_an_open_window_to_the_front(self):
        with mock.patch.object(tray, "find_window", return_value=1234), mock.patch.object(tray, "_u32") as user32, \
                mock.patch.object(scheduler, "launch") as launch:
            user32.IsIconic.return_value = True  # minimised
            tray.open_window()
        launch.assert_not_called()
        user32.ShowWindow.assert_called_once_with(1234, tray.SW_RESTORE)
        user32.SetForegroundWindow.assert_called_once_with(1234)

    def test_the_window_is_started_detached_from_the_session(self):
        # It must outlive the recording session that opened it (the user may keep it open afterwards).
        with mock.patch.object(scheduler.subprocess, "Popen") as popen:
            scheduler.launch()
        command = popen.call_args.args[0]
        self.assertEqual(command, scheduler.command_line())
        self.assertNotIn("join", command)  # no command: the window
        flags = popen.call_args.kwargs["creationflags"]
        self.assertTrue(flags & scheduler.subprocess.DETACHED_PROCESS)
        self.assertTrue(flags & scheduler.subprocess.CREATE_NEW_PROCESS_GROUP)

    def test_a_broken_icon_never_stops_the_session(self):
        with mock.patch.object(tray.TrayIcon, "start", side_effect=OSError("no taskbar")), \
                self.assertLogs("smartrecord.tray", "WARNING"):  # the reason is logged, nothing else happens
            self.assertIs(tray.start("Sync"), tray.NO_ICON)
        with mock.patch.object(tray.TrayIcon, "start", return_value=False), \
                self.assertLogs("smartrecord.tray", "WARNING"):  # did not come up in time
            self.assertIs(tray.start("Sync"), tray.NO_ICON)
        self.assertIs(tray.start("Sync", enabled=False), tray.NO_ICON)  # the tray_icon setting
        tray.NO_ICON.show(tray.RECORDING)  # the stand-in accepts everything
        tray.NO_ICON.close()

    def test_status_changes_reach_the_icon(self):
        from smartrecord.session import Session

        session = Session(CFG, "Sync")
        session.icon = FakeIcon()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "LOG_DIR", Path(folder)), \
                mock.patch.object(config, "STATUS_FILE", Path(folder, "status.json")):
            for state in ("waiting", "recording", "saving", "in meeting, waiting for sound", "finished"):
                session._status(state)
        self.assertEqual(session.icon.calls, [tray.WAITING, tray.RECORDING, tray.SAVING, tray.WAITING])

    def test_the_icon_is_removed_even_when_the_session_fails(self):
        from smartrecord import session as session_module

        for setting in (True, False):
            icon = FakeIcon()
            with self.subTest(tray_icon=setting), \
                    mock.patch.object(session_module.winutil, "SessionLock") as lock, \
                    mock.patch.object(session_module.winutil, "keep_awake"), \
                    mock.patch.object(session_module.tray, "start", return_value=icon) as start, \
                    mock.patch.object(session_module.activity, "start",  # the real one writes into the meeting list
                                      return_value=session_module.activity.NO_REPORT), \
                    mock.patch.object(session_module.Session, "_run", side_effect=RuntimeError("boom")), \
                    mock.patch.object(session_module.Session, "_status"):
                lock.return_value.acquire.return_value = True
                with self.assertRaises(RuntimeError):
                    session_module.Session({**CFG, "tray_icon": setting}, "Sync").run()
            start.assert_called_once_with("Sync", setting)
            self.assertEqual(icon.calls, ["closed"])
            lock.return_value.release.assert_called_once()


class WindowIconTests(unittest.TestCase):
    """The SmartRecord window wears the colours of the icon next to the clock: green when nothing is recorded, amber
    while a session waits for sound or saves, red while it records."""

    @staticmethod
    def poll(running, state=None):
        """The icon the window asks for after one look at the session (running or not, its status file says `state`)."""
        import json
        import time
        from types import SimpleNamespace

        from smartrecord import gui

        window = SimpleNamespace(_follow_when_done_file=mock.Mock(), _follow_upload_status=mock.Mock(), _session_was_running=False,
                                 status_var=mock.Mock(), stop_button=mock.Mock(),
                                 _show_icon=mock.Mock(), after=mock.Mock(), _poll_status=mock.Mock(),
                                 meetings={}, list_problem="", me="PC")
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(config, "STATUS_FILE", Path(folder, "status.json")), \
                mock.patch.object(gui.winutil, "session_running", return_value=running):
            if state is not None:
                config.STATUS_FILE.write_text(json.dumps({"state": state, "title": "Sync", "since": time.time()}),
                                              encoding="utf-8")
            gui.App._poll_status(window)
        window._show_icon.assert_called_once()
        window.after.assert_called_once()  # the window keeps looking
        return window._show_icon.call_args.args[0]

    def test_green_when_no_session_runs(self):
        self.assertEqual(self.poll(running=False), tray.IDLE)
        self.assertEqual(self.poll(running=False, state="recording"), tray.IDLE)  # left by a session that was killed

    def test_amber_while_a_session_waits_or_saves_and_red_while_it_records(self):
        for state, kind in (("waiting", tray.WAITING), ("in meeting, waiting for sound", tray.WAITING),
                            ("recording", tray.RECORDING), ("saving", tray.SAVING)):
            with self.subTest(state=state):
                self.assertEqual(self.poll(running=True, state=state), kind)

    def test_green_again_when_the_session_is_closing_down(self):
        self.assertEqual(self.poll(running=True, state="finished"), tray.IDLE)  # the icon next to the clock is gone too

    def test_amber_when_a_session_runs_but_has_not_said_anything_yet(self):
        self.assertEqual(self.poll(running=True), tray.WAITING)  # no status file

    def test_the_window_follows_the_table_the_session_uses_for_its_own_icon(self):
        from smartrecord.session import Session

        self.assertIs(Session.ICON_STATES, tray.STATUS_KINDS)

    def test_the_icon_goes_on_the_outer_window(self):
        from types import SimpleNamespace

        from smartrecord import gui

        with mock.patch.object(gui.tray, "set_window_icon") as set_icon:
            gui.App._show_icon(SimpleNamespace(wm_frame=lambda: "0x1f40"), tray.RECORDING)
        set_icon.assert_called_once_with(0x1F40, tray.RECORDING)  # the one with the title bar (keep_on_desktop's)

    def test_a_closing_window_is_not_an_error(self):
        import tkinter
        from types import SimpleNamespace

        from smartrecord import gui

        def gone():
            raise tkinter.TclError("bad window path name")

        gui.App._show_icon(SimpleNamespace(wm_frame=gone), tray.IDLE)  # the poll goes on, or stops with the window

    def test_windows_gets_a_small_and_a_big_icon_of_the_kind_and_keeps_them(self):
        user32 = tray._u32
        hwnd = user32.CreateWindowExW(0, "Static", "SmartRecord icon test", 0, 0, 0, 0, 0, None, None, None, None)
        self.assertTrue(hwnd)  # a window that is never shown: nothing appears on the screen
        self.addCleanup(user32.DestroyWindow, hwnd)

        def icons():
            return tuple(user32.SendMessageW(hwnd, tray.WM_GETICON, which, 0)
                         for which in (tray.ICON_SMALL, tray.ICON_BIG))

        shown = {}
        for kind in (tray.IDLE, tray.WAITING, tray.RECORDING):
            with self.subTest(kind=kind):
                tray.set_window_icon(hwnd, kind)
                shown[kind] = icons()
                self.assertTrue(all(shown[kind]))
                self.assertNotEqual(shown[kind][0], shown[kind][1])  # two sizes
        self.assertEqual(len({handle for pair in shown.values() for handle in pair}), 6)  # three colours
        made = dict(tray._window_icons)
        tray.set_window_icon(hwnd, tray.IDLE)
        tray.set_window_icon(hwnd, tray.IDLE)  # the poll says it every 2 seconds: nothing new is made
        self.assertEqual(tray._window_icons, made)
        self.assertEqual(icons(), shown[tray.IDLE])

    def test_an_icon_that_cannot_be_made_is_not_an_error(self):
        with mock.patch.object(tray, "_make_icon", side_effect=OSError("out of memory")), \
                mock.patch.dict(tray._window_icons, clear=True):
            tray.set_window_icon(0, tray.RECORDING)  # the window keeps the icon it has


class SessionReportsToTheListTests(unittest.TestCase):
    """What a session tells the meeting list about itself, whoever started it (activity.py)."""

    def test_status_changes_reach_the_meeting_list(self):
        from smartrecord.session import Session

        session = Session(CFG, "Sync")
        session.icon, session.report = FakeIcon(), mock.Mock()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "LOG_DIR", Path(folder)), \
                mock.patch.object(config, "STATUS_FILE", Path(folder, "status.json")):
            for state in ("waiting", "recording", "saving", "in meeting, waiting for sound", "finished"):
                session._status(state)
        # the same words as the icon ("finished" is not one of them)
        self.assertEqual([call.args[0] for call in session.report.set.call_args_list],
                         ["waiting", "recording", "saving", "waiting"])

    def test_a_session_has_no_report_until_it_runs(self):
        from smartrecord import activity
        from smartrecord.session import Session

        self.assertIs(Session(CFG, "Sync").report, activity.NO_REPORT)
        activity.NO_REPORT.set("recording")  # the stand-in accepts everything
        activity.NO_REPORT.stop()

    def test_the_line_is_taken_out_when_the_session_ends_before_the_lock_is_released(self):
        from smartrecord import session as session_module

        for failure in (None, RuntimeError("boom")):  # the session ends, or fails
            order, report = [], mock.Mock()
            report.stop.side_effect = lambda: order.append("line taken out")
            with self.subTest(failure=failure), \
                    mock.patch.object(session_module.winutil, "SessionLock") as lock, \
                    mock.patch.object(session_module.winutil, "keep_awake"), \
                    mock.patch.object(session_module.tray, "start", return_value=FakeIcon()), \
                    mock.patch.object(session_module.activity, "start", return_value=report) as start, \
                    mock.patch.object(session_module.Session, "_run", side_effect=failure or [0]), \
                    mock.patch.object(session_module.Session, "_status"):
                lock.return_value.acquire.return_value = True
                lock.return_value.release.side_effect = lambda: order.append("lock released")
                session = session_module.Session(CFG, "Sync")
                if failure:
                    with self.assertRaises(RuntimeError):
                        session.run()
                else:
                    session.run()
                start.assert_called_once_with(CFG, "Sync")
                # the next session writes its own line once it has the lock: the old one must be out by then
                self.assertEqual(order, ["line taken out", "lock released"])

    def test_a_session_that_could_not_get_the_lock_reports_nothing(self):
        from smartrecord import session as session_module

        with mock.patch.object(session_module.winutil, "SessionLock") as lock, \
                mock.patch.object(session_module.activity, "start") as start:
            lock.return_value.acquire.return_value = False
            self.assertEqual(session_module.Session(CFG, "Sync").run(), 2)
        start.assert_not_called()  # it never recorded: the other session's line is not touched


class ConfigTests(unittest.TestCase):
    def test_overrides(self):
        cfg = config.apply_overrides(dict(CFG), ["sound_threshold=0.05", "display_name=Jean"])
        self.assertEqual((cfg["sound_threshold"], cfg["display_name"]), (0.05, "Jean"))
        with self.assertRaises(ValueError):
            config.apply_overrides(dict(CFG), ["no_such_setting=1"])

    def test_file_names_are_safe(self):
        self.assertEqual(config.safe_filename('2026-12-08 14-00 Q&A: "Budget" / 2027?'),
                         "2026-12-08 14-00 Q&A Budget 2027")
        self.assertEqual(config.slug("Réunion d'équipe #3"), "reunion-d-equipe-3")


if __name__ == "__main__":
    unittest.main()
