"""YouTube: connect a channel with Google OAuth, and upload a recording to it.

The connection is made once, in Settings: SmartRecord opens Google's consent page in the browser, receives the answer
on a loopback address (the usual OAuth flow of a Google "Desktop app" client), and keeps the refresh token in
YOUTUBE_TOKEN_FILE. The channel shown after connecting is the channel the Google account owns; that is where every
upload goes.

An upload is a resumable upload of the YouTube Data API (v3), in chunks, so that the window can show its progress and a
large file is never read into memory. Nothing is deleted here: the recording stays on disk, and so does the meeting
line, until the user has opened the URL and checked the video.

Only the standard library is used, so no new dependency is needed by setup.bat or the installer.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import asdict, dataclass
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
SCOPES = ("https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly")
CHUNK_SIZE = 8 * 1024 * 1024  # a multiple of 256 KB, as the resumable upload protocol requires
CONNECT_TIMEOUT_SECONDS = 300  # the user has five minutes to choose the account and accept
RETRY_STATUSES = (429, 500, 502, 503, 504)
RETRIES = 5


class YouTubeError(RuntimeError):
    """Something the user can understand (no connection, no channel, YouTube's answer)."""


class NotConnected(YouTubeError):
    """No channel is connected, or its authorization is no longer valid."""


@dataclass
class Token:
    access_token: str = ""
    refresh_token: str = ""
    expires_at: float = 0.0  # epoch seconds
    scope: str = ""
    channel_id: str = ""
    channel_title: str = ""

    @property
    def connected(self) -> bool:
        return bool(self.refresh_token or self.access_token)


# -- the Google OAuth client and the token ----------------------------------------------------------------------------

def client_config(cfg: dict) -> tuple[str, str]:
    """The OAuth client id and secret: the settings, or a client_secret.json downloaded from Google Cloud."""
    client_id = str(cfg.get("youtube_client_id") or "").strip()
    secret = str(cfg.get("youtube_client_secret") or "").strip()
    if client_id and secret:
        return client_id, secret
    path = config.YOUTUBE_CLIENT_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    block = data.get("installed") or data.get("web") or data
    if isinstance(block, dict):
        client_id = client_id or str(block.get("client_id") or "").strip()
        secret = secret or str(block.get("client_secret") or "").strip()
    if not (client_id and secret):
        raise YouTubeError(
            "No Google OAuth client is set up. In Google Cloud (console.cloud.google.com) enable the YouTube Data "
            "API, create an OAuth client of type 'Desktop app', and paste its client id and secret in Settings. "
            f"You can also put the downloaded client_secret.json in {config.DATA_DIR}."
        )
    return client_id, secret


def token_from(data) -> Token | None:
    """The token a JSON document holds (what youtube_token.json holds), or None when it is not one a computer could
    use: without a refresh token it would stop working within the hour."""
    if not isinstance(data, dict) or not isinstance(data.get("refresh_token"), str) or not data["refresh_token"].strip():
        return None
    values = {key: data[key] for key in Token.__dataclass_fields__ if key in data}
    for key, value in values.items():
        if not isinstance(value, (int, float) if key == "expires_at" else str) or isinstance(value, bool):
            return None
    return Token(**values)


def load_token() -> Token:
    try:
        data = json.loads(config.YOUTUBE_TOKEN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Token()
    known = {name for name in Token.__dataclass_fields__}
    try:
        return Token(**{key: data[key] for key in known if key in data})
    except (TypeError, ValueError):
        return Token()


def save_token(token: Token) -> None:
    config.YOUTUBE_TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = config.YOUTUBE_TOKEN_FILE.with_name(f"{config.YOUTUBE_TOKEN_FILE.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(asdict(token), indent=2) + "\n", encoding="utf-8")
    os.replace(temp, config.YOUTUBE_TOKEN_FILE)


def disconnect() -> None:
    """Forgets the channel: the next upload asks for a new consent."""
    config.YOUTUBE_TOKEN_FILE.unlink(missing_ok=True)


def connection_text(token: Token | None = None) -> str:
    """What the Settings window says about the connection."""
    token = token if token is not None else load_token()
    if not token.connected:
        return "No YouTube channel connected."
    channel = token.channel_title or token.channel_id or "the authorized channel"
    return f"Connected to: {channel}"


# -- HTTP helpers -----------------------------------------------------------------------------------------------------

def _user_agent() -> str:
    from . import __version__

    return f"SmartRecord/{__version__} (Windows)"


def _request(request: urllib.request.Request, timeout: float = 60):
    request.add_header("User-Agent", _user_agent())
    return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - fixed https URLs


def _failure(exc: urllib.error.HTTPError) -> YouTubeError:
    """YouTube's own explanation, when it sends one."""
    try:
        body = exc.read().decode("utf-8", "replace")
    except OSError:
        body = ""
    try:
        data = json.loads(body)
        error = data["error"]
        if isinstance(error, dict):  # YouTube API style: {"error": {"message": ..., "errors": [{"reason": ...}]}}
            message = error.get("message") or ""
            reason = (error.get("errors") or [{}])[0].get("reason") or ""
        else:  # OAuth style: {"error": "invalid_grant", "error_description": "..."}
            reason = str(error)
            message = str(data.get("error_description") or "")
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        message, reason = body.strip()[:500], ""
    detail = f"{reason}: {message}" if reason and message else message or f"HTTP {exc.code}"
    return YouTubeError(f"YouTube refused the request ({detail}).")


def _post_form(url: str, fields: dict) -> dict:
    body = urllib.parse.urlencode(fields).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with _request(request) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise _failure(exc) from None
    except urllib.error.URLError as exc:
        raise YouTubeError(f"Could not reach Google: {exc.reason}") from None
    except ValueError as exc:
        raise YouTubeError(f"Google's answer could not be read: {exc}") from None


def access_token(cfg: dict) -> str:
    """A usable access token, refreshing it when needed."""
    token = load_token()
    if not token.connected:
        raise NotConnected("No YouTube channel is connected. Go to Settings and connect one first.")
    if token.access_token and token.expires_at - 60 > time.time():
        return token.access_token
    if not token.refresh_token:
        raise NotConnected("The YouTube connection has expired. Connect the channel again in Settings.")
    client_id, secret = client_config(cfg)
    try:
        answer = _post_form(TOKEN_URL, {
            "client_id": client_id, "client_secret": secret, "refresh_token": token.refresh_token,
            "grant_type": "refresh_token",
        })
    except YouTubeError as exc:
        if "invalid_grant" in str(exc) or "expired" in str(exc) or "revoked" in str(exc):
            raise NotConnected("The YouTube authorization is no longer valid. Connect the channel again in "
                               "Settings.") from None
        raise
    token.access_token = str(answer.get("access_token") or "")
    token.expires_at = time.time() + float(answer.get("expires_in") or 0)
    if answer.get("refresh_token"):
        token.refresh_token = str(answer["refresh_token"])
    if answer.get("scope"):
        token.scope = str(answer["scope"])
    if not token.access_token:
        raise NotConnected("Google did not return an access token. Connect the channel again in Settings.")
    save_token(token)
    return token.access_token


def _get_json(url: str, token: str) -> dict:
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with _request(request) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise _failure(exc) from None
    except urllib.error.URLError as exc:
        raise YouTubeError(f"Could not reach YouTube: {exc.reason}") from None
    except ValueError as exc:
        raise YouTubeError(f"YouTube's answer could not be read: {exc}") from None


def channel_of(cfg: dict) -> tuple[str, str]:
    """The id and name of the channel the connected Google account owns."""
    data = _get_json(f"{CHANNELS_URL}?part=snippet&mine=true", access_token(cfg))
    items = data.get("items") or []
    if not items:
        raise YouTubeError("This Google account has no YouTube channel. Choose an account that has one.")
    item = items[0]
    return str(item.get("id") or ""), str((item.get("snippet") or {}).get("title") or "")


# -- connecting a channel ---------------------------------------------------------------------------------------------

def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    """Receives Google's answer on http://127.0.0.1:<port>/ (the redirect URI of a Desktop app client)."""

    def do_GET(self) -> None:  # noqa: N802 - the name http.server expects
        parts = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(parts.query)
        if parts.path not in ("/", "/oauth2callback"):
            self._page(404, "Not found", "This address is only used while connecting YouTube.")
            return
        result = self.server.result  # type: ignore[attr-defined]
        if query.get("error"):
            result["error"] = (query.get("error_description") or query["error"])[0]
            self._page(200, "YouTube not connected", "SmartRecord was not given access. You can close this tab.")
        elif query.get("code"):
            if query.get("state", [""])[0] != self.server.expected_state:  # type: ignore[attr-defined]
                result["error"] = "The answer from Google did not match this request (state). Try again."
                self._page(400, "YouTube not connected", result["error"])
            else:
                result["code"] = query["code"][0]
                self._page(200, "YouTube connected",
                           "SmartRecord can now upload recordings to this channel. You can close this tab.")
        else:
            self._page(400, "YouTube not connected", "The answer from Google has no authorization code.")
            return
        self.server.done.set()  # type: ignore[attr-defined]

    def _page(self, status: int, title: str, text: str) -> None:
        page = (f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title></head>"
                f"<body style='font-family:Segoe UI,sans-serif;margin:3em;color:#222'>"
                f"<h2>{title}</h2><p>{text}</p></body></html>")
        body = page.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *args) -> None:
        pass  # no console noise


def connect(cfg: dict, open_page=webbrowser.open, timeout: float = CONNECT_TIMEOUT_SECONDS) -> Token:
    """Asks Google for permission to upload to the account's channel and keeps the token. Blocks until the user has
    answered (or the timeout). Run it in a background thread, not in the window's thread."""
    client_id, secret = client_config(cfg)
    verifier = _b64(secrets.token_bytes(64))
    challenge = _b64(hashlib.sha256(verifier.encode("ascii")).digest())
    state = _b64(secrets.token_bytes(24))
    result: dict[str, str] = {}
    server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    server.result, server.expected_state, server.done = result, state, threading.Event()  # type: ignore[attr-defined]
    server.timeout = 1
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/"
    thread = threading.Thread(target=server.serve_forever, name="youtube-oauth", daemon=True)
    thread.start()
    try:
        query = urllib.parse.urlencode({
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "select_account consent",  # choose the right account/channel, and get a refresh token
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        if not open_page(f"{AUTH_URL}?{query}"):
            raise YouTubeError("The browser could not be opened. Open this address yourself:\n\n"
                               f"{AUTH_URL}?{query}")
        if not server.done.wait(timeout):
            raise YouTubeError("Google did not answer in time. Try connecting again.")
        if result.get("error"):
            raise YouTubeError(result["error"])
        if not result.get("code"):
            raise YouTubeError("Google did not send an authorization code. Try connecting again.")
        answer = _post_form(TOKEN_URL, {
            "client_id": client_id,
            "client_secret": secret,
            "code": result["code"],
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        })
    finally:
        server.shutdown()
        server.server_close()

    token = Token(
        access_token=str(answer.get("access_token") or ""),
        refresh_token=str(answer.get("refresh_token") or ""),
        expires_at=time.time() + float(answer.get("expires_in") or 0),
        scope=str(answer.get("scope") or ""),
    )
    if not token.access_token:
        raise YouTubeError("Google did not return an access token. Try connecting again.")
    if not token.refresh_token:
        raise YouTubeError("Google did not return a refresh token. Remove SmartRecord from your Google account's "
                           "third-party access (myaccount.google.com/permissions) and connect again.")
    save_token(token)  # the channel is asked for with the token just received
    try:
        token.channel_id, token.channel_title = channel_of(cfg)
    except YouTubeError:
        disconnect()  # do not keep a token that cannot say which channel it is
        raise
    save_token(token)
    log.info("YouTube channel connected: %s", token.channel_title or token.channel_id)
    return token


# -- uploading --------------------------------------------------------------------------------------------------------

def video_title(title: str) -> str:
    """What YouTube accepts as a title: no < or >, at most 100 characters."""
    value = re.sub(r"[<>]", "", str(title)).strip()
    return (value or "Recording")[:100]


def video_description(text: str) -> str:
    return str(text or "").strip()[:5000]


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _start_session(cfg: dict, path: Path, token: str, title: str, description: str, privacy: str,
                   category_id: str) -> str:
    size = path.stat().st_size
    content_type = "audio/mp4" if path.suffix.lower() == ".m4a" else "video/mp4"
    metadata = {
        "snippet": {"title": video_title(title), "description": video_description(description),
                    "categoryId": str(category_id or "22")},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    query = urllib.parse.urlencode({"uploadType": "resumable", "part": "snippet,status"})
    request = urllib.request.Request(
        f"{UPLOAD_URL}?{query}", data=json.dumps(metadata).encode("utf-8"), method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": content_type,
            "X-Upload-Content-Length": str(size),
        },
    )
    try:
        with _request(request) as response:
            location = response.headers.get("Location")
    except urllib.error.HTTPError as exc:
        raise _failure(exc) from None
    except urllib.error.URLError as exc:
        raise YouTubeError(f"Could not reach YouTube: {exc.reason}") from None
    if not location:
        raise YouTubeError("YouTube did not give an upload address. Try again.")
    return location


def _received_offset(headers, fallback: int) -> int:
    """Where a resumable upload goes on: one past the last byte YouTube confirms (Range: bytes=0-123)."""
    value = (headers.get("Range") or "").strip()
    match = re.match(r"bytes=(\d+)-(\d+)$", value)
    return int(match.group(2)) + 1 if match else fallback


def upload(cfg: dict, path: Path, title: str, description: str = "", privacy: str | None = None,
           progress=None) -> dict:
    """Uploads a file to the connected channel. Returns the API's video resource (with its id).

    `progress(percent)` is called while the bytes go out, from this thread. The upload is resumable: a temporary
    network error is retried, and the file is read in chunks (it is never loaded into memory).
    """
    path = Path(path)
    if not path.is_file():
        raise YouTubeError(f"The recording file no longer exists:\n{path}")
    privacy = str(privacy or cfg.get("youtube_privacy") or "private").lower()
    if privacy not in config.YOUTUBE_PRIVACY:
        privacy = "private"
    token = access_token(cfg)
    size = path.stat().st_size
    if not size:
        raise YouTubeError(f"The recording file is empty:\n{path}")
    location = _start_session(cfg, path, token, title, description, privacy,
                              str(cfg.get("youtube_category_id") or "22"))
    content_type = "audio/mp4" if path.suffix.lower() == ".m4a" else "video/mp4"
    if progress:
        progress(0)
    offset, attempts = 0, 0
    with path.open("rb") as handle:
        while offset < size:
            handle.seek(offset)
            chunk = handle.read(min(CHUNK_SIZE, size - offset))
            end = offset + len(chunk) - 1
            request = urllib.request.Request(location, data=chunk, method="PUT", headers={
                "Content-Type": content_type,
                "Content-Length": str(len(chunk)),
                "Content-Range": f"bytes {offset}-{end}/{size}",
            })
            try:
                with _request(request, timeout=180) as response:
                    answer = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 308:  # not finished: YouTube says how much it kept
                    received = _received_offset(exc.headers, offset + len(chunk))
                    exc.close()
                    if received <= offset:
                        raise YouTubeError("YouTube stopped accepting the file (no progress). Try again.") from None
                    offset = received
                    attempts = 0
                    if progress:
                        progress(min(99, int(offset * 100 / size)))
                    continue
                if exc.code in RETRY_STATUSES and attempts < RETRIES:
                    attempts += 1
                    exc.close()
                    time.sleep(min(2 ** attempts, 30))
                    continue  # same offset: the request is sent again
                raise _failure(exc) from None
            except urllib.error.URLError as exc:
                if attempts < RETRIES:
                    attempts += 1
                    time.sleep(min(2 ** attempts, 30))
                    continue
                raise YouTubeError(f"The upload was interrupted: {exc.reason}") from None
            except ValueError as exc:
                raise YouTubeError(f"YouTube's answer could not be read: {exc}") from None
            if not answer.get("id"):
                raise YouTubeError("YouTube did not return a video id. Check the channel's YouTube Studio.")
            if progress:
                progress(100)
            log.info("Uploaded %s to YouTube: %s", path.name, watch_url(str(answer["id"])))
            return answer
    raise YouTubeError("The upload ended without an answer from YouTube. Check the channel's YouTube Studio.")
