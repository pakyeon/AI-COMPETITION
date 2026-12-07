import json
import unittest
from datetime import date
from unittest.mock import patch

from collect import public_events as feeds
from collect.network import comparison_source


def json_ld(data):
    return '<script type="application/ld+json">' + json.dumps(data) + "</script>"


class PublicEventSourceTests(unittest.TestCase):
    def test_cerebral_catalogues_open_events_using_individual_announcements(self):
        upcoming = "https://cerebralvalley.ai/e/ai-hackathon"
        older = "https://cerebralvalley.ai/e/closed-hackathon"
        external = "https://luma.com/ai-challenge"
        cancelled = "https://cerebralvalley.ai/e/cancelled-hackathon"
        item = {"@type": ["Event", "Hackathon"], "name": "AI Hackathon", "url": upcoming,
                "startDate": "2026-12-10T17:00:00Z", "endDate": "2026-12-11T03:00:00Z"}
        listing = json_ld({"itemListElement": [
            {"item": {**item, "startDate": "2026-12-09T17:00:00Z"}},
            {"item": {**item, "name": "AI Coding Meetup", "@type": "Event", "url": "https://luma.com/meetup"}},
            {"item": {**item, "name": "AI Challenge Hackathon", "url": external}},
            {"item": {**item, "url": cancelled, "eventStatus": "https://schema.org/EventCancelled"}},
        ]})
        sitemap = f"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>{upcoming}</loc><lastmod>2026-12-07</lastmod></url>
          <url><loc>{older}</loc><lastmod>2026-12-06</lastmod></url>
        </urlset>"""
        official = json_ld({
            **item, "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
            "location": {"name": "San Francisco", "address": {"addressCountry": "US"}},
            "organizer": [{"name": "Event Host"}],
            "offers": {"validFrom": "2026-11-22T09:00:00Z", "validThrough": "2026-12-11T03:00:00Z"},
        }) + (
            "<p>Apply for an invitation.</p><p>Dec 1, 2026: Applications open</p>"
            "<p>Dec 10, 2026: Submissions due by 11:59 PM AoE. Applications close</p>"
        )
        pages = {feeds.CEREBRAL_EVENTS: listing, feeds.CEREBRAL_SITEMAP: sitemap, upcoming: official, older: json_ld({
            **item, "url": older, "startDate": "2026-11-10T17:00:00Z", "endDate": "2026-11-11T03:00:00Z",
        })}
        with patch.object(feeds, "request", side_effect=lambda url: (pages[url], url)) as request:
            candidates = list(feeds.cerebral_valley(date(2026, 12, 7)))
        self.assertEqual([item["url"] for item in candidates], [external, upcoming])
        self.assertTrue(candidates[0]["discovery_only"])
        self.assertNotIn("event", candidates[0])
        schedule = candidates[1]["event"]
        self.assertEqual(schedule["country"], "US")
        self.assertEqual(schedule["event_start"], "2026-12-10T17:00:00+00:00")
        self.assertEqual(schedule["application_start"], "2026-12-01")
        self.assertEqual(schedule["application_deadline"], "2026-12-10")
        self.assertEqual(schedule["submission_deadline"], "2026-12-10T23:59:00-12:00")
        self.assertEqual([call.args[0] for call in request.call_args_list].count(upcoming), 1)

    def test_private_cerebral_event_with_a_public_page_is_excluded(self):
        url = "https://cerebralvalley.ai/e/private-ai-hackathon"
        html = json_ld({"@type": "Event", "url": url, "name": "Private AI Hackathon", "startDate": "2026-12-10"})
        with patch.object(feeds, "request", return_value=(html + "<p>This is a private event.</p>", url)):
            self.assertIsNone(feeds.cerebral_detail(url, date(2026, 12, 7)))

    def test_okky_returns_official_link_without_using_the_post_as_schedule_evidence(self):
        article = "https://okky.kr/articles/100"
        mirror = "https://okky.kr/articles/101"
        listing = (
            '<a href="/articles/100">AI 활용 경진대회</a>'
            '<a href="/articles/101">AI 활용 경진대회 안내</a>'
            '<a href="/articles/199">AI 경진대회 수상자 발표</a>'
            '<a href="/articles/200">AI 밋업</a>'
        )
        post = (
            '<a href="https://sponsor.example.org">대회 홈페이지</a>'
            '<div class="tiptap okky-readable-body"><div><p>접수 마감 2026.12.30</p>'
            '<a href="https://forms.gle/example">참가 신청하기</a>'
            '<a href="https://dev-event.vercel.app/events">공식 페이지</a>'
            '<a href="https://contest.example.org/2026/?utm_source=okky">대회 홈페이지</a>'
            '</div></div>'
        )
        pages = {feeds.OKKY_EVENTS: listing, article: post, mirror: post}
        with patch.object(feeds, "request", side_effect=lambda url: (pages[url], url)):
            candidates = list(feeds.okky_announcements())
        self.assertTrue(comparison_source("https://dev-event.vercel.app/events"))
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["url"], "https://contest.example.org/2026")
        self.assertEqual(candidates[0]["discovery_url"], article)
        self.assertNotIn("official_text", candidates[0])
        self.assertNotIn("event", candidates[0])
