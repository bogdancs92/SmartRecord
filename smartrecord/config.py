"""Settings (config.json) and scheduled meetings (meetings.json), plus where the program keeps its files."""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import secrets
import sys
import unicodedata
from dataclasses import asdict, dataclass, fields
from pathlib import Path

log = logging.getLogger(__name__)

FROZEN = bool(getattr(sys, "frozen", False))  # True inside the packaged SmartRecord.exe
# Where the program lives: the project folder, or the folder SmartRecord.exe is installed in.
PROGRAM_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent.parent
# Where settings, meetings and logs live: next to the sources while developing, per user once installed
# (the install folder is read-only for normal users).
DATA_DIR = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "SmartRecord"
    if FROZEN
    else PROGRAM_DIR
)
CONFIG_FILE = DATA_DIR / "config.json"
MEETINGS_FILE = DATA_DIR / "meetings.json"
LOG_DIR = DATA_DIR / "logs"
STATUS_FILE = LOG_DIR / "status.json"

# Every setting is documented in README.md.
DEFAULT_CONFIG: dict = {
    "recordings_dir": "",
    "display_name": "",
    "join_early_minutes": 2,
    "sound_threshold": 0.01,
    "wait_for_sound_minutes": 30,
    "split_after_silence_minutes": 5,
    "leave_after_silence_minutes": 30,
    "keep_after_last_sound_seconds": 15,
    "max_hours": 8,
    "tray_icon": True,
    "leave_meeting_when_done": True,
    "video_fps": 15,
    "video_codec_args": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28"],
    "audio_bitrate": "160k",
    "ffmpeg_path": "",
    "zoom_audio_apps": ["zoom.exe"],
    "zoom_meeting_window_class": "ZPContentViewWndClass",
}


def load_config() -> dict:
    """Defaults overlaid with config.json (the file is created/completed so every setting is visible)."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    stored: dict = {}
    if CONFIG_FILE.exists():
        try:
            stored = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("Ignoring %s (using default settings): %s", CONFIG_FILE.name, exc)
            return cfg
    cfg.update(stored)
    if set(DEFAULT_CONFIG) - set(stored):
        save_config(cfg)
    return cfg


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)  # the data folder does not exist before the first run
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def save_config(cfg: dict) -> None:
    _write_json(CONFIG_FILE, cfg)


def apply_overrides(cfg: dict, overrides: list[str]) -> dict:
    """Applies "key=value" pairs (value parsed as JSON when possible) for this run only."""
    for item in overrides or []:
        key, sep, value = item.partition("=")
        key = key.strip()
        if not sep or key not in DEFAULT_CONFIG:
            raise ValueError(f"Unknown setting in --set {item!r}. Known: {', '.join(DEFAULT_CONFIG)}")
        try:
            cfg[key] = json.loads(value)
        except ValueError:
            cfg[key] = value
    return cfg


def recordings_dir(cfg: dict) -> Path:
    if cfg.get("recordings_dir"):
        return Path(os.path.expandvars(cfg["recordings_dir"])).expanduser()
    from .winutil import videos_dir

    return videos_dir() / "SmartRecord"


@dataclass
class Meeting:
    id: str
    title: str
    link: str
    start: str  # local time, "YYYY-MM-DDTHH:MM"
    repeat: str = "once"  # once | daily | weekdays | weekly | biweekly
    # This meeting's own "stop after N minutes without sound"; None = the setting in config.json.
    split_after_silence_minutes: float | None = None


def load_meetings() -> list[Meeting]:
    if not MEETINGS_FILE.exists():
        return []
    known = {field.name for field in fields(Meeting)}  # ignore fields a newer version may have added
    data = json.loads(MEETINGS_FILE.read_text(encoding="utf-8"))
    return [Meeting(**{key: value for key, value in item.items() if key in known}) for item in data]


def save_meetings(meetings: list[Meeting]) -> None:
    _write_json(MEETINGS_FILE, [asdict(m) for m in meetings])


def find_meeting(meeting_id: str) -> Meeting | None:
    return next((m for m in load_meetings() if m.id == meeting_id), None)


def for_meeting(cfg: dict, meeting: Meeting) -> dict:
    """The settings to use for one meeting: its own silence interval, if it has one, replaces the general one."""
    if meeting.split_after_silence_minutes is None:
        return cfg
    return {**cfg, "split_after_silence_minutes": meeting.split_after_silence_minutes}


def parse_minutes(text: str, minimum: float = 0.5, maximum: float = 180) -> float:
    """Minutes as a person types them ("5", "0.5" or "0,5"): a number from `minimum` to `maximum`."""
    try:
        value = float(str(text).strip().replace(",", "."))
    except ValueError:
        value = float("nan")
    if not minimum <= value <= maximum:  # also false for nan
        raise ValueError(f"Enter a number of minutes between {minimum:g} and {maximum:g} (not {str(text).strip()!r}).")
    return value


def slug(text: str, max_length: int = 24) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()  # é -> e
    value = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:max_length].strip("-")
    return value or "meeting"


def new_meeting_id(title: str) -> str:
    return f"{slug(title)}-{secrets.token_hex(3)}"


def safe_filename(text: str, max_length: int = 80) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", text)
    value = re.sub(r"\s+", " ", value).strip(" .")[:max_length].strip(" .")
    return value or "Meeting"
