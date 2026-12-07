"""Setup check: verifies everything SmartRecord needs and explains how to fix what is missing."""
from __future__ import annotations

import re
import shutil
import subprocess
import time

from . import __version__, config, links, scheduler
from .recorder import find_ffmpeg

OK, WARN, FAIL, INFO = "OK", "WARN", "FAIL", "INFO"

ZOOM_SETTINGS = (
    "In Zoom > Settings, set once: Audio: tick 'Automatically join audio by computer when joining "
    "a meeting' (otherwise no sound is played and nothing gets recorded) and 'Always mute my "
    "microphone when joining'. Video: tick 'Turn off my video when joining' and untick 'Always "
    "show video preview dialog'. Optional: General: 'Enter full screen automatically when joining'."
)


def run_checks(cfg: dict) -> list[tuple[str, str, str]]:
    results: list[tuple[str, str, str]] = []

    def add(status: str, title: str, detail: str = "") -> None:
        results.append((status, title, detail))

    add(INFO, "SmartRecord", f"version {__version__}; settings, schedule and logs are in {config.DATA_DIR}")
    no_window = subprocess.CREATE_NO_WINDOW
    try:
        ffmpeg = find_ffmpeg(cfg["ffmpeg_path"])
        version = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True,
                                 errors="replace", creationflags=no_window).stdout.split("\n")[0]
        add(OK, "ffmpeg", version)
        grab = subprocess.run(
            [ffmpeg, "-hide_banner", "-f", "gdigrab", "-framerate", "5", "-i", "desktop",
             "-frames:v", "1", "-f", "null", "-"],
            capture_output=True, text=True, errors="replace", creationflags=no_window, timeout=30,
        )
        size = re.search(r"Video: .*?(\d{3,5}x\d{3,5})", grab.stderr)
        if grab.returncode == 0:
            add(OK, "Screen capture", f"desktop {size.group(1) if size else '?'}")
        else:
            add(FAIL, "Screen capture", grab.stderr.strip()[-300:])
    except Exception as exc:  # noqa: BLE001 - report anything
        reinstall = ("Reinstall SmartRecord." if config.FROZEN
                     else "Reinstall: .venv\\Scripts\\pip install imageio-ffmpeg")
        add(FAIL, "ffmpeg", f"{exc}. {reinstall}")

    try:
        from .winaudio import AudioCapture, output_device_names

        names = output_device_names()
        received = bytearray()
        capture = AudioCapture(received.extend)
        capture.start()
        capture.ready.wait(5)
        time.sleep(0.3)
        capture.stop()
        if capture.error or not received:
            add(FAIL, "Sound capture", str(capture.error or "no data"))
        else:
            add(OK, "Sound capture", "output devices: " + ", ".join(names))
    except Exception as exc:  # noqa: BLE001
        add(FAIL, "Sound capture", str(exc))

    if links.protocol_registered("zoommtg"):
        add(OK, "Zoom desktop app", "installed (Zoom links join automatically)")
        add(INFO, "Zoom settings", ZOOM_SETTINGS)
    else:
        add(WARN, "Zoom desktop app",
            "not installed: Zoom links would open in the browser and need clicks. Install Zoom "
            "Workplace from https://zoom.us/download (or: winget install Zoom.Zoom), then set it up: "
            + ZOOM_SETTINGS)
    if not cfg.get("display_name"):
        add(INFO, "Display name",
            "Not set. Fine if you are signed in to Zoom; otherwise set \"display_name\" in config.json "
            "or Zoom will ask for a name and the automatic join will wait.")

    folder = config.recordings_dir(cfg)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        free_gb = shutil.disk_usage(folder).free / 1e9
        add(OK if free_gb > 5 else WARN, "Recordings folder", f"{folder} ({free_gb:.0f} GB free)")
    except OSError as exc:
        add(FAIL, "Recordings folder", f"{folder}: {exc}")

    shown = scheduler.view(cfg)
    where = config.list_file(cfg)
    if shown.problem:
        add(WARN, "Meeting list", f"{where}: {shown.problem}. Recordings use this computer's own copies.")
    else:
        names = ", ".join(shown.computers) or "none yet"
        add(OK, "Meeting list", f"{where} ({len(shown.meetings)} meeting(s); computers: {names})")
    try:
        recorded = config.load_local().copies
    except config.ListError as exc:
        add(FAIL, "Scheduled meetings", str(exc))
    else:
        installed = set(scheduler.installed_ids())
        missing = [m.title for m in recorded.values()
                   if m.id not in installed and scheduler.next_start(m) is not None]
        if missing:
            add(WARN, "Scheduled meetings", f"{len(missing)} meeting(s) recorded here have no Windows entry: "
                f"{', '.join(missing)}. Click 'Repair schedule' (or run: smartrecord sync).")
        else:
            add(OK, "Scheduled meetings", f"{len(recorded)} meeting(s) recorded on this computer, all registered "
                "in the Task Scheduler")

    add(INFO, "At meeting time",
        "The PC must be on (sleep is fine if 'Allow wake timers' is enabled in Power Options) and "
        "your Windows session open. Keep the screen unlocked for the video: a locked screen can only "
        "give a sound-only recording. SmartRecord keeps the PC awake while it records.")
    return results


def format_report(results: list[tuple[str, str, str]]) -> str:
    return "\n".join(f"[{status:4}] {title}: {detail}" for status, title, detail in results)
