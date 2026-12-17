"""Command line: `python -m smartrecord <command>` (no command opens the window)."""
from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

from . import __version__, alert, config, links, scheduler, winutil

log = logging.getLogger("smartrecord")


def setup_logging(name: str | None = None) -> None:
    """Logs to the console (if any) and, for recording sessions, to logs/<date>_<name>.log."""
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:  # pythonw (Task Scheduler) has no console
        handlers.append(logging.StreamHandler(sys.stderr))
    if name:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = config.LOG_DIR / f"{datetime.now():%Y-%m-%d_%H-%M-%S}_{config.slug(name)}.log"
        handlers.append(logging.FileHandler(path, encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers or [logging.NullHandler()],
        force=True,
    )


def silence_option(text: str) -> float:
    """argparse type of --silence: minutes of silence after which the recording is saved and stopped."""
    try:
        return config.parse_minutes(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def cmd_add(args, cfg) -> int:
    start = scheduler.parse_when(args.at)
    meeting = scheduler.add_meeting(args.link, args.title, start, args.repeat, args.computer, cfg, args.silence)
    print(f"Added '{meeting.title}' ({scheduler.REPEATS[meeting.repeat]}), first start "
          f"{start:%a %Y-%m-%d %H:%M}, to be recorded by {meeting.computer}. id: {meeting.id}")
    if config.same_computer(meeting.computer, config.computer_name()):
        print(f"It is scheduled on this computer, which joins {cfg['join_early_minutes']:g} min early.")
    else:
        print(f"{meeting.computer} schedules it the next time it looks at the list (every minute while SmartRecord "
              "is open there). `smartrecord list` shows when it has it.")
    if args.silence is not None:
        print(f"The recording stops after {args.silence:g} min without sound.")
    note = links.resolve(meeting.link, cfg).note
    if note:
        print("Note:", note)
    return 0


def cmd_list(args, cfg) -> int:
    shown = scheduler.view(cfg)
    if shown.problem:
        print(f"The meeting list is not read right now ({shown.problem}). Showing this computer's meetings.")
    if not shown.meetings:
        print("No scheduled meetings.")
    for meeting in sorted(shown.meetings, key=lambda m: scheduler.next_start(m) or datetime.max):
        upcoming = scheduler.next_start(meeting)
        when = f"{upcoming:%a %Y-%m-%d %H:%M}" if upcoming else "done"
        print(f"{meeting.id:32} {when:20} {scheduler.REPEATS[meeting.repeat]:13} {meeting.title}")
        silence = meeting.split_after_silence_minutes
        stops = f"   [stops after {silence:g} min without sound]" if silence is not None else ""
        print(f"{'':32} {links.redact(meeting.link)}{stops}")
        state, text = shown.state(meeting)
        colour = {"received": "green", "waiting": "orange", "done": "done"}.get(state)
        if colour:
            print(f"{'':32} [{colour}] {text}")
        if meeting.youtube_url:
            print(f"{'':32} [youtube] {meeting.youtube_url}")
    if shown.computers:
        print("Computers using this list:", ", ".join(shown.computers))
    for name in shown.computers:  # the ones with a recording session: what it is doing
        kind, text = shown.doing(name)
        if kind not in ("idle", "unknown"):
            print(f"{name}: {text}")
    return 0


def cmd_remove(args, cfg) -> int:
    if scheduler.remove_meeting(args.id, cfg):
        print("Removed", args.id, "from the meeting list.")
        return 0
    print("No meeting with id", args.id)
    return 1


def cmd_assign(args, cfg) -> int:
    scheduler.assign(args.id, args.computer, cfg)
    print(f"{args.id} is assigned to {args.computer}: orange until that computer has it (green).")
    return 0


def cmd_refresh(args, cfg) -> int:
    """What the window does every minute: look at the list, schedule what is assigned to this computer."""
    result = scheduler.refresh(cfg)
    if result.unreachable:
        print(f"The meeting list cannot be read: {result.unreachable}")
        return 1
    for label, titles in (("Scheduled here", result.new), ("Registered again", result.fixed),
                          ("No longer recorded here", result.dropped)):
        for title in titles:
            print(f"{label}: {title}")
    for problem in result.problems:
        print("Problem:", problem)
    if not (result.changed or result.problems):
        print("Nothing to change on this computer.")
    return 1 if result.problems else 0


def cmd_join(args, cfg) -> int:
    from .session import Session

    meeting, note = config.find_for_join(args.id, cfg)
    setup_logging(meeting.title if meeting else f"unknown-{args.id}")
    if meeting is None:
        log.error("Not recorded: no meeting %s (%s)", args.id, note or "not in the meeting list")
        return 1
    if note:
        log.warning("Recording '%s' anyway: %s", meeting.title, note)
    log.info("Scheduled meeting '%s' starting", meeting.title)
    alert.play()  # the beeps come before the session listens, so they are not recorded
    return Session(config.for_meeting(cfg, meeting), meeting.title, meeting.link, meeting_id=meeting.id).run()


def cmd_record(args, cfg) -> int:
    from .session import Session

    title = args.title or ("Meeting" if args.link else "Recording")
    setup_logging(title)
    if args.silence is not None:
        cfg = {**cfg, "split_after_silence_minutes": args.silence}
    return Session(cfg, title, args.link, set(args.app) if args.app else None,
                   meeting_id=getattr(args, "meeting_id", ""),
                   upload=getattr(args, "upload", False)).run()


def cmd_browse(args, cfg) -> int:
    """SmartRecord's own browser window: a recording session starts this as a program of its own."""
    from . import browser

    config.LOG_DIR.mkdir(parents=True, exist_ok=True)  # nobody sees this program's console: what goes wrong is kept
    logging.getLogger().addHandler(logging.FileHandler(config.LOG_DIR / "browser.log", "w", encoding="utf-8"))
    try:
        return browser.run_inapp(args.url, Path(args.profile) if args.profile else None)
    except Exception as exc:  # noqa: BLE001 - say what it was, and leave the window's exit code to say it failed
        log.exception("SmartRecord's own browser stopped: %s", exc)
        return 1


def cmd_stop(args, cfg) -> int:
    if winutil.request_stop():
        print("Asked the running session to stop; it is finishing the file.")
    else:
        print("No recording session is running.")
    return 0


def cmd_meter(args, cfg) -> int:
    from .winaudio import SessionMeter

    meter = SessionMeter(refresh_seconds=1)
    threshold = float(cfg["sound_threshold"])
    print(f"Sound level per app every 0.5 s ('*' = counts as talking, threshold {threshold}). Ctrl+C to quit.")
    end = time.monotonic() + args.seconds
    try:
        while time.monotonic() < end:
            peaks: dict[str, float] = {}
            for _ in range(5):
                for name, _device, peak in meter.read():
                    peaks[name] = max(peaks.get(name, 0.0), peak)
                time.sleep(0.1)
            line = "  ".join(f"{n} {p:.3f}{'*' if p >= threshold else ' '}" for n, p in sorted(peaks.items()))
            print(f"{datetime.now():%H:%M:%S}  {line or '(no app is playing sound)'}", flush=True)
    except KeyboardInterrupt:
        pass
    return 0


def cmd_doctor(args, cfg) -> int:
    from .doctor import FAIL, format_report, run_checks

    results = run_checks(cfg)
    print(format_report(results))
    return 1 if any(status == FAIL for status, _, _ in results) else 0


def cmd_sync(args, cfg) -> int:
    problems = scheduler.sync(cfg)
    for problem in problems:
        print("Problem:", problem)
    count = len(config.load_local().copies)
    print(f"Re-registered {count - len(problems)} of the {count} meeting(s) recorded on this computer.")
    return 1 if problems else 0


def cmd_unschedule(args, cfg) -> int:
    removed = scheduler.uninstall_all()
    print(f"Removed {len(removed)} entr{'y' if len(removed) == 1 else 'ies'} that start this copy of SmartRecord "
          "from the Task Scheduler. The meetings stay recorded here; 'sync' registers them again.")
    others = scheduler.installed_ids()
    if others:
        print(f"Left {len(others)} entr{'y' if len(others) == 1 else 'ies'} of another copy of SmartRecord alone.")
    scheduler.set_autostart(False)  # the start with Windows, when it starts this copy
    return 0


def cmd_pull(args, cfg) -> int:
    """Takes the settings the server keeps for all the computers (what the window's "Pull from server" does)."""
    pull = config.fetch_pull(cfg)
    if pull.empty:
        print("The server keeps no settings for the computers yet: add them in its web page.")
        return 0
    for line in config.describe_pull(pull):
        print(line)
    if not pull.changes:
        print("Nothing to change on this computer.")
        return 0
    config.apply_pull(pull)
    print(f"Took {len(pull.changes)} setting(s) from the server, into {config.CONFIG_FILE}.")
    return 0


def cmd_gui(args, cfg) -> int:
    from .gui import run

    run()
    return 0


COMMANDS = {
    "gui": cmd_gui, "add": cmd_add, "list": cmd_list, "remove": cmd_remove, "assign": cmd_assign,
    "refresh": cmd_refresh, "join": cmd_join, "record": cmd_record, "stop": cmd_stop, "meter": cmd_meter,
    "doctor": cmd_doctor, "sync": cmd_sync, "unschedule": cmd_unschedule, "browse": cmd_browse, "pull": cmd_pull,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smartrecord",
        description="Joins online meetings on schedule and records them while people talk.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", metavar="command")

    def command(name: str, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text, description=help_text)
        p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                       help="override a config.json setting for this run")
        return p

    command("gui", "open the window (default)")
    p = command("add", "add a meeting to the meeting list, to be recorded by one computer")
    p.add_argument("link", help="meeting link (Zoom, Teams, Meet, ...)")
    p.add_argument("--at", required=True, help="start time: '2026-12-08 14:00', '08/12/2026 14:00' or '14:00'")
    p.add_argument("--title", default="", help="name used for the recording files")
    p.add_argument("--repeat", choices=list(scheduler.REPEATS), default="once")
    p.add_argument("--computer", default="", metavar="NAME",
                   help="the computer that records it (default: this computer)")
    p.add_argument("--silence", type=silence_option, metavar="MINUTES",
                   help="stop recording after this many minutes without sound (default: the setting in config.json)")
    command("list", "show the meeting list: which computer records each meeting, and whether it has it yet")
    p = command("remove", "delete a meeting from the meeting list (for every computer)")
    p.add_argument("id")
    p = command("assign", "choose the computer that records a meeting")
    p.add_argument("id")
    p.add_argument("computer", help="a computer that uses the list (see `list`)")
    command("refresh", "look at the meeting list now and schedule what is assigned to this computer")
    command("pull", "take the settings the server keeps for all the computers (the YouTube client, the recording "
                    "options...) into this computer's config.json")
    p = command("join", "join and record a meeting now (used by Task Scheduler)")
    p.add_argument("id")
    p = command("record", "join a link now and record it; without a link, record the meeting you are in")
    p.add_argument("link", nargs="?")
    p.add_argument("--title", default="")
    p.add_argument("--app", action="append", metavar="EXE",
                   help="only listen to this app's sound, e.g. zoom.exe (repeatable; default: any app)")
    p.add_argument("--silence", type=silence_option, metavar="MINUTES",
                   help="stop recording after this many minutes without sound (default: the setting in config.json)")
    p.add_argument("--meeting-id", default="", help=argparse.SUPPRESS)  # the list's line: notes the file for Upload
    p.add_argument("--upload", action="store_true",
                   help="upload the recording to the YouTube channel once it is saved")
    command("stop", "stop the running recording session (stays in the meeting)")
    p = command("browse", "open a link in SmartRecord's own full-screen browser window (meeting_browser=inapp)")
    p.add_argument("url")
    p.add_argument("--profile", metavar="FOLDER", help="where the window keeps its temporary data (deleted at the end)")
    p = command("meter", "show live sound levels per app, to check or tune sound_threshold")
    p.add_argument("--seconds", type=float, default=30)
    command("doctor", "check the setup")
    command("sync", "re-create this computer's Windows entries (after moving the folder or editing settings)")
    command("unschedule", "remove this copy's entries from the Task Scheduler and its start with Windows "
            "(the uninstaller does this)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    command = args.command or "gui"
    if command not in ("join", "record"):
        setup_logging()
    try:
        cfg = config.apply_overrides(config.load_config(), getattr(args, "set", []))
        return COMMANDS[command](args, cfg)
    except (ValueError, scheduler.SchedulerError, config.ListError) as exc:
        log.error("%s", exc)
        return 2
    except Exception:  # noqa: BLE001 - under pythonw this is the only trace left
        log.exception("Unexpected error")
        return 1
