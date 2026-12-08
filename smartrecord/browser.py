"""The meeting in a browser window of its own: Google Chrome with a new empty profile, or SmartRecord's own window.

The setting `meeting_browser` chooses (see README.md):
  "default"  the meeting opens the way Windows opens its link: the Zoom or Teams app, or your usual browser;
  "chrome"   Google Chrome, as a new user who is not signed in (an empty profile, deleted afterwards);
  "inapp"    SmartRecord's own browser window (the Microsoft Edge engine, WebView2), not signed in either.

Both windows are full screen with nothing around the page (no tabs, address bar or title bar), so the recording shows
only the meeting. A session opens its window when it joins and closes it when it ends: a full-screen window has no
buttons to leave the meeting with (Alt+F4 closes it by hand).

SmartRecord's own window runs in a program of its own (`smartrecord browse <link>`, see run_inapp), so a problem inside
the browser cannot stop the recording.
"""
from __future__ import annotations

import importlib.util
import logging
import os
import shutil
import subprocess
import time
import winreg
from pathlib import Path

import psutil

from . import config, scheduler, winutil

log = logging.getLogger(__name__)

DEFAULT, CHROME, INAPP = "default", "chrome", "inapp"
MODES = (DEFAULT, CHROME, INAPP)
LABELS = {CHROME: "Google Chrome (a new empty profile)", INAPP: "SmartRecord's own browser"}
# Whose sound means "people are talking": what each browser window plays its sound with.
SOUND_APPS = {CHROME: {"chrome.exe"}, INAPP: {"msedgewebview2.exe"}}
WINDOW_TITLE = "SmartRecord browser"  # not "SmartRecord <version>": that is the title tray.py looks for
# Without it a page may not play sound before somebody clicked in it (a meeting that nobody joins by hand).
AUTOPLAY = "--autoplay-policy=no-user-gesture-required"
WEBVIEW2_KEY = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
# Only programs of these names are ever closed as "left over from an earlier session".
OURS = {"chrome.exe", "msedgewebview2.exe", "python.exe", "pythonw.exe", "smartrecord.exe", "smartrecord-cli.exe"}


class BrowserError(RuntimeError):
    """The browser window could not be opened."""


def mode(cfg: dict) -> str:
    """The `meeting_browser` setting: "default", "chrome" or "inapp" (anything else counts as "default")."""
    value = str(cfg.get("meeting_browser") or DEFAULT).strip().lower()
    if value not in MODES:
        log.warning("Unknown meeting_browser %r in config.json (use %s): using %r", value, ", ".join(MODES), DEFAULT)
        return DEFAULT
    return value


def find_chrome() -> str | None:
    """Where Google Chrome is installed, or None."""
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as key:
                path = winreg.QueryValue(key, None)
        except OSError:
            continue
        if path and Path(path).is_file():
            return path
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base and (candidate := Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe").is_file():
            return str(candidate)
    return None


def webview2_version() -> str:
    """The version of the Microsoft WebView2 runtime, "" if it is not installed. It comes with Windows 11 and with an
    up-to-date Windows 10 (it is what Microsoft Edge and many other programs show web pages with)."""
    for root, view in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY), (winreg.HKEY_CURRENT_USER, 0)):
        try:
            with winreg.OpenKey(root, WEBVIEW2_KEY, 0, winreg.KEY_READ | view) as key:
                version = str(winreg.QueryValueEx(key, "pv")[0])
        except OSError:
            continue
        if version and version != "0.0.0.0":
            return version
    return ""


def inapp_problem() -> str:
    """Why SmartRecord's own browser cannot be used on this PC ("" = it can)."""
    try:
        has_package = importlib.util.find_spec("webview") is not None
    except (ImportError, ValueError):
        has_package = False
    if not has_package:
        fix = "reinstall SmartRecord" if config.FROZEN else "run setup.bat again"
        return f"the pywebview package is missing, {fix}"
    if not webview2_version():
        return ("the Microsoft WebView2 runtime is not installed, "
                "get it at https://developer.microsoft.com/microsoft-edge/webview2/")
    return ""


def choose(cfg: dict) -> tuple[str, str]:
    """The browser window the meetings open in, and a note. The window is "chrome" or "inapp"; "" means the usual
    way, and then the note says why when the chosen browser cannot be used here."""
    wanted = mode(cfg)
    if wanted == CHROME:
        if find_chrome():
            return CHROME, ""
        return "", "Google Chrome was not found on this PC, so the meeting opens the usual way."
    if wanted == INAPP:
        problem = inapp_problem()
        if not problem:
            return INAPP, ""
        return "", f"SmartRecord's own browser cannot be used ({problem}), so the meeting opens the usual way."
    return "", ""


def profile_dir(kind: str) -> Path:
    """Where a window keeps its data while it is open. It is deleted before a window opens and after it closes."""
    return config.DATA_DIR / "browser" / kind


def chrome_command(chrome: str, url: str, profile: Path) -> list[str]:
    """Chrome as a new user (an empty profile of its own, so not signed in), full screen with no bars (kiosk)."""
    return [chrome, "--kiosk", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
            AUTOPLAY, "--disable-features=Translate", url]


def _wipe(path: Path) -> None:
    """Deletes a profile folder (a browser takes a moment to let go of its files)."""
    for _attempt in range(10):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        time.sleep(0.5)
    log.warning("Could not delete %s completely", path)


def _uses(process: psutil.Process, profile: Path) -> bool:
    """True for a browser (or SmartRecord's own window) that was started on this profile folder."""
    try:
        if (process.name() or "").lower() not in OURS:
            return False
        folder = str(profile).lower()  # WebView2 keeps its data in a sub-folder of it
        return any(arg.lower().startswith(f"--user-data-dir={folder}") or arg.lower() == folder
                   for arg in process.cmdline())
    except psutil.Error:
        return False


def _stop_leftovers(profile: Path) -> None:
    """Closes a window of an earlier session that is still open on this profile (SmartRecord was stopped by force, say):
    a new window would otherwise join that one and be gone at once."""
    for process in psutil.process_iter():
        if _uses(process, profile):
            log.info("Closing a browser window left open by an earlier session (process %d)", process.pid)
            winutil.close_program(process.pid, wait_seconds=3)


class BrowserWindow:
    """A browser window opened for a meeting. close() ends it and deletes its profile."""

    def __init__(self, kind: str, process: subprocess.Popen, profile: Path) -> None:
        self.kind = kind
        self.process = process
        self.profile = profile

    def running(self) -> bool:
        return self.process.poll() is None

    def bring_to_front(self) -> bool:
        """Puts the window above the other windows, once it has one (a browser takes a few seconds to show it)."""
        try:
            children = psutil.Process(self.process.pid).children(recursive=True)
        except psutil.Error:
            return False
        return winutil.bring_to_front({self.process.pid, *(child.pid for child in children)})

    def close(self) -> None:
        winutil.close_program(self.process.pid)
        _wipe(self.profile)


def open_window(kind: str, url: str) -> BrowserWindow:
    """Opens `url` in a new full-screen window of this kind. Raises BrowserError when that is not possible."""
    profile = profile_dir(kind)
    _stop_leftovers(profile)
    _wipe(profile)
    try:
        profile.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BrowserError(f"could not create {profile}: {exc.strerror or exc}") from exc
    if kind == CHROME:
        chrome = find_chrome()
        if chrome is None:
            raise BrowserError("Google Chrome was not found")
        command = chrome_command(chrome, url, profile)
    elif kind == INAPP:
        command = scheduler.command_line("browse", url, "--profile", str(profile))
    else:
        raise BrowserError(f"unknown browser {kind!r}")
    try:
        process = subprocess.Popen(command, cwd=config.PROGRAM_DIR)
    except OSError as exc:
        raise BrowserError(f"could not start {command[0]}: {exc.strerror or exc}") from exc
    return BrowserWindow(kind, process, profile)


def run_inapp(url: str, profile: Path | None = None) -> int:
    """What `smartrecord browse <link>` does: SmartRecord's own browser window, full screen, until it is closed. The
    window keeps nothing: it is not signed in anywhere and its data is deleted when it closes."""
    problem = inapp_problem()
    if problem:
        raise BrowserError(problem)
    os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", AUTOPLAY)
    import webview  # only here: the rest of SmartRecord does not need it

    icon = Path(__file__).with_name("smartrecord.ico")
    webview.create_window(WINDOW_TITLE, url, fullscreen=True, text_select=True, background_color="#000000")
    webview.start(private_mode=True, storage_path=str(profile) if profile else None,
                  icon=str(icon) if icon.exists() else None)
    return 0
