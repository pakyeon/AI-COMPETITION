import unittest
from datetime import date
from unittest.mock import patch

from collect import sources
from collect.pipeline import event_status, merge, normalize, rotating, scale


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 12, 3)
        self.catalogue = {}
        self.review = []
        self.overrides = {"aliases": {}, "events": {}}
        self.event = {
            "id": "first",
            "official_url": "https://example.com/hack/",
            "title": "AI Hack 2026",
            "kind": "hackathon",
            "status": "open",
            "submission_deadline": "2026-12-09",
        }

    def test_same_event_updates_without_losing_discovery(self):
        args = (self.review, self.day, self.overrides)
        event = {**self.event, "discovery_url": "https://x.com/organizer/status/1"}
        self.assertEqual(merge(self.catalogue, event, *args), "new")
        update = {**self.event, "id": "another", "submission_deadline": "2026-12-22"}
        self.assertEqual(merge(self.catalogue, update, *args), "changed")
        self.assertEqual(list(self.catalogue), ["first"])
        self.assertEqual(self.catalogue["first"]["submission_deadline"], "2026-12-22")
        self.assertEqual(self.catalogue["first"]["discovery_url"], event["discovery_url"])

    def test_conflict_is_held_until_override(self):
        merge(self.catalogue, self.event, self.review, self.day, self.overrides)
        second = {**self.event, "id": "second", "official_url": "https://example.org/hack",
                  "submission_deadline": "2026-12-20"}
        self.assertIsNone(merge(self.catalogue, second, self.review, self.day, self.overrides))
        self.assertEqual(len(self.review), 1)
        self.overrides["aliases"][second["official_url"]] = "first"
        self.overrides["events"]["first"] = {"submission_deadline": "2026-12-20"}
        merge(self.catalogue, second, self.review, self.day, self.overrides)
        self.assertEqual(self.catalogue["first"]["submission_deadline"], "2026-12-20")

    def test_seoul_day_and_cancellation(self):
        event = normalize({**self.event, "submission_deadline": "2026-12-02T23:00:00+00:00"})
        self.assertEqual(event_status(event, self.day), "open")
        self.assertEqual(event_status(event, date(2026, 12, 4)), "ended")
        event["status"] = "cancelled"
        self.assertEqual(event_status(event, date(2026, 12, 4)), "cancelled")

    def test_scale_and_search_rotation(self):
        self.assertEqual(scale({"prize": "₩10,000,000"}), "unknown")
        self.assertEqual(scale({"prize": "$50,000", "participants": None}), "large")
        self.assertEqual(scale({"participants": 100}), "medium")
        self.assertNotEqual(rotating(list(range(5)), 2, self.day), rotating(list(range(5)), 2, date(2026, 12, 4)))

    def test_drivendata_preserves_utc_time(self):
        markup = '<section id="prize"><h3 class="panel-competition-title"><a href="/competitions/42/ai/">AI challenge</a></h3><span class="end-date" title="Dec. 3, 2026, 10 p.m. UTC">hours left</span></section>'
        with patch.object(sources, "request", return_value=(markup, "https://www.drivendata.org/competitions/")):
            events = list(sources.drivendata())
        self.assertEqual(events[0]["event"]["submission_deadline"], "2026-12-03T22:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
