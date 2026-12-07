"""Unit tests for the pure logic (links, dates, Task Scheduler XML). Run: python -m unittest -v"""
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime
from unittest import mock

from smartrecord import config, links, scheduler
from smartrecord.config import Meeting

CFG = dict(config.DEFAULT_CONFIG)
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class LinkTests(unittest.TestCase):
    def resolve(self, link, installed=True, **settings):
        with mock.patch.object(links, "protocol_registered", return_value=installed):
            return links.resolve(link, {**CFG, **settings})

    def test_zoom_link_opens_the_desktop_app(self):
        target = self.resolve("https://us02web.zoom.us/j/81234567890?pwd=AbCdEf.1&from=addon")
        self.assertEqual(target.platform, "zoom")
        self.assertEqual(target.uri, "zoommtg://us02web.zoom.us/join?action=join&confno=81234567890&pwd=AbCdEf.1")
        self.assertEqual(target.apps, {"zoom.exe"})
        self.assertEqual(target.close_apps, ["zoom.exe"])
        self.assertEqual(target.meeting_window_class, "ZPContentViewWndClass")

    def test_display_name_is_passed_to_zoom(self):
        target = self.resolve("https://zoom.us/j/123456789", display_name="Jean Dupont")
        self.assertIn("uname=Jean%20Dupont", target.uri)

    def test_webinar_and_web_client_links(self):
        self.assertIn("confno=98765432101&pwd=PW&tk=TOKEN",
                      self.resolve("https://zoom.us/w/98765432101?tk=TOKEN&pwd=PW").uri)
        self.assertIn("confno=123456789", self.resolve("https://zoom.us/wc/join/123456789").uri)
        self.assertIn("confno=123456789", self.resolve("https://zoom.us/wc/123456789/join?pwd=x").uri)

    def test_link_pasted_without_https(self):
        self.assertEqual(self.resolve("zoom.us/j/123456789").platform, "zoom")

    def test_zoom_without_the_app_opens_in_browser(self):
        target = self.resolve("https://zoom.us/j/123456789", installed=False)
        self.assertEqual((target.platform, target.apps), ("browser", None))
        self.assertIn("not installed", target.note)

    def test_personal_zoom_link_opens_in_browser(self):
        self.assertEqual(self.resolve("https://zoom.us/my/someone").platform, "browser")

    def test_teams_link_opens_the_teams_app(self):
        link = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc%40thread.v2/0?context=%7b%22Tid%22%7d"
        target = self.resolve(link)
        self.assertEqual(target.uri, "msteams:/l/meetup-join/19%3ameeting_abc%40thread.v2/0?context=%7b%22Tid%22%7d")
        self.assertIsNone(target.apps)

    def test_other_links_open_in_browser_and_listen_to_any_app(self):
        target = self.resolve("https://meet.google.com/abc-defg-hij")
        self.assertEqual((target.platform, target.apps), ("browser", None))

    def test_empty_link_is_rejected(self):
        with self.assertRaises(ValueError):
            self.resolve("   ")

    def test_redact_hides_passcodes(self):
        redacted = links.redact("zoommtg://zoom.us/join?action=join&confno=1&pwd=SECRET&tk=TOK")
        self.assertNotIn("SECRET", redacted)
        self.assertNotIn("TOK", redacted)


class ScheduleTests(unittest.TestCase):
    @staticmethod
    def meeting(start, repeat):
        return Meeting("weekly-sync-abc123", "Weekly sync", "https://zoom.us/j/123456789", start, repeat)

    def test_parse_when(self):
        now = datetime(2026, 12, 7, 13, 0)
        self.assertEqual(scheduler.parse_when("2026-12-08 14:00", now), datetime(2026, 12, 8, 14, 0))
        self.assertEqual(scheduler.parse_when("2026-12-08T14:00", now), datetime(2026, 12, 8, 14, 0))
        self.assertEqual(scheduler.parse_when("08/12/2026 14:00", now), datetime(2026, 12, 8, 14, 0))
        self.assertEqual(scheduler.parse_when("14:30", now), datetime(2026, 12, 7, 14, 30))
        self.assertEqual(scheduler.parse_when("09:00", now), datetime(2026, 12, 8, 9, 0))
        with self.assertRaises(ValueError):
            scheduler.parse_when("tomorrow")

    def test_next_start(self):
        wednesday_noon = datetime(2026, 12, 9, 12, 0)
        cases = [
            ("2026-12-08T10:00", "once", None),
            ("2026-12-10T10:00", "once", datetime(2026, 12, 10, 10, 0)),
            ("2026-12-01T10:00", "daily", datetime(2026, 12, 10, 10, 0)),
            ("2026-12-07T10:00", "weekly", datetime(2026, 12, 14, 10, 0)),
            ("2026-11-30T10:00", "biweekly", datetime(2026, 12, 14, 10, 0)),
            ("2026-12-01T13:00", "weekdays", datetime(2026, 12, 9, 13, 0)),
        ]
        for start, repeat, expected in cases:
            with self.subTest(repeat=repeat, start=start):
                self.assertEqual(scheduler.next_start(self.meeting(start, repeat), wednesday_noon), expected)
        friday_afternoon = datetime(2026, 12, 11, 14, 0)
        self.assertEqual(scheduler.next_start(self.meeting("2026-12-01T13:00", "weekdays"), friday_afternoon),
                         datetime(2026, 12, 14, 13, 0))

    def task(self, start, repeat, early=2):
        xml = scheduler.build_task_xml(self.meeting(start, repeat), early)
        return ET.fromstring(xml.split("?>", 1)[1])  # drop the UTF-16 declaration for parsing

    def test_weekly_task_joins_early(self):
        root = self.task("2026-12-07T10:00", "weekly")  # a Monday
        self.assertEqual(root.find(".//t:StartBoundary", NS).text, "2026-12-07T09:58:00")
        days = [d.tag.split("}")[1] for d in root.find(".//t:DaysOfWeek", NS)]
        self.assertEqual(days, ["Monday"])
        self.assertEqual(root.find(".//t:WeeksInterval", NS).text, "1")
        self.assertEqual(root.find(".//t:WakeToRun", NS).text, "true")
        self.assertEqual(root.find(".//t:Arguments", NS).text, "-m smartrecord join weekly-sync-abc123")

    def test_joining_early_across_midnight_moves_the_day(self):
        root = self.task("2026-12-07T00:01", "weekdays")  # Monday 00:01 -> Sunday 23:59
        self.assertEqual(root.find(".//t:StartBoundary", NS).text, "2026-12-06T23:59:00")
        days = [d.tag.split("}")[1] for d in root.find(".//t:DaysOfWeek", NS)]
        self.assertEqual(days, ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday"])

    def test_once_daily_biweekly_triggers(self):
        self.assertIsNotNone(self.task("2026-12-08T14:00", "once").find(".//t:TimeTrigger", NS))
        self.assertEqual(self.task("2026-12-08T14:00", "daily").find(".//t:DaysInterval", NS).text, "1")
        self.assertEqual(self.task("2026-12-08T14:00", "biweekly").find(".//t:WeeksInterval", NS).text, "2")


class ConfigTests(unittest.TestCase):
    def test_overrides(self):
        cfg = config.apply_overrides(dict(CFG), ["sound_threshold=0.05", "display_name=Jean"])
        self.assertEqual((cfg["sound_threshold"], cfg["display_name"]), (0.05, "Jean"))
        with self.assertRaises(ValueError):
            config.apply_overrides(dict(CFG), ["no_such_setting=1"])

    def test_file_names_are_safe(self):
        self.assertEqual(config.safe_filename('2026-12-08 14-00 Q&A: "Budget" / 2027?'),
                         "2026-12-08 14-00 Q&A Budget 2027")
        self.assertEqual(config.slug("Réunion d'équipe #3"), "reunion-d-equipe-3")


if __name__ == "__main__":
    unittest.main()
