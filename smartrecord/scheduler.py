"""Windows Task Scheduler entries, the start with Windows, and the meetings this computer records.

Each meeting assigned to this computer has a task "SmartRecord\\<id>" that runs `SmartRecord.exe join <id>` a few
minutes before the meeting, even if SmartRecord is closed, and wakes the PC from sleep if needed. The meeting list is
one file shared between computers (config.py): `refresh` keeps this computer's tasks in step with it, and writes into
it what this computer did, so that the other computers see (orange or green) whether it has each meeting.
"""
from __future__ import annotations

import contextlib
import csv
import functools
import logging
import math
import os
import re
import subprocess
import sys
import tempfile
import winreg
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape, unescape

from . import config, recordings, winutil
from .activity import RECORDING, SAVING, WAITING, describe as describe_activity
from .config import Meeting

log = logging.getLogger(__name__)
TASK_FOLDER = "SmartRecord"
GUI_EXE = "SmartRecord.exe"  # the windowed program: no console window when Task Scheduler starts it
REPEATS = {
    "once": "Once",
    "daily": "Every day",
    "weekdays": "Mon-Fri",
    "weekly": "Every week",
    "biweekly": "Every 2 weeks",
}
DAY_TAGS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


class SchedulerError(RuntimeError):
    pass


def task_name(meeting_id: str) -> str:
    return f"\\{TASK_FOLDER}\\{meeting_id}"


def program_command() -> tuple[str, list[str]]:
    """What starts SmartRecord without a console window: the installed exe, or pythonw running the sources."""
    if config.FROZEN:
        # Not sys.executable: that is SmartRecord-cli.exe (which has a console) when started from a terminal.
        exe = config.PROGRAM_DIR / GUI_EXE
        return str(exe if exe.exists() else sys.executable), []
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return str(pythonw if pythonw.exists() else exe), ["-m", "smartrecord"]


def command_line(*args: str) -> list[str]:
    """The full command that runs `smartrecord <args>` in the background."""
    exe, lead = program_command()
    return [exe, *lead, *args]


def launch(*args: str) -> subprocess.Popen:
    """Runs `smartrecord <args>` in the background (no arguments: the window). It keeps going when the program
    that started it ends, also when that is a recording session started by Task Scheduler."""
    return subprocess.Popen(
        command_line(*args),
        cwd=config.PROGRAM_DIR,
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )


AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"  # the programs Windows starts at sign-in
AUTOSTART_NAME = "SmartRecord"


def autostart_command() -> str:
    """What Windows runs at sign-in: this copy's window, started the way the meetings start (the same program, in the
    same folder). A start entry cannot set the folder, so cmd starts the program there, as SmartRecord.bat does."""
    program, lead = program_command()
    return subprocess.list2cmdline(["cmd", "/c", "start", "", "/D", str(config.PROGRAM_DIR), program, *lead])


def autostart_entry() -> str | None:
    """The command Windows runs at sign-in under the name SmartRecord, or None when there is no such entry."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY) as key:
            return str(winreg.QueryValueEx(key, AUTOSTART_NAME)[0])
    except OSError:
        return None


def autostart_enabled() -> bool:
    """True when Windows starts THIS copy at sign-in. An entry that starts another copy does not count."""
    return autostart_entry() == autostart_command()


def set_autostart(enabled: bool) -> None:
    """Makes Windows start this copy at sign-in, or stops it. The entry is per user: no administrator needed.
    Turning it off leaves an entry that starts another copy alone."""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, AUTOSTART_NAME, 0, winreg.REG_SZ, autostart_command())
        elif autostart_enabled():
            winreg.DeleteValue(key, AUTOSTART_NAME)


def parse_when(text: str, now: datetime | None = None) -> datetime:
    """Accepts '2026-12-08 14:00', '2026-12-08T14:00', '08/12/2026 14:00' (day first) or '14:00'."""
    now = now or datetime.now()
    value = re.sub(r"\s+", " ", text.strip().replace("T", " "))
    for fmt in ("%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%d.%m.%Y %H:%M", "%d-%m-%Y %H:%M"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            pass
    try:
        clock = datetime.strptime(value, "%H:%M").time()
    except ValueError:
        raise ValueError(f"Unrecognised date/time {text!r}; use e.g. 2026-12-08 14:00") from None
    when = datetime.combine(now.date(), clock)
    return when if when > now else when + timedelta(days=1)


def next_start(meeting: Meeting, now: datetime | None = None) -> datetime | None:
    """Start time of the next occurrence (None for a one-off meeting that is over)."""
    now = now or datetime.now()
    start = datetime.fromisoformat(meeting.start)
    if meeting.repeat == "once":
        return start if start >= now else None
    if meeting.repeat == "weekdays":
        day = max(start, datetime.combine(now.date(), start.time()))
        if day < now:
            day += timedelta(days=1)
        while day.weekday() >= 5:
            day += timedelta(days=1)
        return day
    step = timedelta(days={"daily": 1, "weekly": 7, "biweekly": 14}[meeting.repeat])
    if start >= now:
        return start
    return start + step * math.ceil((now - start) / step)


def _trigger_xml(meeting: Meeting, early_minutes: float) -> str:
    start = datetime.fromisoformat(meeting.start)
    fire = start - timedelta(minutes=early_minutes)
    head = f"<StartBoundary>{fire:%Y-%m-%dT%H:%M:%S}</StartBoundary><Enabled>true</Enabled>"
    if meeting.repeat == "once":
        return f"<TimeTrigger>{head}</TimeTrigger>"
    if meeting.repeat == "daily":
        return f"<CalendarTrigger>{head}<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>"
    shift = (fire.date() - start.date()).days  # -1 when joining early crosses midnight
    days = range(5) if meeting.repeat == "weekdays" else [start.weekday()]
    tags = "".join(f"<{DAY_TAGS[(d + shift) % 7]} />" for d in days)
    weeks = 2 if meeting.repeat == "biweekly" else 1
    return (
        f"<CalendarTrigger>{head}<ScheduleByWeek><DaysOfWeek>{tags}</DaysOfWeek>"
        f"<WeeksInterval>{weeks}</WeeksInterval></ScheduleByWeek></CalendarTrigger>"
    )


def build_task_xml(meeting: Meeting, early_minutes: float, enabled: bool = True) -> str:
    if meeting.repeat not in REPEATS:
        raise ValueError(f"repeat must be one of: {', '.join(REPEATS)}")
    user = "\\".join(filter(None, [os.environ.get("USERDOMAIN"), os.environ.get("USERNAME")]))
    program, lead = program_command()
    arguments = subprocess.list2cmdline([*lead, "join", meeting.id])
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{escape(f"SmartRecord: joins and records '{meeting.title}'")}</Description>
  </RegistrationInfo>
  <Triggers>
    {_trigger_xml(meeting, early_minutes)}
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>{str(enabled).lower()}</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>true</WakeToRun>
    <ExecutionTimeLimit>PT12H</ExecutionTimeLimit>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(program)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(str(config.PROGRAM_DIR))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["schtasks", *args],
        capture_output=True,
        encoding="oem",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def install(meeting: Meeting, cfg: dict, enabled: bool = True) -> None:
    xml = build_task_xml(meeting, float(cfg["join_early_minutes"]), enabled)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "task.xml"
        path.write_text(xml, encoding="utf-16")
        result = _schtasks("/Create", "/TN", task_name(meeting.id), "/XML", str(path), "/F")
    if result.returncode != 0:
        raise SchedulerError((result.stderr or result.stdout).strip())


def uninstall(meeting_id: str) -> None:
    _schtasks("/Delete", "/TN", task_name(meeting_id), "/F")


def is_installed(meeting_id: str) -> bool:
    return _schtasks("/Query", "/TN", task_name(meeting_id)).returncode == 0


def installed_ids() -> list[str]:
    """Ids of every SmartRecord task registered right now (also those whose meeting is no longer listed)."""
    result = _schtasks("/Query", "/FO", "CSV", "/NH")
    prefix = task_name("")
    names = (row[0] for row in csv.reader(result.stdout.splitlines()) if row)
    return sorted({name[len(prefix):] for name in names if name.startswith(prefix)})


def _as_printed_by_schtasks(text: str) -> str:
    """schtasks prints in the OEM code page: characters it cannot represent come out as '?'."""
    return text.encode("oem", errors="replace").decode("oem", errors="replace")


def starts_this_program(meeting_id: str) -> bool:
    """True if the task exists and starts this copy of SmartRecord (not another install, not the sources)."""
    result = _schtasks("/Query", "/TN", task_name(meeting_id), "/XML")
    if result.returncode != 0:
        return False
    registered = re.search(r"<Command>(.*?)</Command>", result.stdout, re.S)
    expected = _as_printed_by_schtasks(program_command()[0])
    return bool(registered) and unescape(registered.group(1)).strip().casefold() == expected.casefold()


def uninstall_all() -> list[str]:
    """Removes the tasks that start this copy of SmartRecord (the uninstaller does this): the meetings stay
    recorded here and `sync` registers them again. Tasks of another copy, e.g. run from the sources, are left alone."""
    removed = [meeting_id for meeting_id in installed_ids() if starts_this_program(meeting_id)]
    for meeting_id in removed:
        uninstall(meeting_id)
    if not installed_ids():
        _schtasks("/Delete", "/TN", f"\\{TASK_FOLDER}", "/F")  # the folder itself, now empty
    return removed


def needs_install(meeting: Meeting) -> bool:
    """True if the meeting's task is missing or starts another copy of SmartRecord (moved or reinstalled)."""
    return not starts_this_program(meeting.id)


# -- the meeting list and this computer's entries --------------------------------------------------------------------

def _plan(meeting: Meeting) -> tuple:
    """What a Windows entry is made from: when one of these changes, the entry is registered again."""
    return meeting.title, meeting.link, meeting.start, meeting.repeat, meeting.split_after_silence_minutes


def delivery(meeting: Meeting) -> tuple[str, str]:
    """Whether the computer a meeting is assigned to has it: ("received", text) once that computer scheduled it,
    ("waiting", text) until then, ("done", text) when the meeting is over."""
    if next_start(meeting) is None:
        return "done", "Done"
    computer = meeting.computer
    if computer and config.same_computer(meeting.received_by, computer):
        return "received", f"{computer} has it"
    if not computer:
        return "waiting", "No computer chosen"
    if meeting.problem:
        return "waiting", f"{computer} could not schedule it: {meeting.problem}"
    return "waiting", f"Waiting for {computer}"


def _unknown_computer(name: str) -> ValueError:
    return ValueError(f"{name} does not use this meeting list yet. Open SmartRecord on it once, with this file chosen "
                      "in Settings.")


def add_meeting(link: str, title: str, start: datetime, repeat: str, computer: str, cfg: dict,
                split_after_silence_minutes: float | None = None) -> Meeting:
    """Adds a meeting to the list, to be recorded by `computer`. When that is this computer it is scheduled at once
    (green); another computer schedules it the next time it looks at the list (orange until then)."""
    if repeat not in REPEATS:
        raise ValueError(f"repeat must be one of: {', '.join(REPEATS)}")
    if not link.strip():
        raise ValueError("The meeting link is empty.")
    if repeat == "once" and start <= datetime.now():
        raise ValueError(f"{start:%Y-%m-%d %H:%M} is in the past.")
    title = title.strip() or "Meeting"
    me = config.computer_name()
    here = not computer.strip() or config.same_computer(computer, me)
    meeting = Meeting(config.new_meeting_id(title), title, link.strip(), start.isoformat(timespec="minutes"), repeat,
                      split_after_silence_minutes, computer=me if here else computer.strip())
    path = config.list_file(cfg)
    listing = config.read_list(path)  # the list must be reachable before anything is scheduled
    if not here:
        known = listing.computer_named(meeting.computer)
        if known is None:
            raise _unknown_computer(meeting.computer)
        meeting.computer = known

    def add(current: config.MeetingList) -> None:
        if not here and current.computer_named(meeting.computer) is None:
            raise _unknown_computer(meeting.computer)
        current.add_computer(me)
        current.meetings.append(meeting)

    if here:
        install(meeting, cfg)
        meeting.received_by = me
    try:
        if here:
            config.remember(meeting)
        config.update_list(path, add)
    except (config.ListError, ValueError):
        if here:
            uninstall(meeting.id)
            with contextlib.suppress(config.ListError):
                config.forget(meeting.id)
        raise
    return meeting


def adhoc_meeting(link: str, title: str, split_after_silence_minutes: float | None = None) -> Meeting:
    """A meeting for a recording that starts right now, without having been planned ("Join & record now"). Its start
    is just in the past, so the list shows it as done: it is only there to upload the recording from. It is not
    scheduled with Windows, because the session is already running."""
    link = link.strip()
    title = title.strip() or ("Meeting" if link else "Recording")
    me = config.computer_name()
    start = datetime.now() - timedelta(minutes=1)
    return Meeting(config.new_meeting_id(title), title, link, start.isoformat(timespec="minutes"), "once",
                   split_after_silence_minutes, computer=me, received_by=me)


def add_adhoc(meeting: Meeting, cfg: dict) -> None:
    """Adds a meeting made by `adhoc_meeting` to the list. Nothing is scheduled: the recording is already running, and
    the row stays as done so that its recording can be uploaded."""
    def add(current: config.MeetingList) -> None:
        current.add_computer(config.computer_name())
        current.meetings.append(meeting)

    config.update_list(config.list_file(cfg), add)


def add_past_recordings(found: list[recordings.Found], cfg: dict) -> list[Meeting]:
    """Adds a done line for each recording that is in the folder but not in the list yet, so that it can be uploaded.
    Every file is registered with its new meeting, so that the next start does not add it again. Returns the new
    meetings. Raises ListError (having changed nothing) when the list cannot be written."""
    if not found:
        return []
    me = config.computer_name()
    now = datetime.now()
    pairs = []
    for item in found:
        title = item.title.strip() or "Recording"
        start = item.recorded_at if item.recorded_at < now else now - timedelta(minutes=1)
        meeting = Meeting(config.new_meeting_id(title), title, "", start.isoformat(timespec="minutes"), "once",
                          None, computer=me, received_by=me)
        pairs.append((meeting, item))

    def add(current: config.MeetingList) -> None:
        current.add_computer(me)
        current.meetings.extend(meeting for meeting, _ in pairs)

    config.update_list(config.list_file(cfg), add)
    for meeting, item in pairs:
        with contextlib.suppress(OSError):
            recordings.register(meeting.id, Path(item.path), meeting.title)
    return [meeting for meeting, _ in pairs]


def assign(meeting_id: str, computer: str, cfg: dict) -> None:
    """Chooses the computer that records a meeting. It goes back to orange: the new computer schedules it the next
    time it looks at the list (this computer does it at once when it is the new one, and drops its own entry when it
    was the old one)."""
    me = config.computer_name()

    def change(current: config.MeetingList) -> None:
        meeting = current.get(meeting_id)
        if meeting is None:
            raise ValueError("This meeting is not in the meeting list (it was removed).")
        name = current.computer_named(computer)
        if name is None:
            raise _unknown_computer(computer)
        if next_start(meeting) is None:
            raise ValueError(f"'{meeting.title}' is over: there is nothing left to record.")
        current.add_computer(me)
        if not config.same_computer(meeting.computer, name):
            meeting.computer, meeting.received_by, meeting.problem = name, "", ""

    config.update_list(config.list_file(cfg), change)
    problems = refresh(cfg, verify=False).problems  # this computer's own part, at once
    if problems:
        raise SchedulerError("\n".join(problems))


def set_youtube(meeting_id: str, url: str, video_id: str, channel: str, cfg: dict) -> None:
    """Writes into the shared list where the meeting's recording was uploaded. Every computer then shows the URL
    (the file itself stays on the computer that recorded it)."""
    when = datetime.now().astimezone().isoformat(timespec="seconds")

    def change(current: config.MeetingList) -> None:
        meeting = current.get(meeting_id)
        if meeting is None:
            raise ValueError("This meeting is not in the meeting list any more, so the URL could not be saved there.")
        meeting.youtube_url, meeting.youtube_video_id = url, video_id
        meeting.youtube_channel, meeting.youtube_uploaded_at = channel, when

    config.update_list(config.list_file(cfg), change)


def remove_meeting(meeting_id: str, cfg: dict) -> bool:
    """Deletes a meeting from the list: no computer records it after that (each drops its entry the next time it looks
    at the list). Returns False if the list had no such meeting. Raises ListError (having changed nothing) if the
    list cannot be reached."""
    me = config.computer_name()
    existed: list[bool] = []

    def take_off(current: config.MeetingList) -> None:
        existed.append(current.get(meeting_id) is not None)
        current.meetings = [m for m in current.meetings if m.id != meeting_id]
        current.add_computer(me)

    config.update_list(config.list_file(cfg), take_off)
    if meeting_id in config.load_local().copies:
        config.forget(meeting_id)
        uninstall(meeting_id)
    return existed[-1]  # what the last try saw: a server makes the change again when another computer was faster


def sync(cfg: dict) -> list[str]:
    """Re-creates the Windows entry of every meeting scheduled here (after moving SmartRecord, or after changing
    join_early_minutes). Works without the meeting list. Returns the problems."""
    problems = []
    for meeting in config.load_local().copies.values():
        try:
            install(meeting, cfg)
        except SchedulerError as exc:
            problems.append(f"{meeting.title}: {exc}")
    return problems


@dataclass
class View:
    """What the window and `smartrecord list` show."""

    meetings: list[Meeting]  # the list; this computer's own copies while the list cannot be read
    computers: list[str]  # the computers that use the list
    problem: str = ""  # why the list is not read right now ("" = it is read)
    activity: dict[str, config.Activity] = field(default_factory=dict)  # what each computer is doing, if anything

    def state(self, meeting: Meeting) -> tuple[str, str]:
        """("running" | "received" | "waiting" | "done" | "unknown", text): see delivery() and running(). Nothing is
        known while the list cannot be read."""
        if self.problem:
            return "unknown", ""
        line = self.running(meeting)
        if line is not None:
            return "running", describe_activity(line)[1]
        return delivery(meeting)

    def running(self, meeting: Meeting) -> config.Activity | None:
        """The session that is recording (or about to record) this meeting right now, as its computer reports it in the
        list. None when there is none, or when its line is out of date (the session stopped without saying so)."""
        if not meeting.computer:
            return None
        line = next((a for name, a in self.activity.items() if config.same_computer(name, meeting.computer)), None)
        if line is None or line.title != meeting.title or line.state not in (WAITING, RECORDING, SAVING):
            return None
        return None if describe_activity(line)[0] == "stale" else line

    def doing(self, computer: str) -> tuple[str, str]:
        """("recording" | "waiting" | "stale" | "idle" | "unknown", text): what a computer is doing now, see
        activity.describe(). Nothing is known while the list cannot be read."""
        if self.problem:
            return "unknown", ""
        return describe_activity(next((a for name, a in self.activity.items() if config.same_computer(name, computer)),
                                      None))


def view(cfg: dict) -> View:
    try:
        listing = config.read_list(config.list_file(cfg))
    except config.ListError as exc:
        try:
            own = sorted(config.load_local().copies.values(), key=lambda m: m.start)
        except config.ListError:
            own = []
        return View(own, [config.computer_name()], str(exc))
    return View(sorted(listing.meetings, key=lambda m: m.start), sorted(listing.computers, key=str.casefold),
                activity=listing.activity)


@dataclass
class Refresh:
    """What a look at the meeting list changed on this computer."""

    new: list[str] = field(default_factory=list)  # titles scheduled here because they were assigned to this computer
    dropped: list[str] = field(default_factory=list)  # titles whose entry was removed (given away, or taken off the list)
    fixed: list[str] = field(default_factory=list)  # titles whose Windows entry was missing and is registered again
    problems: list[str] = field(default_factory=list)
    unreachable: str = ""  # why the list cannot be read right now (then nothing was changed)

    @property
    def changed(self) -> bool:
        return bool(self.new or self.dropped or self.fixed)


def _report(me: str, outcomes: dict[str, str], current: config.MeetingList) -> None:
    """Writes into the list what this computer found: that it uses the list, and for each meeting assigned to it that
    it has the meeting (received_by) or why it could not schedule it (problem). Also that it is not recording when no
    session is running here: a session that was killed leaves its line behind."""
    current.add_computer(me)
    for meeting in current.meetings:
        if meeting.id in outcomes and config.same_computer(meeting.computer, me):  # not given away in the meantime
            if outcomes[meeting.id]:
                meeting.problem = outcomes[meeting.id]
            else:
                meeting.received_by, meeting.problem = me, ""
    if not winutil.session_running():
        current.set_activity(me, None)


def refresh(cfg: dict, verify: bool = True) -> Refresh:
    """What this computer does each time it looks at the meeting list (when the window opens, on Refresh, and every
    minute): schedules the meetings assigned to it, drops its entries for meetings given to another computer or taken
    off the list, and writes into the list what it did. Nothing is changed while the list cannot be read.
    verify=False does not check that each Windows entry still exists (one Task Scheduler query per meeting): the
    every-minute look does not need to."""
    result = Refresh()
    path = config.list_file(cfg)
    try:
        local = config.load_local()
        listing = config.read_list(path)
    except config.ListError as exc:
        result.unreachable = str(exc)
        return result
    me = config.computer_name()
    mine = {m.id: m for m in listing.meetings if config.same_computer(m.computer, me)}
    for meeting_id in [i for i in local.copies if i not in mine]:  # given to another computer, or taken off the list
        result.dropped.append(local.copies.pop(meeting_id).title)
        if starts_this_program(meeting_id):
            uninstall(meeting_id)
    outcomes: dict[str, str] = {}  # for each meeting of this computer: "" = scheduled, otherwise why not
    for meeting in mine.values():
        if next_start(meeting) is None:  # over: nothing to schedule (an entry that exists stays)
            continue
        saved = local.copies.get(meeting.id)
        try:
            if saved is None or _plan(saved) != _plan(meeting):
                install(meeting, cfg)
                (result.new if saved is None else result.fixed).append(meeting.title)
            elif verify and needs_install(meeting):
                install(meeting, cfg)
                result.fixed.append(meeting.title)
            local.copies[meeting.id] = meeting
            outcomes[meeting.id] = ""
        except SchedulerError as exc:
            outcomes[meeting.id] = str(exc)
            result.problems.append(f"{meeting.title}: {exc}")

    def says_so(meeting: Meeting) -> bool:  # the list already holds what this computer found
        outcome = outcomes.get(meeting.id)
        if outcome is None:
            return True
        if outcome:
            return meeting.problem == outcome
        return not meeting.problem and config.same_computer(meeting.received_by, me)

    left_behind = listing.activity_of(me) is not None and not winutil.session_running()  # a session that was killed
    try:
        if result.changed:
            config.save_local(local)
        if listing.computer_named(me) is None or left_behind or not all(says_so(m) for m in mine.values()):
            config.update_list(path, functools.partial(_report, me, outcomes))
    except config.ListError as exc:
        result.problems.append(str(exc))
    return result
