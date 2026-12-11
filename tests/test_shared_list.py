"""The shared meeting list: one file, each meeting assigned to a computer, orange until that computer has it.

Task Scheduler is replaced by one FakeSchtasks per computer, so these tests never touch the real tasks. Two computers
(PC-A, PC-B) are simulated by switching the computer name, the local schedule file and the fake Task Scheduler.
Run: python -m unittest -v"""
import contextlib
import io
import itertools
import json
import os
import re
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import escape, unescape

from smartrecord import activity, cli, config, recordings, scheduler
from smartrecord.config import Meeting

CFG = dict(config.DEFAULT_CONFIG)
PROGRAM = r"C:\Apps\SmartRecord\SmartRecord.exe"
LINK = "https://zoom.us/j/123456789"
FUTURE = datetime(2099, 1, 1, 10, 0)
NOW = datetime(2026, 12, 8, 14, 5).astimezone()  # a local time


def activity_line(state="recording", began=3, seen=0, title="Weekly sync", now=None):
    """What a computer writes about its session: it got into `state` `began` minutes before `now` and said so `seen`
    minutes before `now` (`now` is the real time unless given)."""
    now = now or datetime.now().astimezone()

    def utc(minutes_ago):
        return (now - timedelta(minutes=minutes_ago)).astimezone(timezone.utc).isoformat(timespec="seconds")

    return config.Activity(state, title, utc(began), utc(seen))


def completed(returncode=0, stdout="", stderr=""):
    return mock.Mock(returncode=returncode, stdout=stdout, stderr=stderr)


class FakeSchtasks:
    """Stands in for schtasks.exe. `tasks` maps each task name to the program it starts."""

    def __init__(self):
        self.tasks: dict[str, str] = {}

    def __call__(self, *args):
        name = args[args.index("/TN") + 1] if "/TN" in args else ""
        if args[0] == "/Create":
            xml = Path(args[args.index("/XML") + 1]).read_text(encoding="utf-16")
            self.tasks[name] = unescape(re.search(r"<Command>(.*?)</Command>", xml, re.S).group(1))
            return completed()
        if args[0] == "/Delete":
            return completed(0 if self.tasks.pop(name, None) is not None else 1)
        if args[0] == "/Query" and "/XML" in args:
            if name not in self.tasks:
                return completed(1)
            return completed(stdout=f"<Task><Exec><Command>{escape(self.tasks[name])}</Command></Exec></Task>")
        if args[0] == "/Query" and "/TN" in args:
            return completed(0 if name in self.tasks else 1)
        return completed(stdout="".join(f'"{task}","N/A","Ready"\n' for task in self.tasks))  # every task, as CSV


class SharedListTests(unittest.TestCase):
    """A meeting list file in a temporary folder, and two computers that use it: PC-A (the one the test runs on) and
    PC-B (reached with `with self.on("PC-B"):`). Each has its own schedule file and Task Scheduler."""

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.path, self.cfg, self.gone = self.where_the_list_is()
        self.schtasks = {name: FakeSchtasks() for name in ("PC-A", "PC-B")}
        self.enterContext(mock.patch.object(scheduler, "program_command", return_value=(PROGRAM, [])))
        self.enterContext(self.on("PC-A"))

    def where_the_list_is(self):
        """The meeting list (what config.list_file gives), the settings that choose it, and settings that choose a place
        that cannot be reached. tests/test_server.py puts the list on a server instead, and replays these tests."""
        path = self.root / "share" / "meeting-list.json"
        path.parent.mkdir()  # the folder exists, so the list can be reached
        return (path, {**CFG, "meeting_file": str(path)},
                {**CFG, "meeting_file": str(self.root / "gone" / "deeper" / "meeting-list.json")})

    @contextlib.contextmanager
    def on(self, name):
        """Runs the code of the `with` block as computer `name`."""
        with mock.patch.object(config, "LOCAL_FILE", self.root / f"local-{name}.json"), \
                mock.patch.object(config, "computer_name", return_value=name), \
                mock.patch.object(scheduler, "_schtasks", self.schtasks[name]):
            yield

    def b_joins_the_list(self):
        """PC-B looks at the list for the first time: it is now one of the computers that use it."""
        with self.on("PC-B"):
            scheduler.refresh(self.cfg)

    def put(self, meeting_id="sync-1", computer="PC-A", received_by="", start="2099-01-01T10:00", **fields):
        """Writes a meeting into the list the way any computer would."""
        meeting = Meeting(meeting_id, "Sync", LINK, start, "once", computer=computer, received_by=received_by, **fields)
        config.update_list(self.path, lambda current: current.meetings.append(meeting))
        return meeting

    def state(self, meeting_id="sync-1"):
        return scheduler.delivery(config.read_list(self.path).get(meeting_id))

    def tasks_of(self, name):
        with self.on(name):
            return scheduler.installed_ids()


class MeetingListTests(SharedListTests):
    def test_a_meeting_for_this_computer_is_scheduled_at_once_and_is_green(self):
        meeting = scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        stored = config.read_list(self.path)
        self.assertEqual((stored.get(meeting.id).computer, stored.get(meeting.id).received_by), ("PC-A", "PC-A"))
        self.assertEqual(stored.computers, ["PC-A"])
        self.assertEqual(self.tasks_of("PC-A"), [meeting.id])
        self.assertEqual(self.state(meeting.id), ("received", "PC-A has it"))
        self.assertIn(meeting.id, config.load_local().copies)

    def test_a_meeting_for_another_computer_is_orange_until_that_computer_has_it(self):
        self.b_joins_the_list()
        meeting = scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "pc-b", self.cfg)  # the case does not matter
        self.assertEqual(config.read_list(self.path).get(meeting.id).computer, "PC-B")
        self.assertEqual(self.state(meeting.id), ("waiting", "Waiting for PC-B"))
        self.assertEqual(self.tasks_of("PC-A"), [])  # not recorded here: it is PC-B's
        with self.on("PC-B"):
            self.assertEqual(scheduler.refresh(self.cfg).new, ["Sync"])  # PC-B looks at the list
        self.assertEqual(self.tasks_of("PC-B"), [meeting.id])
        self.assertEqual(self.state(meeting.id), ("received", "PC-B has it"))  # and the dot turns green

    def test_a_computer_that_does_not_use_the_list_cannot_be_chosen(self):
        with self.assertRaises(ValueError):
            scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "PC-X", self.cfg)
        self.assertEqual(config.read_list(self.path).meetings, [])

    def test_a_meeting_needs_a_link_and_a_time_still_to_come(self):
        with self.assertRaises(ValueError):
            scheduler.add_meeting("   ", "Sync", FUTURE, "once", "", self.cfg)
        with self.assertRaises(ValueError):
            scheduler.add_meeting(LINK, "Sync", datetime(2020, 1, 1, 10, 0), "once", "", self.cfg)
        self.assertEqual(self.tasks_of("PC-A"), [])

    def test_changing_the_computer_turns_the_dot_orange_until_the_new_computer_has_it(self):
        self.b_joins_the_list()
        meeting = scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        scheduler.assign(meeting.id, "PC-B", self.cfg)
        self.assertEqual(self.state(meeting.id), ("waiting", "Waiting for PC-B"))
        self.assertEqual(self.tasks_of("PC-A"), [])  # this computer gave its entry up at once
        with self.on("PC-B"):
            scheduler.refresh(self.cfg)
        self.assertEqual(self.state(meeting.id)[0], "received")
        scheduler.assign(meeting.id, "PC-A", self.cfg)  # and back
        self.assertEqual(self.state(meeting.id), ("received", "PC-A has it"))  # PC-A schedules it at once
        self.assertEqual(self.tasks_of("PC-A"), [meeting.id])
        with self.on("PC-B"):
            self.assertEqual(scheduler.refresh(self.cfg).dropped, ["Sync"])  # PC-B sees it was taken back
        self.assertEqual(self.tasks_of("PC-B"), [])

    def test_a_meeting_cannot_be_given_to_an_unknown_computer_or_when_it_is_over(self):
        meeting = scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        with self.assertRaises(ValueError):
            scheduler.assign(meeting.id, "PC-X", self.cfg)
        with self.assertRaises(ValueError):
            scheduler.assign("no-such-meeting", "PC-A", self.cfg)
        self.assertEqual(self.state(meeting.id)[0], "received")  # nothing changed
        self.put("old-1", start="2020-01-01T10:00")
        with self.assertRaises(ValueError):
            scheduler.assign("old-1", "PC-A", self.cfg)

    def test_removing_a_meeting_takes_it_off_for_every_computer(self):
        self.b_joins_the_list()
        meeting = scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "PC-B", self.cfg)
        with self.on("PC-B"):
            scheduler.refresh(self.cfg)
        self.assertTrue(scheduler.remove_meeting(meeting.id, self.cfg))
        self.assertEqual(config.read_list(self.path).meetings, [])
        self.assertFalse(scheduler.remove_meeting(meeting.id, self.cfg))  # it was already gone
        with self.on("PC-B"):
            self.assertEqual(scheduler.refresh(self.cfg).dropped, ["Sync"])  # PC-B drops its entry at its next look
        self.assertEqual(self.tasks_of("PC-B"), [])

    def test_removing_a_meeting_scheduled_here_removes_the_entry_here_at_once(self):
        meeting = scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        scheduler.remove_meeting(meeting.id, self.cfg)
        self.assertEqual(self.tasks_of("PC-A"), [])
        self.assertEqual(config.load_local().copies, {})

    def test_removing_refuses_when_the_list_cannot_be_reached(self):
        meeting = scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        with self.assertRaises(config.ListError):
            scheduler.remove_meeting(meeting.id, self.gone)
        self.assertIn(meeting.id, config.load_local().copies)  # nothing was changed
        self.assertEqual(self.tasks_of("PC-A"), [meeting.id])

    def test_computers_list_themselves_when_they_look_at_the_list(self):
        self.assertEqual((scheduler.view(self.cfg).meetings, scheduler.view(self.cfg).computers, scheduler.view(self.cfg).problem), ([], [], ""))
        scheduler.refresh(self.cfg)
        self.b_joins_the_list()
        self.assertEqual(scheduler.view(self.cfg).computers, ["PC-A", "PC-B"])

    def test_the_window_falls_back_to_this_computers_meetings_when_the_list_is_unreachable(self):
        meeting = scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        shown = scheduler.view(self.gone)
        self.assertEqual([m.id for m in shown.meetings], [meeting.id])
        self.assertIn("cannot be reached", shown.problem)
        self.assertEqual(shown.state(shown.meetings[0]), ("unknown", ""))  # nothing is known about the others

    def test_a_damaged_list_file_is_reported_and_left_alone(self):
        self.path.write_text("{broken", encoding="utf-8")
        self.assertIn("damaged", scheduler.view(self.cfg).problem)
        with self.assertRaises(config.ListError):
            scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        self.assertIn("damaged", scheduler.refresh(self.cfg).unreachable)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{broken")  # never overwritten
        self.assertEqual(self.tasks_of("PC-A"), [])


class RefreshTests(SharedListTests):
    def test_a_meeting_assigned_to_this_computer_is_scheduled_once_and_reported(self):
        self.put()
        self.assertEqual(self.state()[0], "waiting")
        self.assertEqual(scheduler.refresh(self.cfg).new, ["Sync"])
        self.assertEqual(scheduler.refresh(self.cfg).new, [])  # reported once
        self.assertEqual(self.tasks_of("PC-A"), ["sync-1"])
        self.assertEqual(self.state(), ("received", "PC-A has it"))

    def test_the_every_minute_look_does_not_check_each_windows_entry(self):
        self.put()
        scheduler.refresh(self.cfg)
        self.schtasks["PC-A"].tasks.clear()  # Windows lost it (a cleanup tool, a reinstall)
        self.assertEqual(scheduler.refresh(self.cfg, verify=False).fixed, [])
        self.assertEqual(scheduler.refresh(self.cfg).fixed, ["Sync"])  # opening the window and Refresh do
        self.assertEqual(self.tasks_of("PC-A"), ["sync-1"])

    def test_a_meeting_that_cannot_be_scheduled_stays_orange_with_the_reason(self):
        self.put()
        with mock.patch.object(scheduler, "install", side_effect=scheduler.SchedulerError("Access is denied.")):
            result = scheduler.refresh(self.cfg)
        self.assertEqual(result.problems, ["Sync: Access is denied."])
        self.assertEqual(self.state(), ("waiting", "PC-A could not schedule it: Access is denied."))
        scheduler.refresh(self.cfg)  # the next look succeeds: green, and the reason is gone
        self.assertEqual(self.state(), ("received", "PC-A has it"))
        self.assertEqual(config.read_list(self.path).get("sync-1").problem, "")

    def test_the_list_is_not_written_when_there_is_nothing_to_report(self):
        self.put()
        scheduler.refresh(self.cfg)
        with mock.patch.object(config, "_save_file", wraps=config._save_file) as save:
            scheduler.refresh(self.cfg)
            scheduler.refresh(self.cfg, verify=False)
        save.assert_not_called()

    def test_an_unreachable_list_changes_nothing(self):
        meeting = scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        result = scheduler.refresh(self.gone)
        self.assertTrue(result.unreachable)
        self.assertEqual(result.dropped, [])
        self.assertEqual(self.tasks_of("PC-A"), [meeting.id])
        self.assertIn(meeting.id, config.load_local().copies)

    def test_entries_this_program_did_not_make_are_left_alone(self):
        self.schtasks["PC-A"].tasks[scheduler.task_name("old-1")] = PROGRAM  # left over from an older version
        result = scheduler.refresh(self.cfg)
        self.assertEqual((result.dropped, result.problems), ([], []))
        self.assertEqual(self.tasks_of("PC-A"), ["old-1"])

    def test_a_meeting_that_is_over_is_not_scheduled(self):
        self.put("old-1", start="2020-01-01T10:00")
        result = scheduler.refresh(self.cfg)
        self.assertEqual((result.new, result.problems), ([], []))
        self.assertEqual(self.tasks_of("PC-A"), [])
        self.assertEqual(self.state("old-1")[0], "done")

    def test_a_damaged_schedule_file_stops_everything(self):
        self.put()
        config.LOCAL_FILE.write_text("{not json", encoding="utf-8")
        self.schtasks["PC-A"].tasks[scheduler.task_name("old-1")] = PROGRAM
        result = scheduler.refresh(self.cfg)
        self.assertIn("damaged", result.unreachable)
        self.assertEqual(config.LOCAL_FILE.read_text(encoding="utf-8"), "{not json")  # left as it is
        self.assertEqual(self.tasks_of("PC-A"), ["old-1"])  # and no entry is touched

    def test_a_computer_does_not_report_on_a_meeting_given_away_while_it_was_working(self):
        self.put()
        scheduler.refresh(self.cfg)
        config.update_list(self.path, lambda current: (setattr(current.get("sync-1"), "computer", "PC-B"),
                                                       setattr(current.get("sync-1"), "received_by", "")))
        # PC-A decided on the list as it was before the change: its report must not mark PC-B's meeting as received
        outcomes = {"sync-1": ""}
        config.update_list(self.path, lambda current: scheduler._report("PC-A", outcomes, current))
        self.assertEqual(config.read_list(self.path).get("sync-1").received_by, "")


class AdHocTests(SharedListTests):
    """A recording started with "Join & record now" is in the list at once, so that it can be uploaded afterwards."""

    def test_a_recording_started_now_is_shown_as_done_and_needs_no_windows_entry(self):
        meeting = scheduler.adhoc_meeting(LINK, "Board call", 2.5)
        scheduler.add_adhoc(meeting, self.cfg)
        stored = config.read_list(self.path).get(meeting.id)
        self.assertEqual((stored.title, stored.link, stored.repeat), ("Board call", LINK, "once"))
        self.assertEqual((stored.computer, stored.received_by), ("PC-A", "PC-A"))
        self.assertEqual(stored.split_after_silence_minutes, 2.5)
        self.assertLess(datetime.fromisoformat(stored.start), datetime.now())
        self.assertEqual(self.state(meeting.id), ("done", "Done"))
        self.assertEqual(self.tasks_of("PC-A"), [])
        self.assertEqual(scheduler.refresh(self.cfg).new, [])  # looking at the list does not schedule it
        self.assertEqual(self.tasks_of("PC-A"), [])

    def test_a_recording_without_a_link_is_called_recording(self):
        meeting = scheduler.adhoc_meeting("  ", "")
        self.assertEqual((meeting.title, meeting.link), ("Recording", ""))
        self.assertEqual(meeting.split_after_silence_minutes, None)  # it follows the general setting


class PastRecordingTests(SharedListTests):
    """Videos already in the recordings folder are added to the list as done lines, so that they can be uploaded."""

    def setUp(self):
        super().setUp()
        self.folder = self.root / "recordings"
        self.folder.mkdir()
        self.enterContext(mock.patch.object(recordings, "INDEX_FILE", self.root / "recordings.json"))
        self.enterContext(mock.patch.object(config, "recordings_dir", return_value=self.folder))

    def test_a_past_video_becomes_a_done_line_once_and_its_file_is_offered_for_upload(self):
        file = self.folder / "2026-12-08 14-02 Weekly sync.mp4"
        file.write_bytes(b"video")
        found = recordings.unlisted(self.cfg, config.read_list(self.path).meetings, now=datetime(2026, 12, 9))
        added = scheduler.add_past_recordings(found, self.cfg)
        self.assertEqual(len(added), 1)
        meeting = added[0]
        self.assertEqual((meeting.title, meeting.link, meeting.repeat), ("Weekly sync", "", "once"))
        self.assertEqual(self.state(meeting.id), ("done", "Done"))
        self.assertEqual(self.tasks_of("PC-A"), [])  # it is over: nothing is scheduled with Windows
        entry = recordings.find(meeting, self.cfg)
        self.assertEqual(entry.path if entry else None, str(file))
        self.assertEqual(recordings.unlisted(self.cfg, config.read_list(self.path).meetings,
                                              now=datetime(2026, 12, 9)), [])  # no second line
    def test_several_past_videos_are_added_newest_first(self):
        older = self.folder / "2026-12-01 09-00 Old talk.m4a"
        newer = self.folder / "2026-12-08 14-02 Weekly sync.mp4"
        older.write_bytes(b"sound")
        newer.write_bytes(b"video")
        found = recordings.unlisted(self.cfg, [], now=datetime(2026, 12, 9))
        added = scheduler.add_past_recordings(found, self.cfg)
        self.assertEqual([meeting.title for meeting in added], ["Weekly sync", "Old talk"])
        self.assertEqual(len(config.read_list(self.path).meetings), 2)


class JoinTests(SharedListTests):
    def test_joining_uses_the_list_and_falls_back_to_this_computers_copy(self):
        meeting = scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        found, note = config.find_for_join(meeting.id, self.cfg)
        self.assertEqual((found.title, note), ("Sync", ""))
        copy, note = config.find_for_join(meeting.id, self.gone)
        self.assertEqual(copy.title, "Sync")  # the list cannot be read: this computer's copy is recorded
        self.assertIn("cannot be read", note)
        scheduler.remove_meeting(meeting.id, self.cfg)
        self.assertEqual(config.find_for_join(meeting.id, self.cfg), (None, "it was removed from the meeting list"))

    def test_joining_refuses_a_meeting_given_to_another_computer(self):
        self.b_joins_the_list()
        meeting = scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        config.update_list(self.path, lambda current: setattr(current.get(meeting.id), "computer", "PC-B"))
        self.assertEqual(config.find_for_join(meeting.id, self.cfg), (None, "it is assigned to PC-B now"))


class ListFileTests(SharedListTests):
    def test_a_change_is_made_on_the_latest_content_of_the_file(self):
        def add_a_meeting_the_way_another_computer_would(current):
            current.meetings.append(Meeting("late-1", "Late", LINK, "2099-01-01T10:00", computer="PC-B"))

        def change(current):
            self.assertEqual(current.get("early-1").title, "Early")  # what is in the file now, not an earlier copy
            add_a_meeting_the_way_another_computer_would(current)

        config.update_list(self.path, lambda current: current.meetings.append(
            Meeting("early-1", "Early", LINK, "2099-01-01T09:00", computer="PC-B")))
        config.update_list(self.path, change)
        self.assertEqual([m.id for m in config.read_list(self.path).meetings], ["early-1", "late-1"])

    def test_computers_take_turns_and_a_lock_left_behind_is_ignored(self):
        lock = self.path.with_name(f"{self.path.name}.lock")
        lock.write_text("", encoding="utf-8")
        with mock.patch.object(config, "LOCK_WAIT_SECONDS", 0.3), self.assertRaises(config.ListError):
            config.update_list(self.path, lambda current: current.add_computer("PC-A"))  # busy: it waits, then gives up
        self.assertFalse(self.path.exists())
        old = time.time() - config.LOCK_STALE_SECONDS - 10
        os.utime(lock, (old, old))  # a computer that stopped in the middle of a change
        config.update_list(self.path, lambda current: current.add_computer("PC-A"))
        self.assertEqual(config.read_list(self.path).computers, ["PC-A"])
        self.assertFalse(lock.exists())  # and the lock is released afterwards

    def test_a_change_that_fails_leaves_the_file_and_the_lock_as_they_were(self):
        config.update_list(self.path, lambda current: current.add_computer("PC-A"))
        before = self.path.read_text(encoding="utf-8")

        def failing(current):
            current.add_computer("PC-X")
            raise ValueError("no")

        with self.assertRaises(ValueError):
            config.update_list(self.path, failing)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        self.assertFalse(self.path.with_name(f"{self.path.name}.lock").exists())

    def test_the_file_is_only_written_when_something_changed(self):
        config.update_list(self.path, lambda current: current.add_computer("PC-A"))
        stamp = self.path.stat().st_mtime_ns
        config.update_list(self.path, lambda current: current.add_computer("pc-a"))  # already there (case differs)
        self.assertEqual(self.path.stat().st_mtime_ns, stamp)

    def test_the_folder_is_created_when_its_parent_exists_but_not_in_an_unreachable_place(self):
        inside = self.root / "share" / "new" / "list.json"
        self.assertEqual(config.read_list(inside).meetings, [])  # an empty list: the folder is made at the first change
        config.update_list(inside, lambda current: current.add_computer("PC-A"))
        self.assertTrue(inside.exists())
        with self.assertRaises(config.ListError):
            config.update_list(self.root / "gone" / "deeper" / "list.json", lambda current: None)
        self.assertFalse((self.root / "gone").exists())

    def test_saving_tries_again_while_another_computer_is_reading_the_file(self):
        real_replace = os.replace
        refusals = [PermissionError("in use"), PermissionError("in use")]

        def replace(source, target):
            if refusals:
                raise refusals.pop()
            real_replace(source, target)

        with mock.patch.object(os, "replace", replace), mock.patch.object(time, "sleep"):
            config.update_list(self.path, lambda current: current.add_computer("PC-A"))
        self.assertEqual(config.read_list(self.path).computers, ["PC-A"])

    def test_a_new_file_starts_as_a_copy_of_the_current_list_and_an_existing_one_is_kept(self):
        scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        new_path = self.root / "share" / "other.json"
        new_cfg = {**CFG, "meeting_file": str(new_path)}
        self.assertEqual(config.start_list_from(self.cfg, new_cfg), 1)
        self.assertEqual([m.title for m in config.read_list(new_path).meetings], ["Sync"])
        self.assertEqual(config.read_list(new_path).computers, ["PC-A"])
        config.update_list(new_path, lambda current: setattr(current, "meetings", []))
        self.assertEqual(config.start_list_from(self.cfg, new_cfg), 0)  # it exists now: used as it is
        self.assertEqual(config.read_list(new_path).meetings, [])

    def test_a_new_file_that_cannot_be_reached_is_refused_without_writing_anything(self):
        scheduler.add_meeting(LINK, "Sync", FUTURE, "once", "", self.cfg)
        with self.assertRaises(config.ListError):
            config.start_list_from(self.cfg, self.gone)
        self.assertFalse((self.root / "gone").exists())

    def test_the_default_file_is_on_this_computer(self):
        self.assertEqual(config.list_file(CFG), config.DEFAULT_LIST_FILE)
        self.assertFalse(config.is_shared(CFG))
        self.assertTrue(config.is_shared(self.cfg))
        self.assertEqual(config.list_file({**CFG, "meeting_file": ' "list.json" '}), config.DATA_DIR / "list.json")


class SyncTests(SharedListTests):
    def test_sync_registers_again_the_meetings_scheduled_here(self):
        config.remember(Meeting("sync-1", "Sync", LINK, "2099-01-01T10:00", "once", None, computer="PC-A"))
        self.assertEqual(scheduler.sync(self.cfg), [])
        self.assertEqual(self.tasks_of("PC-A"), ["sync-1"])

    def test_sync_reports_what_windows_refuses(self):
        config.remember(Meeting("sync-1", "Sync", LINK, "2099-01-01T10:00", "once", None, computer="PC-A"))
        with mock.patch.object(scheduler, "_schtasks", return_value=completed(1, stderr="Access is denied.")):
            self.assertEqual(scheduler.sync(self.cfg), ["Sync: Access is denied."])


class ActivityTextTests(unittest.TestCase):
    """How a computer's line in the list reads to the others."""

    def test_a_computer_with_no_line_is_not_recording(self):
        self.assertEqual(activity.describe(None), ("idle", "not recording"))

    def test_the_text_says_what_the_computer_is_doing_and_since_when(self):
        for state, kind, text in (
                ("waiting", "waiting", "waiting for the start of 'Weekly sync' since 14:02"),
                ("recording", "recording", "recording 'Weekly sync' since 14:02"),
                ("saving", "recording", "saving the recording of 'Weekly sync' since 14:02")):
            with self.subTest(state=state):
                self.assertEqual(activity.describe(activity_line(state, now=NOW), NOW), (kind, text))

    def test_a_line_that_is_not_renewed_is_shown_as_out_of_date(self):
        stopped = activity_line("recording", began=40, seen=10, now=NOW)  # nothing for ten minutes: it stopped
        self.assertEqual(activity.describe(stopped, NOW),
                         ("stale", "no news since 13:55 (was recording 'Weekly sync')"))
        late = activity_line("recording", began=40, seen=4, now=NOW)  # a renewal or two late: it goes on
        self.assertEqual(activity.describe(late, NOW)[0], "recording")

    def test_the_day_is_shown_when_it_is_not_today(self):
        line = activity_line("recording", began=26 * 60, now=NOW)  # began yesterday, and is renewed
        line.seen = activity_line(now=NOW).seen
        began = NOW - timedelta(minutes=26 * 60)
        self.assertEqual(activity.describe(line, NOW),
                         ("recording", f"recording 'Weekly sync' since {began:%a %d %b %H:%M}"))

    def test_a_line_whose_times_cannot_be_read_breaks_nothing(self):
        for seen in ("garbage", "", "0001-01-01T00:00:00+00:00", "9999-12-31T23:59:59+00:00"):
            with self.subTest(seen=seen):
                kind, text = activity.describe(config.Activity("recording", "Weekly sync", "garbage", seen), NOW)
                self.assertIn("Weekly sync", text)
                self.assertIn(kind, ("stale", "recording"))

    def test_the_icon_and_the_list_use_the_same_words(self):
        from smartrecord import tray

        self.assertEqual({tray.WAITING, tray.RECORDING, tray.SAVING}, set(activity.DOING))


class ActivityTests(SharedListTests):
    """A computer that records writes what it is doing into the list, so that the other computers can see it."""

    def line(self, name="PC-A", path=None):
        """The computer's line in the list now (None: it has none, or the file was being replaced at that moment)."""
        try:
            return config.read_list(path or self.path).activity_of(name)
        except config.ListError:
            return None

    def wait_until(self, condition, what):
        deadline = time.monotonic() + 5
        while not condition():
            self.assertLess(time.monotonic(), deadline, f"gave up waiting for {what}")
            time.sleep(0.02)

    def report(self, computer="PC-A", path=None):
        reporter = activity.Reporter(path or self.path, computer, "Weekly sync").start()
        self.addCleanup(reporter.stop)
        return reporter

    def test_a_session_writes_what_it_does_and_takes_it_out_when_it_ends(self):
        reporter = self.report()
        self.wait_until(self.line, "the first line")
        self.assertEqual((self.line().state, self.line().title), ("waiting", "Weekly sync"))
        reporter.set("recording")
        self.wait_until(lambda: self.line() and self.line().state == "recording", "the new state")
        reporter.set("saving")
        self.wait_until(lambda: self.line() and self.line().state == "saving", "the last state")
        reporter.stop()  # waits until the line is out
        self.assertIsNone(self.line())
        self.assertEqual(config.read_list(self.path).computers, ["PC-A"])  # it uses the list, so others can pick it

    def test_the_line_is_renewed_every_minute_while_the_session_lasts(self):
        ticks = itertools.count()

        def tick():
            n = next(ticks)
            return f"2026-12-08T13:{n // 60:02d}:{n % 60:02d}+00:00"

        began, renewed = set(), set()

        def renewed_three_times():
            line = self.line()
            if line:
                began.add(line.since)
                renewed.add(line.seen)
            return len(renewed) >= 3

        with mock.patch.object(activity, "HEARTBEAT_SECONDS", 0.05), mock.patch.object(activity, "_now", tick):
            reporter = self.report()
            self.wait_until(renewed_three_times, "three renewals")
            reporter.stop()
        self.assertEqual(began, {"2026-12-08T13:00:00+00:00"})  # it is still the same state, since the same moment

    def test_a_list_that_cannot_be_reached_never_holds_the_session_back(self):
        folder = self.root / "later" / "deeper"  # neither it nor its parent exists: the place cannot be reached
        path = folder / "meeting-list.json"
        with mock.patch.object(activity, "RETRY_SECONDS", 0.05), \
                self.assertLogs("smartrecord.activity", "WARNING") as logs:
            started = time.monotonic()
            reporter = self.report(path=path)
            reporter.set("recording")
            self.assertLess(time.monotonic() - started, 1)  # the session does not wait for the list
            time.sleep(0.3)  # several tries
            self.assertFalse(folder.exists())  # a place that cannot be reached is not created
            folder.mkdir(parents=True)  # the share is back
            self.wait_until(lambda: self.line(path=path) and self.line(path=path).state == "recording",
                            "the line, once the list can be reached")
            reporter.stop()
        self.assertEqual(len(logs.records), 1)  # told once, not at each try

    def test_a_session_ends_even_when_its_line_cannot_be_taken_out(self):
        reporter = self.report()
        self.wait_until(self.line, "the line")
        with mock.patch.object(config, "set_activity", side_effect=config.ListError("the share is down")), \
                self.assertLogs("smartrecord.activity", "WARNING"):
            reporter.stop()  # it comes back: a share that is down does not keep the session
        self.assertIsNotNone(self.line())  # the line stays, and goes out of date for the others

    def test_a_session_that_said_nothing_leaves_the_list_alone(self):
        activity.Reporter(self.path, "PC-A", "Weekly sync").stop()
        self.assertFalse(self.path.exists())

    def test_the_other_computers_see_what_a_computer_is_doing(self):
        self.b_joins_the_list()
        self.assertEqual(scheduler.view(self.cfg).doing("PC-B"), ("idle", "not recording"))
        config.set_activity(self.path, "PC-B", activity_line("waiting"))
        kind, text = scheduler.view(self.cfg).doing("pc-b")  # the case does not matter
        self.assertEqual(kind, "waiting")
        self.assertIn("waiting for the start of 'Weekly sync' since", text)
        config.set_activity(self.path, "PC-B", None)
        self.assertEqual(scheduler.view(self.cfg).doing("PC-B")[0], "idle")
        self.assertEqual(scheduler.view(self.gone).doing("PC-B"), ("unknown", ""))  # nothing is known

    def test_a_change_to_the_list_keeps_the_lines_of_the_other_computers(self):
        config.set_activity(self.path, "PC-B", activity_line("recording"))
        scheduler.refresh(self.cfg)  # this computer looks at the list, and registers itself
        self.put()  # and a meeting is added
        self.assertEqual(self.line("PC-B").state, "recording")
        self.assertEqual(config.read_list(self.path).computers, ["PC-A", "PC-B"])

    def test_a_computer_clears_its_own_line_when_no_session_runs_here(self):
        config.set_activity(self.path, "PC-A", activity_line("recording"))
        config.set_activity(self.path, "PC-B", activity_line("recording"))
        with mock.patch.object(scheduler.winutil, "session_running", return_value=True):
            scheduler.refresh(self.cfg)
        self.assertIsNotNone(self.line("PC-A"))  # a session is running here: the line is its
        with mock.patch.object(scheduler.winutil, "session_running", return_value=False):
            scheduler.refresh(self.cfg)
        self.assertIsNone(self.line("PC-A"))  # the session was killed: nobody else would take the line out
        self.assertIsNotNone(self.line("PC-B"))  # another computer's line is not for this one to judge

    def test_a_line_that_cannot_be_understood_never_makes_the_list_unreadable(self):
        for bad in ("garbage", ["a"], None, {"PC-B": "x", "PC-C": {"state": "recording"}}):
            with self.subTest(activity=bad):
                self.path.write_text(json.dumps({"computers": ["PC-A"], "activity": bad, "meetings": []}),
                                     encoding="utf-8")
                self.assertEqual(config.read_list(self.path).activity, {})
        self.path.write_text(json.dumps({"computers": ["PC-A"], "meetings": []}), encoding="utf-8")  # an older file
        self.assertEqual(config.read_list(self.path).computers, ["PC-A"])

    def test_a_list_written_before_activity_existed_is_not_rewritten_for_it(self):
        self.path.write_text(json.dumps({"computers": ["PC-A"], "meetings": []}), encoding="utf-8")
        stamp = self.path.stat().st_mtime_ns
        config.update_list(self.path, lambda current: current.add_computer("PC-A"))
        scheduler.refresh(self.cfg)
        self.assertEqual(self.path.stat().st_mtime_ns, stamp)


class CommandLineTests(SharedListTests):
    """The commands, against the fake Task Scheduler and the temporary files only."""

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(config, "CONFIG_FILE", self.root / "config.json"))
        config.save_config(self.cfg)

    def run_cli(self, *argv):
        out = io.StringIO()
        with mock.patch("smartrecord.cli.setup_logging"), contextlib.redirect_stdout(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_add_list_assign_and_remove(self):
        self.b_joins_the_list()
        code, out = self.run_cli("add", LINK, "--at", "2099-01-01 10:00", "--title", "CLI sync", "--silence", "3")
        self.assertEqual(code, 0)
        self.assertIn("stops after 3 min", out)
        meeting_id = scheduler.view(self.cfg).meetings[0].id
        out = self.run_cli("list")[1]
        self.assertIn("[green] PC-A has it", out)
        self.assertIn("stops after 3 min without sound", out)
        self.assertIn("Computers using this list: PC-A, PC-B", out)
        self.assertEqual(self.run_cli("assign", meeting_id, "PC-B")[0], 0)
        self.assertIn("[orange] Waiting for PC-B", self.run_cli("list")[1])
        self.assertEqual(self.tasks_of("PC-A"), [])
        with self.on("PC-B"):
            code, out = self.run_cli("refresh")
        self.assertEqual(code, 0)
        self.assertIn("Scheduled here: CLI sync", out)
        self.assertIn("[green] PC-B has it", self.run_cli("list")[1])
        self.assertEqual(self.run_cli("remove", meeting_id)[0], 0)
        self.assertEqual(self.run_cli("remove", meeting_id), (1, f"No meeting with id {meeting_id}\n"))

    def test_list_shows_what_the_computers_are_doing(self):
        self.b_joins_the_list()
        self.assertNotIn("PC-B:", self.run_cli("list")[1])  # nothing is going on
        config.set_activity(self.path, "PC-B", activity_line("recording"))
        config.set_activity(self.path, "PC-A", activity_line("waiting", title="Board call"))
        out = self.run_cli("list")[1]
        self.assertIn("Computers using this list: PC-A, PC-B", out)
        self.assertIn("PC-A: waiting for the start of 'Board call' since", out)
        self.assertIn("PC-B: recording 'Weekly sync' since", out)
        config.set_activity(self.path, "PC-B", activity_line("recording", seen=30))  # nothing from it for 30 minutes
        self.assertIn("PC-B: no news since", self.run_cli("list")[1])

    def test_adding_for_another_computer(self):
        self.b_joins_the_list()
        code, out = self.run_cli("add", LINK, "--at", "2099-01-01 10:00", "--computer", "PC-B")
        self.assertEqual(code, 0)
        self.assertIn("PC-B schedules it the next time it looks at the list", out)
        self.assertEqual(self.run_cli("add", LINK, "--at", "2099-01-01 10:00", "--computer", "PC-X")[0], 2)

    def test_a_meeting_in_the_past_is_refused(self):
        self.assertEqual(self.run_cli("add", LINK, "--at", "2020-01-01 10:00")[0], 2)
        self.assertEqual(self.tasks_of("PC-A"), [])

    def test_refresh_says_when_the_list_cannot_be_read(self):
        config.save_config(self.gone)
        code, out = self.run_cli("refresh")
        self.assertEqual(code, 1)
        self.assertIn("cannot be read", out)

    def test_join_refuses_a_meeting_that_is_not_in_the_list(self):
        self.assertEqual(self.run_cli("join", "no-such-meeting")[0], 1)  # nothing is recorded

    def test_unschedule_keeps_the_meetings_scheduled_here(self):
        self.run_cli("add", LINK, "--at", "2099-01-01 10:00", "--title", "CLI sync")
        self.assertEqual(self.run_cli("unschedule")[0], 0)
        self.assertEqual(self.tasks_of("PC-A"), [])
        self.assertEqual(len(config.load_local().copies), 1)  # sync registers them again
        self.assertEqual(self.run_cli("sync")[0], 0)
        self.assertEqual(len(self.tasks_of("PC-A")), 1)


if __name__ == "__main__":
    unittest.main()
