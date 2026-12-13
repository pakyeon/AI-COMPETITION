import unittest
from datetime import date
from unittest.mock import Mock, patch

from collect import korea, korean_feeds
from collect.network import Page, canonical, comparison_source
from collect.openai_client import dates_in_evidence
from collect.pipeline import discovery_jobs, event_status, normalize


class KoreanSourcesTests(unittest.TestCase):
    def test_closed_dacon_header_is_distinct_from_closed_stage(self):
        url = "https://dacon.io/competitions/official/123/overview/description"
        self.assertTrue(korea.closed_detail(url, "AI 경진대회\n마감\n대회안내\n일정"))
        self.assertFalse(korea.closed_detail(url, "AI 경진대회\n진행중\n대회안내\n예선\n마감\n본선"))
        self.assertFalse(korea.closed_detail("https://example.org/", "마감\n대회안내"))

    def test_dacon_competition_links_and_separate_deadlines(self):
        index = "https://dacon.io/competitions"
        links = [(index + "/official/10/overview", "AI 경진대회\n진행중"),
                 (index + "/official/10/overview/schedule", "일정"),
                 (index + "/open/11/overview", "AI 대회\n연습"),
                 ("https://elsewhere.org/competitions/official/12", "경진대회")]
        with patch.object(korea, "browser_page", return_value=("", links)):
            events = list(korea.dacon_listing(index))
        self.assertEqual([event["closed"] for event in events], [False, True])
        self.assertEqual(korea.notice_schedule(events[0], (
            "참가 기간 : 2026년 9월 30일 10:00 ~ 11월 2일 10:00\n"
            "리더보드 제출 마감 : 2026년 11월 1일(일) 10:00"
        )), {"application_start": "2026-09-30T10:00:00+09:00",
             "application_deadline": "2026-11-02T10:00:00+09:00",
             "submission_deadline": "2026-11-01T10:00:00+09:00"})

    def test_bdai_uses_year_span_and_explicit_kickoff(self):
        rows = ("2026.11.16 - 2027.02.27\n11.16\n참가 신청 및 팀 빌딩 시작\n"
                "01.10\n참가 신청 및 팀 빌딩 마감\n01.18\n해커톤 시작(과제 공개)\n"
                "02.14\n과제 수행 및 최종 산출물 제출 마감\n02.27\n최종 발표 및 시상식")
        self.assertEqual(korea.bdai_schedule(rows), {
            "application_start": "2026-11-16", "application_deadline": "2027-01-10",
            "event_start": "2027-01-18", "submission_deadline": "2027-02-14", "event_end": "2027-02-27",
        })
        self.assertEqual(korea.bdai_schedule(rows.split("\n", 1)[1]), {})

    def test_aifactory_uses_last_submission_without_inventing_an_event(self):
        content = ("참가 접수\n2026.12.11 13:00 ~ 2027.01.07 18:00\n신청\n"
                   "예선(사전제안서 제출)\n2026.12.11 13:00 ~ 2027.01.07 18:00\n접수\n"
                   "본선(결과물 제출)\n2027.02.01 09:00 ~ 2027.03.05 18:00\n최종\n"
                   "심사 기간\n2027.03.08 09:00 ~ 2027.03.11 18:00\n심사")
        self.assertEqual(korea.aifactory_schedule(content), {
            "application_start": "2026-12-11T13:00:00+09:00", "application_deadline": "2027-01-07T18:00:00+09:00",
            "submission_start": "2026-12-11T13:00:00+09:00", "submission_deadline": "2027-03-05T18:00:00+09:00",
        })

    def test_backup_uses_only_relevant_university_notices(self):
        url = "https://www.snu.ac.kr/snunow/notice/genernal?bbsidx=12&md=v"
        board = Mock(links=[(url, "서울대 ANCHOR AI 경진대회 공고"),
                            (url.replace("12", "13"), "AI 경진대회"),
                            (url.replace("snu.ac.kr", "snu.ac.kr.example.org"), "ANCHOR AI 경진대회")])
        with patch.object(korea, "public_page", return_value=board), patch.object(
            korean_feeds.social_search, "available", return_value=False
        ):
            route, results = korean_feeds.university_backup("서울대 ANCHOR", date(2026, 12, 13))
        self.assertEqual(route, "서울대학교 일반공지")
        self.assertEqual([item["url"] for item in results], [url])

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
            "event_start": "2027-01-29T10:00:00+09:00", "event_end": "2027-01-29T17:00:00+09:00",
            "application_start": "2026-12-02T10:00:00+09:00",
            "application_deadline": "2027-01-04T10:00:00+09:00",
            "submission_start": "2026-12-02T10:00:00+09:00", "submission_deadline": "2027-01-23T10:00:00+09:00",
        })
        results_only = korea.daker_schedule(content.replace("발표 평가", "최종 결과 발표"))
        self.assertNotIn("event_start", results_only)
        self.assertNotIn("event_end", results_only)

    def test_kwater_submission_window_is_not_an_event(self):
        candidate = {"source": "K-water 공고", "url": "https://hackathon.imaginationgroup.co.kr/kwater"}
        timetable = ("참가 신청 2026년 11월 20일(금) 10:00 ~ 12월 6일(일) 23:59\n"
                     "리더보드 제출 2026년 11월 25일(수) 10:00 ~ 12월 13일(일) 10:00")
        self.assertEqual(korea.notice_schedule(candidate, timetable), {
            "application_start": "2026-11-20T10:00:00+09:00",
            "application_deadline": "2026-12-06T23:59:00+09:00",
            "submission_start": "2026-11-25T10:00:00+09:00",
            "submission_deadline": "2026-12-13T10:00:00+09:00",
        })

    def test_korean_index_ignores_the_comparison_catalogue_and_recaps(self):
        query = "2026 AI 해커톤 참가 모집"
        official = "https://events.example.org/ai-hackathon"
        results = {"results": [
            {"title": query, "url": "https://devevent.app/events/example"},
            {"title": query, "url": "https://dev-event.vercel.app/events/example"},
            {"title": query, "url": "https://github.com/chanyeong-dev/Dev-Event/blob/master/README.md"},
            {"title": "AI 해커톤 수상작 발표", "url": "https://events.example.org/past"},
            {"title": query, "url": official},
        ]}
        with patch.object(korea.social_search, "search", return_value=results) as search:
            records = list(korea.indexed(query, date(2026, 12, 4)))
        self.assertIn("-site:devevent.app", search.call_args.args[0])
        self.assertIn("-site:dev-event.vercel.app", search.call_args.args[0])
        self.assertEqual(search.call_args.kwargs, {"language": "ko-KR"})
        self.assertEqual([record["url"] for record in records], [official])

    def test_notice_links_keep_distinct_identifiers(self):
        base = "https://example.ac.kr/boards/notice"
        self.assertEqual(canonical(base + "?md=v&bbsidx=17&page=4"), base + "?bbsidx=17&md=v")
        self.assertNotEqual(canonical(base + "?bbsidx=1"), canonical(base + "?bbsidx=2"))
        self.assertTrue(comparison_source("https://www.devevent.app/event/detail/1"))
        self.assertTrue(comparison_source("https://raw.githubusercontent.com/chanyeong-dev/Dev-Event/main/README.md"))
        self.assertTrue(comparison_source("https://api.github.com/repos/brave-people/Dev-Event/contents/README.md"))
        self.assertEqual(canonical("https://example.ac.kr/notice.do%3BCMS_JSESSIONID%3Dexample?articleNo=17&mode=view"),
                         "https://example.ac.kr/notice.do?articleNo=17&mode=view")

    def test_notice_board_extracts_each_post_from_its_link(self):
        url = korean_feeds.FEEDS["한전KPS 공고"][0]
        content = '''<a href="javascript:;" onclick="pf_DetailMove('100')">AI 서비스 경진대회 참가 모집</a>
        <a href="javascript:;" onclick="pf_DetailMove('200')">인공지능 아이디어 공모</a>
        <a href="javascript:;" onclick="pf_DetailMove('300')">AI 공모전 수상작 발표</a>'''
        with patch.object(korea, "public_page", return_value=Page(content, url)):
            records = list(korean_feeds.listing("한전KPS 공고", date(2026, 12, 4)))
        self.assertEqual([row["url"] for row in records], [
            "https://www.kps.co.kr/web/Board/100/detailView.do?menu=2467",
            "https://www.kps.co.kr/web/Board/200/detailView.do?menu=2467",
        ])

    def test_short_korean_years_and_midnight_use_the_published_window(self):
        self.assertEqual(korea.application_window("● 접수기간: ‘26. 11. 23.(월) ~ 12. 6.(일) ● 공모내용"), {
            "application_start": "2026-11-23", "application_deadline": "2026-12-06",
        })
        self.assertEqual(korea.application_window("접수 기간 2026년 12월 23일 ~ 1월 6일 24:00"), {
            "application_start": "2026-12-23", "application_deadline": "2027-01-07T00:00:00+09:00",
        })

    def test_public_renderer_reports_an_invitation_only_competition(self):
        with patch.object(korea, "browser_page", return_value=(korea.INVITE_ONLY, [])):
            with self.assertRaisesRegex(ValueError, "invitation-only"):
                korea.rendered_detail("https://daker.ai/public/hackathons/a-competition")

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
