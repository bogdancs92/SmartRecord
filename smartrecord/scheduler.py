"""Scheduling through the Windows Task Scheduler.

Each meeting becomes a task "\\SmartRecord\\<id>" that runs `SmartRecord.exe join <id>` (from the sources:
`pythonw -m smartrecord join <id>`) a few minutes before the meeting, even if SmartRecord is closed, and
wakes the PC from sleep if needed.
"""
from __future__ import annotations

import csv
import math
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape, unescape

from . import config
from .config import Meeting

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
    """Ids of every SmartRecord task registered right now (also those whose meeting was deleted)."""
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
    listed and `sync` registers them again. Tasks of another copy, e.g. run from the sources, are left alone."""
    removed = [meeting_id for meeting_id in installed_ids() if starts_this_program(meeting_id)]
    for meeting_id in removed:
        uninstall(meeting_id)
    if not installed_ids():
        _schtasks("/Delete", "/TN", f"\\{TASK_FOLDER}", "/F")  # the folder itself, now empty
    return removed


def needs_install(meeting: Meeting) -> bool:
    """True if the meeting's task is missing or starts another copy of SmartRecord (moved or reinstalled)."""
    return not starts_this_program(meeting.id)


def repair(cfg: dict) -> tuple[list[str], list[str]]:
    """Re-registers the upcoming meetings whose task is missing or outdated: (titles repaired, problems).

    Happens after a reinstall, when the program folder was moved, or when a cleanup tool removed the tasks.
    """
    fixed: list[str] = []
    problems: list[str] = []
    for meeting in config.load_meetings():
        if next_start(meeting) is None or not needs_install(meeting):
            continue
        try:
            install(meeting, cfg)
            fixed.append(meeting.title)
        except SchedulerError as exc:
            problems.append(f"{meeting.title}: {exc}")
    return fixed, problems


def add_meeting(link: str, title: str, start: datetime, repeat: str, cfg: dict,
                split_after_silence_minutes: float | None = None) -> Meeting:
    if repeat not in REPEATS:
        raise ValueError(f"repeat must be one of: {', '.join(REPEATS)}")
    if not link.strip():
        raise ValueError("The meeting link is empty.")
    if repeat == "once" and start <= datetime.now():
        raise ValueError(f"{start:%Y-%m-%d %H:%M} is in the past.")
    title = title.strip() or "Meeting"
    meeting = Meeting(config.new_meeting_id(title), title, link.strip(), start.isoformat(timespec="minutes"), repeat,
                      split_after_silence_minutes)
    install(meeting, cfg)
    meetings = config.load_meetings()
    meetings.append(meeting)
    config.save_meetings(meetings)
    return meeting


def remove_meeting(meeting_id: str) -> bool:
    meetings = config.load_meetings()
    remaining = [m for m in meetings if m.id != meeting_id]
    uninstall(meeting_id)
    config.save_meetings(remaining)
    return len(remaining) != len(meetings)


def sync(cfg: dict) -> list[str]:
    """Re-creates the task of every meeting (after moving the folder or changing join_early_minutes)."""
    problems = []
    for meeting in config.load_meetings():
        try:
            install(meeting, cfg)
        except SchedulerError as exc:
            problems.append(f"{meeting.id}: {exc}")
    return problems
