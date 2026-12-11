"""Settings (config.json), the meeting list, and this computer's own schedule.

The meeting list is ONE file, chosen in the settings ("meeting_file"): every computer points at the same file, for
example on a network share (empty = a file on this PC). It holds the computers that use it and the meetings. Each
meeting is assigned to one computer. That computer schedules it in the Windows Task Scheduler and writes its own name
in the meeting's "received_by": the window shows green once the computer a meeting is assigned to has it, and orange
until then.

Every computer looks at the file every minute and changes it only when it has something to report. A change is made
on the latest content of the file, one computer at a time (a lock file next to the list), so changes are not lost.

Instead of a file, "meeting_file" can be the address of a SmartRecord server (server/): the list is then kept there, with
a web page to see and edit it. The key the server asks for is in "meeting_server_key". Nothing else changes: the list
is read and changed in the same way (read_list, update_list); only where it is kept differs (see ServerList).

The same server can also keep the settings the computers have in common (the YouTube client, the recording options...),
in a second document that is never read with the list. A computer takes them when the user asks (fetch_pull, then
apply_pull); the server never changes a computer's settings by itself.

A computer that runs a recording session, started by a meeting or by hand, also writes what it is doing ("activity":
waiting for the start, recording...) so that the other computers can see it (activity.py).

local.json is this computer's own copy of the meetings it scheduled: a recording starts from this copy, so it does not
need the list to be reachable at meeting time.
"""
from __future__ import annotations

import contextlib
import copy
import http.client
import json
import logging
import os
import platform
import random
import re
import secrets
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

log = logging.getLogger(__name__)

FROZEN = bool(getattr(sys, "frozen", False))  # True inside the packaged SmartRecord.exe
# Where the program lives: the project folder, or the folder SmartRecord.exe is installed in.
PROGRAM_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent.parent
# Where settings, the schedule and logs live: next to the sources while developing, per user once installed
# (the install folder is read-only for normal users).
DATA_DIR = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "SmartRecord"
    if FROZEN
    else PROGRAM_DIR
)
CONFIG_FILE = DATA_DIR / "config.json"
LOCAL_FILE = DATA_DIR / "local.json"  # this computer's own copy of what it scheduled (see Local)
DEFAULT_LIST_FILE = DATA_DIR / "meeting-list.json"  # the meeting list while "meeting_file" is empty
LOG_DIR = DATA_DIR / "logs"
STATUS_FILE = LOG_DIR / "status.json"
WHEN_DONE_FILE = DATA_DIR / "when_done.json"  # the window's box: what the computer does once a recording is saved
WHEN_DONE_CHOICES = ("nothing", "shut down", "hibernate", "sleep")
# Google OAuth for YouTube uploads: the token of the channel the user connected, and the "Desktop app" client of the
# Google Cloud project (or a client_secret.json downloaded from it, put next to config.json).
YOUTUBE_TOKEN_FILE = DATA_DIR / "youtube_token.json"
YOUTUBE_CLIENT_FILE = DATA_DIR / "client_secret.json"
YOUTUBE_PRIVACY = ("private", "unlisted", "public")
LOCK_WAIT_SECONDS = 10  # how long a change waits for another computer to finish its own
LOCK_STALE_SECONDS = 120  # a lock this old was left by a computer that stopped in the middle of a change
SERVER_TIMEOUT_SECONDS = 10  # how long a request to the server waits for its answer
SERVER_TRIES = 8  # how often a change is made again because another computer changed the list at the same moment
SERVER_ADDRESS = re.compile(r"^https?://", re.IGNORECASE)
# The settings that say where THIS computer finds the list: the server does not keep them for the others (the same
# names are in server/api.php, and a test checks that the two lists are the same).
NOT_SHARED = ("meeting_file", "meeting_server_key")

# Every setting is documented in README.md.
DEFAULT_CONFIG: dict = {
    "meeting_file": "",  # the meeting list file, shared by the computers; "" = a list kept on this PC
    "meeting_server_key": "",  # the key of the SmartRecord server, when "meeting_file" is the address of one
    "recordings_dir": "",
    "display_name": "",
    "meeting_browser": "default",  # how meetings open: "default" (as Windows opens the link), "chrome" or "inapp"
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
    # YouTube uploads. Create an OAuth client of type "Desktop app" in Google Cloud and paste its id and secret here
    # (or put the downloaded client_secret.json next to config.json); then connect the channel in Settings.
    "youtube_client_id": "",
    "youtube_client_secret": "",
    "youtube_privacy": "private",  # what an uploaded video is: private (default), unlisted or public
    "youtube_category_id": "22",  # YouTube category: 22 = People & Blogs, 28 = Science & Technology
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
    cfg.pop("meeting_folder", None)  # a setting of an earlier version: the list is now one file ("meeting_file")
    if set(DEFAULT_CONFIG) - set(stored):
        save_config(cfg)
    return cfg


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)  # the data folder does not exist before the first run
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def save_config(cfg: dict) -> None:
    _write_json(CONFIG_FILE, cfg)


def read_when_done() -> str:
    """What the computer does once a recording is saved, as the window's box left it in WHEN_DONE_FILE: "nothing"
    unless the file holds one of WHEN_DONE_CHOICES (or cannot be read)."""
    try:
        choice = json.loads(WHEN_DONE_FILE.read_text(encoding="utf-8")).get("when_done")
    except (OSError, ValueError, AttributeError):
        return "nothing"
    return choice if choice in WHEN_DONE_CHOICES else "nothing"


def write_when_done(choice: str) -> None:
    _write_json(WHEN_DONE_FILE, {"when_done": choice})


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


def computer_name() -> str:
    """How this computer is named in the meeting list: its Windows computer name."""
    return (os.environ.get("COMPUTERNAME") or platform.node() or "this PC").strip()


def same_computer(a: str, b: str) -> bool:
    """Windows computer names are not case-sensitive."""
    return a.strip().casefold() == b.strip().casefold()


@dataclass
class Meeting:
    id: str
    title: str
    link: str
    start: str  # local time, "YYYY-MM-DDTHH:MM"
    repeat: str = "once"  # once | daily | weekdays | weekly | biweekly
    # This meeting's own "stop after N minutes without sound"; None = the setting in config.json.
    split_after_silence_minutes: float | None = None
    computer: str = ""  # the computer that records it
    received_by: str = ""  # the computer that scheduled it: it is green once this is the same as `computer`
    problem: str = ""  # why `computer` could not schedule it (it stays orange)
    # The YouTube video this meeting's recording was uploaded to (written into the shared list, so all computers see
    # it). Empty until an upload succeeds.
    youtube_url: str = ""
    youtube_video_id: str = ""
    youtube_channel: str = ""
    youtube_uploaded_at: str = ""


@dataclass
class Activity:
    """What a computer is doing now: the recording session it runs, however it was started (a scheduled meeting, Join &
    record now, or recording what is already open). The computer writes it in the meeting list while the session
    lasts, and takes it out when the session ends, so that the other computers can see it."""

    state: str  # "waiting" (for the start: nobody has talked yet), "recording" or "saving"
    title: str  # what it records
    since: str  # when it got into this state (UTC: "2026-12-08T13:02:23+00:00", so a time zone does not matter)
    seen: str  # when it last said so: every minute while the session lasts. A line that is not renewed is out of date


@dataclass
class MeetingList:
    """What the meeting list file holds."""

    computers: list[str] = field(default_factory=list)  # the computers that use the list
    meetings: list[Meeting] = field(default_factory=list)
    activity: dict[str, Activity] = field(default_factory=dict)  # by computer: only those with a session running

    def get(self, meeting_id: str) -> Meeting | None:
        return next((m for m in self.meetings if m.id == meeting_id), None)

    def computer_named(self, name: str) -> str | None:
        """The way the list spells a computer's name (the case may differ), or None if it is not in the list."""
        return next((c for c in self.computers if same_computer(c, name)), None)

    def add_computer(self, name: str) -> None:
        if self.computer_named(name) is None:
            self.computers.append(name)

    def activity_of(self, name: str) -> Activity | None:
        return next((a for key, a in self.activity.items() if same_computer(key, name)), None)

    def set_activity(self, name: str, activity: Activity | None) -> None:
        """Sets what a computer is doing (None: nothing, its line is taken out)."""
        for key in [key for key in self.activity if same_computer(key, name)]:
            del self.activity[key]
        if activity is not None:
            self.activity[name] = activity


@dataclass
class Local:
    """This computer's own copy of the meetings it scheduled, kept in local.json."""

    copies: dict[str, Meeting] = field(default_factory=dict)  # by id


class ListError(OSError):
    """The meeting list, or this computer's schedule, cannot be read or saved right now."""


# -- the meeting list file -------------------------------------------------------------------------------------------

def list_file(cfg: dict) -> Path | ServerList:
    """Where the meeting list is kept: the file in the "meeting_file" setting, this computer's own file when that is
    empty, or a SmartRecord server when it is an address (http:// or https://)."""
    setting = str(cfg.get("meeting_file") or "").strip().strip('"').strip()
    if not setting:
        return DEFAULT_LIST_FILE
    if SERVER_ADDRESS.match(setting):
        return ServerList(setting.rstrip("/"), str(cfg.get("meeting_server_key") or "").strip())
    path = Path(os.path.expandvars(setting)).expanduser()
    return path if path.is_absolute() else DATA_DIR / path


def is_shared(cfg: dict) -> bool:
    """True when the list is in a file chosen in the settings, which the other computers can use."""
    return bool(str(cfg.get("meeting_file") or "").strip())


def _is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def _meeting_from(data: dict) -> Meeting:
    known = {f.name for f in fields(Meeting)}  # fields a newer version may have added are ignored
    return Meeting(**{key: value for key, value in data.items() if key in known})


def _activity_from(data) -> dict[str, Activity]:
    """The activity lines of a file. They are only there to be shown: a line that cannot be understood is left out,
    it never makes the list unreadable (a missing "activity" is a list that has none)."""
    known = {f.name for f in fields(Activity)}
    found: dict[str, Activity] = {}
    for name, item in (data.items() if isinstance(data, dict) else ()):
        if isinstance(item, dict) and known <= item.keys():
            found[str(name)] = Activity(**{key: str(item[key]) for key in known})
    return found


def _content(listing: MeetingList) -> dict:
    """What is written to the file: always in the same order, so that only real changes change the file."""
    activity = sorted(listing.activity.items(), key=lambda item: item[0].casefold())
    return {"computers": sorted(listing.computers, key=str.casefold),
            "activity": {name: asdict(a) for name, a in activity},
            "meetings": [asdict(m) for m in sorted(listing.meetings, key=lambda m: (m.start, m.id))]}


def _list_from(data: dict) -> MeetingList:
    """The meeting list a JSON document holds. Raises ValueError, TypeError, KeyError or AttributeError when the
    document is not one."""
    return MeetingList([str(name) for name in data["computers"]],
                       [_meeting_from(item) for item in data["meetings"]],
                       _activity_from(data.get("activity")))


def read_list(path: Path | ServerList) -> MeetingList:
    """Reads the meeting list (a file, or a server). Raises ListError when it cannot be reached or read: then nothing
    may be concluded from it. A file that does not exist yet is an empty list, if its folder (or the folder above it,
    which is then where the list's folder is created) can be reached."""
    if isinstance(path, ServerList):
        return path.read()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if not _is_dir(path.parent) and not _is_dir(path.parent.parent):
            raise ListError(f"the folder {path.parent} cannot be reached") from None
        return MeetingList()
    except OSError as exc:
        raise ListError(f"could not read {path}: {exc.strerror or exc}") from exc
    try:
        return _list_from(json.loads(text))
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ListError(f"{path} is damaged ({exc}); fix or delete it") from exc


def _save_file(path: Path, data) -> None:
    """Saves a file in one step (a temporary file renamed over the old one), so that nobody reads half of it."""
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for attempt in range(10):
            try:
                os.replace(temp, path)
                return
            except PermissionError:  # another computer has the file open to read it, for a moment
                if attempt == 9:
                    raise
                time.sleep(0.2)
    except OSError as exc:
        with contextlib.suppress(OSError):
            temp.unlink(missing_ok=True)
        raise ListError(f"could not save {path}: {exc.strerror or exc}") from exc


def _ensure_folder(path: Path) -> None:
    """Creates the list's folder when the folder above it exists. A place that cannot be reached (a share that is down,
    a mistyped drive) is not created."""
    folder = path.parent
    if _is_dir(folder):
        return
    if not _is_dir(folder.parent):
        raise ListError(f"the folder {folder} cannot be reached")
    try:
        folder.mkdir()
    except OSError as exc:
        raise ListError(f"could not create {folder}: {exc.strerror or exc}") from exc


@contextlib.contextmanager
def _one_at_a_time(path: Path):
    """Makes the computers take turns to change the list: whoever creates the lock file next to it goes first."""
    lock = path.with_name(f"{path.name}.lock")
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError):  # taken by another computer (Windows says "denied" while it deletes)
            with contextlib.suppress(OSError):
                if time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS:
                    lock.unlink(missing_ok=True)  # left behind by a computer that stopped in the middle of a change
                    continue
            if time.monotonic() > deadline:
                raise ListError(f"could not change {path.name}: another computer is changing it, or its folder is "
                                "read-only. Try again in a moment") from None
            time.sleep(0.2)
        except OSError as exc:
            raise ListError(f"could not lock {path}: {exc.strerror or exc}") from exc
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            lock.unlink(missing_ok=True)


def update_list(path: Path | ServerList, change) -> MeetingList:
    """Applies change(list) to the latest content of the list and saves the result when it is different. Computers take
    turns, so a change made at the same moment by another computer is not lost. Whatever change() raises leaves the
    list as it was. Returns the list as it is now."""
    if isinstance(path, ServerList):
        return path.update(change)
    _ensure_folder(path)
    with _one_at_a_time(path):
        listing = read_list(path)
        before = _content(listing)
        change(listing)
        after = _content(listing)
        if after != before:
            _save_file(path, after)
        return listing


def set_activity(path: Path, computer: str, activity: Activity | None) -> None:
    """Writes into the list what `computer` is doing now (and that it uses the list), or, with None, that it is doing
    nothing. Taking a line out never creates the file. Raises ListError when the list cannot be changed right now."""

    def change(listing: MeetingList) -> None:
        if activity is not None:
            listing.add_computer(computer)
        listing.set_activity(computer, activity)

    update_list(path, change)


def start_list_from(old_cfg: dict, new_cfg: dict) -> int:
    """After the file was changed in the settings: a file that does not exist yet starts as a copy of the current
    list, so the meetings follow; one that exists is used as it is. Returns the number of meetings copied. Raises
    ListError, having written nothing, when the new file cannot be reached."""
    new_path, old_path = list_file(new_cfg), list_file(old_cfg)
    if new_path == old_path:
        return 0
    read_list(new_path)  # raises when it cannot be reached or read
    if new_path.exists():
        return 0
    try:
        old = read_list(old_path)
    except ListError:
        return 0  # the old list cannot be read now: the new file starts empty
    if not old.meetings:
        return 0

    def copy_all(listing: MeetingList) -> None:
        listing.computers = list(old.computers)
        listing.meetings = copy.deepcopy(old.meetings)

    update_list(new_path, copy_all)
    return len(old.meetings)


# -- the meeting list on a server ------------------------------------------------------------------------------------

class _Conflict(Exception):
    """The server refused a change: another computer changed the list since it was read."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an error here: the key must not follow a request to an address the user did not choose."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _why(exc: BaseException) -> str:
    """Why a request failed, in words a person can read."""
    reason = getattr(exc, "reason", exc)  # a URLError keeps the cause in .reason
    if isinstance(reason, TimeoutError):
        return f"no answer within {SERVER_TIMEOUT_SECONDS} seconds"
    return str(getattr(reason, "strerror", None) or reason)


@dataclass(frozen=True)
class ServerList:
    """The meeting list kept on a SmartRecord server (server/api.php, a PHP file for a web host) instead of in a file;
    read_list and update_list use it as they use a file. The server holds one document, the same as the file, with a
    revision: GET api.php reads it, POST api.php replaces it. A change is made on the latest revision. When another
    computer changed the list at the same moment the server refuses it, and it is made again on what that computer
    left: no change is lost, as with the lock file of a shared file."""

    url: str  # the server's address, without a slash at the end
    key: str = field(default="", repr=False, compare=False)  # what the server asks for (never shown)

    def __str__(self) -> str:
        return self.url

    @property
    def endpoint(self) -> str:
        """Where the API is: api.php next to the web page (an address that already ends with .php is used as it is)."""
        return self.url if self.url.lower().endswith(".php") else f"{self.url}/api.php"

    def is_dir(self) -> bool:
        return False

    def exists(self) -> bool:
        """True when the server already holds a list: a new server holds an empty one."""
        listing = self.read()
        return bool(listing.computers or listing.meetings)

    def read(self) -> MeetingList:
        return self._parse(self._ask("GET")[0])

    def update(self, change) -> MeetingList:
        """What update_list does, on the server. Raises ListError when the list cannot be read or saved."""
        for _ in range(SERVER_TRIES):
            data, revision = self._ask("GET")
            listing = self._parse(data)
            before = _content(listing)
            change(listing)
            after = _content(listing)
            if after == before:
                return listing
            if not revision:
                raise ListError("the server did not say which version of the list this is: is that the address of a "
                                "SmartRecord server?")
            try:
                self._ask("POST", after, revision)
            except _Conflict:
                time.sleep(random.uniform(0.05, 0.3))  # so that two computers do not collide again at once
                continue
            return listing
        raise ListError("could not change the list on the server: other computers keep changing it. Try again in a "
                        "moment")

    def _parse(self, data) -> MeetingList:
        try:
            return _list_from(data)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ListError(f"the server did not answer with a meeting list ({exc}): is that the address of a "
                            "SmartRecord server?") from exc

    def read_settings(self) -> dict:
        """The settings the server keeps for all the computers (none yet = an empty dict). Raises ListError when they
        cannot be read, or when the server is older than this program: it then answers with the meeting list."""
        data = self._ask("GET", doc="settings")[0]
        if not isinstance(data, dict):
            raise ListError("the server did not answer with settings: is that the address of a SmartRecord server?")
        if "meetings" in data and "computers" in data:  # an older api.php answers with the list, whatever is asked
            raise ListError("the server does not keep settings for the computers: it is older than this program. "
                            "Upload the new api.php and index.php of the server/ folder, then try again")
        return data

    def _ask(self, method: str, content: dict | None = None, revision: str = "",
             doc: str = "list") -> tuple[dict, str]:
        """One request to the server, about the meeting list ("list") or about the settings of the computers
        ("settings"). Returns the JSON it answered and the revision of the document (its ETag). Raises _Conflict when a
        change was refused because the document had changed, and ListError for anything else."""
        # The key travels in a header of its own: some web hosts do not pass "Authorization" on to PHP.
        headers = {"X-SmartRecord-Key": self.key, "Accept": "application/json", "User-Agent": "SmartRecord"}
        body = None
        if content is not None:
            body = json.dumps(content, ensure_ascii=False).encode("utf-8")
            headers.update({"Content-Type": "application/json; charset=utf-8", "If-Match": revision})
        try:
            url = self.endpoint if doc == "list" else f"{self.endpoint}?doc={doc}"
            request = urllib.request.Request(url, body, headers, method=method)
            with _OPENER.open(request, timeout=SERVER_TIMEOUT_SECONDS) as answer:
                raw, etag = answer.read(), answer.headers.get("ETag", "")
        except urllib.error.HTTPError as exc:  # the server answered, with a refusal
            try:
                if exc.code == 412:
                    raise _Conflict from None
                raise ListError(self._refusal(exc)) from None
            finally:
                exc.close()
        except (OSError, http.client.HTTPException) as exc:  # a URLError is an OSError
            raise ListError(f"the server cannot be reached: {_why(exc)}") from exc
        except ValueError as exc:  # an address urllib cannot use
            raise ListError(f"this cannot be used as the address of a server ({exc})") from exc
        try:
            return json.loads(raw.decode("utf-8")), etag
        except ValueError:
            raise ListError(f"the server did not answer with {'a meeting list' if doc == 'list' else 'settings'}: is "
                            "that the address of a SmartRecord server?") from None

    @staticmethod
    def _refusal(exc: urllib.error.HTTPError) -> str:
        """What a refusal from the server means."""
        if exc.code == 401:
            return "the server refused the key: check the server key in Settings"
        if exc.code == 403:  # api.php answers a wrong key with 401: a 403 is the web host (a firewall) refusing the request
            return "the server answered 403: the web host refused the request (a firewall?), it is not the key"
        if 300 <= exc.code < 400:
            return f"the server sends us to {exc.headers.get('Location') or 'another address'}: use that address in " \
                   "Settings"
        said = ""
        with contextlib.suppress(OSError, ValueError, AttributeError, http.client.HTTPException):
            said = str(json.loads(exc.read().decode("utf-8")).get("error") or "")
        return f"the server answered {exc.code}: {said or exc.reason}"


# -- the settings the computers have in common -----------------------------------------------------------------------

SECRET_SETTINGS = ("youtube_client_secret", "meeting_server_key")  # what a list on the screen does not show
# The YouTube channel connected on a computer (its youtube_token.json) can be kept on the server too, under this name
# in the settings, so that the other computers are connected to the same channel without asking Google again.
YOUTUBE_TOKEN_SETTING = "youtube_token"


@dataclass
class Pull:
    """What taking the settings of the server would do on this computer (see fetch_pull)."""

    changes: dict[str, tuple] = field(default_factory=dict)  # name -> (the value here now, the value of the server)
    same: list[str] = field(default_factory=list)  # kept by the server, and this computer already has them so
    left_out: dict[str, str] = field(default_factory=dict)  # name -> why it is not taken
    notes: list[str] = field(default_factory=list)  # what the user should know about what is taken

    @property
    def empty(self) -> bool:
        """True when the server keeps no settings at all."""
        return not (self.changes or self.same or self.left_out)


def _same_kind(value, default) -> bool:
    """True when `value` is the kind of value a setting takes (what its default is): text, a number, true or false, or
    a list of texts. A settings document is typed by a person, so a wrong kind must not reach config.json."""
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if isinstance(default, str):
        return isinstance(value, str)
    if isinstance(default, list):
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    return False


def fetch_pull(cfg: dict) -> Pull:
    """Reads the settings the server keeps for all the computers and works out what taking them would change here.
    Nothing is changed (apply_pull does that, once the user has seen it). `cfg` holds the address of the server and its
    key. Raises ListError when the list is not on a server, or the server cannot be asked."""
    remote = list_file(cfg)
    if not isinstance(remote, ServerList):
        raise ListError("the meeting list is not on a server: put the address of a SmartRecord server and its key in "
                        "Settings first")
    pull = Pull()
    for name, value in remote.read_settings().items():
        if name in NOT_SHARED:
            pull.left_out[name] = "it says where this computer finds the list"
        elif name == YOUTUBE_TOKEN_SETTING:
            _pull_channel(pull, value)
        elif name not in DEFAULT_CONFIG:
            pull.left_out[name] = "this version of SmartRecord has no such setting"
        elif not _same_kind(value, DEFAULT_CONFIG[name]):
            pull.left_out[name] = "the value is not the kind this setting takes"
        elif value == cfg.get(name, DEFAULT_CONFIG[name]):
            pull.same.append(name)
        else:
            pull.changes[name] = (cfg.get(name, DEFAULT_CONFIG[name]), value)
    if "youtube_client_id" in pull.changes and YOUTUBE_TOKEN_SETTING not in pull.changes and YOUTUBE_TOKEN_FILE.exists():
        pull.notes.append("The YouTube channel of this computer was connected with the client it has now: connect it "
                          "again (Settings, Connect YouTube channel) if uploads are refused.")
    return pull


def _pull_channel(pull: Pull, value) -> None:
    """The YouTube channel the server keeps: it is taken when it is another one than the channel connected here."""
    from . import youtube  # (youtube uses this module)

    token = youtube.token_from(value)
    if token is None:
        pull.left_out[YOUTUBE_TOKEN_SETTING] = "it is not the content of a youtube_token.json with a refresh token"
        return
    current = youtube.load_token()
    if current.refresh_token == token.refresh_token:
        pull.same.append(YOUTUBE_TOKEN_SETTING)
    else:
        pull.changes[YOUTUBE_TOKEN_SETTING] = (asdict(current) if current.connected else None, asdict(token))


def apply_pull(pull: Pull) -> dict:
    """Puts what a pull changes in config.json, on what the file holds now (a --set of this run is not saved), and the
    channel in youtube_token.json. Returns the settings as saved."""
    cfg = load_config()
    cfg.update({name: new for name, (_, new) in pull.changes.items() if name != YOUTUBE_TOKEN_SETTING})
    save_config(cfg)
    if YOUTUBE_TOKEN_SETTING in pull.changes:
        from . import youtube

        youtube.save_token(youtube.Token(**pull.changes[YOUTUBE_TOKEN_SETTING][1]))
    return cfg


def show_setting(name: str, value) -> str:
    """A value as a list on the screen shows it: a secret is only said to be there, a long value is cut."""
    if name in SECRET_SETTINGS:
        return "(set)" if value else "(empty)"
    if name == YOUTUBE_TOKEN_SETTING:  # the token itself is never shown, only whose channel it is
        return f"(channel: {value.get('channel_title') or value.get('channel_id') or 'not named'})" if value else "(none)"
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 60 else text[:57] + "..."


def describe_pull(pull: Pull) -> list[str]:
    """What a pull changes or leaves out, one line each (the window and the command line show the same lines)."""
    lines = [f"{name}: {show_setting(name, old)} -> {show_setting(name, new)}"
             for name, (old, new) in pull.changes.items()]
    if pull.same:
        lines.append(f"Already the same here: {', '.join(pull.same)}")
    lines += [f"Not taken, {name}: {why}" for name, why in pull.left_out.items()]
    return lines + pull.notes


# -- this computer's own copy ----------------------------------------------------------------------------------------

def load_local() -> Local:
    try:
        text = LOCAL_FILE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Local()
    except OSError as exc:
        raise ListError(f"could not read {LOCAL_FILE}: {exc.strerror or exc}") from exc
    try:
        data = json.loads(text)
        return Local({str(meeting_id): _meeting_from(item) for meeting_id, item in data["copies"].items()})
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ListError(f"{LOCAL_FILE} is damaged ({exc}); repair or delete it") from exc


def save_local(local: Local) -> None:
    _save_file(LOCAL_FILE, {"copies": {meeting_id: asdict(m) for meeting_id, m in sorted(local.copies.items())}})


def remember(meeting: Meeting) -> None:
    """Notes that this computer scheduled `meeting` (keeping a copy for the recordings)."""
    local = load_local()
    local.copies[meeting.id] = meeting
    save_local(local)


def forget(meeting_id: str) -> None:
    """Notes that this computer no longer schedules the meeting."""
    local = load_local()
    local.copies.pop(meeting_id, None)
    save_local(local)


def find_for_join(meeting_id: str, cfg: dict) -> tuple[Meeting | None, str]:
    """The meeting a scheduled entry records, and a note saying why it came from this computer's copy (or why it is
    None). The list decides when it can be read: a meeting taken off it, or given to another computer, is not recorded
    here. Without the list (the file unreachable) this computer's copy is used, so a recording does not depend on the
    shared file being reachable at that time."""
    try:
        saved = load_local().copies.get(meeting_id)
    except ListError as exc:
        return None, str(exc)
    try:
        listing = read_list(list_file(cfg))
    except ListError as exc:
        return saved, f"the meeting list cannot be read ({exc})"
    meeting = listing.get(meeting_id)
    if meeting is None:
        return None, "it was removed from the meeting list"
    if not same_computer(meeting.computer, computer_name()):
        return None, f"it is assigned to {meeting.computer or 'no computer'} now"
    return meeting, ""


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
