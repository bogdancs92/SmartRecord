"""Turns a meeting link into something Windows can open, and says whose sound to listen to."""
from __future__ import annotations

import re
import winreg
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote, urlencode, urlsplit

ZOOM_DOMAINS = ("zoom.us", "zoom.com", "zoomgov.com")
TEAMS_HOSTS = ("teams.microsoft.com", "teams.live.com")
# /j/<id> meeting, /w/<id> webinar, /s/<id> host start, /wc/join/<id> or /wc/<id>/join web client
ZOOM_PATH = re.compile(r"^/(?:j|w|s|wc/join|wc)/(\d{8,13})(?:/|$)")


@dataclass
class Target:
    platform: str  # "zoom" (desktop app), "teams" (desktop app) or "browser"
    uri: str  # what gets opened
    apps: set[str] | None = None  # whose sound means "people are talking" (None = any app)
    meeting_window_class: str | None = None  # a window that exists only while in the meeting
    close_apps: list[str] = field(default_factory=list)  # closing these leaves the meeting
    note: str = ""  # warning to show the user


def protocol_registered(scheme: str) -> bool:
    """True if an app handles links like `scheme:...` (e.g. zoommtg = Zoom desktop app)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{scheme}\shell\open\command"):
            return True
    except OSError:
        return False


def redact(uri: str) -> str:
    """Hides passcodes/tokens before a link is written to a log."""
    return re.sub(r"\b(pwd|tk|p|passcode)=[^&\s]+", r"\1=***", uri)


def _is_zoom_host(host: str) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in ZOOM_DOMAINS)


def resolve(link: str, cfg: dict) -> Target:
    raw = link.strip()
    if not raw:
        raise ValueError("The meeting link is empty.")
    if not re.match(r"^[a-z][a-z0-9+.-]*:", raw, re.I):
        raw = "https://" + raw
    parts = urlsplit(raw)
    scheme, host = parts.scheme.lower(), (parts.hostname or "").lower()
    zoom_apps = {app.lower() for app in cfg["zoom_audio_apps"]}
    zoom_window = cfg.get("zoom_meeting_window_class") or None

    if scheme in ("zoommtg", "zoomus"):
        return Target("zoom", raw, zoom_apps, zoom_window, ["zoom.exe"])

    if _is_zoom_host(host):
        match = ZOOM_PATH.match(parts.path)
        if not protocol_registered("zoommtg"):
            note = (
                "The Zoom desktop app is not installed, so the link opens in the web browser and "
                "you may have to click 'Join from your browser' yourself. Install Zoom Workplace "
                "for fully automatic joining."
            )
            return Target("browser", raw, note=note)
        if not match:
            note = "Personal (/my/...) Zoom links cannot be opened directly; opening it in the browser."
            return Target("browser", raw, note=note)
        query = parse_qs(parts.query)
        params = {"action": "join", "confno": match.group(1)}
        for key in ("pwd", "tk", "uname"):
            if query.get(key):
                params[key] = query[key][0]
        if cfg.get("display_name") and "uname" not in params:
            params["uname"] = cfg["display_name"]
        uri = f"zoommtg://{host}/join?" + urlencode(params, quote_via=quote)
        return Target("zoom", uri, zoom_apps, zoom_window, ["zoom.exe"])

    if host in TEAMS_HOSTS and protocol_registered("msteams"):
        uri = "msteams:" + parts.path + (f"?{parts.query}" if parts.query else "")
        note = "Teams shows a 'Join now' button that SmartRecord cannot press for you."
        return Target("teams", uri, note=note)

    return Target("browser", raw, note="This link opens in the web browser; joining may need a click.")
