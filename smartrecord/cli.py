"""Command line: `python -m smartrecord <command>` (no command opens the window)."""
from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime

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
    meeting = scheduler.add_meeting(args.link, args.title, start, args.repeat, cfg, args.silence)
    print(f"Scheduled '{meeting.title}' ({scheduler.REPEATS[meeting.repeat]}), "
          f"first start {start:%a %Y-%m-%d %H:%M}; SmartRecord joins "
          f"{cfg['join_early_minutes']:g} min early. id: {meeting.id}")
    if args.silence is not None:
        print(f"The recording stops after {args.silence:g} min without sound.")
    note = links.resolve(meeting.link, cfg).note
    if note:
        print("Note:", note)
    return 0


def cmd_list(args, cfg) -> int:
    meetings = config.load_meetings()
    if not meetings:
        print("No scheduled meetings.")
    for meeting in sorted(meetings, key=lambda m: scheduler.next_start(m) or datetime.max):
        upcoming = scheduler.next_start(meeting)
        when = f"{upcoming:%a %Y-%m-%d %H:%M}" if upcoming else "done"
        missing = "" if scheduler.is_installed(meeting.id) else "  [task missing: run sync]"
        print(f"{meeting.id:32} {when:20} {scheduler.REPEATS[meeting.repeat]:13} {meeting.title}{missing}")
        silence = meeting.split_after_silence_minutes
        stops = f"   [stops after {silence:g} min without sound]" if silence is not None else ""
        print(f"{'':32} {links.redact(meeting.link)}{stops}")
    return 0


def cmd_remove(args, cfg) -> int:
    if scheduler.remove_meeting(args.id):
        print("Removed", args.id)
        return 0
    print("No meeting with id", args.id)
    return 1


def cmd_join(args, cfg) -> int:
    from .session import Session

    meeting = config.find_meeting(args.id)
    setup_logging(meeting.title if meeting else f"unknown-{args.id}")
    if meeting is None:
        log.error("No scheduled meeting with id %s (was it removed?)", args.id)
        return 1
    log.info("Scheduled meeting '%s' starting", meeting.title)
    alert.play()  # the beeps come before the session listens, so they are not recorded
    return Session(config.for_meeting(cfg, meeting), meeting.title, meeting.link).run()


def cmd_record(args, cfg) -> int:
    from .session import Session

    title = args.title or ("Meeting" if args.link else "Recording")
    setup_logging(title)
    if args.silence is not None:
        cfg = {**cfg, "split_after_silence_minutes": args.silence}
    return Session(cfg, title, args.link, set(args.app) if args.app else None).run()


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
    print(f"Re-registered {len(config.load_meetings()) - len(problems)} meeting(s).")
    return 1 if problems else 0


def cmd_unschedule(args, cfg) -> int:
    removed = scheduler.uninstall_all()
    print(f"Removed {len(removed)} entr{'y' if len(removed) == 1 else 'ies'} that start this copy of SmartRecord "
          "from the Task Scheduler. The meetings stay in the list; 'sync' registers them again.")
    others = scheduler.installed_ids()
    if others:
        print(f"Left {len(others)} entr{'y' if len(others) == 1 else 'ies'} of another copy of SmartRecord alone.")
    return 0


def cmd_gui(args, cfg) -> int:
    from .gui import run

    run()
    return 0


COMMANDS = {
    "gui": cmd_gui, "add": cmd_add, "list": cmd_list, "remove": cmd_remove, "join": cmd_join,
    "record": cmd_record, "stop": cmd_stop, "meter": cmd_meter, "doctor": cmd_doctor, "sync": cmd_sync,
    "unschedule": cmd_unschedule,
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
    p = command("add", "schedule a meeting")
    p.add_argument("link", help="meeting link (Zoom, Teams, Meet, ...)")
    p.add_argument("--at", required=True, help="start time: '2026-12-08 14:00', '08/12/2026 14:00' or '14:00'")
    p.add_argument("--title", default="", help="name used for the recording files")
    p.add_argument("--repeat", choices=list(scheduler.REPEATS), default="once")
    p.add_argument("--silence", type=silence_option, metavar="MINUTES",
                   help="stop recording after this many minutes without sound (default: the setting in config.json)")
    command("list", "show scheduled meetings")
    p = command("remove", "delete a scheduled meeting")
    p.add_argument("id")
    p = command("join", "join and record a scheduled meeting now (used by Task Scheduler)")
    p.add_argument("id")
    p = command("record", "join a link now and record it; without a link, record the meeting you are in")
    p.add_argument("link", nargs="?")
    p.add_argument("--title", default="")
    p.add_argument("--app", action="append", metavar="EXE",
                   help="only listen to this app's sound, e.g. zoom.exe (repeatable; default: any app)")
    p.add_argument("--silence", type=silence_option, metavar="MINUTES",
                   help="stop recording after this many minutes without sound (default: the setting in config.json)")
    command("stop", "stop the running recording session (stays in the meeting)")
    p = command("meter", "show live sound levels per app, to check or tune sound_threshold")
    p.add_argument("--seconds", type=float, default=30)
    command("doctor", "check the setup")
    command("sync", "re-create all Task Scheduler entries (after moving the folder or editing settings)")
    command("unschedule", "remove this copy's entries from the Task Scheduler (the uninstaller does this)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    command = args.command or "gui"
    if command not in ("join", "record"):
        setup_logging()
    try:
        cfg = config.apply_overrides(config.load_config(), getattr(args, "set", []))
        return COMMANDS[command](args, cfg)
    except (ValueError, scheduler.SchedulerError) as exc:
        log.error("%s", exc)
        return 2
    except Exception:  # noqa: BLE001 - under pythonw this is the only trace left
        log.exception("Unexpected error")
        return 1
