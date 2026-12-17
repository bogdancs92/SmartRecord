"""The meeting-list server (server/api.php) and the way SmartRecord uses it: the HTTP API, the key, changes made at the
same moment, and the scenarios of test_shared_list.py replayed with the list on a real server.

The server is PHP's own web server running on a folder made like the one on a web host (api.php, index.php,
config.php). It needs PHP on this PC: on the PATH, or give its path in the PHP environment variable. Without PHP these
tests are skipped. The tests of the web page's script also need Node.js on the PATH (skipped without it). Nothing here
touches the real Task Scheduler, the real settings or the real meeting list.
Run: python -m unittest -v"""
import contextlib
import http.client
import http.server
import io
import itertools
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from smartrecord import activity, cli, config, links, scheduler
from smartrecord.config import Meeting
from tests import test_shared_list as shared  # the module, not its classes: they would be collected a second time

SERVER = Path(__file__).resolve().parent.parent / "server"
PHP = os.environ.get("PHP") or shutil.which("php")
NODE = shutil.which("node")  # only to run the JavaScript of the web page: without it those tests are skipped
KEY = "test-key-0123456789abcdef"
LINK = shared.LINK
DOWN = "http://down.test"  # an address where nobody answers (see Network)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
GUARD = "<?php http_response_code(404); exit; ?>\n"  # the first line of the stored list (see api.php)
# What a youtube_token.json holds once a channel is connected (the fields of youtube.Token)
CHANNEL = {"access_token": "access-1", "refresh_token": "refresh-1", "expires_at": 1999999999.5,
           "scope": "https://www.googleapis.com/auth/youtube.upload", "channel_id": "UC123", "channel_title": "My channel"}


def setUpModule():
    if not PHP:
        raise unittest.SkipTest("PHP was not found (put it on the PATH, or set PHP to its path): server tests skipped")


def meeting(meeting_id="m1", **fields):
    """A meeting as the list holds it."""
    return {"id": meeting_id, "title": "Sync", "link": LINK, "start": "2099-01-01T10:00", "repeat": "once",
            "split_after_silence_minutes": None, "computer": "PC-A", "received_by": "", "problem": "", **fields}


def listing(*meetings, computers=("PC-A",)):
    return {"computers": list(computers), "activity": {}, "meetings": list(meetings)}


def php_quote(text):
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Server:
    """What a web host does with the files of server/: PHP's own web server, serving a folder that holds api.php,
    index.php and the config.php of the owner (the key, and where the list is kept)."""

    def __init__(self, test, key=KEY, folder=None, port=None):
        self.folder = Path(folder or test.enterContext(tempfile.TemporaryDirectory()))
        for name in ("api.php", "index.php"):
            shutil.copy(SERVER / name, self.folder / name)
        self.data = self.folder / "data"
        self.stored = self.data / "meeting-list.php"
        self.config = self.folder / "config.php"
        self.config.write_text(f"<?php\nreturn ['key' => {php_quote(key)}, 'data_dir' => "
                               f"{php_quote(self.data.as_posix())}];\n", encoding="utf-8")
        self.port = port or free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.log = open(self.folder / "php.log", "wb")  # what the server saw: read it when a test fails
        self.process = subprocess.Popen([PHP, "-S", f"127.0.0.1:{self.port}", "-t", str(self.folder)], cwd=self.folder,
                                        stdout=self.log, stderr=self.log, creationflags=NO_WINDOW)
        test.addCleanup(self.stop)
        self.wait()

    def wait(self):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.log.flush()
                raise RuntimeError("php stopped at once: " + (self.folder / "php.log").read_text(errors="replace"))
            with contextlib.suppress(OSError):
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                return
            time.sleep(0.05)
        raise RuntimeError("php did not start")

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(5)
        self.log.close()

    def store(self, text, name="meeting-list.php"):
        """Puts `text` in the stored list (or in another stored file), as if somebody had edited it on the server."""
        self.data.mkdir(exist_ok=True)
        (self.data / name).write_text(text, encoding="utf-8")

    def keep_settings(self, data):
        """What the web page does when the settings of all the computers are saved there."""
        revision = call_server(self, "GET", "/api.php?doc=settings")[1].getheader("ETag")
        status, _, body = call_server(self, "POST", "/api.php?doc=settings", data, headers={"If-Match": revision})
        assert status == 200, body

    def stored_json(self):
        """What the stored list holds (the first line, which keeps the web out of the file, is not JSON)."""
        text = self.stored.read_text(encoding="utf-8")
        assert text.startswith(GUARD), text[:80]
        return json.loads(text[len(GUARD):])


def call_server(server, method, path="/api.php", body=None, key=KEY, headers=None):
    """One request to a Server. Returns (status, response, body), the body decoded when it is JSON."""
    headers = dict(headers or {})
    if key is not None:
        headers["X-SmartRecord-Key"] = key
    if body is not None and not isinstance(body, bytes):
        body = json.dumps(body).encode("utf-8")
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=15)
    try:
        connection.request(method, path, body, headers)
        answer = connection.getresponse()
        raw = answer.read()
    finally:
        connection.close()
    return answer.status, answer, (json.loads(raw) if "json" in answer.getheader("Content-Type", "") else
                                   raw.decode("utf-8"))


def hanging_address(test):
    """An address that accepts connections and never answers (a server that hangs)."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    test.addCleanup(sock.close)
    return f"http://127.0.0.1:{sock.getsockname()[1]}"


def serve(test, handler):
    """Any web server, for the tests of addresses that are not a SmartRecord server. Returns its address."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    return f"http://127.0.0.1:{server.server_address[1]}"


def answering(status, body, kind, headers=(), seen=None):
    """The handler of a web server that answers every GET in the same way (and notes which key it was sent)."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if seen is not None:
                seen.append(self.headers.get("X-SmartRecord-Key"))
            self.send_response(status)
            for name, value in (("Content-Type", kind), ("Content-Length", str(len(body))), *headers):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


class Network:
    """The real network, except that one address is down: it refuses at once. (On Windows a closed port takes two
    seconds to refuse, which adds up over the many tests that use an address that cannot be reached.)"""

    def __init__(self, real, down):
        self.real, self.down = real, down

    def open(self, request, timeout=None):
        if request.full_url.startswith(self.down):
            raise urllib.error.URLError(ConnectionRefusedError(10061, "the target machine refused the connection"))
        return self.real.open(request, timeout=timeout)


def spy_on_requests(test):
    """The kinds of request SmartRecord sends to the server from now on (GET, POST)."""
    sent = []
    real = config.ServerList._ask

    def spy(remote, method, *args, **kwargs):
        sent.append(method)
        return real(remote, method, *args, **kwargs)

    test.enterContext(mock.patch.object(config.ServerList, "_ask", spy))
    return sent


class ApiTests(unittest.TestCase):
    """The HTTP API, as a computer or the web page uses it."""

    def setUp(self):
        self.server = Server(self)

    def call(self, method, path="/api.php", body=None, key=KEY, headers=None):
        """One request. Returns (status, response, body), the body decoded when it is JSON."""
        return call_server(self.server, method, path, body, key, headers)

    def etag(self):
        return self.call("GET")[1].getheader("ETag")

    def save(self, data, etag=None):
        """Changes the list the way a computer does: on the revision it read (the current one, unless given)."""
        return self.call("POST", body=data, headers={"If-Match": etag or self.etag()})

    def test_the_page_is_open_but_the_list_needs_the_key(self):
        status, answer, page = self.call("GET", "/", key=None)
        self.assertEqual(status, 200)
        self.assertIn("text/html", answer.getheader("Content-Type"))
        self.assertIn("SmartRecord", page)
        self.assertIn("frame-ancestors 'none'", answer.getheader("Content-Security-Policy"))
        for key in (None, "", "wrong", KEY[:-1], KEY + "x"):
            with self.subTest(key=key):
                status, answer, body = self.call("GET", key=key)
                self.assertEqual(status, 401)
                self.assertTrue(answer.getheader("WWW-Authenticate").startswith("Bearer"))  # no password box in a browser
        self.assertEqual(self.call("POST", body=listing(), key="wrong", headers={"If-Match": '"x"'})[0], 401)
        self.assertFalse(self.server.stored.exists())  # the list was not written (the wrong keys are noted, see below)
        self.assertEqual(self.call("GET", key=None, headers={"Authorization": f"Bearer {KEY}"})[0], 200)  # also accepted

    def test_a_new_server_holds_an_empty_list_and_writes_nothing_until_the_first_change(self):
        status, answer, body = self.call("GET")
        self.assertEqual((status, body), (200, listing(computers=())))
        self.assertTrue(answer.getheader("ETag"))
        self.assertEqual(answer.getheader("Cache-Control"), "no-store")
        self.assertEqual(answer.getheader("X-Content-Type-Options"), "nosniff")
        self.assertFalse(self.server.data.exists())

    def test_a_change_gets_a_new_revision_and_is_kept(self):
        first = self.etag()
        status, answer, body = self.call("POST", body=listing(meeting()), headers={"If-Match": first})
        self.assertEqual(status, 200)
        second = answer.getheader("ETag")
        self.assertNotEqual(first, second)
        status, answer, body = self.call("GET")
        self.assertEqual((body["meetings"][0]["title"], answer.getheader("ETag")), ("Sync", second))
        self.assertEqual(self.server.stored_json(), body)

    def test_a_change_made_on_an_old_revision_is_refused_and_writes_nothing(self):
        old = self.etag()
        self.assertEqual(self.save(listing(meeting("first")), old)[0], 200)
        status, _, body = self.save(listing(meeting("second")), old)
        self.assertEqual(status, 412)
        self.assertIn("read it again", body["error"])
        self.assertEqual([m["id"] for m in self.call("GET")[2]["meetings"]], ["first"])

    def test_the_same_list_keeps_the_same_revision(self):
        self.assertEqual(self.save(listing(meeting()))[0], 200)
        revision = self.etag()
        self.assertEqual(self.save(listing(meeting()))[0], 200)  # written again, nothing different
        self.assertEqual(self.etag(), revision)

    def test_a_proxy_may_weaken_or_decorate_the_revision(self):
        self.assertEqual(self.save(listing(meeting("a")), "W/" + self.etag())[0], 200)
        self.assertEqual(self.save(listing(meeting("b")), self.etag()[:-1] + '-gzip"')[0], 200)

    def test_a_change_must_say_which_revision_it_was_made_on(self):
        self.assertEqual(self.call("POST", body=listing())[0], 428)
        self.assertEqual(self.save(listing(), '"not-a-revision"')[0], 412)
        self.assertFalse(self.server.stored.exists())

    def test_other_requests_are_refused(self):
        for method in ("PUT", "DELETE"):
            status, answer, _ = self.call(method, body=listing(), headers={"If-Match": '"x"'})
            self.assertEqual((status, answer.getheader("Allow")), (405, "GET, POST"))

    def test_what_the_computers_could_not_use_is_refused(self):
        bad = {
            "a list that is not an object": [],
            "no computers": {"meetings": []},
            "computers that are not a list": {"computers": {}, "meetings": []},
            "a computer that is not a name": {"computers": [1], "meetings": []},
            "a computer with an empty name": {"computers": [" "], "meetings": []},
            "no meetings": {"computers": []},
            "meetings that are not a list": {"computers": [], "meetings": {}},
            "a meeting that is not an object": listing("x"),
            "a meeting without an id": listing({"title": "T", "link": "", "start": "2099-01-01T10:00"}),
            "two meetings with one id": listing(meeting("a"), meeting("a")),
            "a meeting without a title": listing({"id": "a", "link": "", "start": "2099-01-01T10:00"}),
            "a start in words": listing(meeting(start="tomorrow")),
            "a start that is not a date": listing(meeting(start="2099-13-45T10:00")),
            "a start at hour 24": listing(meeting(start="2099-01-01T24:00")),
            "a repeat that does not exist": listing(meeting(repeat="monthly")),
            "a repeat that is empty": listing(meeting(repeat=None)),
            "a silence that is text": listing(meeting(split_after_silence_minutes="5")),
            "a silence that is yes or no": listing(meeting(split_after_silence_minutes=True)),
            "a problem that is not text": listing(meeting(problem=5)),
        }
        etag = self.etag()
        for name, data in bad.items():
            with self.subTest(name):
                status, _, body = self.save(data, etag)
                self.assertEqual(status, 400)
                self.assertIn("not a meeting list", body["error"])
        self.assertEqual(self.save(b"{not json", etag)[0], 400)
        self.assertEqual(self.save(b"", etag)[0], 400)
        self.assertFalse(self.server.data.exists())

    def test_the_list_of_an_older_version_is_fine(self):
        old = {"computers": ["PC-A"], "meetings": [{"id": "a", "title": "T", "link": "", "start": "2099-01-01T10:00"}]}
        self.assertEqual(self.save(old)[0], 200)

    def test_what_is_written_comes_back_as_it_was(self):
        text = 'Réunion "é" \\ / 😀 <b>'
        data = listing(meeting(title=text, split_after_silence_minutes=5.0, future={"a": [1, 2, {}]}), computers=["PC-A"])
        data["extra"] = 7  # what a newer version may add: it is kept
        self.assertEqual(self.save(data)[0], 200)
        back = self.call("GET")[2]
        self.assertEqual(back["meetings"][0]["title"], text)
        self.assertIsInstance(back["meetings"][0]["split_after_silence_minutes"], float)  # 5.0 stays 5.0
        self.assertEqual((back["meetings"][0]["future"], back["extra"], back["activity"]), ({"a": [1, 2, {}]}, 7, {}))
        self.assertIn("Réunion", self.server.stored.read_text(encoding="utf-8"))  # readable, not \u00e9

    def test_a_list_that_is_too_big_is_refused(self):
        status, _, body = self.call("POST", body=b"x" * 2_000_001, headers={"If-Match": '"x"'})
        self.assertEqual(status, 413)
        self.assertFalse(self.server.data.exists())

    def test_a_stored_list_that_cannot_be_used_is_reported_and_left_alone(self):
        self.server.store("{broken")
        status, _, body = self.call("GET")
        self.assertEqual(status, 500)
        self.assertIn("cannot be used", body["error"])
        self.assertEqual(self.save(listing(), '"x"')[0], 500)
        self.assertEqual(self.server.stored.read_text(encoding="utf-8"), "{broken")

    def test_the_list_before_the_last_change_is_kept(self):
        self.save(listing(meeting("first")))
        self.save(listing(meeting("second")))
        before = (self.server.data / "meeting-list.bak.php").read_text(encoding="utf-8")
        self.assertEqual([m["id"] for m in json.loads(before[len(GUARD):])["meetings"]], ["first"])

    def test_the_meeting_links_cannot_be_read_from_the_web(self):
        self.save(listing(meeting(link="https://zoom.us/j/123?pwd=SECRET-PASSCODE")))
        for path in ("/data/meeting-list.php", "/data/meeting-list.bak.php", "/config.php"):
            with self.subTest(path=path):
                status, _, body = self.call("GET", path, key=None)
                self.assertNotIn("SECRET-PASSCODE", str(body))
                self.assertNotIn(KEY, str(body))
        self.assertEqual(self.call("GET", "/data/meeting-list.php", key=None)[0], 404)
        self.assertIn("Deny from all", (self.server.data / ".htaccess").read_text(encoding="utf-8"))

    def test_the_list_and_its_revision_survive_a_restart(self):
        self.save(listing(meeting("a")))
        revision = self.etag()
        self.server.stop()
        again = Server(self, folder=self.server.folder)  # a new server on the same folder
        remote = config.ServerList(again.url, KEY)
        self.assertEqual(([m.id for m in remote.read().meetings], remote._ask("GET")[1]), (["a"], revision))

    def test_a_server_that_is_not_set_up_says_so(self):
        self.server.config.write_text("<?php\nreturn ['key' => ''];\n", encoding="utf-8")
        status, _, body = self.call("GET", key=None)
        self.assertEqual(status, 503)
        self.assertIn("missing or too short", body["error"])
        self.server.config.write_text("<?php\nreturn ['key' => 'short'];\n", encoding="utf-8")
        self.assertEqual(self.call("GET", key="short")[0], 503)  # a short key is never accepted, even when it is sent
        self.server.config.write_text("<?php\nthis is not php;\n", encoding="utf-8")
        self.assertIn("config.php has an error", self.call("GET", key=None)[2]["error"])
        self.server.config.unlink()
        self.assertIn("config.php is missing", self.call("GET", key=None)[2]["error"])

    def test_a_space_pasted_around_the_key_in_config_php_does_not_matter(self):
        # SmartRecord and the page trim the key they send: a key kept with a space or a line break would never match
        self.server.config.write_text(f"<?php\nreturn ['key' => {php_quote(' ' + KEY + ' ')}];\n", encoding="utf-8")
        self.assertEqual(self.call("GET")[0], 200)
        padded = php_quote(" " * 12 + "short" + " " * 12)
        self.server.config.write_text(f"<?php\nreturn ['key' => {padded}];\n", encoding="utf-8")
        self.assertEqual(self.call("GET", key="short")[0], 503)  # the spaces do not make a short key long enough

    def test_a_blank_line_in_config_php_does_not_spoil_the_answers(self):
        text = self.server.config.read_text(encoding="utf-8")
        self.server.config.write_text("\n\n" + text + "\n\n", encoding="utf-8")  # blank lines outside the php tags
        self.assertEqual(self.call("GET")[0], 200)

    # -- somebody who tries keys is stopped -------------------------------------------------------------------------

    def try_keys(self, count, first=0):
        """`count` different wrong keys, one request each: the statuses of the answers."""
        return [self.call("GET", key=f"wrong-key-number-{first + n:03d}")[0] for n in range(count)]

    def record(self):
        """What the server has on record about this PC's address."""
        text = (self.server.data / "wrong-keys.php").read_text(encoding="utf-8")
        self.assertTrue(text.startswith(GUARD))
        return json.loads(text[len(GUARD):])["127.0.0.1"]

    def change_record(self, **changes):
        """Moves what is on record in time (the test does not wait for 15 minutes)."""
        path = self.server.data / "wrong-keys.php"
        data = json.loads(path.read_text(encoding="utf-8")[len(GUARD):])
        data["127.0.0.1"].update(changes)
        path.write_text(GUARD + json.dumps(data), encoding="utf-8")

    def test_an_address_that_tries_many_keys_is_refused_even_with_the_right_key(self):
        self.assertEqual(self.try_keys(9), [401] * 9)
        self.assertEqual(self.call("GET")[0], 200)  # nine different wrong keys: the right key still gets in
        self.assertEqual(self.try_keys(1, first=9), [401])  # the tenth is answered like the others ...
        status, answer, body = self.call("GET")  # ... and from then on the address is refused
        self.assertEqual(status, 429)
        self.assertIn("too many wrong keys from this address: try again in 15 minutes", body["error"])
        self.assertTrue(800 <= int(answer.getheader("Retry-After")) <= 900)
        for method, key in (("GET", None), ("GET", "yet-another-wrong-key"), ("GET", KEY), ("POST", KEY)):
            with self.subTest(method=method, key=key):  # whatever it sends, and not counted again
                status, _, _ = self.call(method, key=key, body=listing() if method == "POST" else None,
                                         headers={"If-Match": '"x"'})
                self.assertEqual(status, 429)
        self.assertFalse(self.server.stored.exists())  # and no change was made

    def test_the_same_wrong_key_again_and_again_is_not_guessing(self):
        # a computer whose key is wrong asks every minute: the other computers behind its address must not be blocked
        self.assertEqual([self.call("GET", key="the-key-of-a-computer-that-is-wrong")[0] for _ in range(30)], [401] * 30)
        self.assertEqual(self.call("GET")[0], 200)
        self.assertEqual(len(self.record()["keys"]), 1)

    def test_no_key_at_all_is_not_guessing(self):
        self.assertEqual([self.call("GET", key=None)[0] for _ in range(30)], [401] * 30)  # the page does it at each visit
        self.assertEqual(self.call("GET")[0], 200)
        self.assertFalse((self.server.data / "wrong-keys.php").exists())

    def test_the_block_ends_by_itself(self):
        self.try_keys(10)
        self.assertEqual(self.call("GET")[0], 429)
        self.assertTrue(time.time() + 800 < self.record()["until"] <= time.time() + 900)
        self.change_record(until=int(time.time()) - 1)  # the time has passed
        self.assertEqual(self.call("GET")[0], 200)
        self.try_keys(1, first=50)
        self.assertEqual(len(self.record()["keys"]), 1)  # the count starts again from nothing

    def test_old_mistakes_are_forgotten(self):
        self.try_keys(9)
        self.change_record(since=int(time.time()) - 901)  # the first of them is older than the window
        self.assertEqual(self.try_keys(1, first=9), [401])  # a tenth different key, but the others no longer count
        self.assertEqual(self.call("GET")[0], 200)
        self.assertEqual(len(self.record()["keys"]), 1)

    def test_what_is_noted_cannot_be_read_from_the_web_and_holds_no_key(self):
        self.try_keys(3)
        status, _, body = self.call("GET", "/data/wrong-keys.php", key=None)
        self.assertEqual((status, body), (404, ""))
        self.assertNotIn("wrong-key-number", (self.server.data / "wrong-keys.php").read_text(encoding="utf-8"))

    def test_a_folder_that_cannot_be_written_does_not_turn_a_wrong_key_into_an_error(self):
        self.server.data.write_text("a file where the folder should be", encoding="utf-8")
        self.assertEqual(self.try_keys(12), [401] * 12)  # nothing can be noted, and nothing breaks
        self.assertEqual(self.call("GET")[0], 200)

    # -- the settings the computers share: a second document, with the same key and the same rules --------------------

    SHARED = {"sound_threshold": 0.02, "max_hours": 6, "youtube_client_id": "id.apps.example.com",
              "youtube_client_secret": "the-secret", "video_codec_args": ["-c:v", "libx264", "-crf", "30"],
              "tray_icon": False, "display_name": "Réunion é 😀"}

    def settings(self, method, body=None, key=KEY, headers=None):
        return self.call(method, "/api.php?doc=settings", body=body, key=key, headers=headers)

    def settings_etag(self):
        return self.settings("GET")[1].getheader("ETag")

    def share(self, data=None, etag=None):
        return self.settings("POST", self.SHARED if data is None else data, headers={"If-Match": etag or self.settings_etag()})

    def test_a_new_server_shares_no_settings(self):
        status, answer, body = self.settings("GET")
        self.assertEqual((status, body), (200, {}))
        self.assertTrue(answer.getheader("ETag"))
        self.assertFalse(self.server.data.exists())  # reading writes nothing

    def test_settings_are_kept_and_come_back_as_they_were(self):
        data = {**self.SHARED, "ratio": 5.0}
        status, answer, body = self.share(data)
        self.assertEqual((status, body), (200, data))
        status, answer, body = self.settings("GET")
        self.assertEqual((status, body), (200, data))
        self.assertIsInstance(body["ratio"], float)  # 5.0 stays 5.0
        self.assertIn("Réunion", (self.server.data / "settings.php").read_text(encoding="utf-8"))  # readable, not é

    def test_the_settings_and_the_list_do_not_touch_each_other(self):
        self.assertEqual(self.save(listing(meeting("a")))[0], 200)
        list_revision = self.etag()
        self.assertEqual(self.share()[0], 200)
        self.assertEqual(self.etag(), list_revision)  # the list did not change
        self.assertEqual(self.call("GET")[2]["meetings"][0]["id"], "a")
        self.assertEqual(self.save(listing(meeting("b")))[0], 200)
        self.assertEqual(self.settings("GET")[2], self.SHARED)  # nor did the settings

    def test_a_change_of_the_settings_is_made_on_the_revision_that_was_read(self):
        first = self.settings_etag()
        self.assertEqual(self.share({"max_hours": 4}, first)[0], 200)
        status, _, body = self.share({"max_hours": 6}, first)  # an old revision
        self.assertEqual(status, 412)
        self.assertIn("read it again", body["error"])
        self.assertEqual(self.settings("GET")[2], {"max_hours": 4})
        self.assertEqual(self.settings("POST", {"max_hours": 6})[0], 428)  # no If-Match
        self.assertEqual(self.settings("GET")[2], {"max_hours": 4})

    def test_the_settings_before_the_last_change_are_kept(self):
        self.share({"max_hours": 4})
        self.share({"max_hours": 6})
        before = (self.server.data / "settings.bak.php").read_text(encoding="utf-8")
        self.assertEqual(json.loads(before[len(GUARD):]), {"max_hours": 4})

    def test_the_settings_that_say_where_the_list_is_are_not_shared(self):
        etag = self.settings_etag()
        for name in ("meeting_file", "meeting_server_key"):
            with self.subTest(name):
                status, _, body = self.share({"max_hours": 4, name: "anything"}, etag)
                self.assertEqual(status, 400)
                self.assertIn(f'"{name}" says where a computer finds the list: it is not shared', body["error"])
        self.assertFalse((self.server.data / "settings.php").exists())

    def test_what_is_not_a_settings_object_is_refused(self):
        etag = self.settings_etag()
        for name, data in {"a list": [], "a number": 5, "text": "meeting_file", "null": None}.items():
            with self.subTest(name):
                status, _, body = self.settings("POST", json.dumps(data).encode(), headers={"If-Match": etag})
                self.assertEqual(status, 400)
                self.assertIn("this is not settings the computers can use", body["error"])
        self.assertEqual(self.settings("POST", b"{not json", headers={"If-Match": etag})[0], 400)
        self.assertEqual(self.share({}, etag)[0], 200)  # nothing shared (yet) is fine
        self.assertEqual(self.settings("GET")[2], {})

    def test_the_settings_are_for_the_key_too(self):
        self.share()
        for key in (None, "", "wrong"):
            with self.subTest(key=key):
                self.assertEqual(self.settings("GET", key=key)[0], 401)
                self.assertEqual(self.settings("POST", {"max_hours": 1}, key=key, headers={"If-Match": '"x"'})[0], 401)
        self.assertEqual(self.settings("GET")[2], self.SHARED)

    def test_wrong_keys_are_counted_on_the_settings_too(self):
        for number in range(10):
            self.settings("GET", key=f"wrong-key-number-{number:03d}")
        self.assertEqual(self.call("GET")[0], 429)  # the list is refused to the address that tried keys on the settings
        self.assertEqual(self.settings("GET")[0], 429)

    def test_a_document_that_does_not_exist_is_refused_after_the_key(self):
        for path in ("/api.php?doc=other", "/api.php?doc=", "/api.php?doc[]=settings", "/api.php?doc=LIST"):
            with self.subTest(path=path):
                status, _, body = self.call("GET", path)
                self.assertEqual(status, 400)
                self.assertIn("unknown document", body["error"])
                self.assertEqual(self.call("GET", path, key=None)[0], 401)  # the key comes first
        self.assertEqual(self.call("GET", "/api.php?doc=list")[0], 200)  # "list" is the meeting list, as without doc

    def test_the_stored_settings_cannot_be_read_from_the_web(self):
        self.share()
        self.share({**self.SHARED, "youtube_client_secret": "another-secret"})  # the first ones are kept as the backup
        self.assertTrue((self.server.data / "settings.bak.php").exists())
        for path in ("/data/settings.php", "/data/settings.bak.php", "/api.php?doc=settings"):
            with self.subTest(path=path):
                status, _, body = self.call("GET", path, key=None)
                self.assertIn(status, (401, 404))
                self.assertNotIn("the-secret", str(body))
                self.assertNotIn("another-secret", str(body))
        self.assertEqual(self.call("GET", "/data/settings.php", key=None)[0], 404)
        self.assertEqual(self.call("GET", "/data/settings.bak.php", key=None)[0], 404)

    def test_stored_settings_that_cannot_be_used_are_reported_and_left_alone(self):
        self.server.data.mkdir()
        (self.server.data / "settings.php").write_text("{broken", encoding="utf-8")
        status, _, body = self.settings("GET")
        self.assertEqual(status, 500)
        self.assertIn("the stored settings cannot be used", body["error"])
        self.assertEqual(self.share(None, '"x"')[0], 500)
        self.assertEqual((self.server.data / "settings.php").read_text(encoding="utf-8"), "{broken")
        self.assertEqual(self.call("GET")[0], 200)  # the list is not affected


def page_script():
    """The JavaScript of the web page, as the browser gets it (api.php is next to the page)."""
    page = (SERVER / "index.php").read_text(encoding="utf-8")
    return re.search(r'<script nonce="<\?= \$nonce \?>">(.*?)</script>', page, re.S).group(1).replace("<?= $api ?>", '"/api.php"')


class PushTests(unittest.TestCase):
    """Notifications on the phones: the key they need, the subscriptions the server keeps, and what the page offers."""

    def setUp(self):
        self.server = Server(self)

    def call(self, method, path, body=None, key=KEY):
        return call_server(self.server, method, path, body, key, None)

    SUBSCRIPTION = {"endpoint": "https://push.example.test/send/abc",
                    "keys": {"p256dh": "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM",
                             "auth": "tBHItJI5svbpez7KI4CCXg"}}

    def test_the_phone_gets_the_public_key_only_with_the_server_key(self):
        self.assertEqual(self.call("GET", "/api.php?push=key", key=None)[0], 401)
        status, answer, body = self.call("GET", "/api.php?push=key")
        self.assertEqual(status, 200)
        self.assertRegex(body["key"], r"^[A-Za-z0-9_-]{87}$")  # the 65 bytes of an uncompressed P-256 point

    def test_a_phone_subscribes_with_a_lead_time_from_1_to_60_minutes_and_can_leave(self):
        self.assertEqual(self.call("POST", "/api.php?push=subscribe", {"subscription": self.SUBSCRIPTION, "minutes": 10})[0], 200)
        for minutes in (0, 61, "10", None):
            status, _, _ = self.call("POST", "/api.php?push=subscribe", {"subscription": self.SUBSCRIPTION, "minutes": minutes})
            self.assertEqual(status, 400, minutes)
        plain_web = dict(self.SUBSCRIPTION, endpoint="http://push.example.test/send/abc")
        self.assertEqual(self.call("POST", "/api.php?push=subscribe", {"subscription": plain_web, "minutes": 5})[0], 400)
        self.assertEqual(self.call("POST", "/api.php?push=unsubscribe", {"endpoint": self.SUBSCRIPTION["endpoint"]})[0], 200)

    def test_the_notify_command_is_not_offered_on_the_web(self):
        self.assertEqual(self.call("POST", "/api.php?push=notify", {})[0], 400)
        self.assertEqual(self.call("GET", "/api.php?push=subscribe")[0], 405)

    def test_the_page_is_an_app_with_a_manifest_and_a_service_worker(self):
        status, answer, body = self.call("GET", "/?manifest")
        self.assertEqual(status, 200)
        self.assertIn("application/manifest+json", answer.getheader("Content-Type"))
        self.assertEqual(body["display"], "standalone")
        self.assertEqual([icon["sizes"] for icon in body["icons"]], ["192x192", "512x512"])
        self.assertIn("manifest-src 'self'", self.call("GET", "/")[1].getheader("Content-Security-Policy"))
        self.assertTrue((SERVER / "sw.js").is_file())


class PageTests(unittest.TestCase):
    """The web page, as the host sends it: its policy lets the page work, and lets nothing else run."""

    def setUp(self):
        self.server = Server(self)

    def get(self, path="/"):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=15)
        try:
            connection.request("GET", path)
            answer = connection.getresponse()
            return answer, answer.read().decode("utf-8")
        finally:
            connection.close()

    def test_each_request_gets_its_own_nonce_and_only_the_script_and_style_of_the_page_may_run(self):
        nonces = []
        for _ in range(2):
            answer, page = self.get()
            policy = answer.getheader("Content-Security-Policy")
            nonce = re.search(r"script-src 'nonce-([^']+)'", policy).group(1)
            self.assertIn(f"style-src 'nonce-{nonce}'", policy)
            self.assertEqual(re.findall(r"<script\b[^>]*>", page), [f'<script nonce="{nonce}">'])
            self.assertEqual(re.findall(r"<style\b[^>]*>", page), [f'<style nonce="{nonce}">'])
            nonces.append(nonce)
        self.assertNotEqual(*nonces)

    def test_nothing_in_the_page_is_something_its_own_policy_would_block(self):
        answer, page = self.get()
        markup = re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=re.S)  # the page without its script and style
        self.assertEqual(re.findall(r"\son\w+\s*=", markup), [], "an inline event handler cannot run")
        self.assertEqual(re.findall(r"\sstyle\s*=", markup), [], "an inline style cannot apply")
        self.assertNotIn("javascript:", page)
        for address in re.findall(r'(?<![\w-])(?:src|href|action)="([^"]*)"', markup):  # (not data-action)
            same_site = not re.match(r"[a-z][a-z0-9+.-]*:|//", address)  # relative: the manifest, the icon
            self.assertTrue(address.startswith("data:") or same_site, f"{address} is loaded from elsewhere")
        self.assertNotRegex(page, r"@import|url\(\s*['\"]?(?:https?:)?//")
        self.assertEqual(answer.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(answer.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(answer.getheader("Cache-Control"), "no-store")
        self.assertEqual(answer.getheader("Referrer-Policy"), "no-referrer")

    def test_the_page_finds_the_api_next_to_it_wherever_the_folder_is(self):
        self.assertIn('const API = "/api.php";', self.get("/")[1])
        folder = self.server.folder / "tools" / "smartrecord"
        folder.mkdir(parents=True)
        shutil.copy(SERVER / "index.php", folder / "index.php")
        self.assertIn('const API = "/tools/smartrecord/api.php";', self.get("/tools/smartrecord/")[1])

    def test_the_form_offers_the_repeats_of_the_program(self):
        page = self.get()[1]
        options = re.findall(r'<option value="(\w+)">([^<]+)</option>', page)
        self.assertEqual([option for option in options if option[0] in scheduler.REPEATS], list(scheduler.REPEATS.items()))


@unittest.skipUnless(NODE, "Node.js was not found: the script of the web page is not run")
class PageScriptTests(unittest.TestCase):
    """The script of the web page says what the window of SmartRecord says: when a meeting starts next, whether its
    computer has it, what a computer is doing. These are the same rules written twice, so the page's own functions run
    in Node.js on the same cases as the Python ones, and must give the same answers."""

    HARNESS = r"""
const stub = new Proxy(function () {}, {  // a page that is not there: whatever the script asks of it, it answers
  get: (_, key) => (key === Symbol.toPrimitive ? () => '' : stub),
  apply: () => stub, construct: () => stub, set: () => true,
});
globalThis.document = stub;
globalThis.localStorage = {getItem: () => null, setItem() {}, removeItem() {}};
globalThis.fetch = () => new Promise(() => {});  // the page looks at the server at once: nobody answers
globalThis.CSS = {escape: text => text};
/*PAGE*/
const fs = require('fs');
const input = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const page = globalThis.page;
const parts = iso => /^(\d+)-(\d+)-(\d+)T(\d+):(\d+):(\d+)$/.exec(iso).slice(1).map(Number);
const wallOfIso = iso => { const [y, mo, d, h, mi, s] = parts(iso); return Date.UTC(y, mo - 1, d, h, mi, s); };
const localOfIso = iso => { const [y, mo, d, h, mi, s] = parts(iso); return new Date(y, mo - 1, d, h, mi, s); };
const attempt = work => { try { return {ok: work()}; } catch (err) { return {error: err.message}; } };
fs.writeFileSync(process.argv[3], JSON.stringify({
  settingsFiles: input.settingsFiles.map(data => attempt(() => page.readSettingsFile(data))),
  // what the page keeps on the server when a file is loaded and Save settings is chosen at once
  saved: input.settingsFiles.map(data => attempt(() => {
    const found = page.readSettingsFile(data);
    return page.settingsDocument(found.settings ? JSON.stringify(found.settings) : '', found.id, found.secret, found.token);
  })),
  documents: input.documents.map(c => attempt(() => page.settingsDocument(c.text, c.id, c.secret, c.token))),
  splits: input.splits.map(doc => page.splitSettings(doc)),
  again: input.splits.map(doc => attempt(() => {
    const form = page.splitSettings(doc);
    return page.settingsDocument(form.text, form.id, form.secret, form.token);
  })),
  listFiles: input.listFiles.map(data => attempt(() => page.readListFile(data))),
  tokens: input.tokens.map(value => page.tokenFrom(value)),
  next: input.next.map(c => {
    const at = page.nextStart(c.meeting, wallOfIso(c.now));
    return at === null ? null : new Date(at).toISOString().slice(0, 19);
  }),
  delivery: input.delivery.map(c => page.delivery(c.meeting, wallOfIso(c.now))),
  describe: input.describe.map(c => page.describe(c.line, localOfIso(c.now))),
  ids: input.ids.map(title => page.newId(title)),
  redact: input.redact.map(text => page.redact(text)),
  constants: {REPEATS: page.REPEATS, DOING: page.DOING, STALE_SECONDS: page.STALE_SECONDS,
              NOT_SHARED: page.NOT_SHARED, OWN_FOLDERS: page.OWN_FOLDERS, YOUTUBE: page.YOUTUBE, TOKEN: page.TOKEN},
}));
process.exit(0);
"""
    NOWS = [datetime(2026, 12, 11, 13, 17, 5), datetime(2026, 12, 11, 23, 59, 59), datetime(2026, 12, 12, 9, 0, 0),
            datetime(2026, 12, 13, 21, 30, 0), datetime(2026, 12, 14, 9, 15, 0), datetime(2026, 3, 29, 2, 30, 0)]
    STARTS = ["2026-11-20T10:00", "2026-12-14T09:15", "2026-12-11T13:17", "2026-12-11T13:17:05", "2027-01-04T08:00",
              "2026-03-28T02:30", "2026-12-12T09:00", "2026-12-13T23:59"]
    DELIVERIES = [{}, {"computer": ""}, {"received_by": "pc-a"}, {"received_by": "PC-A"}, {"received_by": "PC-B"},
                  {"problem": "Access is denied"}, {"received_by": "PC-A", "problem": "an old problem"},
                  {"computer": "", "received_by": "PC-A"}, {"computer": "pc-a", "received_by": "PC-A"}]
    TITLES = ["Weekly sync", "Réunion équipe été", "  ", "!!!", "x" * 60, "Ünïcödé — ‘quotes’", "日本語 title", "a-b_c d",
              "-leading and trailing-", "abcdefghijklmnopqrstuvw-yz"]
    LINKS = ["https://us02web.zoom.us/j/81234567890?pwd=SECRET&uname=Bob", "https://x/y?tk=abc&p=123",
             "https://x?passcode=zzz and more", "nothing to hide: https://meet.google.com/abc-defg-hij", "?pwd=a&pwd=b"]
    # the client file that Google Cloud gives (client_secret.json)
    GOOGLE = {"installed": {"client_id": "123-abc.apps.googleusercontent.com", "project_id": "my-project",
                            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                            "token_uri": "https://oauth2.googleapis.com/token", "client_secret": "GOCSPX-fake",
                            "redirect_uris": ["http://localhost"]}}
    # the files a person may load as settings, by what they are
    SETTINGS_FILES = {
        "config.json": {**config.DEFAULT_CONFIG, "youtube_client_id": "id-1", "youtube_client_secret": "secret-1",
                        "meeting_file": "https://x.example", "meeting_server_key": "k"},
        "config.json without a client": dict(config.DEFAULT_CONFIG),
        "bundle with a channel": {"max_hours": 4, "youtube_client_id": "id-1", "youtube_token": CHANNEL},
        "bundle with a channel that cannot be used": {"max_hours": 4, "youtube_token": {"access_token": "x"}},
        "google, desktop app": GOOGLE,
        "google, web": {"web": GOOGLE["installed"]},
        "google without a secret": {"installed": {"client_id": "x"}},
        "channel": CHANNEL,
        "channel without a refresh token": {"access_token": "a", "refresh_token": "", "channel_id": "UC1"},
        "channel with an access token only": {"access_token": "a"},
        "meeting list": listing(meeting()),
        "an array": [], "text": "hello", "null": None,
        "some settings": {"max_hours": 4},
        "nothing": {},
    }
    # what the settings form says (JSON text, id, secret, channel)
    DOCUMENTS = {
        "nothing": ("", "", "", None),
        "spaces": ("  \n ", "  ", " ", None),
        "settings": ('{"max_hours": 4, "tray_icon": false, "video_codec_args": ["-c:v", "libx264"]}', "", "", None),
        "boxes": ("", " id-1 ", " secret-1 ", None),
        "everything": ('{"max_hours": 4}', "id-1", "secret-1", CHANNEL),
        "invalid json": ('{"max_hours": ', "", "", None),
        "not an object": ("[1, 2]", "", "", None),
        "a number": ("5", "", "", None),
        "null": ("null", "", "", None),
        "where the list is": ('{"meeting_file": "x"}', "", "", None),
        "the server key": ('{"max_hours": 1, "meeting_server_key": "x"}', "", "", None),
        "the client in the json": ('{"youtube_client_secret": "x"}', "", "", None),
        "the channel in the json": ('{"youtube_token": {}}', "", "", None),
    }
    SPLITS = {
        "nothing": {},
        "everything": {"max_hours": 4, "youtube_client_id": "id", "youtube_client_secret": "s", "youtube_token": CHANNEL},
        "only the channel": {"youtube_token": CHANNEL},
        "values of another kind": {"youtube_client_id": 5, "youtube_client_secret": None, "youtube_token": "x"},
    }
    LIST_FILES = {
        "a list": listing(meeting("a"), meeting("b"), computers=("PC-A", "PC-B")),
        "no computers": {"meetings": [meeting("a")]},
        "computers that are not text": {"computers": [1, "PC-A"], "meetings": []},
        "no meetings": {"computers": ["PC-A"]},
        "settings": {"max_hours": 4},
        "a meeting without an id": {"meetings": [{"title": "x"}]},
        "a meeting that is not an object": {"meetings": ["x"]},
        "an array": [],
    }
    TOKENS = {
        "what the program writes": CHANNEL,
        "a refresh token only": {"refresh_token": "r"},
        "other fields": {"refresh_token": "r", "other": 1},
        "an empty refresh token": {"refresh_token": " "},
        "an access token only": {"access_token": "a"},
        "text": "r", "an array": [CHANNEL], "null": None,
        "time as text": {**CHANNEL, "expires_at": "soon"},
        "time as true": {**CHANNEL, "expires_at": True},
        "time as a whole number": {**CHANNEL, "expires_at": 5},
        "a title that is not text": {**CHANNEL, "channel_title": 5},
    }

    @classmethod
    def setUpClass(cls):
        folder = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, folder, ignore_errors=True)
        script = page_script().rstrip()
        assert script.endswith("})();"), "the script of the page does not end the way this test expects"
        script = script[:-len("})();")] + ("globalThis.page = {nextStart, delivery, describe, newId, redact, REPEATS, "
                                            "DOING, STALE_SECONDS, readSettingsFile, settingsDocument, splitSettings, "
                                            "readListFile, tokenFrom, NOT_SHARED, OWN_FOLDERS, YOUTUBE, TOKEN};\n})();")
        (folder / "run.js").write_text(cls.HARNESS.replace("/*PAGE*/", script), encoding="utf-8")

        def iso(when):
            return when.isoformat(timespec="seconds")

        cls.schedules = [(now, meeting(start=start, repeat=repeat)) for now in cls.NOWS for start in cls.STARTS
                         for repeat in scheduler.REPEATS]
        now = datetime(2026, 12, 11, 13, 17, 5)

        def utc(**ago):
            return iso((now.astimezone(timezone.utc) - timedelta(**ago)).replace(tzinfo=None)) + "+00:00"

        cls.now = now
        cls.lines = [None,
                     {"state": "recording", "title": "Weekly sync", "since": utc(minutes=34), "seen": utc(seconds=10)},
                     {"state": "waiting", "title": "Standup", "since": utc(hours=20), "seen": utc(seconds=59)},
                     {"state": "saving", "title": "Old one", "since": utc(days=3), "seen": utc(seconds=1)},
                     {"state": "recording", "title": "Stale", "since": utc(hours=2), "seen": utc(minutes=10)},
                     {"state": "waiting", "title": "Days ago", "since": utc(days=9), "seen": utc(days=2)},
                     {"state": "recording", "title": "No time", "since": "garbage", "seen": utc(seconds=5)},
                     {"state": "waiting", "title": "No seen", "since": utc(minutes=5), "seen": "garbage"},
                     {"state": "weird", "title": "Odd", "since": utc(minutes=5), "seen": utc(seconds=5)},
                     {"state": "recording", "title": "Just stale", "since": utc(hours=1), "seen": utc(seconds=301)},
                     {"state": "recording", "title": "Just fresh", "since": utc(hours=1), "seen": utc(seconds=300)}]
        cls.deliveries = [(now2, meeting(start=start, repeat=repeat, **fields)) for now2 in cls.NOWS[:2]
                          for start in ("2026-12-10T09:00", "2026-12-18T09:00") for repeat in ("once", "weekly")
                          for fields in cls.DELIVERIES]
        cases = {"next": [{"now": iso(now), "meeting": m} for now, m in cls.schedules],
                 "delivery": [{"now": iso(now), "meeting": m} for now, m in cls.deliveries],
                 "describe": [{"now": iso(now), "line": line} for line in cls.lines],
                 "ids": cls.TITLES, "redact": cls.LINKS,
                 "settingsFiles": list(cls.SETTINGS_FILES.values()),
                 "documents": [dict(zip(("text", "id", "secret", "token"), form)) for form in cls.DOCUMENTS.values()],
                 "splits": list(cls.SPLITS.values()), "listFiles": list(cls.LIST_FILES.values()),
                 "tokens": list(cls.TOKENS.values())}
        (folder / "cases.json").write_text(json.dumps(cases), encoding="utf-8")
        done = subprocess.run([NODE, str(folder / "run.js"), str(folder / "cases.json"), str(folder / "answers.json")],
                              capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        assert done.returncode == 0, done.stderr
        cls.answers = json.loads((folder / "answers.json").read_text(encoding="utf-8"))

    def test_the_script_is_valid_javascript(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "page.js").write_text(page_script(), encoding="utf-8")
        done = subprocess.run([NODE, "--check", str(folder / "page.js")], capture_output=True, text=True,
                              creationflags=NO_WINDOW)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_meeting_starts_next_when_the_program_says(self):
        for (now, data), got in zip(self.schedules, self.answers["next"], strict=True):
            with self.subTest(now=now, start=data["start"], repeat=data["repeat"]):
                expected = scheduler.next_start(config._meeting_from(data), now)
                self.assertEqual(got, expected and expected.isoformat(timespec="seconds"))

    def test_a_computer_has_a_meeting_when_the_program_says(self):
        real = scheduler.next_start
        for (now, data), got in zip(self.deliveries, self.answers["delivery"], strict=True):
            with self.subTest(now=now, **data), mock.patch.object(scheduler, "next_start",
                                                                  lambda m, at=None, now=now: real(m, now)):
                self.assertEqual(got, list(scheduler.delivery(config._meeting_from(data))))

    def test_a_computer_is_doing_what_the_program_says(self):
        for line, got in zip(self.lines, self.answers["describe"], strict=True):
            with self.subTest(line=line):
                self.assertEqual(got, list(activity.describe(config.Activity(**line) if line else None, self.now)))

    def test_a_new_meeting_is_named_as_the_program_names_it(self):
        for title, got in zip(self.TITLES, self.answers["ids"], strict=True):
            with self.subTest(title=title):
                self.assertRegex(got, rf"^{re.escape(config.slug(title))}-[0-9a-f]{{6}}$")

    def test_a_link_is_shown_without_its_passcode_as_in_the_logs(self):
        for text, got in zip(self.LINKS, self.answers["redact"], strict=True):
            with self.subTest(text=text):
                self.assertEqual(got, links.redact(text))

    # -- the settings of the computers, and the files the page loads and saves -------------------------------------------

    def answer(self, kind, name):
        """What the page answered for a case: {"ok": ...} or {"error": ...} (the form's parts, or null, for a few kinds)."""
        cases = {"settingsFiles": self.SETTINGS_FILES, "saved": self.SETTINGS_FILES, "documents": self.DOCUMENTS,
                 "splits": self.SPLITS, "again": self.SPLITS, "listFiles": self.LIST_FILES, "tokens": self.TOKENS}[kind]
        return self.answers[kind][list(cases).index(name)]

    def test_the_page_and_the_program_agree_on_the_names_the_computers_do_not_share(self):
        constants = self.answers["constants"]
        self.assertEqual(constants["NOT_SHARED"], list(config.NOT_SHARED))
        self.assertEqual(constants["TOKEN"], config.YOUTUBE_TOKEN_SETTING)
        self.assertEqual(constants["YOUTUBE"], ["youtube_client_id", "youtube_client_secret"])
        for name in constants["NOT_SHARED"] + constants["OWN_FOLDERS"] + constants["YOUTUBE"]:
            self.assertIn(name, config.DEFAULT_CONFIG)  # they are settings of the program

    def test_a_config_json_gives_the_settings_that_all_the_computers_can_share(self):
        found = self.answer("settingsFiles", "config.json")["ok"]
        left = ["meeting_file", "meeting_server_key", "recordings_dir", "ffmpeg_path"]
        self.assertEqual(found["left"], left)
        self.assertEqual(list(found["settings"]), [name for name in config.DEFAULT_CONFIG
                                                   if name not in left and not name.startswith("youtube_client")])
        self.assertEqual((found["id"], found["secret"], found["token"]), ("id-1", "secret-1", None))
        bare = self.answer("settingsFiles", "config.json without a client")["ok"]
        self.assertEqual((bare["id"], bare["secret"]), ("", ""))  # nothing to put in the boxes

    def test_what_the_page_keeps_for_a_config_json_is_taken_by_a_computer_whole(self):
        doc = self.answer("saved", "config.json")["ok"]
        server = Server(self)
        server.keep_settings(doc)  # the server accepts it
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with mock.patch.object(config, "CONFIG_FILE", root / "config.json"), \
                mock.patch.object(config, "YOUTUBE_TOKEN_FILE", root / "youtube_token.json"):
            pull = config.fetch_pull({**config.DEFAULT_CONFIG, "meeting_file": server.url, "meeting_server_key": KEY})
        self.assertEqual(pull.left_out, {})  # no computer leaves anything out
        self.assertEqual(sorted([*pull.changes, *pull.same]), sorted(doc))

    def test_a_channel_loaded_in_the_page_is_taken_by_a_computer(self):
        server = Server(self)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for case in ("channel", "bundle with a channel"):
            server.keep_settings(self.answer("saved", case)["ok"])
            with mock.patch.object(config, "CONFIG_FILE", root / "config.json"), \
                    mock.patch.object(config, "YOUTUBE_TOKEN_FILE", root / "youtube_token.json"):
                pull = config.fetch_pull({**config.DEFAULT_CONFIG, "meeting_file": server.url, "meeting_server_key": KEY})
            self.assertEqual((pull.left_out, pull.changes["youtube_token"]), ({}, (None, CHANNEL)), case)

    def test_the_program_and_google_read_the_client_file_in_the_same_way(self):
        from smartrecord import youtube

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for case in ("google, desktop app", "google, web"):
            with self.subTest(case):
                file = folder / "client_secret.json"
                file.write_text(json.dumps(self.SETTINGS_FILES[case]), encoding="utf-8")
                with mock.patch.object(config, "YOUTUBE_CLIENT_FILE", file):
                    expected = youtube.client_config({})
                found = self.answer("settingsFiles", case)["ok"]
                self.assertEqual(((found["id"], found["secret"]), found["settings"], found["token"]), (expected, None, None))

    def test_the_file_of_a_channel_is_read_and_the_files_that_are_not_settings_are_refused_with_the_reason(self):
        found = self.answer("settingsFiles", "channel")["ok"]
        self.assertEqual((found["settings"], found["id"], found["secret"], found["token"]), (None, "", "", CHANNEL))
        bundle = self.answer("settingsFiles", "bundle with a channel")["ok"]
        self.assertEqual((bundle["settings"], bundle["id"], bundle["token"]), ({"max_hours": 4}, "id-1", CHANNEL))
        self.assertEqual(self.answer("settingsFiles", "some settings")["ok"]["settings"], {"max_hours": 4})
        self.assertEqual(self.answer("settingsFiles", "nothing")["ok"]["settings"], {})
        for case, expected in {
                "meeting list": "meeting list, not settings", "an array": "JSON object", "text": "JSON object",
                "null": "JSON object", "google without a secret": "client_id and client_secret",
                "channel without a refresh token": "no refresh token", "channel with an access token only": "no refresh token",
                "bundle with a channel that cannot be used": "no refresh token"}.items():
            with self.subTest(case):
                self.assertIn(expected, self.answer("settingsFiles", case)["error"])

    def test_the_settings_form_makes_the_document_the_server_keeps(self):
        def document(name):
            return self.answer("documents", name)

        self.assertEqual(document("nothing")["ok"], {})
        self.assertEqual(document("spaces")["ok"], {})
        self.assertEqual(document("settings")["ok"],
                         {"max_hours": 4, "tray_icon": False, "video_codec_args": ["-c:v", "libx264"]})
        self.assertEqual(document("boxes")["ok"], {"youtube_client_id": "id-1", "youtube_client_secret": "secret-1"})
        self.assertEqual(document("everything")["ok"], {"max_hours": 4, "youtube_client_id": "id-1",
                                                        "youtube_client_secret": "secret-1", "youtube_token": CHANNEL})
        for name, expected in {
                "invalid json": "not valid JSON", "not an object": "must be a JSON object", "a number": "must be a JSON object",
                "null": "must be a JSON object", "where the list is": "“meeting_file” says where a computer finds the list",
                "the server key": "“meeting_server_key” says where a computer finds the list",
                "the client in the json": "its own box", "the channel in the json": "youtube_token.json"}.items():
            with self.subTest(name):
                self.assertIn(expected, document(name)["error"])

    def test_the_server_refuses_what_the_page_refuses_and_keeps_what_the_page_makes(self):
        server = Server(self)
        for name in ("settings", "boxes", "everything"):
            server.keep_settings(self.answer("documents", name)["ok"])  # (it fails when the server says no)
        for name in config.NOT_SHARED:
            etag = call_server(server, "GET", "/api.php?doc=settings")[1].getheader("ETag")
            status = call_server(server, "POST", "/api.php?doc=settings", {name: "x"}, headers={"If-Match": etag})[0]
            self.assertEqual(status, 400, name)

    def test_a_settings_document_is_shown_in_the_form_and_is_made_again_as_it_was(self):
        self.assertEqual(self.answer("splits", "everything"), {
            "id": "id", "secret": "s", "token": CHANNEL, "text": '{\n  "max_hours": 4\n}'})
        self.assertEqual(self.answer("splits", "nothing"), {"id": "", "secret": "", "token": None, "text": ""})
        self.assertEqual(self.answer("splits", "values of another kind"), {"id": "", "secret": "", "token": None, "text": ""})
        self.assertEqual(self.answer("splits", "only the channel")["token"], CHANNEL)
        for name in ("nothing", "everything", "only the channel"):
            with self.subTest(name):
                self.assertEqual(self.answer("again", name)["ok"], self.SPLITS[name])

    def test_a_list_file_is_read_as_the_program_reads_it(self):
        found = self.answer("listFiles", "a list")["ok"]
        self.assertEqual(([m["id"] for m in found["meetings"]], found["computers"]), (["a", "b"], ["PC-A", "PC-B"]))
        config._list_from({**found, "activity": {}})  # the program takes it too
        self.assertEqual(self.answer("listFiles", "no computers")["ok"]["computers"], [])
        self.assertEqual(self.answer("listFiles", "computers that are not text")["ok"]["computers"], ["1", "PC-A"])
        for name, expected in {"no meetings": "not a meeting list", "settings": "not a meeting list",
                               "an array": "not a meeting list", "a meeting without an id": "no id",
                               "a meeting that is not an object": "no id"}.items():
            with self.subTest(name):
                self.assertIn(expected, self.answer("listFiles", name)["error"])

    def test_a_channel_is_read_as_the_program_reads_it(self):
        from smartrecord import youtube

        for name, value in self.TOKENS.items():
            got, token = self.answer("tokens", name), youtube.token_from(value)
            with self.subTest(name):
                if token is None:
                    self.assertIsNone(got)
                else:
                    self.assertEqual({**asdict(youtube.Token()), **got}, asdict(token))

    def test_the_words_are_the_words_of_the_program(self):
        constants = self.answers["constants"]
        self.assertEqual(constants["REPEATS"], scheduler.REPEATS)
        self.assertEqual(constants["DOING"], activity.DOING)
        self.assertEqual(constants["STALE_SECONDS"], activity.STALE_SECONDS)


class LockTests(unittest.TestCase):
    """Several PHP processes changing the same list at the same moment (what a busy web host does)."""

    WORKER = """<?php
require $argv[1];  // api.php: under the command line it only defines its functions
[$dir, $name] = [$argv[2], $argv[3]];
for ($i = 0; $i < 8; $i++) {
    do {  // read the list, add a meeting, save it on the revision that was read: again, when somebody was faster
        [$body, $revision] = read_list($dir);
        $list = json_decode($body, false);
        $list->meetings[] = (object) ['id' => "$name-$i", 'title' => 'T', 'link' => '', 'start' => '2099-01-01T10:00'];
        $saved = replace_list($dir, $list, $revision);
    } while ($saved === null);
}
"""

    def test_processes_changing_the_list_at_the_same_moment_lose_nothing(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "worker.php").write_text(self.WORKER, encoding="utf-8")
        data = folder / "data"
        workers = [subprocess.Popen([PHP, str(folder / "worker.php"), str(SERVER / "api.php"), str(data), f"p{n}"],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
                   for n in range(4)]
        for worker in workers:
            out = worker.communicate(timeout=120)[0].decode(errors="replace")
            self.assertEqual(worker.returncode, 0, out)
        stored = json.loads((data / "meeting-list.php").read_text(encoding="utf-8")[len(GUARD):])
        self.assertEqual(sorted(m["id"] for m in stored["meetings"]),
                         sorted(f"p{n}-{i}" for n in range(4) for i in range(8)))


class WrongKeyCountTests(unittest.TestCase):
    """The counting of wrong keys with the time given by the test, so that nothing has to wait for 15 minutes."""

    SCRIPT = """<?php
require $argv[1];  // api.php: on the command line it only defines its functions
error_reporting(E_ALL);
ini_set('display_errors', 'stderr');
$dir = $argv[2];
$t = 1000000;
$out = [];

for ($i = 0; $i < 50; $i++) {
    note_wrong_key($dir, 'same', 'one-wrong-key', $t + $i);
}
$out['one key again and again'] = seconds_to_wait($dir, 'same', $t + 50);

for ($i = 0; $i < 9; $i++) {
    note_wrong_key($dir, 'tries', "key-$i", $t + $i);
}
$out['nine different keys'] = seconds_to_wait($dir, 'tries', $t + 9);
note_wrong_key($dir, 'tries', 'key-9', $t + 9);
$out['the tenth, at once'] = seconds_to_wait($dir, 'tries', $t + 9);
$out['a second later'] = seconds_to_wait($dir, 'tries', $t + 10);
$out['a second before the end'] = seconds_to_wait($dir, 'tries', $t + 9 + 899);
$out['at the end'] = seconds_to_wait($dir, 'tries', $t + 9 + 900);
$out['another address'] = seconds_to_wait($dir, 'other', $t + 10);
note_wrong_key($dir, 'tries', 'key-10', $t + 500);  // a request that was on its way: the block is not made longer
$out['not made longer'] = seconds_to_wait($dir, 'tries', $t + 500);
note_wrong_key($dir, 'tries', 'key-11', $t + 2000);
$out['counted again after the block'] = [seconds_to_wait($dir, 'tries', $t + 2000),
    count(load_wrong_keys($dir)['tries']['keys'])];

for ($i = 0; $i < 9; $i++) {
    note_wrong_key($dir, 'slow', "key-$i", $t + 3000 + $i * 100);  // nine keys over 800 seconds
}
note_wrong_key($dir, 'slow', 'key-9', $t + 3000 + 901);  // the tenth, but the first is older than the window
$out['old mistakes are forgotten'] = [seconds_to_wait($dir, 'slow', $t + 3901),
    count(load_wrong_keys($dir)['slow']['keys'])];

for ($i = 0; $i < 600; $i++) {
    note_wrong_key($dir, "address-$i", 'k', $t + 9000 + $i);
}
$all = load_wrong_keys($dir);
$out['addresses kept'] = [count($all), isset($all['address-599']), isset($all['address-0'])];
save_wrong_keys($dir, [], $t);
$out['nothing left, no file'] = !file_exists($dir . '/' . WRONG_KEYS_FILE);

$ids = [];
foreach (['203.0.113.5', '2001:db8:1:2:aaaa:bbbb:cccc:dddd', '2001:db8:1:2::1', '2001:db8:1:3::1', '::ffff:203.0.113.5',
        '', 'garbage'] as $address) {
    $_SERVER['REMOTE_ADDR'] = $address;
    $ids[] = client_id();
}
unset($_SERVER['REMOTE_ADDR']);
$out['who is counted'] = $ids;
$out['no address'] = client_id();
echo json_encode($out);
"""

    def test_wrong_keys_are_counted_as_the_comments_of_api_php_say(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "count.php").write_text(self.SCRIPT, encoding="utf-8")
        done = subprocess.run([PHP, str(folder / "count.php"), str(SERVER / "api.php"), str(folder / "data")],
                              capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertEqual(done.stderr, "")
        self.assertEqual(json.loads(done.stdout), {
            "one key again and again": 0,  # the same wrong key is not guessing
            "nine different keys": 0,
            "the tenth, at once": 900,
            "a second later": 899,
            "a second before the end": 1,
            "at the end": 0,
            "another address": 0,
            "not made longer": 409,
            "counted again after the block": [0, 1],
            "old mistakes are forgotten": [0, 1],
            "addresses kept": [500, True, False],
            "nothing left, no file": True,
            # an IPv6 address is its /64 (a person has all of them), an IPv4 address written as IPv6 is the IPv4 address
            "who is counted": ["203.0.113.5", "20010db800010002/64", "20010db800010002/64", "20010db800010003/64",
                               "203.0.113.5", "unknown", "unknown"],
            "no address": "unknown",
        })


class ServerListTests(unittest.TestCase):
    """What SmartRecord does with a server: read_list and update_list, as with a file."""

    def setUp(self):
        self.server = Server(self)
        self.remote = config.ServerList(self.server.url, KEY)

    def add(self, name):
        return lambda current: current.add_computer(name)

    def test_it_is_read_and_changed_like_a_file(self):
        self.assertEqual(config.read_list(self.remote).meetings, [])
        self.assertFalse(self.remote.exists())
        config.update_list(self.remote, lambda current: (
            current.add_computer("PC-A"), current.meetings.append(Meeting("a", "A", LINK, "2099-01-01T10:00"))))
        again = config.read_list(self.remote)
        self.assertEqual((again.computers, [m.title for m in again.meetings]), (["PC-A"], ["A"]))
        self.assertTrue(self.remote.exists())

    def test_nothing_is_sent_when_nothing_changed(self):
        sent = spy_on_requests(self)
        config.update_list(self.remote, self.add("PC-A"))
        config.update_list(self.remote, self.add("pc-a"))  # already there: the case does not matter
        config.read_list(self.remote)
        self.assertEqual(sent.count("POST"), 1)

    def test_a_change_that_fails_changes_nothing(self):
        def failing(current):
            current.add_computer("PC-X")
            raise ValueError("no")

        sent = spy_on_requests(self)
        with self.assertRaises(ValueError):
            config.update_list(self.remote, failing)
        self.assertNotIn("POST", sent)
        self.assertEqual(config.read_list(self.remote).computers, [])

    def test_a_change_is_made_again_when_another_computer_got_there_first(self):
        other, calls = config.ServerList(self.server.url, KEY), []

        def change(current):
            calls.append([m.id for m in current.meetings])
            current.meetings.append(Meeting("mine", "Mine", LINK, "2099-01-01T10:00"))
            if len(calls) == 1:  # while this computer works, another one saves its own change
                other.update(lambda theirs: theirs.meetings.append(Meeting("theirs", "Theirs", LINK, "2099-01-01T11:00")))

        result = self.remote.update(change)
        self.assertEqual(calls, [[], ["theirs"]])  # made again, on what the other computer left
        self.assertEqual(sorted(m.id for m in config.read_list(self.remote).meetings), ["mine", "theirs"])
        self.assertEqual(sorted(m.id for m in result.meetings), ["mine", "theirs"])

    def test_it_gives_up_when_the_list_keeps_changing_and_saves_nothing_of_its_own(self):
        other, names = config.ServerList(self.server.url, KEY), itertools.count()

        def change(current):
            current.add_computer("PC-A")
            other.update(lambda theirs: theirs.add_computer(f"OTHER-{next(names)}"))  # a new change each time

        with mock.patch.object(config, "SERVER_TRIES", 3), mock.patch.object(config.random, "uniform", return_value=0):
            with self.assertRaises(config.ListError) as caught:
                self.remote.update(change)
        self.assertIn("keep changing it", str(caught.exception))
        self.assertNotIn("PC-A", config.read_list(self.remote).computers)

    def test_changes_made_at_the_same_moment_are_all_kept(self):
        errors = []

        def work(number):
            remote = config.ServerList(self.server.url, KEY)
            try:
                for step in range(5):
                    remote.update(lambda current: current.meetings.append(
                        Meeting(f"m-{number}-{step}", "T", LINK, "2099-01-01T10:00")))
            except Exception as exc:  # noqa: BLE001 - reported below
                errors.append(exc)

        with mock.patch.object(config, "SERVER_TRIES", 100), mock.patch.object(config.random, "uniform",
                                                                                return_value=0.01):
            threads = [threading.Thread(target=work, args=(number,)) for number in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(120)
        self.assertEqual(errors, [])
        self.assertEqual(len(config.read_list(self.remote).meetings), 20)

    def test_a_wrong_or_missing_key_is_explained(self):
        for key in ("", "wrong"):
            with self.subTest(key=key), self.assertRaises(config.ListError) as caught:
                config.read_list(config.ServerList(self.server.url, key))
            self.assertIn("refused the key", str(caught.exception))

    def test_a_computer_that_tried_too_many_keys_is_told_why(self):
        for number in range(10):
            with self.assertRaises(config.ListError):
                config.read_list(config.ServerList(self.server.url, f"wrong-key-number-{number:03d}"))
        with self.assertRaises(config.ListError) as caught:
            config.read_list(self.remote)  # the right key, from the address that is refused
        self.assertIn("the server answered 429: too many wrong keys from this address: try again in 15 minutes",
                      str(caught.exception))

    def test_a_server_that_is_not_set_up_is_explained(self):
        self.server.config.unlink()
        with self.assertRaises(config.ListError) as caught:
            config.read_list(self.remote)
        self.assertIn("the server answered 503: config.php is missing", str(caught.exception))

    def test_the_key_is_never_shown(self):
        remote = config.ServerList(self.server.url, "very-secret-key")
        self.assertNotIn("very-secret-key", repr(remote) + str(remote))
        with self.assertRaises(config.ListError) as caught:
            config.read_list(remote)
        self.assertNotIn("very-secret-key", str(caught.exception))

    def test_a_server_that_is_not_there_is_explained(self):
        with self.assertRaises(config.ListError) as caught:  # a closed port: the real thing, which is slow on Windows
            config.read_list(config.ServerList(f"http://127.0.0.1:{free_port()}", KEY))
        self.assertIn("cannot be reached", str(caught.exception))

    def test_a_server_that_does_not_answer_is_explained(self):
        with mock.patch.object(config, "SERVER_TIMEOUT_SECONDS", 0.3), self.assertRaises(config.ListError) as caught:
            config.read_list(config.ServerList(hanging_address(self), KEY))
        self.assertIn("cannot be reached: no answer within 0.3 seconds", str(caught.exception))

    def test_an_address_that_is_not_a_smartrecord_server_is_explained(self):
        cases = (("a web page", answering(200, b"<html>hello</html>", "text/html"), "did not answer with a meeting list"),
                 ("other json", answering(200, b'{"hello": 1}', "application/json"), "did not answer with a meeting list"),
                 ("a missing page", answering(404, b"nope", "text/plain"), "answered 404"),
                 ("a server that says why", answering(500, b'{"error": "disk full"}', "application/json"), "disk full"),
                 ("a firewall of the host", answering(403, b"Forbidden", "text/plain"), "the web host refused the request"))
        for name, handler, expected in cases:
            with self.subTest(name), self.assertRaises(config.ListError) as caught:
                config.read_list(config.ServerList(serve(self, handler), KEY))
            self.assertIn(expected, str(caught.exception))
        with self.assertRaises(config.ListError):
            config.read_list(config.ServerList("http://", KEY))  # not even an address

    def test_a_redirect_is_never_followed_so_the_key_goes_nowhere_else(self):
        seen = []
        elsewhere = serve(self, answering(200, b"{}", "application/json", seen=seen))
        sender = serve(self, answering(302, b"", "text/plain", [("Location", elsewhere + "/api.php")]))
        with self.assertRaises(config.ListError) as caught:
            config.read_list(config.ServerList(sender, KEY))
        self.assertIn("sends us to " + elsewhere, str(caught.exception))
        self.assertEqual(seen, [])  # the key was never sent there

    def test_addresses_in_the_settings(self):
        for text in ("https://records.example.com", "HTTP://records.example.com/", ' "https://records.example.com//" '):
            with self.subTest(text=text):
                found = config.list_file({"meeting_file": text, "meeting_server_key": " k "})
                self.assertIsInstance(found, config.ServerList)
                self.assertEqual(found.url.lower(), text.strip().strip('"').rstrip("/").lower())
                self.assertEqual((found.key, found.endpoint.lower()),
                                 ("k", found.url.lower() + "/api.php"))  # the API is api.php next to the page
        page = config.list_file({"meeting_file": "https://records.example.com/smartrecord/api.php"})
        self.assertEqual(page.endpoint, "https://records.example.com/smartrecord/api.php")  # used as it is
        cfg = {"meeting_file": "https://a.example/", "meeting_server_key": "k"}
        self.assertEqual(config.list_file(cfg), config.list_file({**cfg, "meeting_server_key": "other"}))  # same place
        self.assertTrue(config.is_shared(cfg))
        self.assertFalse(config.list_file(cfg).is_dir())
        self.assertEqual(config.list_file({"meeting_file": r"C:\lists\meeting-list.json"}),
                         Path(r"C:\lists\meeting-list.json"))  # a file is still a file
        self.assertEqual(config.list_file({"meeting_file": "httpish.json"}), config.DATA_DIR / "httpish.json")

    def test_a_new_server_starts_as_a_copy_of_the_current_list_and_an_existing_one_is_kept(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        file = folder / "elsewhere" / "meeting-list.json"
        old_cfg = {**shared.CFG, "meeting_file": str(file)}
        new_cfg = {**shared.CFG, "meeting_file": self.server.url, "meeting_server_key": KEY}
        config.update_list(file, lambda current: (
            current.add_computer("PC-A"), current.meetings.append(Meeting("a", "A", LINK, "2099-01-01T10:00"))))
        self.assertEqual(config.start_list_from(old_cfg, new_cfg), 1)  # the meetings follow
        self.assertEqual([m.title for m in config.read_list(self.remote).meetings], ["A"])
        back = {**shared.CFG, "meeting_file": str(folder / "back.json")}
        self.assertEqual(config.start_list_from(new_cfg, back), 1)  # and from the server to a file
        self.assertEqual([m.title for m in config.read_list(config.list_file(back)).meetings], ["A"])
        config.update_list(self.remote, lambda current: setattr(current, "meetings", []))
        self.assertEqual(config.start_list_from(old_cfg, new_cfg), 0)  # it holds a list now: used as it is
        self.assertEqual(config.read_list(self.remote).meetings, [])

    def test_a_server_that_cannot_be_used_is_refused_without_changing_anything(self):
        config.update_list(self.remote, self.add("PC-A"))
        wrong_key = {**shared.CFG, "meeting_file": self.server.url, "meeting_server_key": "wrong"}
        with self.assertRaises(config.ListError):
            config.start_list_from({**shared.CFG, "meeting_file": ""}, wrong_key)
        self.assertEqual(config.read_list(self.remote).computers, ["PC-A"])


class Var:
    """A tkinter variable, without a window."""

    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class WindowStandIn:
    """What the "Pull from server..." button of the Settings window uses, without a screen: the real methods of the
    window run on this, so what they do with the server and with config.json is real; the window's variables are plain
    ones and the button only notes how it was set."""

    def __init__(self, cfg):
        from smartrecord import gui

        for name in ("pull_settings", "_offer_pull", "_pull_failed", "_address"):
            setattr(self, name, types.MethodType(getattr(gui.SettingsWindow, name), self))
        self.app = types.SimpleNamespace(cfg=cfg, in_background=self.in_background)
        self.file, self.server_key = Var(cfg["meeting_file"]), Var(cfg["meeting_server_key"])
        self.browser, self.youtube_id = Var(cfg["meeting_browser"]), Var(cfg["youtube_client_id"])
        self.youtube_secret, self.youtube_privacy = Var(cfg["youtube_client_secret"]), Var(cfg["youtube_privacy"])
        self.youtube_status = Var("No YouTube channel connected.")
        self.pull_button = mock.Mock()
        self.exists = True

    def winfo_exists(self):
        return self.exists

    @staticmethod
    def in_background(job, then=None, on_error=None):  # at once, and the errors the window shows as they are
        try:
            result = job()
        except (ValueError, config.ListError) as exc:
            on_error(str(exc))
        else:
            then(result)


class PullTests(unittest.TestCase):
    """Taking the settings the server keeps for all the computers: config.fetch_pull and apply_pull, the `pull`
    command, and the button of the Settings window. A temporary config.json: never the real one."""

    SHARED = {"youtube_client_id": "id-1.apps.example.com", "youtube_client_secret": "secret-1", "max_hours": 4,
              "tray_icon": False, "video_codec_args": ["-c:v", "libx264", "-crf", "30"]}

    def setUp(self):
        self.server = Server(self)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(config, "CONFIG_FILE", root / "config.json"))
        self.enterContext(mock.patch.object(config, "YOUTUBE_TOKEN_FILE", root / "youtube_token.json"))
        self.cfg = {**config.DEFAULT_CONFIG, "meeting_file": self.server.url, "meeting_server_key": KEY}
        config.save_config(self.cfg)

    def another_server(self, data):
        """The settings of a computer that uses a server which keeps `data` for all the computers: a server of another
        version, say, which accepts what this api.php refuses."""
        address = serve(self, answering(200, json.dumps(data).encode(), "application/json"))
        return {**self.cfg, "meeting_file": address}

    def run_cli(self, *argv):
        out = io.StringIO()
        with mock.patch("smartrecord.cli.setup_logging"), contextlib.redirect_stdout(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    # -- fetch_pull and apply_pull ---------------------------------------------------------------------------------

    def test_what_the_server_keeps_is_shown_first_and_then_taken(self):
        self.server.keep_settings(self.SHARED)
        pull = config.fetch_pull(self.cfg)
        self.assertEqual(config.load_config(), self.cfg)  # looking changes nothing
        self.assertEqual(pull.changes, {
            "youtube_client_id": ("", "id-1.apps.example.com"), "youtube_client_secret": ("", "secret-1"),
            "max_hours": (8, 4), "tray_icon": (True, False),
            "video_codec_args": (config.DEFAULT_CONFIG["video_codec_args"], ["-c:v", "libx264", "-crf", "30"])})
        text = "\n".join(config.describe_pull(pull))
        self.assertIn("max_hours: 8 -> 4", text)
        self.assertIn('video_codec_args: ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28"] -> '
                      '["-c:v", "libx264", "-crf", "30"]', text)
        self.assertIn("youtube_client_secret: (empty) -> (set)", text)
        self.assertNotIn("secret-1", text)  # a secret is only said to be there
        saved = config.apply_pull(pull)
        self.assertEqual(config.load_config(), saved)
        self.assertEqual({**self.cfg, **self.SHARED}, saved)  # what the server keeps, and everything else as it was

    def test_a_long_value_is_cut_when_shown(self):
        shown = config.show_setting("zoom_audio_apps", ["a-very-long-name.exe"] * 10)
        self.assertEqual(len(shown), 60)
        self.assertTrue(shown.endswith("..."))
        self.assertEqual(config.show_setting("display_name", "Office"), '"Office"')
        self.assertEqual(config.show_setting("youtube_client_secret", "x"), "(set)")
        self.assertEqual(config.show_setting("meeting_server_key", ""), "(empty)")

    def test_what_is_the_same_here_is_not_a_change(self):
        self.server.keep_settings({"max_hours": 8, "display_name": "Office"})
        pull = config.fetch_pull(self.cfg)
        self.assertEqual((pull.same, pull.changes), (["max_hours"], {"display_name": ("", "Office")}))
        self.assertIn("Already the same here: max_hours", config.describe_pull(pull))
        again = config.fetch_pull({**self.cfg, "display_name": "Office"})
        self.assertEqual((again.changes, again.same, again.empty), ({}, ["max_hours", "display_name"], False))

    def test_a_server_that_keeps_nothing_gives_an_empty_pull(self):
        pull = config.fetch_pull(self.cfg)
        self.assertEqual((pull.empty, pull.changes, config.describe_pull(pull)), (True, {}, []))

    def test_what_this_computer_cannot_use_is_left_out_and_said(self):
        pull = config.fetch_pull(self.another_server({
            "meeting_file": r"\\NAS\other.json", "meeting_server_key": "other-key", "future_option": 1,
            "max_hours": "many", "tray_icon": 1, "video_fps": True, "video_codec_args": ["-c:v", 5],
            "zoom_audio_apps": "zoom.exe", "display_name": "Office"}))
        self.assertEqual(pull.changes, {"display_name": ("", "Office")})
        self.assertEqual(sorted(pull.left_out), sorted([
            "meeting_file", "meeting_server_key", "future_option", "max_hours", "tray_icon", "video_fps",
            "video_codec_args", "zoom_audio_apps"]))
        self.assertIn("where this computer finds the list", pull.left_out["meeting_file"])
        self.assertIn("where this computer finds the list", pull.left_out["meeting_server_key"])
        self.assertIn("no such setting", pull.left_out["future_option"])
        for name in ("max_hours", "tray_icon", "video_fps", "video_codec_args", "zoom_audio_apps"):
            self.assertIn("not the kind", pull.left_out[name], name)
        text = "\n".join(config.describe_pull(pull))
        self.assertIn("Not taken, meeting_file: it says where this computer finds the list", text)
        self.assertNotIn("other-key", text)
        saved = config.apply_pull(pull)
        self.assertEqual((saved["meeting_file"], saved["meeting_server_key"]), (self.server.url, KEY))
        self.assertEqual({**self.cfg, "display_name": "Office"}, saved)  # nothing else changed

    def test_numbers_and_texts_of_the_right_kind_are_taken(self):
        self.server.keep_settings({"sound_threshold": 0.05, "join_early_minutes": 1.5, "audio_bitrate": "96k",
                                   "zoom_audio_apps": ["zoom.exe", "teams.exe"], "leave_meeting_when_done": False})
        pull = config.fetch_pull(self.cfg)
        self.assertEqual(sorted(pull.changes), ["audio_bitrate", "join_early_minutes", "leave_meeting_when_done",
                                                "sound_threshold", "zoom_audio_apps"])
        self.assertEqual(pull.left_out, {})

    def test_a_new_client_says_that_the_channel_must_be_connected_again(self):
        self.server.keep_settings({"youtube_client_id": "id-2", "youtube_client_secret": "secret-2"})
        self.assertEqual(config.fetch_pull(self.cfg).notes, [])  # no channel is connected on this computer
        config.YOUTUBE_TOKEN_FILE.write_text("{}", encoding="utf-8")
        pull = config.fetch_pull(self.cfg)
        self.assertIn("connect it again", " ".join(pull.notes))
        self.assertIn("connect it again", "\n".join(config.describe_pull(pull)))
        self.assertEqual(config.fetch_pull({**self.cfg, "youtube_client_id": "id-2"}).notes, [])  # only the secret

    def test_the_youtube_channel_of_the_server_is_taken_without_showing_its_token(self):
        from smartrecord import youtube

        self.server.keep_settings({"youtube_token": CHANNEL, "max_hours": 4})
        pull = config.fetch_pull(self.cfg)
        self.assertEqual(pull.changes["youtube_token"], (None, CHANNEL))
        self.assertFalse(config.YOUTUBE_TOKEN_FILE.exists())  # looking changes nothing
        text = "\n".join(config.describe_pull(pull))
        self.assertIn("youtube_token: (none) -> (channel: My channel)", text)
        self.assertNotIn("refresh-1", text)
        self.assertNotIn("access-1", text)
        saved = config.apply_pull(pull)
        self.assertNotIn("youtube_token", saved)  # the channel is a file of its own, not a line of config.json
        self.assertNotIn("refresh-1", config.CONFIG_FILE.read_text(encoding="utf-8"))
        token = youtube.load_token()
        self.assertEqual((token.refresh_token, token.channel_title, token.expires_at, token.connected),
                         ("refresh-1", "My channel", 1999999999.5, True))
        self.assertEqual(saved["max_hours"], 4)
        again = config.fetch_pull(config.load_config())
        self.assertEqual((again.same, again.changes), (["youtube_token", "max_hours"], {}))

    def test_another_channel_replaces_the_one_connected_here(self):
        from smartrecord import youtube

        youtube.save_token(youtube.Token(access_token="old", refresh_token="refresh-0", channel_title="Old channel"))
        self.server.keep_settings({"youtube_token": CHANNEL})
        pull = config.fetch_pull(self.cfg)
        self.assertEqual(pull.changes["youtube_token"][0]["channel_title"], "Old channel")
        self.assertIn("youtube_token: (channel: Old channel) -> (channel: My channel)", "\n".join(config.describe_pull(pull)))
        config.apply_pull(pull)
        self.assertEqual(youtube.load_token().refresh_token, "refresh-1")

    def test_a_new_client_with_its_channel_needs_no_new_connection(self):
        from smartrecord import youtube

        youtube.save_token(youtube.Token(refresh_token="refresh-0"))
        self.server.keep_settings({"youtube_client_id": "id-2", "youtube_client_secret": "secret-2",
                                   "youtube_token": CHANNEL})
        pull = config.fetch_pull(self.cfg)
        self.assertEqual((sorted(pull.changes), pull.notes),
                         (["youtube_client_id", "youtube_client_secret", "youtube_token"], []))

    def test_a_youtube_channel_that_cannot_be_used_is_left_out(self):
        for name, value in {"text": "refresh-1", "no refresh token": {"access_token": "x"},
                            "empty refresh token": {"refresh_token": " "}, "a list": [CHANNEL],
                            "time as text": {**CHANNEL, "expires_at": "soon"},
                            "time as true": {**CHANNEL, "expires_at": True},
                            "a title that is not text": {**CHANNEL, "channel_title": 5}}.items():
            with self.subTest(name):
                pull = config.fetch_pull(self.another_server({"youtube_token": value, "display_name": "Office"}))
                self.assertEqual(sorted(pull.changes), ["display_name"])
                self.assertIn("youtube_token.json with a refresh token", pull.left_out["youtube_token"])
        self.assertFalse(config.YOUTUBE_TOKEN_FILE.exists())

    def test_a_list_that_is_not_on_a_server_cannot_pull(self):
        for setting in ("", r"C:\lists\meeting-list.json"):
            with self.subTest(setting=setting), self.assertRaises(config.ListError) as caught:
                config.fetch_pull({**self.cfg, "meeting_file": setting})
            self.assertIn("not on a server", str(caught.exception))

    def test_a_wrong_key_and_a_server_that_is_not_there_are_explained(self):
        with self.assertRaises(config.ListError) as caught:
            config.fetch_pull({**self.cfg, "meeting_server_key": "wrong"})
        self.assertIn("refused the key", str(caught.exception))
        with self.assertRaises(config.ListError) as caught:
            config.fetch_pull({**self.cfg, "meeting_file": f"http://127.0.0.1:{free_port()}"})
        self.assertIn("cannot be reached", str(caught.exception))

    def test_a_server_that_is_older_than_this_program_is_explained(self):
        old = answering(200, json.dumps(listing()).encode(), "application/json")  # it answers with the list, always
        with self.assertRaises(config.ListError) as caught:
            config.fetch_pull({**self.cfg, "meeting_file": serve(self, old)})
        self.assertIn("older than this program", str(caught.exception))
        self.assertIn("api.php", str(caught.exception))
        for name, body, kind in (("a list", b"[]", "application/json"), ("a web page", b"<html>hi</html>", "text/html")):
            with self.subTest(name), self.assertRaises(config.ListError) as caught:
                config.fetch_pull({**self.cfg, "meeting_file": serve(self, answering(200, body, kind))})
            self.assertIn("did not answer with settings", str(caught.exception))

    def test_the_server_and_the_program_agree_on_what_is_not_shared(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "names.php").write_text("<?php\nrequire $argv[1];  // api.php: it only defines its functions\n"
                                          "echo json_encode(NOT_SHARED);\n", encoding="utf-8")
        done = subprocess.run([PHP, str(folder / "names.php"), str(SERVER / "api.php")], capture_output=True,
                              text=True, timeout=60, creationflags=NO_WINDOW)
        self.assertEqual((done.returncode, json.loads(done.stdout)), (0, list(config.NOT_SHARED)), done.stderr)
        self.assertLessEqual(set(config.NOT_SHARED), set(config.DEFAULT_CONFIG))

    # -- the command -----------------------------------------------------------------------------------------------

    def test_the_command_shows_and_takes_the_settings_but_not_what_was_set_for_one_run(self):
        self.server.keep_settings({"max_hours": 4, "youtube_client_secret": "secret-1"})
        code, out = self.run_cli("pull", "--set", "display_name=Only today")
        self.assertEqual(code, 0)
        self.assertIn("max_hours: 8 -> 4", out)
        self.assertIn("youtube_client_secret: (empty) -> (set)", out)
        self.assertNotIn("secret-1", out)
        self.assertIn("Took 2 setting(s) from the server", out)
        saved = config.load_config()
        self.assertEqual((saved["max_hours"], saved["youtube_client_secret"], saved["display_name"]),
                         (4, "secret-1", ""))  # the --set of this run is not kept
        code, out = self.run_cli("pull")
        self.assertEqual(code, 0)
        self.assertIn("Nothing to change on this computer.", out)
        self.assertNotIn("Took", out)

    def test_the_command_explains_what_is_wrong(self):
        code, out = self.run_cli("pull")
        self.assertEqual(code, 0)
        self.assertIn("The server keeps no settings for the computers yet", out)
        with self.assertLogs("smartrecord", "ERROR") as logs:
            code = self.run_cli("pull", "--set", "meeting_file=")[0]
        self.assertEqual(code, 2)
        self.assertIn("not on a server", logs.output[0])
        self.assertEqual(config.load_config(), self.cfg)

    # -- the button of the Settings window -------------------------------------------------------------------------

    @contextlib.contextmanager
    def boxes(self, answer=True):
        """The boxes the window shows, recorded: what they said, and (askokcancel) what the user answered."""
        from smartrecord import gui

        with mock.patch.object(gui.messagebox, "askokcancel", return_value=answer) as ask, \
                mock.patch.object(gui.messagebox, "showinfo") as info, \
                mock.patch.object(gui.messagebox, "showerror") as error:
            yield types.SimpleNamespace(ask=ask, info=info, error=error)

    def test_the_window_shows_what_would_change_and_takes_it_when_the_user_agrees(self):
        self.server.keep_settings({**self.SHARED, "meeting_browser": "chrome"})
        window = WindowStandIn(config.load_config())
        window.youtube_privacy.set("public")  # typed, not saved, and not something the server keeps: left alone
        with self.boxes() as boxes:
            window.pull_settings()
        question = boxes.ask.call_args.args[1]
        self.assertIn("Take these settings from the server?", question)
        self.assertIn("max_hours: 8 -> 4", question)
        self.assertNotIn("secret-1", question)
        saved = config.load_config()
        self.assertEqual((saved["max_hours"], saved["youtube_client_secret"], saved["meeting_browser"]),
                         (4, "secret-1", "chrome"))
        self.assertEqual(window.app.cfg, saved)
        self.assertEqual((window.youtube_id.get(), window.youtube_secret.get(), window.browser.get(),
                          window.youtube_privacy.get()), ("id-1.apps.example.com", "secret-1", "chrome", "public"))
        self.assertIn("Took 6 setting(s) from the server.", boxes.info.call_args.args[1])
        self.assertNotIn("Click Save", boxes.info.call_args.args[1])  # the address typed is the one that is saved
        boxes.error.assert_not_called()
        self.assertEqual([call.kwargs for call in window.pull_button.configure.call_args_list],
                         [{"state": "disabled"}, {"state": "normal"}])

    def test_the_window_shows_the_channel_it_was_connected_to(self):
        self.server.keep_settings({"youtube_token": CHANNEL})
        window = WindowStandIn(config.load_config())
        with self.boxes() as boxes:
            window.pull_settings()
        question = boxes.ask.call_args.args[1]
        self.assertIn("youtube_token: (none) -> (channel: My channel)", question)
        self.assertNotIn("refresh-1", question)
        self.assertEqual(window.youtube_status.get(), "Connected to: My channel")

    def test_the_window_changes_nothing_when_the_user_says_no(self):
        self.server.keep_settings(self.SHARED)
        window = WindowStandIn(config.load_config())
        with self.boxes(answer=False) as boxes:
            window.pull_settings()
        self.assertEqual(config.load_config(), self.cfg)
        self.assertEqual((window.youtube_id.get(), window.app.cfg), ("", self.cfg))
        boxes.info.assert_not_called()
        self.assertEqual(window.pull_button.configure.call_args.kwargs, {"state": "normal"})

    def test_the_window_uses_the_address_and_key_typed_in_it_and_does_not_save_them(self):
        config.save_config({**self.cfg, "meeting_file": "", "meeting_server_key": ""})  # a computer being set up
        self.server.keep_settings({"max_hours": 4})
        window = WindowStandIn(config.load_config())
        window.file.set(f' "{self.server.url}" ')
        window.server_key.set(KEY)
        with self.boxes() as boxes:
            window.pull_settings()
        saved = config.load_config()
        self.assertEqual((saved["max_hours"], saved["meeting_file"], saved["meeting_server_key"]), (4, "", ""))
        self.assertIn("Click Save to keep the server address and key", boxes.info.call_args.args[1])

    def test_the_window_says_when_there_is_nothing_to_take(self):
        window = WindowStandIn(config.load_config())
        with self.boxes() as boxes:
            window.pull_settings()
        boxes.ask.assert_not_called()
        self.assertIn("keeps no settings for the computers yet", boxes.info.call_args.args[1])
        self.server.keep_settings({"max_hours": 8})
        with self.boxes() as boxes:
            window.pull_settings()
        boxes.ask.assert_not_called()
        self.assertIn("already has the settings of the server", boxes.info.call_args.args[1])
        self.assertIn("Already the same here: max_hours", boxes.info.call_args.args[1])

    def test_the_window_explains_a_server_that_cannot_be_used(self):
        window = WindowStandIn(config.load_config())
        window.server_key.set("wrong")
        with self.boxes() as boxes:
            window.pull_settings()
        self.assertIn("could not be taken: the server refused the key", boxes.error.call_args.args[1])
        boxes.ask.assert_not_called()
        self.assertEqual(window.pull_button.configure.call_args.kwargs, {"state": "normal"})  # it can be tried again
        window.file.set("")
        with self.boxes() as boxes:
            window.pull_settings()
        self.assertIn("not on a server", boxes.error.call_args.args[1])

    def test_a_window_that_was_closed_meanwhile_is_not_touched(self):
        self.server.keep_settings(self.SHARED)
        window = WindowStandIn(config.load_config())
        window.exists = False
        with self.boxes() as boxes:
            window._offer_pull(config.fetch_pull(self.cfg))
            window._pull_failed("anything")
        for box in (boxes.ask, boxes.info, boxes.error):
            box.assert_not_called()
        self.assertEqual(config.load_config(), self.cfg)


class OnServer:
    """The scenarios of test_shared_list.py, with the meeting list on a server instead of in a file."""

    def where_the_list_is(self):
        self.server = Server(self)
        self.enterContext(mock.patch.object(config, "_OPENER", Network(config._OPENER, DOWN)))
        cfg = {**shared.CFG, "meeting_file": self.server.url, "meeting_server_key": KEY}
        return config.list_file(cfg), cfg, {**shared.CFG, "meeting_file": DOWN, "meeting_server_key": KEY}


class MeetingListOnServer(OnServer, shared.MeetingListTests):
    test_a_damaged_list_file_is_reported_and_left_alone = None  # a file: see below

    def test_a_damaged_list_on_the_server_is_reported_and_left_alone(self):
        self.server.store("{broken")
        self.assertIn("cannot be used", scheduler.view(self.cfg).problem)
        with self.assertRaises(config.ListError):
            scheduler.add_meeting(shared.LINK, "Sync", shared.FUTURE, "once", "", self.cfg)
        self.assertIn("cannot be used", scheduler.refresh(self.cfg).unreachable)
        self.assertEqual(self.server.stored.read_text(encoding="utf-8"), "{broken")  # never overwritten
        self.assertEqual(self.tasks_of("PC-A"), [])


class RefreshOnServer(OnServer, shared.RefreshTests):
    test_the_list_is_not_written_when_there_is_nothing_to_report = None  # see below

    def test_the_list_is_not_sent_when_there_is_nothing_to_report(self):
        self.put()
        scheduler.refresh(self.cfg)
        sent = spy_on_requests(self)
        scheduler.refresh(self.cfg)
        scheduler.refresh(self.cfg, verify=False)
        self.assertNotIn("POST", sent)


class AdHocOnServer(OnServer, shared.AdHocTests):
    pass


class PastRecordingsOnServer(OnServer, shared.PastRecordingTests):
    pass


class JoinOnServer(OnServer, shared.JoinTests):
    pass


class ActivityOnServer(OnServer, shared.ActivityTests):
    test_a_list_that_cannot_be_reached_never_holds_the_session_back = None  # see below
    test_a_line_that_cannot_be_understood_never_makes_the_list_unreadable = None
    test_a_list_written_before_activity_existed_is_not_rewritten_for_it = None

    def test_a_server_that_hangs_never_holds_the_session_back(self):
        remote = config.ServerList(hanging_address(self), KEY)
        with mock.patch.object(activity, "RETRY_SECONDS", 0.05), mock.patch.object(config, "SERVER_TIMEOUT_SECONDS", 0.2), \
                self.assertLogs("smartrecord.activity", "WARNING") as logs:
            started = time.monotonic()
            reporter = self.report(path=remote)
            reporter.set("recording")
            self.assertLess(time.monotonic() - started, 1)  # the session does not wait for the server
            time.sleep(0.8)  # several tries
        self.assertEqual(len(logs.records), 1)  # told once, not at each try
        reporter.stop()

    def test_the_line_is_written_once_the_server_answers_again(self):
        port, folder = self.server.port, self.server.folder
        self.server.stop()  # the web host is down
        with mock.patch.object(activity, "RETRY_SECONDS", 0.05), mock.patch.object(config, "SERVER_TIMEOUT_SECONDS", 0.3), \
                self.assertLogs("smartrecord.activity", "WARNING"):
            reporter = self.report()
            reporter.set("recording")
            time.sleep(0.5)  # a few tries that fail
            Server(self, folder=folder, port=port)  # the host is back, at the same address
            self.wait_until(lambda: self.line() and self.line().state == "recording",
                            "the line, once the server answers")
        reporter.stop()

    def test_a_line_that_cannot_be_understood_never_makes_the_list_unreadable(self):
        for bad in ("garbage", ["a"], None, {"PC-B": "x", "PC-C": {"state": "recording"}}):
            with self.subTest(activity=bad):
                self.server.store(json.dumps({"computers": ["PC-A"], "activity": bad, "meetings": []}))
                self.assertEqual(config.read_list(self.path).activity, {})
        self.server.store(json.dumps({"computers": ["PC-A"], "meetings": []}))  # an older file
        self.assertEqual(config.read_list(self.path).computers, ["PC-A"])

    def test_a_list_written_before_activity_existed_is_not_sent_again_for_it(self):
        self.server.store(json.dumps({"computers": ["PC-A"], "meetings": []}))
        before = self.server.stored.read_bytes()
        sent = spy_on_requests(self)
        config.update_list(self.path, lambda current: current.add_computer("PC-A"))
        scheduler.refresh(self.cfg)
        self.assertNotIn("POST", sent)
        self.assertEqual(self.server.stored.read_bytes(), before)


class CommandLineOnServer(OnServer, shared.CommandLineTests):
    pass


if __name__ == "__main__":
    unittest.main()
