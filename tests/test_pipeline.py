import unittest
import json
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from collect import korea, sources
from collect.network import Page
from collect.openai_client import OpenAI, SCHEDULE_FIELDS, cited_schedule, dates_in_evidence
from collect.pipeline import event_status, merge, normalize, prioritize_details, read, rotating, save, scale, unresolved_fields, work
from collect.schedule import in_window, local_day, retention_window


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

    def test_review_keeps_missing_days_but_not_unsupported_clock_or_reviewed_fields(self):
        self.overrides["events"]["first"] = {"event_start": None}
        fields = ["submission_deadline", "application_deadline", "event_start"]
        self.assertEqual(unresolved_fields(self.event["official_url"], self.event, fields, self.overrides),
                         ["application_deadline"])
        self.assertEqual(unresolved_fields("https://example.org/", None, ["schedule"], self.overrides), ["schedule"])

    def test_cached_event_uses_new_official_schedule_without_another_model_call(self):
        url = "https://aifactory.space/ko/competitions/12"
        candidate = {"source": "AI Factory", "url": url, "official_text": (
            "공식 대회 안내\n" * 25 + "본선(결과물 제출)\n2027.02.01 09:00 ~ 2027.03.05 18:00\n본선 진출팀"
        )}
        cache = {}
        client = OpenAI()
        answer = {"eligible": True, "event": {"title": "AI", "event_start": "2026-12-30"},
                  "date_evidence": {"event_start": []}}
        with patch.object(client, "authenticate", return_value=[{"text": json.dumps(answer)}]) as call:
            client.extract(candidate, cache)
            cache[url]["event"]["submission_deadline"] = None
            cache[url]["unverified"].append("submission_deadline")
            event, missing = client.extract(candidate, cache)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(event["submission_deadline"], "2027-03-05T18:00:00+09:00")
        self.assertEqual(missing, ["event_start"])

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

    def test_daker_keeps_first_submission_and_holds_unconfirmed_presentation_deadline(self):
        root = Path(__file__).resolve().parents[1]
        overrides = read(root / "config/overrides.json", {})
        event_id = "event-443ba54b397d71c0"
        stored = read(root / "data/events" / f"{event_id}.json", {})
        self.assertIsNone(stored["submission_deadline"])
        self.catalogue[event_id] = normalize(stored)
        self.catalogue[event_id]["submission_deadline"] = "2027-01-23T10:00:00+09:00"
        for conflicting in ("2027-01-23T10:00:00+09:00", "2027-01-27T10:00:00+09:00"):
            incoming = {**stored, "submission_deadline": conflicting}
            merge(self.catalogue, incoming, self.review, self.day, overrides)
            self.assertEqual(self.catalogue[event_id]["entry_submission_deadline"], "2027-01-04T10:00:00+09:00")
            self.assertIsNone(self.catalogue[event_id]["submission_deadline"])

    def test_daker_refresh_retains_optional_recruiting_context(self):
        root = Path(__file__).resolve().parents[1]
        overrides = read(root / "config/overrides.json", {})
        event_id = "event-443ba54b397d71c0"
        stored = read(root / "data/events" / f"{event_id}.json", {})
        self.catalogue[event_id] = normalize(stored)
        incoming = {**stored, "eligibility": "데이커라면 누구나; 1인 팀 참가만 가능",
                    "prize": "총 1,000,000원"}
        merge(self.catalogue, incoming, self.review, self.day, overrides)
        published = self.catalogue[event_id]
        self.assertEqual(published["eligibility"], stored["eligibility"])
        self.assertIn("채용을 희망하는 경우에만", published["eligibility"])
        self.assertEqual(published["prize"], stored["prize"])
        self.assertIn("채용 전형 참여 기회", published["prize"])
        self.assertEqual(published["entry_submission_deadline"], "2027-01-04T10:00:00+09:00")
        self.assertIsNone(published["submission_deadline"])

    def test_akbc_2027_preserves_test_and_required_paper_deadlines(self):
        root = Path(__file__).resolve().parents[1]
        overrides = read(root / "config/overrides.json", {})
        event_id = "event-e3ab13dae491b9f9"
        stored = read(root / "data/events" / f"{event_id}.json", {})
        first = "2027-05-20T23:59:00-12:00"
        final = "2027-05-27T23:59:00-12:00"
        self.assertEqual(stored["official_url"], "https://www.akbc.ws/2027/shared-task/")
        self.assertEqual(stored["entry_submission_deadline"], first)
        self.assertEqual(stored["submission_deadline"], final)
        self.assertEqual(local_day(first), date(2027, 5, 21))
        self.assertEqual(local_day(final), date(2027, 5, 28))
        self.catalogue[event_id] = normalize(stored)
        incoming = {**stored, "entry_submission_deadline": None,
                    "submission_deadline": "2027-05-20"}
        merge(self.catalogue, incoming, self.review, date(2026, 12, 30), overrides)
        self.assertEqual(self.catalogue[event_id]["entry_submission_deadline"], first)
        self.assertEqual(self.catalogue[event_id]["submission_deadline"], final)
        self.assertEqual(self.catalogue[event_id]["official_url"], stored["official_url"])

    def test_seoul_day_and_cancellation(self):
        event = normalize({**self.event, "submission_deadline": "2026-12-02T23:00:00+00:00"})
        self.assertEqual(event_status(event, self.day), "open")
        self.assertEqual(event_status(event, date(2026, 12, 4)), "ended")
        event["status"] = "cancelled"
        self.assertEqual(event_status(event, date(2026, 12, 4)), "cancelled")

    def test_retention_uses_calendar_months_and_includes_both_seoul_dates(self):
        self.assertEqual(retention_window(date(2027, 8, 31)), (date(2027, 2, 28), date(2028, 2, 29)))
        window = retention_window(date(2026, 12, 13))
        cases = [
            ({"application_start": "2026-06-13"}, True),
            ({"submission_deadline": "2027-06-13"}, True),
            ({"event_end": "2027-06-13T15:00:00Z"}, False),
            ({"event_start": "2026-06-12T15:00:00Z"}, True),
            ({"event_start": "2026-06-12", "event_end": "2027-06-14"}, True),
            ({"application_deadline": "2026-06-12", "event_start": "2027-06-14"}, False),
        ]
        for schedule, expected in cases:
            with self.subTest(schedule=schedule):
                self.assertEqual(in_window(schedule, window), expected)

    def test_merge_checks_retention_after_preserving_known_dates_and_overrides(self):
        args = (self.review, self.day, self.overrides)
        earliest = {**self.event, "application_start": "2026-12-01"}
        self.assertEqual(merge(self.catalogue, earliest, *args), "new")
        future_submission = {**self.event, "submission_deadline": "2027-06-10"}
        self.assertEqual(merge(self.catalogue, future_submission, *args), "changed")
        self.assertEqual(self.catalogue["first"]["application_start"], "2026-12-01")
        self.assertEqual(self.catalogue["first"]["submission_deadline"], "2027-06-10")

        self.catalogue.clear()
        self.assertEqual(merge(self.catalogue, future_submission, *args), "outside_window")
        self.assertEqual(self.catalogue, {})
        self.overrides["events"]["first"] = {"application_start": "2026-12-01"}
        self.assertEqual(merge(self.catalogue, future_submission, *args), "new")

    def test_refresh_prunes_expired_records_and_admits_future_candidates_when_window_moves(self):
        existing = {**self.event, "source": "Devpost", "submission_deadline": "2026-06-13",
                    "first_seen": "2026-05-18", "last_verified": "2026-06-01", "scale": "unknown"}
        expired = {**existing, "id": "expired", "official_url": "https://example.org/expired",
                   "first_seen": "2026-05-18", "last_verified": "2026-05-18",
                   "submission_deadline": "2026-06-12"}
        next_event = {**self.event, "id": "next", "title": "AI Hack 2027", "submission_deadline": "2027-06-14"}
        official_url = "https://example.org/next"
        pending_url = "https://example.org/pending"
        with TemporaryDirectory() as directory:
            state = Path(directory) / "data"
            site = Path(directory) / "site"
            save(site / "events.json", {"events": [existing, expired]})
            save(state / "cache.json", {
                expired["official_url"]: {"event": expired},
                pending_url: {"event": None},
            })
            save(state / "review.json", [{"url": expired["official_url"]}, {"url": pending_url}])
            candidate = {"url": official_url, "source": "Devpost", "event": next_event}
            with patch("collect.pipeline.OpenAI") as ai, patch("collect.pipeline.today") as current, patch(
                "collect.pipeline.source_jobs", return_value=[("Devpost", lambda: [candidate], "")]
            ), redirect_stdout(StringIO()):
                ai.return_value.key = None
                ai.return_value.extraction_requests = 0
                current.return_value = date(2026, 12, 13)
                work(state, site, smoke=True)
                self.assertEqual([item["id"] for item in read(site / "events.json", {})["events"]], ["first"])
                self.assertEqual(read(state / "report.json", {})["retention"], {
                    "start": "2026-06-13", "end": "2027-06-13", "excluded_candidates": 1, "removed_events": 1,
                })
                self.assertFalse((state / "cache.json").exists())
                self.assertEqual(list(read(state / "state/cache.json", {})), [pending_url])
                self.assertEqual(read(state / "review.json", []), [{"url": pending_url, "review_after": "2027-01-12"}])

                current.return_value = date(2026, 12, 14)
                (site / "events.json").unlink()
                work(state, site, smoke=True)
                self.assertEqual([item["id"] for item in read(site / "events.json", {})["events"]], ["next"])
                self.assertFalse((state / "events/first.json").exists())
                self.assertEqual(list(read(state / "state/metrics.json", {})), ["next"])
                self.assertEqual(list(read(state / "state/verification.json", {})["events"]), ["next"])

    def test_ask_replay_skips_only_the_umbrella_notice_and_keeps_both_tracks(self):
        umbrella = "https://hmsnt.yonsei.ac.kr/hmsnt/announcement/notice.do"
        reposts = [umbrella + "?mode=view&articleNo=79261",
                   "https://computing.sogang.ac.kr/ko/community/externalInfo/detail/2007"]
        other = umbrella + "?articleNo=79262&mode=view"
        first_deadline = "2027-01-07T18:00:00+09:00"
        tracks = [
            ("event-38751bfb46eea645", "9332", "2027-02-22T18:00:00+09:00"),
            ("event-68b5610d6f94f1f9", "9333", "2027-03-05T18:00:00+09:00"),
        ]
        originals = [
            {**self.event, "id": key, "official_url": f"https://aifactory.space/ko/competitions/{portal}",
             "title": f"ASK Track {portal}", "application_deadline": first_deadline, "submission_deadline": final}
            for key, portal, final in tracks
        ]
        repost_events = [{**self.event, "id": f"repost-{i}", "official_url": repost, "title": "ASK umbrella"}
                         for i, repost in enumerate(reposts)]
        other_event = {**self.event, "id": "same-board-other", "official_url": other, "title": "Other competition"}
        name = "Fixture"
        candidates = [{"url": repost, "source": name} for repost in reposts] + [
            {"url": e["official_url"], "source": name, "event": e}
            for e in [*originals, *repost_events, other_event]
        ]
        with TemporaryDirectory() as directory:
            state = Path(directory) / "data"
            site = Path(directory) / "site"
            save(site / "events.json", {"events": [{**e, "source": name} for e in [*originals, *repost_events]]})
            save(state / "review.json", [{"url": repost} for repost in reposts])
            with patch("collect.pipeline.OpenAI") as ai, patch("collect.pipeline.today", return_value=self.day), patch(
                "collect.pipeline.source_jobs", return_value=[(name, lambda: candidates, "")]
            ), patch("collect.pipeline.discovery_jobs", return_value=[]), patch(
                "collect.pipeline.recover_discovery"
            ), patch.dict("os.environ", {"SOCIAL_RESULTS_DIR": ""}), redirect_stdout(StringIO()):
                ai.return_value.key = "fixture"
                ai.return_value.model = "fixture"
                ai.return_value.extraction_requests = 0
                work(state, site)
                ai.return_value.extract.assert_not_called()
            events = {e["id"]: e for e in read(site / "events.json", {})["events"]}
            self.assertEqual(set(events), {"same-board-other", *(key for key, _, _ in tracks)})
            self.assertEqual(read(state / "review.json", []), [])
            for key, _, final in tracks:
                self.assertEqual(events[key]["application_deadline"], first_deadline)
                self.assertEqual(events[key]["entry_submission_deadline"], first_deadline)
                self.assertEqual(events[key]["submission_deadline"], final)
            self.assertIn("졸업생", events[tracks[0][0]]["eligibility"])
            self.assertIn("증명서", events[tracks[0][0]]["eligibility"])
            self.assertIn("도메인 연구자는", events[tracks[1][0]]["eligibility"])
            self.assertIn("한국 국적자", events[tracks[1][0]]["eligibility"])

    def test_semeval_replay_keeps_individual_tasks_not_workshop_or_duplicate_dates(self):
        umbrella = "https://semeval.github.io/SemEval2027/"
        duplicate = "https://clas-semeval2027.github.io/clas.semeval2027/dates/"
        canonical = "https://clas-semeval2027.github.io/clas.semeval2027/submit"
        other = "https://propaganda.math.unipd.it/semeval2027task9"
        name = "Fixture"
        records = [
            {**self.event, "id": "umbrella", "official_url": umbrella, "title": "SemEval-2027"},
            {**self.event, "id": "duplicate", "official_url": duplicate, "title": "CLaS dates"},
            {**self.event, "id": "event-694f37a0798efa82", "official_url": canonical,
             "title": "CLaS separate task", "submission_deadline": "2027-01-31"},
            {**self.event, "id": "other-task", "official_url": other, "title": "Separate task 9"},
        ]
        candidates = [{"url": url, "source": name} for url in (umbrella, duplicate)] + [
            {"url": e["official_url"], "source": name, "event": e} for e in records
        ]
        with TemporaryDirectory() as directory:
            state = Path(directory) / "data"
            site = Path(directory) / "site"
            save(site / "events.json", {"events": [{**e, "source": name} for e in records]})
            save(state / "review.json", [{"url": url} for url in (umbrella, duplicate)])
            with patch("collect.pipeline.OpenAI") as ai, patch("collect.pipeline.today", return_value=self.day), patch(
                "collect.pipeline.source_jobs", return_value=[(name, lambda: candidates, "")]
            ), patch("collect.pipeline.discovery_jobs", return_value=[]), patch(
                "collect.pipeline.recover_discovery"
            ), patch.dict("os.environ", {"SOCIAL_RESULTS_DIR": ""}), redirect_stdout(StringIO()):
                ai.return_value.key = "fixture"
                ai.return_value.model = "fixture"
                ai.return_value.extraction_requests = 0
                work(state, site)
                ai.return_value.extract.assert_not_called()
            events = {e["id"]: e for e in read(site / "events.json", {})["events"]}
            self.assertEqual(set(events), {"event-694f37a0798efa82", "other-task"})
            self.assertEqual(events["event-694f37a0798efa82"]["submission_deadline"], "2027-01-31T23:59:00-12:00")
            self.assertEqual(read(state / "review.json", []), [])

    def test_uec_holds_conflicting_deadline_and_keeps_hybrid_format(self):
        root = Path(__file__).resolve().parents[1]
        overrides = read(root / "config/overrides.json", {})
        event_id = "devpost-32483"
        stored = read(root / "data/events" / f"{event_id}.json", {})
        self.assertIsNone(stored["submission_deadline"])
        self.assertEqual(stored["submission_start"], "2026-12-28")
        self.catalogue[event_id] = normalize(stored)
        for advertised in ("2027-01-20", "2027-01-20T23:45:00+05:30", "2027-01-03"):
            incoming = {**stored, "submission_start": "2026-12-27",
                        "submission_deadline": advertised, "mode": "online",
                        "status": "open", "eligibility": "", "location": "Online"}
            merge(self.catalogue, incoming, self.review, date(2027, 1, 2), overrides)
            current = self.catalogue[event_id]
            self.assertIsNone(current["submission_deadline"])
            self.assertEqual(current["submission_start"], "2026-12-28")
            self.assertEqual(current["mode"], "hybrid")
            self.assertEqual(current["status"], "scheduled")
            self.assertIn("선발팀만 현장 결선", current["eligibility"])
            self.assertIsNone(current["korea_eligible"])

    def test_lpcvc_replay_preserves_three_tracks_and_excludes_umbrella(self):
        root = Path(__file__).resolve().parents[1]
        umbrella = "https://lpcv.ai/2027LPCVC/introduction"
        track_ids = ("event-78d4880d5e750b18", "event-06aeb958637b7a21", "event-8d2f3fbb8e78ca46")
        name = "Fixture"
        records = [{**self.event, "id": "umbrella", "official_url": umbrella, "title": "LPCVC umbrella"}]
        for idx, event_id in enumerate(track_ids, 1):
            event = read(root / "data/events" / f"{event_id}.json", {})
            self.assertIn(f"Track {idx}:", event["title"])
            records.append({**event, "status": "upcoming", "source": name,
                            "application_start": None, "application_deadline": None,
                            "submission_start": "2027-03-01", "submission_deadline": "2027-04-30"})
        candidates = [{"url": umbrella + "/", "source": name},
                      {"url": umbrella, "source": name, "event": records[0]}]
        candidates += [{"url": e["official_url"] + "/", "source": name,
                        "event": {**e, "official_url": e["official_url"] + "/"}} for e in records[1:]]
        current = date(2027, 1, 2)
        with TemporaryDirectory() as directory:
            state = Path(directory) / "data"
            site = Path(directory) / "site"
            save(site / "events.json", {"events": records})
            save(state / "review.json", [{"url": umbrella + "/"}])
            with patch("collect.pipeline.OpenAI") as ai, patch("collect.pipeline.today", return_value=current), patch(
                "collect.pipeline.source_jobs", return_value=[(name, lambda: candidates, "")]
            ), patch("collect.pipeline.discovery_jobs", return_value=[]), patch(
                "collect.pipeline.recover_discovery"
            ), patch.dict("os.environ", {"SOCIAL_RESULTS_DIR": ""}), redirect_stdout(StringIO()):
                ai.return_value.key = "fixture"
                ai.return_value.model = "fixture"
                ai.return_value.extraction_requests = 0
                work(state, site)
                ai.return_value.extract.assert_not_called()
            events = {event["id"]: event for event in read(site / "events.json", {})["events"]}
            self.assertEqual(set(events), set(track_ids))
            self.assertEqual(len({event["official_url"] for event in events.values()}), 3)
            self.assertEqual(read(state / "review.json", []), [])
            for event in events.values():
                self.assertEqual(event["application_start"], "2027-02-01T00:00:00-05:00")
                self.assertEqual(event["submission_start"], "2027-03-01T00:00:00-05:00")
                self.assertEqual(event["application_deadline"], "2027-04-30T23:59:00-04:00")
                self.assertEqual(event["submission_deadline"], "2027-04-30T23:59:00-04:00")
                self.assertEqual(local_day(event["submission_deadline"]), date(2027, 5, 1))

    def test_organizer_corrections_survive_listing_replays(self):
        root = Path(__file__).resolve().parents[1]
        overrides = read(root / "config/overrides.json", {})
        current = date(2026, 12, 21)
        cases = {
            "event-93bb30f5bde9825e": {
                "application_deadline": "2026-12-21T20:00:00+09:00",
                "event_end": "2026-12-21T20:00:00+09:00",
                "submission_deadline": "2026-12-21T20:00:00+09:00",
            },
            "event-a436e0fbc199420f": {
                "event_start": None, "location": "Greece", "eligibility": "Solo or team",
            },
            "devpost-32368": {"mode": "onsite"},
            "devpost-32197": {
                "submission_start": "2026-12-18", "submission_deadline": "2027-03-11", "korea_eligible": None,
            },
            "devpost-32428": {
                "submission_start": "2026-12-19", "submission_deadline": "2026-12-25",
            },
        }
        for event_id, stale_fields in cases.items():
            with self.subTest(event=event_id):
                event = read(root / "data/events" / f"{event_id}.json", {})
                stale = {**event, **stale_fields}
                catalogue = {event_id: normalize(stale)}
                merge(catalogue, stale, [], current, overrides)
                for key in stale_fields:
                    self.assertEqual(catalogue[event_id][key], event[key])
                self.catalogue[event_id] = catalogue[event_id]
        greece = self.catalogue["event-a436e0fbc199420f"]
        self.assertEqual(greece["application_deadline"], "2027-02-07")
        self.assertEqual((greece["event_start"], greece["event_end"]), ("2027-03-19", "2027-03-21"))
        self.assertIn("2~6인 팀", greece["eligibility"])
        self.assertIn("이력서", greece["eligibility"])
        kiro = self.catalogue["devpost-32428"]
        self.assertIsNone(kiro["application_deadline"])
        self.assertEqual(local_day(kiro["submission_deadline"]), date(2026, 12, 26))
        langchain = self.catalogue["event-93bb30f5bde9825e"]
        self.assertEqual(langchain["submission_deadline"], "2026-12-22T20:00:00+09:00")
        self.assertEqual(langchain["application_deadline"], langchain["submission_deadline"])

    def test_date_only_listing_keeps_the_official_time_until_the_date_changes(self):
        args = (self.review, self.day, self.overrides)
        timed = {**self.event, "submission_deadline": "2026-12-09T14:30:00+05:30"}
        merge(self.catalogue, timed, *args)
        merge(self.catalogue, self.event, *args)
        self.assertEqual(self.catalogue["first"]["submission_deadline"], timed["submission_deadline"])
        merge(self.catalogue, {**self.event, "submission_deadline": "2026-12-10"}, *args)
        self.assertEqual(self.catalogue["first"]["submission_deadline"], "2026-12-10")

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

    def test_devpost_classifies_published_period_as_submissions(self):
        row = {
            "id": 42, "url": "https://example.devpost.com/", "title": "AI Challenge",
            "themes": [], "submission_period_dates": "Dec 07, 2026 - Jan 03, 2027",
        }
        payload = {"hackathons": [row], "meta": {"per_page": 9, "total_count": 1}}
        with patch.object(sources, "request", return_value=(json.dumps(payload), "")) as request:
            candidate = next(sources.devpost())
        self.assertEqual(request.call_count, 1)
        self.assertEqual(candidate["event"]["submission_start"], "2026-12-07")
        self.assertEqual(candidate["event"]["submission_deadline"], "2027-01-03")
        self.assertNotIn("event_start", candidate["event"])
        self.assertNotIn("application_start", candidate["event"])
        self.assertEqual(sources.devpost_submission_dates("Dec 07 - Jan 03, 2027"), {
            "submission_start": "2026-12-07", "submission_deadline": "2027-01-03",
        })
        self.assertEqual(sources.devpost_submission_dates("Jan 08 - 10, 2027"), {
            "submission_start": "2027-01-08", "submission_deadline": "2027-01-10",
        })
        self.assertEqual(sources.devpost_submission_dates("Dec 09, 2026"), {"submission_deadline": "2026-12-09"})

    def test_evalai_uses_deadlines_in_the_announcement(self):
        current = {"id": 2742, "title": "Model Competition", "end_date": "2027-01-30T21:00:00Z",
                   "description": "<p>Each member must register on this form by the end of December 14th, 2026.</p>"
                   "<p>December 15, 2026: Evaluation phase opens: Competitors can start submitting their predictions.</p>"
                   "<p>January 15, 2027: Final Submission deadline.</p>"}
        evergreen = {**current, "id": 2743, "end_date": "2099-01-01T00:00:00Z"}
        ongoing = (json.dumps({"results": [current, evergreen]}), "https://eval.ai/api")
        future = (json.dumps({"results": []}), "https://eval.ai/api")
        with patch.object(sources, "request", side_effect=[ongoing, future]):
            events = list(sources.evalai(self.day))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event"]["application_deadline"], "2026-12-14")
        self.assertEqual(events[0]["event"]["submission_start"], "2026-12-15")
        self.assertEqual(events[0]["event"]["submission_deadline"], "2027-01-15")

    def test_numbered_evidence_has_to_support_each_claimed_day(self):
        event = {"application_deadline": "2026-12-14", "submission_deadline": "2027-01-15"}
        self.assertTrue(dates_in_evidence(event, "Registration: December 14th, 2026\n2027年1月15日 提出締切"))
        self.assertFalse(dates_in_evidence(event, "Registration: December 14th, 2026\nJanuary 16, 2027"))

    def test_registration_and_submission_evidence_do_not_supply_event_boundaries(self):
        event = {"application_start": "2026-12-01", "event_start": "2026-12-01", "event_end": "2026-12-09"}
        lines = ["Registration opens on Dec 1, 2026", "리더보드 제출 기간", "2026.12.05 ~ 2026.12.09"]
        citations = dict.fromkeys(SCHEDULE_FIELDS, [])
        citations.update(application_start=[1], event_start=[1], event_end=[3])
        self.assertEqual(cited_schedule(event, citations, lines, {}),
                         ({"application_start": "2026-12-01"}, ["event_start", "event_end"]))
        lines[2] = "리더보드 제출 2026.12.05 10:00 ~ 2026.12.09 10:00"
        self.assertEqual(cited_schedule(event, citations, lines, {}),
                         ({"application_start": "2026-12-01"}, ["event_start", "event_end"]))

    def test_same_day_registration_and_event_require_independent_evidence(self):
        event = {"application_start": "2026-12-01", "event_start": "2026-12-01"}
        lines = ["접수 시작 2026.12.01", "해커톤 개회 2026.12.01"]
        citations = dict.fromkeys(SCHEDULE_FIELDS, [])
        citations.update(application_start=[1], event_start=[2])
        self.assertEqual(cited_schedule(event, citations, lines, {}), (event, []))
        citations["application_start"] = [2]
        self.assertEqual(cited_schedule(event, citations, lines, {}),
                         ({"event_start": "2026-12-01"}, ["application_start"]))

    def test_verified_registration_opening_is_a_valid_schedule(self):
        event = normalize({**self.event, "submission_deadline": None, "application_start": "2026-12-04"})
        self.assertEqual(event_status(event, self.day), "upcoming")
        self.assertIsNone(event["event_start"])

    def test_independent_dates_and_offset_from_primary_line(self):
        event = {"application_deadline": "2026-12-14T18:00:00+09:00",
                 "submission_deadline": "2027-01-15", "event_start": "2026-12-14T17:00:00+09:00"}
        lines = ["접수 마감 2026.12.14 18:00 KST", "제출 마감 2027년 1월 16일",
                 "행사: 2026-12-14T17:00:00+02:00", "자료 갱신: 2026년 12월"]
        citations = dict.fromkeys(SCHEDULE_FIELDS, [])
        citations.update(application_deadline=[1, 4], submission_deadline=[2], event_start=[3])
        verified, review = cited_schedule(event, citations, lines, {})
        self.assertEqual(verified, {"application_deadline": "2026-12-14T18:00:00+09:00",
                                    "event_start": "2026-12-14"})
        self.assertEqual(review, ["submission_deadline", "event_start"])

    def test_search_lanes_reserve_distinct_fresh_urls(self):
        direct = [{"source": "DACON", "url": f"https://dacon.io/competitions/official/{i}"} for i in range(12)]
        discovery = [
            {"source": korea.INDEX, "url": direct[0]["url"] + "?utm_source=search"},
            {"source": korea.INDEX, "url": "https://example.ac.kr/ai-entry?utm_source=search"},
            {"source": korea.OPENAI, "url": "https://example.ac.kr/ai-entry"},
            {"source": korea.OPENAI, "url": "https://example.go.kr/contest"},
            {"source": "OpenAI 웹 검색 · 경진대회", "url": "https://example.org/challenge"},
        ]
        priority, _ = prioritize_details(direct + discovery, {}, self.day)
        self.assertEqual({item["url"] for item in priority[:3]}, {
            "https://example.org/challenge", "https://example.go.kr/contest", "https://example.ac.kr/ai-entry",
        })
        self.assertEqual(sum(item["source"] == "DACON" for item in priority), 8)

    def test_zindi_uses_submission_close_and_skips_restricted_competitions(self):
        row = {"id": "public", "kind": "competition", "open": True,
               "title": "Model Challenge", "organization": "Example University",
               "submissions_closed_at": "2026-12-13T21:30:00Z", "end_time": "2026-12-13T22:00:00Z"}
        index = {"data": [row, {**row, "id": "private", "is_access_restricted": True}]}
        with patch.object(sources, "request", side_effect=[(json.dumps(index), ""), (json.dumps({"data": row}), "")]) as request:
            items = list(sources.zindi())
        self.assertEqual(request.call_count, 2)
        self.assertEqual(items[0]["event"]["submission_deadline"], "2026-12-13T21:30:00+00:00")
        self.assertEqual(items[0]["event"]["organizer"], "Example University")

    def test_submission_table_separates_labels_and_preserves_verified_milestone(self):
        table = "<table><tr><th>Results submission deadline</th><td>December 25, 2026</td></tr></table>"
        lines = Page(table, "https://example.org/").content.splitlines()
        lines.append("Registration will close after the results submission deadline on December 25, 2026.")
        self.assertEqual(lines[0], "Results submission deadline December 25, 2026")
        event = {"application_deadline": "2026-12-25", "submission_deadline": "2026-12-25"}
        citations = dict.fromkeys(SCHEDULE_FIELDS, [])
        citations.update(application_deadline=[2], submission_deadline=[1])
        self.assertEqual(cited_schedule(event, citations, lines, {}),
                         ({"submission_deadline": "2026-12-25"}, ["application_deadline"]))

    def test_main_event_date_is_not_a_submission_and_title_variant_is_reviewed(self):
        citations = dict.fromkeys(SCHEDULE_FIELDS, [])
        citations.update(event_start=[1], submission_deadline=[1])
        event = {"event_start": "2026-12-16", "submission_deadline": "2026-12-16"}
        self.assertEqual(cited_schedule(event, citations, ["본선 2026.12.16.(수)"], {}),
                         ({"event_start": "2026-12-16"}, ["submission_deadline"]))
        first = {**self.event, "organizer": "동해대학교 연구단", "title": "2026 동해 AI 활용 창업 경진대회"}
        second = {**first, "id": "new", "official_url": "https://example.org/event",
                  "title": "2026 동해 AI 창업 경진대회"}
        merge(self.catalogue, first, self.review, self.day, self.overrides)
        self.assertIsNone(merge(self.catalogue, second, self.review, self.day, self.overrides))
        self.assertEqual(len(self.catalogue), 1)
        self.assertEqual(self.review[0]["matched_url"], "https://example.com/hack")

    def test_list_with_only_unrelated_event_titles_is_successfully_empty(self):
        html = '<a href="/competitions/unrelated-456">Singing contest</a>'
        url = "https://unstop.com/hackathons"
        feed = {"name": "Unstop", "url": url, "ai_title": True, "path": r"/competitions/[^/]+-\d+$"}
        with patch.object(sources, "request", return_value=(html, url)):
            self.assertEqual(list(sources.listing(feed)), [])


if __name__ == "__main__":
    unittest.main()
