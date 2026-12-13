import unittest
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from collect import storage
from collect.build import build
from collect.pipeline import load_cache, work
from collect.storage import load_catalogue, read, save, save_refresh


class StorageTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name) / "data"
        self.site = Path(directory.name) / "site"
        self.public = self.site / "events.json"
        self.record = self.data / "events/first.json"
        self.event = {
            "id": "first", "official_url": "https://example.org/contest", "title": "AI Contest",
            "source": "Devpost", "kind": "competition", "status": "open", "scale": "unknown",
            "submission_deadline": "2026-12-23", "first_seen": "2026-11-01", "last_verified": "2026-12-01",
        }
        self.catalogue = {"updated_at": "2026-12-01T14:00:00+09:00", "events": [self.event]}
        self.report = {"date": "2026-12-01", "confirmed": 1}
        save_refresh(self.data, self.site, self.catalogue, {}, [], self.report, {})

    def test_rebuild_keeps_missing_fields_and_only_writes_changed_files(self):
        self.public.unlink()
        with redirect_stdout(StringIO()):
            build(self.data, self.site)
        self.assertEqual(read(self.public, None), self.catalogue)
        self.assertFalse(storage.STATE_FIELDS.intersection(read(self.record, None)))
        self.event.update(participants=1100, scale="large", last_verified="2026-12-02")
        self.catalogue["updated_at"] = "2026-12-02T12:00:00+09:00"
        with patch.object(storage, "replace", wraps=storage.replace) as replace:
            save_refresh(self.data, self.site, self.catalogue, {}, [], {"date": "2026-12-02"}, self.report)
        writes = [call.args[0] for call in replace.call_args_list]
        self.assertNotIn(self.record, writes)
        self.assertIn(self.data / "state/metrics.json", writes)
        self.assertIn(self.data / "state/verification.json", writes)
        self.assertEqual(load_catalogue(self.data), self.catalogue)

    def test_inconsistent_state_cannot_replace_the_public_snapshot(self):
        save(self.record, {**read(self.record, None), "title": "Changed title"})
        with self.assertRaisesRegex(ValueError, "differ from the collected catalogue"):
            build(self.data, self.site, check=True)
        save(self.data / "state/metrics.json", {})
        with self.assertRaisesRegex(ValueError, "IDs differ"):
            build(self.data, self.site)
        self.assertEqual(read(self.public, None), self.catalogue)
        self.event["id"] = "../report"
        with self.assertRaisesRegex(ValueError, "invalid event ID"):
            storage.catalogue_files(self.data, self.catalogue)

    def test_failed_save_restores_removed_records_and_old_state(self):
        replace = storage.replace

        def fail_on_report(path, content):
            if path == self.data / "report.json":
                raise OSError("interrupted write")
            replace(path, content)

        empty = {**self.catalogue, "events": []}
        with patch.object(storage, "replace", side_effect=fail_on_report), self.assertRaises(OSError):
            save_refresh(self.data, self.site, empty, {}, [], {"date": "2026-12-02"}, self.report)
        self.assertEqual(load_catalogue(self.data), self.catalogue)
        self.assertEqual(read(self.public, None), self.catalogue)
        self.assertFalse((self.data / "reports/2026-12-01.json").exists())

    def test_cache_expiry_and_archive_use_thirty_calendar_days(self):
        cache = {
            "old": {"cached_on": "2026-11-01", "event": None},
            "recent": {"cached_on": "2026-11-02", "event": None},
            "dated": {"event": self.event},
        }
        save(self.data / "state/cache.json", cache)
        self.assertEqual(set(load_cache(self.data, date(2026, 12, 1))), {"recent", "dated"})
        save(self.data / "reports/2026-11-01.json", {"date": "2026-11-01"})
        previous = {"date": "2026-11-02"}
        save_refresh(self.data, self.site, self.catalogue, cache, [], self.report, previous)
        save_refresh(self.data, self.site, self.catalogue, cache, [], self.report, self.report)
        self.assertEqual(list((self.data / "reports").iterdir()), [self.data / "reports/2026-11-02.json"])

    def test_recheck_uses_one_existing_detail_slot_and_keeps_other_notices(self):
        pending = [
            {"url": "https://example.org/later", "review_after": "2026-12-02"},
            {"url": "https://example.org/first", "review_after": "2026-12-01"},
        ]
        save(self.data / "review.json", pending)
        with (
            patch("collect.pipeline.OpenAI") as api,
            patch("collect.pipeline.today", return_value=date(2026, 12, 2)),
            patch("collect.pipeline.source_jobs", return_value=[("Test", list, "")]),
            patch("collect.pipeline.discovery_jobs", return_value=[]),
            redirect_stdout(StringIO()),
        ):
            client = api.return_value
            client.key = "test"
            client.model = "test"
            client.extract.return_value = (None, ["schedule"])
            client.extraction_requests = 1
            work(self.data, self.site)
        client.extract.assert_called_once()
        self.assertTrue(client.extract.call_args.args[0]["recheck"])
        self.assertEqual(client.extract.call_args.args[0]["url"], pending[1]["url"])
        rows = read(self.data / "review.json", [])
        self.assertEqual([row["review_after"] for row in rows], ["2026-12-02", "2027-01-01"])
        self.assertEqual(read(self.data / "report.json", {})["detail_checks"], 1)

    def test_waiting_for_dates_is_checked_weekly_and_changes_are_not_suppressed(self):
        url = "https://example.org/task"
        save(self.data / "review.json", [{"url": url, "review_after": "2026-12-02", "awaiting_schedule": True}])
        save(self.data / "state/cache.json", {url: {
            "digest": "old", "event": None, "unverified": ["schedule"], "cached_on": "2026-12-01",
        }})

        def changed(candidate, cache):
            cache[url] = {"digest": "new", "event": None, "unverified": ["submission_deadline"]}
            return None, ["submission_deadline"]

        with (
            patch("collect.pipeline.OpenAI") as api,
            patch("collect.pipeline.today", return_value=date(2026, 12, 2)) as day,
            patch("collect.pipeline.source_jobs", return_value=[("Test", list, "")]),
            patch("collect.pipeline.discovery_jobs", return_value=[]),
            redirect_stdout(StringIO()),
        ):
            client = api.return_value
            client.key, client.model, client.extraction_requests = "test", "test", 0
            client.extract.return_value = (None, ["schedule"])
            work(self.data, self.site)
            self.assertTrue(client.extract.call_args.args[0]["awaiting_schedule"])
            self.assertEqual(read(self.data / "review.json", [])[0]["review_after"], "2026-12-09")
            self.assertEqual(read(self.data / "report.json", {})["review_count"], 0)
            day.return_value = date(2026, 12, 9)
            client.extract.side_effect = changed
            work(self.data, self.site)
        self.assertEqual(read(self.data / "report.json", {})["review_count"], 1)
        self.assertEqual(read(self.data / "report.json", {})["awaiting_schedule"], 0)
        self.assertEqual(read(self.data / "review.json", [])[0]["fields"], ["submission_deadline"])

    def test_all_sources_failing_preserves_prior_reports_and_events(self):
        def failed():
            raise OSError("offline")

        with (
            patch("collect.pipeline.source_jobs", return_value=[("Test", failed, "")]),
            patch("collect.pipeline.today", return_value=date(2027, 12, 1)),
            self.assertRaises(SystemExit),
        ):
            work(self.data, self.site, smoke=True)
        self.assertEqual(read(self.data / "report.json", None), self.report)
        self.assertEqual(load_catalogue(self.data), self.catalogue)

    def test_two_failed_links_retry_within_budget_and_skip_directories(self):
        urls = ["https://example.org/removed", "https://example.org/offline"]
        save(self.data / "review.json", [
            {"url": url, "last_error": "HTTP 503", "review_after": "2026-12-01"} for url in urls
        ])
        leads = [{"source": "Test", "url": url} for url in (
            "https://www.drivendata.org/competitions/", "https://aifactory.page/en/community"
        )]
        leads.append({"source": "Test", "url": "https://example.org/closed", "closed": True})

        def extract(candidate, cache):
            if candidate["url"] == urls[1]:
                raise TimeoutError()
            cache[candidate["url"]] = {"event": None, "unverified": [], "digest": "checked"}
            return None, []

        with (
            patch("collect.pipeline.OpenAI") as api,
            patch("collect.pipeline.today", return_value=date(2026, 12, 2)),
            patch("collect.pipeline.source_jobs", return_value=[("Test", lambda: leads, "")]),
            patch("collect.pipeline.discovery_jobs", return_value=[]),
            redirect_stdout(StringIO()),
        ):
            client = api.return_value
            client.key, client.model, client.extraction_requests = "test", "test", 1
            client.extract.side_effect = extract
            work(self.data, self.site)
        self.assertEqual(client.extract.call_count, 2)
        self.assertEqual(read(self.data / "review.json", []), [
            {"url": urls[1], "last_error": "TimeoutError", "review_after": "2026-12-03"}
        ])
        report = read(self.data / "report.json", {})
        self.assertEqual(report["detail_checks"], 2)
        self.assertEqual(report["sources"]["Test"]["closed"], 1)
