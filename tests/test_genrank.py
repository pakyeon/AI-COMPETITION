import io
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from collect import genrank, network, pipeline

DAY = date(2026, 12, 17)
NOTICE = "https://www.genrank.com/ko-kr/hackathon/2027"
ALIAS = "https://www.genrank.com/hackathon"
CONTEST = "https://www.genrank.com/ko-kr/contest"
SNIPPET = "GenRank.com 온라인 해커톤 2027 참가 등록 시작"


class GenRankTests(unittest.TestCase):
    def test_uses_search_only_and_prefers_dated_official_url(self):
        with patch.object(genrank.social_search, "search", return_value={"results": [
            {"url": ALIAS, "content": SNIPPET},
            {"url": "https://example.org/ko-kr/hackathon/2027", "title": SNIPPET},
            {"url": "https://www.genrank.com/ko-kr/e/genrank", "title": SNIPPET},
            {"url": "https://www.genrank.com/ko-kr/hackathon/2025"},
            {"url": NOTICE + "/?utm_source=test"},
        ]}) as search:
            self.assertEqual(list(genrank.indexed(DAY)), [
                {"url": NOTICE, "source": genrank.INDEX, "index_edition": "2027"},
            ])
        search.assert_called_once_with(genrank.QUERY, language="ko-KR")

    def test_current_contest_wins_over_legacy_urls_but_not_entry_form(self):
        with patch.object(genrank.social_search, "search", return_value={"results": [
            {"url": CONTEST + "/entry", "title": "GenRank.com 공모전 2027"},
            {"url": NOTICE, "title": SNIPPET},
            {"url": CONTEST, "title": "GenRank.com 개발·영상 공모전 2027"},
            {"url": ALIAS, "content": SNIPPET},
        ]}):
            self.assertEqual(list(genrank.indexed(DAY)), [
                {"url": CONTEST, "source": genrank.INDEX, "index_edition": "2027"},
            ])
        with patch.object(genrank.social_search, "search", return_value={"results": [
            {"url": CONTEST, "title": "GenRank.com 개발 공모전"},
            {"url": CONTEST, "title": "GenRank.com 개발 공모전 2026·공모전 2027"},
            {"url": CONTEST + "/entry", "title": "GenRank.com 공모전 2027"},
        ]}):
            self.assertEqual(list(genrank.indexed(DAY)), [])

    def test_undated_alias_requires_one_explicit_edition_in_search_result(self):
        with patch.object(genrank.social_search, "search", return_value={"results": [
            {"url": ALIAS, "title": "젠랭크 온라인 해커톤"},
            {"url": ALIAS, "content": "해커톤 2026 또는 해커톤 2027"},
        ]}):
            self.assertEqual(list(genrank.indexed(DAY)), [])
        with patch.object(genrank.social_search, "search", return_value={"results": [
            {"url": ALIAS, "content": SNIPPET},
        ]}):
            self.assertEqual(list(genrank.indexed(DAY))[0]["url"], ALIAS)

    def test_upstream_failure_is_not_reported_as_healthy_empty_search(self):
        with patch.object(genrank.social_search, "search", return_value={
            "results": [], "unresponsive_engines": [["bing", "timeout"]],
        }):
            with self.assertRaisesRegex(ValueError, "upstream engines"):
                list(genrank.indexed(DAY))

    def test_direct_request_and_redirect_are_blocked_before_dns(self):
        with patch.object(network.socket, "getaddrinfo") as dns:
            with self.assertRaisesRegex(ValueError, "search-index only"):
                network.request(NOTICE)
            with self.assertRaisesRegex(ValueError, "search-index only"):
                network.PublicRedirects().redirect_request(
                    None, None, 302, "", {}, "https://www.genrank.com./ko-kr/hackathon/2027",
                )
        dns.assert_not_called()

    def test_refresh_integrates_search_routes_without_extraction_or_automatic_publish(self):
        config = {"searches": {"social": {"Threads": [], "Instagram": {}}, "regional": []},
                  "social_daily_queries": 0, "feeds": [], "instagram_accounts": []}
        with patch.object(pipeline.social_search, "available", return_value=True):
            self.assertTrue(any(name == genrank.INDEX for name, _, _ in pipeline.source_jobs(config, DAY, False)))
            self.assertFalse(any(name == genrank.INDEX for name, _, _ in pipeline.source_jobs(config, DAY, True)))

        with TemporaryDirectory() as root, redirect_stdout(io.StringIO()):
            state, site = Path(root) / "data", Path(root) / "site"
            candidates = [{"url": ALIAS, "source": genrank.INDEX, "index_edition": "2027"}]
            jobs = [(genrank.INDEX, lambda: iter(candidates), genrank.QUERY)]
            with patch.object(pipeline, "OpenAI") as ai, patch.object(pipeline, "today", return_value=DAY), \
                 patch.object(pipeline, "source_jobs", return_value=jobs), \
                 patch.object(pipeline, "discovery_jobs", return_value=[]):
                ai.return_value.key = "mock"
                ai.return_value.model = "mock"
                ai.return_value.extraction_requests = 0
                pipeline.work(state, site)
                pending = pipeline.read(state / "review.json", [])
                self.assertEqual([item["url"] for item in pending], [ALIAS])
                self.assertEqual(pending[0]["index_edition"], NOTICE)
                self.assertEqual(pipeline.read(site / "events.json", {})["events"], [])

                # A dated result supersedes the alias and neither recheck contacts GenRank.
                pending[0]["review_after"] = DAY.isoformat()
                pipeline.save(state / "review.json", pending)
                candidates[:] = [{"url": NOTICE, "source": genrank.INDEX, "index_edition": "2027"}]
                pipeline.work(state, site)
                self.assertEqual([item["url"] for item in pipeline.read(state / "review.json", [])], [NOTICE])
                ai.return_value.extract.assert_not_called()

                # The preferred current URL replaces the earlier dated route.
                candidates[:] = [{"url": CONTEST, "source": genrank.INDEX, "index_edition": "2027"}]
                pipeline.work(state, site)
                self.assertEqual([item["url"] for item in pipeline.read(state / "review.json", [])], [CONTEST])

                # Readers do not see the announcement until someone confirms the schedule.
                repo = Path(__file__).resolve().parent.parent
                current = pipeline.load_catalogue(repo / "data")
                verified = next(row for row in current["events"] if row["official_url"] == CONTEST)
                self.assertEqual(verified["id"], "event-9a9241738793319a")
                self.assertEqual(verified["discovery_url"], NOTICE)
                self.assertEqual(verified["application_deadline"], "2027-01-11T23:59:00+09:00")
                self.assertIsNone(verified["submission_start"])
                current["events"] = [verified]
                from collect.storage import catalogue_files, write_changes
                write_changes(catalogue_files(state, current))
                candidates[:] = [{"url": NOTICE, "source": genrank.INDEX, "index_edition": "2027"},
                                 {"url": CONTEST, "source": genrank.INDEX, "index_edition": "2027"}]
                pipeline.work(state, site)
                self.assertEqual(pipeline.read(state / "review.json", []), [])
                self.assertEqual(len(pipeline.read(site / "events.json", {})["events"]), 1)
                ai.return_value.extract.assert_not_called()
