"""What a recording session is doing, written into the meeting list so that the other computers can see it.

Whatever started the session (a scheduled meeting, Join & record now, recording what is already open), its computer has
a line in the list's "activity" while it lasts: waiting for the start, recording, saving. The line is taken out when the
session ends.

A thread of its own writes it, so that a slow or unreachable share can never hold a recording back. The line is renewed
every minute: one that is not renewed any more belongs to a computer that stopped for good (switched off, crashed), and
the other computers show it as out of date instead of "recording".
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .config import Activity

log = logging.getLogger(__name__)

WAITING, RECORDING, SAVING = "waiting", "recording", "saving"  # what a session can be doing (as for the tray icon)
HEARTBEAT_SECONDS = 60  # a line is renewed this often while the session lasts
RETRY_SECONDS = 15  # or after this long when the list could not be written (a share that is busy or down)
STALE_SECONDS = 300  # a line that was not renewed for this long is out of date
STOP_WAIT_SECONDS = 15  # how long the end of a session waits for its line to be taken out of the list
DOING = {WAITING: "waiting for the start of", RECORDING: "recording", SAVING: "saving the recording of"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _local(text: str) -> datetime | None:
    """A time written in the list, as local time (None when it is not a time)."""
    try:
        return datetime.fromisoformat(text).astimezone()
    except (ValueError, OverflowError, OSError):
        return None


def _clock(when: datetime, now: datetime) -> str:
    """"14:02", with the day when it is not today."""
    return f"{when:%H:%M}" if when.date() == now.date() else f"{when:%a %d %b %H:%M}"


def describe(activity: Activity | None, now: datetime | None = None) -> tuple[str, str]:
    """How a computer shows to the others: ("recording" | "waiting" | "stale" | "idle", text).
    "stale": its line was not renewed for a while, so it stopped without saying so."""
    if activity is None:
        return "idle", "not recording"
    now = (now or datetime.now()).astimezone()
    since, seen = _local(activity.since), _local(activity.seen)
    doing = f"{DOING.get(activity.state, activity.state)} '{activity.title}'"
    if seen is None or (now - seen).total_seconds() > STALE_SECONDS:
        last = f" since {_clock(seen, now)}" if seen else ""
        return "stale", f"no news{last} (was {doing})"
    began = f" since {_clock(since, now)}" if since else ""
    return (WAITING if activity.state == WAITING else RECORDING), f"{doing}{began}"


class Reporter:
    """Writes into the meeting list what this computer's session is doing (see the top of this file)."""

    def __init__(self, path: Path, computer: str, title: str) -> None:
        self.path, self.computer, self.title = path, computer, title
        self._lock = threading.Lock()
        self._wake = threading.Event()  # the session said something new, or it is over
        self._state, self._since = "", ""
        self._stopping = False
        self._written = False  # a line of this session is in the list
        self._failed = False  # the last try did not work
        self._thread = threading.Thread(target=self._run, name="activity", daemon=True)

    def start(self, state: str = WAITING) -> Reporter:
        self.set(state)
        self._thread.start()
        return self

    def set(self, state: str) -> None:
        """The session is now `state` (waiting, recording or saving)."""
        with self._lock:
            if state == self._state:
                return
            self._state, self._since = state, _now()
        self._wake.set()

    def stop(self) -> None:
        """The session is over: takes this computer's line out of the list, waiting a little for that."""
        with self._lock:
            self._stopping = True
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(STOP_WAIT_SECONDS)

    def _run(self) -> None:
        while not self._send():
            self._wake.wait(RETRY_SECONDS if self._failed else HEARTBEAT_SECONDS)
            self._wake.clear()

    def _send(self) -> bool:
        """Writes the line as it is now, or takes it out when the session is over. True once it is over."""
        with self._lock:
            state, since, stopping = self._state, self._since, self._stopping
        try:
            if stopping:
                if self._written:
                    config.set_activity(self.path, self.computer, None)
            elif state:
                config.set_activity(self.path, self.computer, Activity(state, self.title, since, _now()))
                self._written = True
        except Exception as exc:  # noqa: BLE001 - this is an extra: whatever goes wrong here, the session goes on
            (log.debug if self._failed else log.warning)(
                "The meeting list could not be told what this computer is doing (the other computers do not see "
                "it): %s", exc)
            self._failed = True
        else:
            if self._failed:
                log.info("The meeting list is told what this computer is doing again")
            self._failed = False
        return stopping


class _NoReport:
    """Stands in for a Reporter when nothing is reported: a session that has not started, or tests."""

    def set(self, state: str) -> None:
        pass

    def stop(self) -> None:
        pass


NO_REPORT = _NoReport()


def start(cfg: dict, title: str) -> Reporter | _NoReport:
    """Starts telling the meeting list that this computer's session is waiting for the start."""
    try:
        return Reporter(config.list_file(cfg), config.computer_name(), title).start()
    except Exception as exc:  # noqa: BLE001 - see _send
        log.warning("This computer's activity will not be shown to the other computers: %s", exc)
        return NO_REPORT
