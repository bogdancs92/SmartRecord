"""YouTube uploads and the recordings index: pure logic, without a network or a real Google account.

Run: .venv\\Scripts\\python -m unittest discover -s tests -t .
"""
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from unittest import mock

from smartrecord import config, recordings, scheduler, youtube
from smartrecord.config import Meeting

CFG = dict(config.DEFAULT_CONFIG)


class FakeResponse:
    def __init__(self, body=b"{}", headers=None):
        self.body, self.headers = body, headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


class YouTubeLogicTests(unittest.TestCase):
    def test_a_title_is_made_acceptable_for_youtube(self):
        self.assertEqual(youtube.video_title("  Q&A <live>  "), "Q&A live")
        self.assertEqual(youtube.video_title(""), "Recording")
        self.assertEqual(len(youtube.video_title("x" * 150)), 100)

    def test_the_client_can_come_from_the_settings_or_a_downloaded_json(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "client_secret.json")
            with mock.patch.object(config, "YOUTUBE_CLIENT_FILE", path):
                with self.assertRaises(youtube.YouTubeError):
                    youtube.client_config({**CFG, "youtube_client_id": "", "youtube_client_secret": ""})
                path.write_text(json.dumps({"installed": {"client_id": "id-1", "client_secret": "secret-1"}}),
                                encoding="utf-8")
                self.assertEqual(youtube.client_config(CFG), ("id-1", "secret-1"))
                self.assertEqual(youtube.client_config({**CFG, "youtube_client_id": "id-2",
                                                        "youtube_client_secret": "secret-2"}), ("id-2", "secret-2"))

    def test_the_token_is_read_back_and_says_which_channel_it_is(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(config, "YOUTUBE_TOKEN_FILE", Path(folder, "youtube_token.json")):
            self.assertFalse(youtube.load_token().connected)
            youtube.save_token(youtube.Token("access", "refresh", 1, "scope", "UC1", "My channel"))
            token = youtube.load_token()
            self.assertEqual((token.refresh_token, token.channel_title), ("refresh", "My channel"))
            self.assertIn("My channel", youtube.connection_text(token))
            youtube.disconnect()
            self.assertFalse(youtube.load_token().connected)

    def test_the_upload_sends_the_file_in_chunks_and_reports_progress(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "recording.mp4")
            path.write_bytes(b"0123456789")
            sent, percentages = [], []

            def fake_request(request, timeout=60):
                chunk = request.data
                content_range = request.headers["Content-range"]
                sent.append((content_range, chunk))
                offset = int(content_range.split()[1].split("-")[0])
                if offset == 0:
                    raise urllib.error.HTTPError(request.full_url, 308, "Resume", {"Range": "bytes=0-3"}, io.BytesIO())
                if offset == 4:
                    raise urllib.error.HTTPError(request.full_url, 308, "Resume", {"Range": "bytes=0-7"}, io.BytesIO())
                return FakeResponse(b'{"id": "vid-123"}')

            with mock.patch.object(youtube, "access_token", return_value="token"), \
                    mock.patch.object(youtube, "_start_session", return_value="https://upload.example/session"), \
                    mock.patch.object(youtube, "_request", fake_request), mock.patch.object(youtube, "CHUNK_SIZE", 4):
                answer = youtube.upload(CFG, path, "Weekly <sync>", progress=percentages.append)
        self.assertEqual(answer["id"], "vid-123")
        self.assertEqual([chunk for _range, chunk in sent], [b"0123", b"4567", b"89"])
        self.assertEqual(percentages, [0, 40, 80, 100])
        self.assertEqual(youtube.watch_url("vid-123"), "https://www.youtube.com/watch?v=vid-123")

    def test_an_upload_never_reads_a_file_that_is_gone(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(youtube.YouTubeError):
                youtube.upload(CFG, Path(folder, "gone.mp4"), "Title")

    def test_the_oauth_callback_takes_the_code_and_rejects_a_wrong_state(self):
        class FakeServer:
            def __init__(self):
                self.result, self.expected_state, self.done = {}, "state-1", mock.Mock()

        def callback(query):
            handler = object.__new__(youtube._CallbackHandler)
            handler.path, handler.server = f"/?{query}", FakeServer()
            handler.wfile, handler.send_response = io.BytesIO(), mock.Mock()
            handler.send_header, handler.end_headers = mock.Mock(), mock.Mock()
            handler.do_GET()
            return handler.server

        accepted = callback("code=the-code&state=state-1")
        self.assertEqual(accepted.result, {"code": "the-code"})
        accepted.done.set.assert_called_once_with()
        rejected = callback("code=the-code&state=another-state")
        self.assertIn("did not match", rejected.result["error"])
        self.assertNotIn("code", rejected.result)
        denied = callback("error=access_denied&error_description=The+user+denied")
        self.assertEqual(denied.result["error"], "The user denied")

    def test_uploads_are_private_unless_another_privacy_is_chosen(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "recording.mp4")
            path.write_bytes(b"video")
            seen = {}

            def start(cfg, path, token, title, description, privacy, category):
                seen["privacy"] = privacy
                raise youtube.YouTubeError("stopped after the privacy was chosen")

            with mock.patch.object(youtube, "access_token", return_value="token"), \
                    mock.patch.object(youtube, "_start_session", side_effect=start), \
                    self.assertRaises(youtube.YouTubeError):
                youtube.upload({}, path, "Weekly sync")
        self.assertEqual(seen["privacy"], "private")

    def test_connecting_a_channel_uses_the_loopback_answer_and_keeps_the_token(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(config, "YOUTUBE_TOKEN_FILE", Path(folder, "youtube_token.json")):
            cfg = {**CFG, "youtube_client_id": "client-1", "youtube_client_secret": "secret-1"}

            def open_page(url):
                self.assertIn("accounts.google.com", url)
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                self.assertEqual(query["prompt"][0], "select_account consent")
                redirect, state = query["redirect_uri"][0], query["state"][0]

                def answer():
                    urllib.request.urlopen(f"{redirect}?code=code-1&state={state}", timeout=5).read()

                threading.Thread(target=answer, daemon=True).start()
                return True

            with mock.patch.object(youtube, "_post_form", return_value={
                    "access_token": "access-1", "refresh_token": "refresh-1", "expires_in": 3600}), \
                    mock.patch.object(youtube, "channel_of", return_value=("UC-1", "My channel")):
                token = youtube.connect(cfg, open_page=open_page, timeout=5)
            stored = youtube.load_token()
        self.assertEqual((token.channel_title, token.refresh_token), ("My channel", "refresh-1"))
        self.assertEqual((stored.access_token, stored.channel_id), ("access-1", "UC-1"))


class RecordingsIndexTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.folder = self.root / "recordings"
        self.folder.mkdir()
        self.enterContext(mock.patch.object(recordings, "INDEX_FILE", self.root / "recordings.json"))
        self.enterContext(mock.patch.object(config, "recordings_dir", return_value=self.folder))
        self.cfg = CFG

    @staticmethod
    def meeting(meeting_id="sync-1", title="Weekly sync", start="2026-12-08T14:00"):
        return Meeting(meeting_id, title, "https://zoom.us/j/123456789", start, "once")

    def test_a_saved_recording_is_found_by_its_meeting(self):
        file = self.folder / "2026-12-08 14-02 Weekly sync.mp4"
        file.write_bytes(b"video")
        recordings.register("sync-1", file, "Weekly sync")
        found = recordings.find_many([self.meeting()], self.cfg)
        self.assertEqual(found["sync-1"].path, str(file))
        self.assertTrue(found["sync-1"].exists())

    def test_an_older_recording_is_found_by_its_name_and_date(self):
        file = self.folder / "2026-12-08 14-00 Weekly sync.mp4"
        file.write_bytes(b"video")
        found = recordings.find(self.meeting(), self.cfg)
        self.assertEqual(found.path if found else None, str(file))

    def test_a_recording_of_another_day_is_not_taken_for_this_meeting(self):
        (self.folder / "2026-12-01 14-00 Weekly sync.mp4").write_bytes(b"video")
        self.assertIsNone(recordings.find(self.meeting(), self.cfg))

    def test_videos_that_no_meeting_accounts_for_are_found_for_importing(self):
        indexed = self.folder / "2026-12-08 14-02 Weekly sync.mp4"
        indexed.write_bytes(b"video")
        recordings.register("sync-1", indexed, "Weekly sync")
        matched = self.folder / "2026-12-07 10-00 Board call.mp4"
        matched.write_bytes(b"video")
        loose = self.folder / "2026-11-30 09-15 Old talk.m4a"
        loose.write_bytes(b"sound")
        found = recordings.unlisted(
            self.cfg, [self.meeting(), self.meeting("board-1", "Board call", "2026-12-07T10:00")],
            now=datetime(2026, 12, 9))
        self.assertEqual([item.path for item in found], [str(loose)])
        self.assertEqual((found[0].title, found[0].recorded_at), ("Old talk", datetime(2026, 11, 30, 9, 15)))

    def test_a_recording_of_a_recurring_meeting_becomes_a_done_line_of_its_own(self):
        file = self.folder / "2026-12-01 14-02 Weekly sync.mp4"
        file.write_bytes(b"video")
        weekly = Meeting("weekly-1", "Weekly sync", "https://zoom.us/j/123456789", "2026-12-01T14:00", "weekly")
        recordings.register("weekly-1", file, "Weekly sync")
        found = recordings.unlisted(self.cfg, [weekly], now=datetime(2026, 12, 9))
        self.assertEqual([item.path for item in found], [str(file)])  # the weekly line itself is never done

    def test_a_video_of_a_meeting_that_was_removed_is_found_again(self):
        file = self.folder / "2026-12-08 14-02 Weekly sync.mp4"
        file.write_bytes(b"video")
        recordings.register("gone-1", file, "Weekly sync")  # the line was removed from the list
        self.assertEqual([item.path for item in recordings.unlisted(self.cfg, [])], [str(file)])

    def test_the_index_keeps_the_url_and_falls_back_to_a_file_that_is_gone(self):
        file = self.folder / "2026-12-08 14-02 Weekly sync.mp4"
        file.write_bytes(b"video")
        recordings.register("sync-1", file, "Weekly sync")
        recordings.mark_uploaded("sync-1", file, "https://youtu.be/abc", "abc", "My channel")
        self.assertEqual(recordings.latest("sync-1").youtube_url, "https://youtu.be/abc")
        file.unlink()  # the user deleted the file after checking the video
        found = recordings.find(self.meeting(), self.cfg)
        self.assertEqual((found.path, found.youtube_url), (str(file), "https://youtu.be/abc"))

    def test_the_url_is_written_into_the_shared_list(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "meeting-list.json")
            cfg = {**CFG, "meeting_file": str(path)}
            config.update_list(path, lambda current: current.meetings.append(self.meeting()))
            scheduler.set_youtube("sync-1", "https://youtu.be/abc", "abc", "My channel", cfg)
            meeting = config.read_list(path).get("sync-1")
        self.assertEqual((meeting.youtube_url, meeting.youtube_video_id, meeting.youtube_channel),
                         ("https://youtu.be/abc", "abc", "My channel"))
        self.assertTrue(meeting.youtube_uploaded_at)

    def test_a_recording_that_could_not_be_noted_does_not_stop_the_session(self):
        from smartrecord.session import Session

        session = Session(CFG, "Weekly sync", meeting_id="sync-1")
        fake = mock.Mock()
        fake.stop.return_value = self.folder / "2026-12-08 14-02 Weekly sync.mp4"
        with mock.patch.object(recordings, "register", side_effect=OSError("disk full")) as register, \
                mock.patch.object(session, "_status"):
            self.assertTrue(session._finish(fake, None, 15, 10))
        register.assert_called_once()


if __name__ == "__main__":
    unittest.main()
