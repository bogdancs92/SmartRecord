"""Which recording file belongs to a meeting.

A recording is saved under a name made of the date and the meeting title, but that is not enough to be sure: a
meeting can start earlier, a recording can begin later, and a title can be used twice. So when a scheduled recording
is saved, the session also writes its meeting id and file in this local index (DATA_DIR/recordings.json). That is what
lets the window put an "Upload" button on the line of a meeting that is over.

Older recordings, saved before this index existed, are found by their name: the title and a date around the meeting's
start. The index is local to the computer that recorded the file (a path of another computer would be meaningless), so
the shared meeting list only holds the YouTube URL once an upload succeeded.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path

from . import config

INDEX_FILE = config.DATA_DIR / "recordings.json"
VIDEO_SUFFIXES = (".mp4", ".m4a")


@dataclass
class Entry:
    """One saved recording of a meeting."""

    path: str = ""
    title: str = ""
    saved_at: str = ""  # local time, ISO
    youtube_url: str = ""
    youtube_video_id: str = ""
    youtube_channel: str = ""

    def exists(self) -> bool:
        try:
            path = Path(self.path)
            return bool(self.path) and path.is_file() and path.stat().st_size > 0
        except OSError:
            return False


def _entry(data: dict) -> Entry:
    known = {item.name for item in fields(Entry)}
    if not isinstance(data, dict):
        return Entry()
    return Entry(**{key: str(value) for key, value in data.items() if key in known})


def _load() -> dict[str, list[Entry]]:
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    meetings = data.get("meetings") if isinstance(data, dict) else None
    result: dict[str, list[Entry]] = {}
    for meeting_id, items in (meetings.items() if isinstance(meetings, dict) else ()):
        if isinstance(items, list):
            result[str(meeting_id)] = [_entry(item) for item in items]
    return result


def _save(index: dict[str, list[Entry]]) -> None:
    INDEX_FILE.parent.mkdir(parents=True, exist_ok=True)
    data = {"meetings": {meeting_id: [asdict(entry) for entry in entries]
                         for meeting_id, entries in sorted(index.items())}}
    temp = INDEX_FILE.with_name(f"{INDEX_FILE.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, INDEX_FILE)


def register(meeting_id: str, path: Path, title: str = "") -> None:
    """Notes the file a scheduled recording was just saved as. Raises OSError when the index cannot be written; the
    recording itself is never affected."""
    if not meeting_id:
        return
    index = _load()
    entries = index.setdefault(meeting_id, [])
    name = str(Path(path))
    for entry in entries:
        if entry.path == name:
            entry.title = entry.title or title
            break
    else:
        entries.append(Entry(path=name, title=title,
                             saved_at=datetime.now().astimezone().isoformat(timespec="seconds")))
    _save(index)


def mark_uploaded(meeting_id: str, path: Path, url: str, video_id: str, channel: str) -> None:
    """Keeps the URL next to the local file too, so the window can show it even if the shared list cannot be written
    for a moment."""
    if not meeting_id:
        return
    index = _load()
    entries = index.setdefault(meeting_id, [])
    name = str(Path(path))
    entry = next((item for item in entries if item.path == name), None)
    if entry is None:
        entry = Entry(path=name, saved_at=datetime.now().astimezone().isoformat(timespec="seconds"))
        entries.append(entry)
    entry.youtube_url, entry.youtube_video_id, entry.youtube_channel = url, video_id, channel
    _save(index)


def latest(meeting_id: str) -> Entry | None:
    entries = _load().get(meeting_id) or []
    return entries[-1] if entries else None


def _video_files(folder: Path) -> list[Path]:
    try:
        candidates = list(folder.iterdir())
    except OSError:
        return []
    files = []
    for path in candidates:
        try:
            if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES and path.stat().st_size > 0:
                files.append(path)
        except OSError:
            continue
    return files


def _title_key(title: str) -> str:
    # The recording name is at most 80 characters and starts with "YYYY-MM-DD HH-MM ": keep the part that always
    # fits in it, so a long title is still recognised.
    return config.safe_filename(title, max_length=60).casefold()


def _recording_date(path: Path) -> datetime | None:
    try:
        return datetime.strptime(path.stem[:10], "%Y-%m-%d")
    except ValueError:
        return None


def _matches(meeting: config.Meeting, path: Path) -> bool:
    """A recording of this meeting by its name: the meeting title appears in it, and it was recorded around the
    meeting's date (a recording may start before midnight, or after a late meeting)."""
    if _title_key(meeting.title) not in path.stem.casefold():
        return False
    try:
        start = datetime.fromisoformat(meeting.start)
    except ValueError:
        return True
    recorded = _recording_date(path)
    if recorded is None:
        return True
    return abs((recorded.date() - start.date()).days) <= 1


def _best_match(meeting: config.Meeting, files: list[Path]) -> Path | None:
    def modified(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    found = [path for path in files if _matches(meeting, path)]
    return max(found, key=modified, default=None)


def find_many(meetings: list[config.Meeting], cfg: dict) -> dict[str, Entry]:
    """For each meeting, the recording to offer for upload: the last indexed file that still exists, or the best
    older file found by name. The recordings folder is read once for all the meetings."""
    index = _load()
    folder = config.recordings_dir(cfg)
    files: list[Path] | None = None
    result: dict[str, Entry] = {}
    for meeting in meetings:
        entries = index.get(meeting.id) or []
        entry = next((item for item in reversed(entries) if item.exists()), None)
        if entry is not None:
            result[meeting.id] = entry
            continue
        if files is None:
            files = _video_files(folder)
        path = _best_match(meeting, files)
        if path is not None:
            result[meeting.id] = Entry(path=str(path), title=meeting.title)
            continue
        # No file (it may have been moved or deleted), but a previous upload still has a URL worth showing.
        with_url = next((item for item in reversed(entries) if item.youtube_url), None)
        if with_url is not None:
            result[meeting.id] = with_url
    return result


@dataclass
class Found:
    """A video in the recordings folder that no meeting in the list accounts for yet."""

    path: str
    title: str
    recorded_at: datetime


def _file_key(path: str | Path) -> str:
    """The same file is one file however its path is spelled (Windows ignores the case)."""
    return os.path.normcase(os.path.abspath(str(path)))


def _describe(path: Path) -> Found:
    """A recording's title and when it was made: from its name ("2026-12-08 14-02 Weekly sync.mp4"), or else from when
    the file was last changed."""
    stem = path.stem
    recorded = None
    if len(stem) > 16:
        try:
            recorded = datetime.strptime(stem[:16], "%Y-%m-%d %H-%M")
        except ValueError:
            pass
    if recorded is None:
        try:
            recorded = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            recorded = datetime.now()
    title = stem[17:].strip() if len(stem) > 17 and stem[16] == " " else stem.strip()
    return Found(str(path), title or "Recording", recorded)


def _is_over(meeting: config.Meeting, now: datetime) -> bool:
    """Whether the list shows this meeting as done. A recurring meeting is never done (it always has a next time), so
    its old recordings have to become lines of their own to be uploadable."""
    if meeting.repeat != "once":
        return False
    try:
        return datetime.fromisoformat(meeting.start) < now
    except ValueError:
        return False


def unlisted(cfg: dict, meetings: list[config.Meeting], now: datetime | None = None) -> list[Found]:
    """Videos in the recordings folder that no over meeting accounts for, newest first. A file is accounted for when
    the index gives it to a meeting that is over and still in the list, or when an older over meeting's title and date
    match it. The session registers every file it saves, so this is normally only about recordings made before the
    index existed (or by hand), and about recordings of recurring meetings: those are never done, so each recording
    becomes a done line of its own."""
    now = now or datetime.now()
    index = _load()
    files = _video_files(config.recordings_dir(cfg))
    claimed: set[str] = set()
    older: list[config.Meeting] = []
    for meeting in meetings:
        entries = index.get(meeting.id) or []
        here = [entry for entry in entries if entry.exists()]
        if here:
            if _is_over(meeting, now):
                claimed.update(_file_key(entry.path) for entry in here)
        elif _is_over(meeting, now):
            older.append(meeting)
    # A recording of a meeting that was saved before the index existed is matched by its name and date. Do that for
    # every over meeting without a file first, so that such a file is not also added as a line of its own.
    for meeting in older:
        path = _best_match(meeting, [file for file in files if _file_key(file) not in claimed])
        if path is not None:
            claimed.add(_file_key(path))
    return sorted((_describe(file) for file in files if _file_key(file) not in claimed),
                  key=lambda found: found.recorded_at, reverse=True)


def find(meeting: config.Meeting, cfg: dict) -> Entry | None:
    return find_many([meeting], cfg).get(meeting.id)
