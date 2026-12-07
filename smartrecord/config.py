"""Settings (config.json) and scheduled meetings (meetings.json), stored next to the app."""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import secrets
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger(__name__)

APP_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = APP_DIR / "config.json"
MEETINGS_FILE = APP_DIR / "meetings.json"
LOG_DIR = APP_DIR / "logs"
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


def save_config(cfg: dict) -> None:
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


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


def load_meetings() -> list[Meeting]:
    if not MEETINGS_FILE.exists():
        return []
    data = json.loads(MEETINGS_FILE.read_text(encoding="utf-8"))
    return [Meeting(**item) for item in data]


def save_meetings(meetings: list[Meeting]) -> None:
    MEETINGS_FILE.write_text(
        json.dumps([asdict(m) for m in meetings], indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def find_meeting(meeting_id: str) -> Meeting | None:
    return next((m for m in load_meetings() if m.id == meeting_id), None)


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
