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
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from smartrecord import activity, config, links, scheduler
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

    def store(self, text):
        """Puts `text` in the stored list, as if somebody had edited the file on the server."""
        self.data.mkdir(exist_ok=True)
        self.stored.write_text(text, encoding="utf-8")

    def stored_json(self):
        """What the stored list holds (the first line, which keeps the web out of the file, is not JSON)."""
        text = self.stored.read_text(encoding="utf-8")
        assert text.startswith(GUARD), text[:80]
        return json.loads(text[len(GUARD):])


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

    def spy(remote, method, *args):
        sent.append(method)
        return real(remote, method, *args)

    test.enterContext(mock.patch.object(config.ServerList, "_ask", spy))
    return sent


class ApiTests(unittest.TestCase):
    """The HTTP API, as a computer or the web page uses it."""

    def setUp(self):
        self.server = Server(self)

    def call(self, method, path="/api.php", body=None, key=KEY, headers=None):
        """One request. Returns (status, response, body), the body decoded when it is JSON."""
        headers = dict(headers or {})
        if key is not None:
            headers["X-SmartRecord-Key"] = key
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=15)
        try:
            connection.request(method, path, body, headers)
            answer = connection.getresponse()
            raw = answer.read()
        finally:
            connection.close()
        return answer.status, answer, (json.loads(raw) if "json" in answer.getheader("Content-Type", "") else
                                       raw.decode("utf-8"))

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


def page_script():
    """The JavaScript of the web page, as the browser gets it (api.php is next to the page)."""
    page = (SERVER / "index.php").read_text(encoding="utf-8")
    return re.search(r'<script nonce="<\?= \$nonce \?>">(.*?)</script>', page, re.S).group(1).replace("<?= $api ?>", '"/api.php"')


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
            self.assertTrue(address.startswith("data:"), f"{address} is loaded from elsewhere")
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
        self.assertEqual(re.findall(r'<option value="(\w+)">([^<]+)</option>', page), list(scheduler.REPEATS.items()))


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
fs.writeFileSync(process.argv[3], JSON.stringify({
  next: input.next.map(c => {
    const at = page.nextStart(c.meeting, wallOfIso(c.now));
    return at === null ? null : new Date(at).toISOString().slice(0, 19);
  }),
  delivery: input.delivery.map(c => page.delivery(c.meeting, wallOfIso(c.now))),
  describe: input.describe.map(c => page.describe(c.line, localOfIso(c.now))),
  ids: input.ids.map(title => page.newId(title)),
  redact: input.redact.map(text => page.redact(text)),
  constants: {REPEATS: page.REPEATS, DOING: page.DOING, STALE_SECONDS: page.STALE_SECONDS},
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

    @classmethod
    def setUpClass(cls):
        folder = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, folder, ignore_errors=True)
        script = page_script().rstrip()
        assert script.endswith("})();"), "the script of the page does not end the way this test expects"
        script = script[:-len("})();")] + ("globalThis.page = {nextStart, delivery, describe, newId, redact, REPEATS, "
                                            "DOING, STALE_SECONDS};\n})();")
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
                 "ids": cls.TITLES, "redact": cls.LINKS}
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
