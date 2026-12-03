import unittest
from datetime import date
from unittest.mock import Mock, patch

from collect import korea
from collect.network import canonical
from collect.openai_client import dates_in_evidence
from collect.pipeline import discovery_jobs, event_status, normalize


class KoreanSourcesTests(unittest.TestCase):
    def test_aifactory_keeps_open_events_and_ignores_early_closures(self):
        html = """
            <a href="/ko/competitions/1">진행중 생성형 AI 해커톤</a>
            <a href="/ko/competitions/1">참가 접수중 생성형 AI 해커톤</a>
            <a href="/ko/competitions/2">진행중 [선착 마감으로 인한 조기 종료] AI 공모전</a>
            <a href="/ko/competitions/3">종료 AI 경진대회</a>
            <a href="/ko/competitions/4">접수 예정 AI 해커톤</a>
        """
        with patch.object(korea, "request", return_value=(html, korea.PLATFORMS["AI Factory"][0])):
            urls = [candidate["url"] for candidate in korea.listing("AI Factory")]
        self.assertEqual(urls, ["https://aifactory.space/ko/competitions/1", "https://aifactory.space/ko/competitions/4"])

    def test_kwater_notice_query_identifies_each_announcement(self):
        base = "https://m.kwater.or.kr/kiwe/news/notiView.do"
        first = base + "?seq=142&brdId=KW17&s_mid=2034&tracking=ignored"
        self.assertEqual(canonical(first), base + "?brdId=KW17&s_mid=2034&seq=142")
        self.assertNotEqual(canonical(first), canonical(first.replace("seq=142", "seq=143")))

    def test_korean_search_keeps_the_default_three_call_budget(self):
        config = {"discovery_daily_queries": 3, "searches": {
            "competition": ["ML competition"], "hackathon": ["AI hackathon"],
            "korean_web": ["{year} 인공지능 경진대회"], "regional": [],
        }}
        day = date(2026, 12, 4)
        api = Mock(key="available")
        jobs = discovery_jobs(config, api, day, {})
        self.assertEqual(len(jobs), 3)
        self.assertEqual(jobs[-1][0], korea.OPENAI)
        jobs[-1][1]()
        api.discover.assert_called_once_with("2026 인공지능 경진대회", korean=True, day=day)

    def test_short_schedule_dates_use_the_published_year(self):
        event = {"application_deadline": "2027-01-04T10:00:00+09:00"}
        self.assertTrue(dates_in_evidence(event, "2026.12.02 ~ 2027.01.29\n참가 접수 12/2 10:00 ~ 1/4 10:00"))
        self.assertFalse(dates_in_evidence(event, "2026.12.02 ~ 2026.12.29\n참가 접수 12/2 10:00 ~ 1/4 10:00"))
        self.assertFalse(dates_in_evidence(event, "2026.12.02 ~ 2027.01.29\n참가 접수 12/2 10:00 ~ 1/14 10:00"))
        self.assertFalse(dates_in_evidence(event, "다음 대회 2027.01.29\n참가 접수 마감 2026.01.04"))

    def test_daker_stage_table_keeps_entry_and_final_submission_separate(self):
        content = (
            "상세 일정\n2026.12.02 ~ 2027.01.29\n진행중\n기타\n#1\n참가 접수\n\n12/2 10:00 ~ 1/4 10:00\n\n"
            "진행중\n제출\n#2\n1차 기획서 제출\n\n12/2 10:00 ~ 1/4 10:00\n\n"
            "예정\n제출\n#3\n발표 자료 제출\n\n1/20 10:00 ~ 1/23 10:00\n\n"
            "예정\n최종\n#4\n발표 평가\n\n1/29 10:00 ~ 1/29 17:00\n\n상금 및 혜택\n"
        )
        self.assertEqual(korea.daker_schedule(content), {
            "event_start": "2026-12-02", "event_end": "2027-01-29",
            "application_start": "2026-12-02T10:00:00+09:00",
            "application_deadline": "2027-01-04T10:00:00+09:00", "submission_deadline": "2027-01-23T10:00:00+09:00",
        })

    def test_korean_index_ignores_the_comparison_catalogue_and_recaps(self):
        query = "2026 AI 해커톤 참가 모집"
        official = "https://events.example.org/ai-hackathon"
        results = {"results": [
            {"title": query, "url": "https://devevent.app/events/example"},
            {"title": "AI 해커톤 수상작 발표", "url": "https://events.example.org/past"},
            {"title": query, "url": official},
        ]}
        with patch.object(korea.social_search, "search", return_value=results) as search:
            records = list(korea.indexed(query, date(2026, 12, 4)))
        search.assert_called_once_with(query, language="ko-KR")
        self.assertEqual([record["url"] for record in records], [official])

    def test_domestic_online_event_uses_official_entry_window_without_a_venue(self):
        event = normalize({
            "official_url": "https://example.org/ai", "title": "AI 공모전", "source": "NIPA 공고",
            "kind": "competition", "mode": "online", "status": "upcoming", "country": "KR",
            "application_start": "2026-11-16", "application_deadline": "2026-12-10", "submission_deadline": "2026-12-14",
            "korea_eligible": True,
        })
        self.assertEqual(event["country"], "")
        self.assertTrue(event["korea_eligible"])
        self.assertEqual(event_status(event, date(2026, 11, 15)), "upcoming")
        self.assertEqual(event_status(event, date(2026, 12, 4)), "open")
        self.assertEqual(event_status(event, date(2026, 12, 12)), "scheduled")
