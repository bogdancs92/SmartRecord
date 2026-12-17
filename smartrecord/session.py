"""One recording session: join the meeting, record while people talk, stop when it is over.

Timeline:
  join -> wait until someone talks -> record -> silence for `split_after_silence_minutes`:
  save the file (cut after the last words) and end the session: nothing more is recorded or listened to.
  A file too short to keep (a chime, say) does not count: the session keeps waiting for real sound.
  The session also ends when the meeting window closes (Zoom, or the browser window of browser.py), after
  `leave_after_silence_minutes` of silence, after `max_hours`, or when asked to stop (GUI button / `smartrecord stop`).
  A browser window opened for the meeting is always closed when the session ends: it is full screen, without buttons.
"""
from __future__ import annotations

import collections
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path

from . import activity, browser, config, links, recordings, tray, winutil
from .recorder import Recording, find_ffmpeg
from .winaudio import SessionMeter, device_name

log = logging.getLogger(__name__)

POLL_SECONDS = 0.1
TALK_WINDOW_SECONDS = 2.0  # "someone is talking" = sound in >= 5 polls (0.5 s) within 2 s
TALK_MIN_POLLS = 5
MIN_SOUND_SECONDS = 3.0  # a file with less sound than this (e.g. one notification chime) is deleted
FALLBACK_TO_ANY_APP_AFTER = 120  # seconds without any sound session from the meeting app
WINDOW_GONE_SECONDS = 60  # meeting window must stay closed this long (breakout rooms recreate it)
BROWSER_START_SECONDS = 30  # a browser window that is gone this soon after it was opened did not start
BROWSER_SHOWS_WITHIN = 60  # seconds a browser has to show its window before we stop trying to put it on top


def _unique(path: Path) -> Path:
    candidate, n = path, 2
    while candidate.exists() or candidate.with_suffix(".m4a").exists():
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


def _minutes(value: float) -> str:
    return f"{value:g} min"


def silence_limits(cfg: dict) -> tuple[float, float]:
    """Seconds of silence after which a recording is closed, and after which the whole session ends.

    The session never gives up before the recording is closed: asking to wait 45 minutes of silence while
    `leave_after_silence_minutes` is 30 would otherwise end the session at 30.
    """
    split_after = float(cfg["split_after_silence_minutes"]) * 60
    leave_after = max(float(cfg["leave_after_silence_minutes"]) * 60, split_after)
    return split_after, leave_after


class Session:
    # What the icon in the notification area shows for each status written below, and what the meeting list says
    # this computer is doing (activity.py): the same three words. The window's icon follows the same table.
    ICON_STATES = tray.STATUS_KINDS

    def __init__(self, cfg: dict, title: str, link: str | None = None, apps: set[str] | None = None,
                 meeting_id: str = "", upload: bool = False):
        self.cfg = cfg
        self.title = title
        self.link = link
        self.meeting_id = meeting_id  # a scheduled meeting: its saved recording is noted for the list's Upload button
        self.upload = upload  # the window's "Upload to YouTube" box: each saved recording goes to YouTube at the end
        self.apps = {a.lower() for a in apps} if apps else None
        self.saved: list[Path] = []
        self.icon = tray.NO_ICON  # the notification-area icon, shown by run()
        self.report = activity.NO_REPORT  # tells the meeting list what this session does, started by run()
        self.window: browser.BrowserWindow | None = None  # the browser window opened for the meeting, if any

    # -- status shown by the GUI, by the icon in the notification area and to the other computers ----
    def _status(self, state: str, **extra) -> None:
        if state in self.ICON_STATES:
            self.icon.show(self.ICON_STATES[state])
            self.report.set(self.ICON_STATES[state])
        try:
            config.LOG_DIR.mkdir(parents=True, exist_ok=True)
            data = {"state": state, "title": self.title, "pid": os.getpid(), "since": time.time(), **extra}
            config.STATUS_FILE.write_text(json.dumps(data), encoding="utf-8")
        except OSError:
            pass

    # -- the meeting's own browser window (browser.py) ------------------------------------------------
    def _open(self, target) -> None:
        """Opens the meeting: in the browser window chosen in the settings, or the way Windows opens its link."""
        if target.browser:
            try:
                self.window = browser.open_window(target.browser, target.uri)
                log.info("Opened in %s, full screen", browser.LABELS[target.browser])
                return
            except (browser.BrowserError, OSError) as exc:
                log.warning("Could not open %s (%s): opening the link the usual way instead",
                            browser.LABELS[target.browser], exc)
        winutil.open_uri(target.uri)

    def _close_window(self) -> None:
        window, self.window = self.window, None
        if window is not None:
            log.info("Closing the browser window")
            window.close()

    def run(self) -> int:
        lock = winutil.SessionLock()
        if not lock.acquire(timeout_seconds=180):
            log.error("Another recording session is still running and did not stop; giving up.")
            return 2
        winutil.keep_awake(True)
        try:
            self.icon = tray.start(self.title, bool(self.cfg.get("tray_icon", True)))
            self.report = activity.start(self.cfg, self.title)
            return self._run(lock)
        finally:
            self._close_window()  # whatever went wrong: a full-screen window has no buttons to close it with
            self.icon.close()
            self._status("finished", files=[str(p) for p in self.saved])
            self.report.stop()  # before the lock is released: the next session writes its own line after this one's end
            lock.release()  # after this the next session may start at once; the upload does not need the lock
            self._upload_when_done()  # the PC stays awake meanwhile (keep_awake below)
            winutil.keep_awake(False)
            self._power_off_when_done()  # after the upload: a shutdown would stop it

    def _run(self, lock: winutil.SessionLock) -> int:
        cfg = self.cfg
        ffmpeg = find_ffmpeg(cfg["ffmpeg_path"])
        out_dir = config.recordings_dir(cfg)
        out_dir.mkdir(parents=True, exist_ok=True)

        apps, window_class, target = self.apps, None, None
        if self.link:
            target = links.resolve(self.link, cfg)
            if target.note:
                log.warning(target.note)
            if target.platform == "zoom" and window_class_present(target.meeting_window_class):
                log.info("Leaving the Zoom meeting that is already open, to join this one")
                winutil.close_apps(target.close_apps)
                time.sleep(3)
            log.info("Opening the meeting (%s): %s", target.platform, links.redact(target.uri))
            self._open(target)
            if apps is None:
                apps = target.apps
            window_class = target.meeting_window_class
        elif apps and apps & {a.lower() for a in cfg["zoom_audio_apps"]}:
            window_class = cfg.get("zoom_meeting_window_class") or None
        log.info("Listening for sound from: %s", ", ".join(sorted(apps)) if apps else "any app")
        log.info("Recordings folder: %s", out_dir)

        threshold = float(cfg["sound_threshold"])
        wait_limit = float(cfg["wait_for_sound_minutes"]) * 60
        split_after, leave_after = silence_limits(cfg)
        max_seconds = float(cfg["max_hours"]) * 3600
        tail = float(cfg["keep_after_last_sound_seconds"])

        meter = SessionMeter()
        started = time.monotonic()
        recording: Recording | None = None
        last_sound: float | None = None  # monotonic
        last_sound_epoch: float | None = None
        loud = collections.deque()
        apps_heard_from = False
        window_seen, window_missing_since, next_window_check = False, None, 0.0
        on_top, next_on_top = self.window is None, 0.0  # a browser window is put on top once it has appeared
        video_warned, part_sound = False, 0.0  # part_sound: seconds with sound in the current file
        reason, meeting_ended, silence_ended = None, False, False
        self._status("waiting")

        try:
            while reason is None:
                time.sleep(POLL_SECONDS)
                now = time.monotonic()
                level, device_index, found = meter.level(apps)
                apps_heard_from = apps_heard_from or found
                if apps and not apps_heard_from and now - started > FALLBACK_TO_ANY_APP_AFTER:
                    log.warning("No sound at all from %s so far; listening to every app instead",
                                ", ".join(sorted(apps)))
                    apps = None
                if level >= threshold:
                    last_sound, last_sound_epoch = now, time.time()
                    loud.append(now)
                    part_sound += POLL_SECONDS
                while loud and loud[0] < now - TALK_WINDOW_SECONDS:
                    loud.popleft()
                talking = len(loud) >= TALK_MIN_POLLS

                if not on_top and now >= next_on_top:
                    next_on_top = now + 1
                    on_top = self.window.bring_to_front()
                    if not on_top and now - started > BROWSER_SHOWS_WITHIN:
                        log.warning("The browser window did not appear: the recording shows what is on the screen")
                        on_top = True  # stop trying

                # --- is it over? ---------------------------------------------------
                if lock.stop_requested():
                    reason = "stop requested"
                elif now - started > max_seconds:
                    reason = f"maximum duration of {cfg['max_hours']} h reached"
                elif last_sound is None and now - started > wait_limit:
                    reason = f"nobody was heard during the first {_minutes(cfg['wait_for_sound_minutes'])}"
                elif last_sound is not None and now - last_sound > leave_after:
                    reason = f"silence for {_minutes(leave_after / 60)}"
                elif window_class and now >= next_window_check:
                    next_window_check = now + 2
                    if winutil.window_exists(window_class):
                        if not window_seen:
                            log.info("Joined: the meeting window is open")
                        window_seen, window_missing_since = True, None
                    elif window_seen:
                        window_missing_since = window_missing_since or now
                        if now - window_missing_since > WINDOW_GONE_SECONDS:
                            reason, meeting_ended = "the meeting window closed (meeting ended)", True
                elif self.window is not None and not self.window.running():
                    if now - started < BROWSER_START_SECONDS:
                        reason = "the browser window closed right after it opened (it could not start?)"
                    else:
                        reason = "the browser window was closed (meeting ended)"
                    meeting_ended = True
                if reason:
                    break

                # --- record while people talk ------------------------------------
                if recording is None and talking:
                    name = config.safe_filename(f"{datetime.now():%Y-%m-%d %H-%M} {self.title}")
                    device_id = meter.device_id(device_index)
                    recording = Recording(ffmpeg, _unique(out_dir / f"{name}.mp4"), cfg, device_id)
                    recording.start()
                    video_warned, part_sound = False, len(loud) * POLL_SECONDS
                    log.info("Sound detected: recording to %s (sound from %s)",
                             recording.output.name, device_name(device_id))
                    self._status("recording", file=str(recording.output))
                elif recording is not None and now - last_sound > split_after:
                    # The set silence has passed: save this recording and end the session, without waiting for sound.
                    limit = _minutes(cfg["split_after_silence_minutes"])
                    log.info("Silence for %s: stopping the recording", limit)
                    kept = self._finish(recording, last_sound_epoch, tail, part_sound)
                    recording = None
                    if kept:
                        reason, silence_ended = f"{limit} without sound: recording saved", True
                        break
                    self._status("in meeting, waiting for sound")  # too short to keep (a chime): keep listening
                if recording is not None and not video_warned and not recording.video_running():
                    log.warning("Screen capture stopped (screen locked?); the sound is still being recorded")
                    video_warned = True
        except KeyboardInterrupt:
            reason = "interrupted"
        finally:
            if recording is not None:
                self._finish(recording, last_sound_epoch, tail, part_sound)

        log.info("Session over: %s", reason)
        # Leave only when we decided it's over. After a manual stop, or after the silence limit (a pause can be
        # in the middle of the meeting), you stay in the meeting.
        manual_stop = reason in ("stop requested", "interrupted")
        if target and target.close_apps and cfg["leave_meeting_when_done"] and not (
                manual_stop or meeting_ended or silence_ended):
            log.info("Leaving the meeting (closing %s)", ", ".join(target.close_apps))
            winutil.close_apps(target.close_apps)
        self._close_window()  # always, also after a manual stop: a full-screen window has no buttons to leave with
        if not self.saved:
            log.info("No recording was made.")
        return 0 if self.saved else 1

    def _upload_when_done(self) -> None:
        """The "Upload to YouTube" box: each saved recording goes to the connected channel. A failure is only logged:
        the file stays on this computer, and the meeting list's Upload button can still be used."""
        if not (self.upload and self.saved):
            return
        from . import scheduler, youtube

        cfg = config.load_config()
        token = youtube.load_token()
        if not token.connected:
            log.warning("Not uploaded: no YouTube channel is connected (Settings)")
            return
        channel = token.channel_title or token.channel_id
        for path in self.saved:
            log.info("Uploading %s to YouTube ...", path.name)
            # The window (a separate process) follows these states in STATUS_FILE: progress, then the watch link or the error.
            def progress(percent: int, path=path) -> None:
                self._status("uploading", meeting_id=self.meeting_id, file=path.name, percent=percent)

            progress(0)
            try:
                answer = youtube.upload(cfg, path, self.title, progress=progress)
            except Exception as exc:  # noqa: BLE001 - logged; the file is kept
                log.exception("YouTube upload failed for %s: %s", path.name, exc)
                self._status("upload failed", meeting_id=self.meeting_id, file=path.name, error=str(exc))
                continue
            video_id = str(answer.get("id") or "")
            url = youtube.watch_url(video_id)
            log.info("Uploaded to YouTube: %s", url)
            self._status("uploaded", meeting_id=self.meeting_id, file=path.name, url=url)
            if self.meeting_id:
                try:
                    recordings.mark_uploaded(self.meeting_id, path, url, video_id, channel)
                    scheduler.set_youtube(self.meeting_id, url, video_id, channel, cfg)
                except Exception as exc:  # noqa: BLE001 - the video is on YouTube; only the list line is missing
                    log.warning("Uploaded, but the meeting list was not updated: %s", exc)

    def _power_off_when_done(self) -> None:
        """Once a recording is saved: does what the window's box says (config.WHEN_DONE_FILE). The choice is for one
        recording: it is cleared first, so that it is never done twice. If it cannot be cleared, nothing is done."""
        if not self.saved:
            return  # nothing was recorded: the choice waits for the next recording
        action = config.read_when_done()
        if action == "nothing":
            return
        try:
            config.write_when_done("nothing")
        except OSError:
            log.warning("Could not clear %s: the computer is not changed", config.WHEN_DONE_FILE.name)
            return
        log.info("After the session: the computer will %s", action)
        winutil.power_off(action)

    def _finish(self, recording: Recording, last_sound_epoch: float | None, tail: float,
                sound_seconds: float) -> bool:
        """Stops a recording; returns False if nothing worth keeping was recorded."""
        self._status("saving", file=str(recording.output))
        keep_until = last_sound_epoch + tail if last_sound_epoch is not None else None
        log.info("Finishing %s ...", recording.output.name)
        path = recording.stop(keep_until)
        if path and sound_seconds < MIN_SOUND_SECONDS:
            log.info("Deleted %s: only %.1f s of sound (a notification sound?)", path.name, sound_seconds)
            path.unlink(missing_ok=True)
            return False
        if path:
            self.saved.append(path)
            log.info("Saved: %s", path)
            if self.meeting_id:
                try:  # the window's Upload button finds this file through the meeting id
                    recordings.register(self.meeting_id, path, self.title)
                except OSError as exc:
                    log.warning("Could not note the recording in %s (%s): it can still be uploaded by hand",
                                recordings.INDEX_FILE.name, exc)
        return path is not None


def window_class_present(class_name: str | None) -> bool:
    return bool(class_name) and winutil.window_exists(class_name)
