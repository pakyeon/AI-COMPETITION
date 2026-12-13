import unittest
from datetime import date
from unittest.mock import Mock, patch

from collect import social_search
from collect.pipeline import discovery_jobs, prioritize_details, recover_discovery, source_stats


class SocialSearchTests(unittest.TestCase):
    def test_index_posts_get_followed_even_on_busy_listing_days(self):
        direct = [{"source": "DACON", "url": f"https://example.org/contest/{i}"} for i in range(20)]
        posts = [{"source": "Threads · SearXNG", "url": f"https://threads.com/@account/post/{i}",
                  "social_page": True} for i in range(4)]
        priority, _ = prioritize_details(direct + posts, {}, date(2026, 12, 13))
        self.assertTrue(priority[0]["social_page"])
        self.assertEqual(sum(bool(post.get("social_page")) for post in priority), 1)

    def test_indexed_fallback_preserves_failures_and_avoids_double_counting(self):
        stats = {name: dict(source_stats(), errors=["unavailable"]) for name in ["X", "Threads"]}
        stats["X · SearXNG"] = dict(source_stats(), found=2)
        url = "https://www.threads.net/@account/post/abc"
        leads = []
        with patch.object(social_search, "available", return_value=True), patch.object(
            social_search, "search", side_effect=[TimeoutError(), {"results": [{"url": url, "title": "AI 해커톤"}]}]
        ) as search:
            recover_discovery(stats, leads, {"x_accounts": []}, date(2026, 12, 13))
        self.assertEqual(search.call_count, 2)
        self.assertEqual(stats["X"]["fallback"]["found"], 2)
        self.assertEqual(stats["X"]["found"], 0)
        self.assertEqual(stats["Threads"]["errors"], ["unavailable"])
        self.assertEqual([item["url"] for item in leads], [url])
        self.assertEqual(stats["Threads · SearXNG"]["found"], 1)

    def test_no_indexed_post_is_not_a_recovery(self):
        stats = {"Threads": dict(source_stats(), errors=["unavailable"])}
        with patch.object(social_search, "available", return_value=True), patch.object(
            social_search, "search", return_value={"results": []}
        ):
            recover_discovery(stats, [], {"x_accounts": []}, date(2026, 12, 13))
        self.assertNotIn("fallback", stats["Threads"])

    def test_indexed_search_keeps_individual_posts_from_the_requested_platform(self):
        post = "https://www.instagram.com/p/ABC123/"
        results = {"results": [
            {"url": "https://www.instagram.com/organizer/", "title": "AI Hackathon"},
            {"url": "https://x.com/organizer/status/123", "title": "AI Hackathon"},
            {"url": post, "title": "<b>AI Hackathon</b>", "content": "Applications open"},
            {"url": post, "title": "AI Hackathon", "content": "Duplicate"},
        ]}
        with patch.object(social_search, "search", return_value=results):
            records = list(social_search.indexed_posts("Instagram", "AI hackathon", date(2026, 12, 4)))
        self.assertEqual([record["url"] for record in records], [post])
        self.assertEqual(records[0]["source"], "Instagram · SearXNG")
        self.assertEqual(records[0]["social_title"], "AI Hackathon")

    def test_indexed_lead_requires_a_match_when_the_post_has_no_public_event_link(self):
        post = "https://www.threads.com/@org/post/abc123"
        candidate = {"source": "Threads · SearXNG", "url": post, "discovery_url": post,
                     "social_context": "South Region AI Hackathon registration begins today"}
        results = {"results": [{"url": "https://example.org/hackathon"}]}
        with patch.object(social_search, "request", side_effect=OSError("unavailable")), \
             patch.object(social_search, "available", return_value=True), \
             patch.object(social_search, "search", return_value=results):
            linked = list(social_search.official_links(candidate))
        self.assertEqual(linked[0]["discovery_url"], post)
        self.assertTrue(linked[0]["match_social_context"])

    def test_openai_social_fallback_keeps_the_total_request_limit(self):
        api = Mock(key="available")
        config = {"discovery_daily_queries": 3, "searches": {
            "competition": ["ML competition"], "hackathon": ["AI hackathon"], "regional": ["AI 공모전"]
        }}
        day = date(2026, 12, 4)
        stats = {"X · SearXNG": {"found": 2}, "Threads": {"found": 1}}
        jobs = discovery_jobs(config, api, day, stats)
        for _, job, _ in jobs:
            job()
        self.assertEqual(len(jobs), 3)
        api.discover.assert_any_call("ML competition", kind="competition", day=day)
        api.discover.assert_any_call("AI hackathon", kind="hackathon", day=day)
        api.discover.assert_any_call("AI hackathon registration or machine learning competition submission deadline", ("Instagram",), day=day)

    def test_ranks_recent_datathon_signup_above_a_recap(self):
        results = {"results": [
            {"url": "https://www.threads.com/@host/post/old", "title": "The AI hackathon is a wrap",
             "content": "Jun 1, 2026 · Winner announced"},
            {"url": "https://www.threads.com/@host/post/current", "title": "City Datathon",
             "content": "Dec 1, 2026 · Apply now", "publishedDate": "2026-12-01T01:00:00Z"},
        ]}
        with patch.object(social_search, "search", return_value=results):
            records = list(social_search.indexed_posts("Threads", "datathon", date(2026, 12, 4)))
        self.assertEqual([record["url"].rsplit("/", 1)[-1] for record in records], ["current", "old"])
