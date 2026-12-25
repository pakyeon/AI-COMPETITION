import json
import subprocess
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from collect import korea, korean_feeds, operations, pipeline, social_search, sources
from collect.network import Page, canonical, excluded_source, public
from collect.openai_client import OpenAI, cited_schedule
from collect.storage import load_catalogue, read, save

DAY = date(2026, 12, 13)
CONFIG = read(pipeline.ROOT / "config/sources.json", {})


class PublicBoardTests(unittest.TestCase):
    def test_university_short_years_and_single_competition_day_survive_rechecks(self):
        text = ("강원 AI 활용 창업아이디어 경진대회\n대상: 강원특별자치도 소재 대학 재학생\n"
                "모집기간: 26.11.18.(수) ~ 26.12.07.(월)\n1차 선발 및 결과 발표: 26.12.08.(화)\n"
                "경진대회: 26.12.16.(수)\n")
        notice = {"url": "https://www.example.ac.kr/notice/1", "source": "상지대 일반공지"}
        expected = {"application_start": "2026-11-18", "application_deadline": "2026-12-07",
                    "event_start": "2026-12-16", "event_end": "2026-12-16"}
        for extra in ({"korean_notice": True}, {}, {"recheck": True}):
            self.assertEqual(korea.notice_schedule({**notice, **extra}, text), expected)

        # A prior negative cache entry must not put already confirmed dates
        # back into review when the extractor omits line citations.
        client = OpenAI()
        item = {**notice, "official_text": "공식 공고 내용\n" * 12 + text}
        cache = {}
        result = {"eligible": True, "event": {"title": "AI 경진대회", **expected}, "date_evidence": {}}
        with patch.object(client, "authenticate", return_value=[{"text": json.dumps(result)}]) as call:
            client.extract(item, cache)
            cache[item["url"]].update(event=None, unverified=list(expected))
            event, flagged = client.extract(item, cache)
            self.assertEqual(flagged, [])
            self.assertEqual({key: event[key] for key in expected}, expected)
            self.assertEqual(client.extract(item, cache), (event, []))
            self.assertEqual(call.call_count, 2)

    def test_university_single_day_needs_unambiguous_evidence(self):
        self.assertEqual(korea.university_event_window("○ 대회 일자 : 2027년 1월 8일 (금요일)"),
                         {"event_start": "2027-01-08", "event_end": "2027-01-08"})
        for line in ("경진대회: 12.16.(수)", "경진대회: 26.12.16.(월)", "경진대회: 26.02.30.",
                     "결과 발표: 26.12.08.", "경진대회 접수: 26.12.08.", "시상식: 2026.12.16.",
                     "경진대회: 26.12.16. ~ 26.12.17.", "경진대회: 26.12.16.\n결선: 26.12.17.",
                     "대회: 26.12.16.(예정)", "대회: 26.12.16. 09:00 ~ 17:00"):
            self.assertEqual(korea.university_event_window(line), {}, line)

    def test_competition_period_excludes_separate_awards_and_resolves_short_end_date(self):
        candidate = {"url": "https://example.ac.kr/notice", "source": korea.INDEX}
        schedule = korea.notice_schedule(candidate, (
            "신청 기간 : 2026. 11. 30. ~ 12. 17.\n"
            "◦ 대회 진행 : 2026. 12. 22.(화) ~ 2027. 1. 25.(월)\n"
            "◦ 발표 및 시상 : 2027. 2. 4.(목)"
        ))
        self.assertEqual(schedule, {
            "application_start": "2026-11-30", "application_deadline": "2026-12-17",
            "event_start": "2026-12-22", "event_end": "2027-01-25",
        })
        self.assertEqual(korea.notice_schedule(candidate, "가. 대회기간 및 장소 : 2026. 11. 19.(목) ~ 20.(금)"), {
            "event_start": "2026-11-19", "event_end": "2026-11-20",
        })
        self.assertEqual(korea.notice_schedule(candidate, "대회 진행 : 2026. 11. 19. ~ 18."), {})

    def test_awards_alone_are_not_a_competition_but_combined_finals_are(self):
        for label, accepted in (("수상자 발표회 및 시상식", False), ("발표 및 시상", False),
                                ("Awards ceremony", False), ("본선 및 시상식", True)):
            for field in ("event_start", "event_end"):
                for separator in (" : ", "\n"):
                    lines = (label + separator + "2026. 12. 22.").splitlines()
                    values = {field: "2026-12-22"}
                    result, flagged = cited_schedule(values, {field: [len(lines)]}, lines, {})
                    self.assertEqual(result, values if accepted else {}, label)
                    self.assertEqual(flagged, [] if accepted else [field])

    def test_akbc_shared_task_editions_keep_distinct_urls(self):
        base = "https://www.akbc.ws/2027/shared-task"
        self.assertEqual(canonical(base), base)
        self.assertEqual(canonical(base + "/?utm_source=search#dates"), base + "/")
        self.assertNotEqual(canonical(base), canonical(base + "/"))
        self.assertEqual(canonical("https://www.akbc.ws/2027/about/"),
                         "https://www.akbc.ws/2027/about")

    def test_public_program_ids_survive_search_parameters(self):
        start = korean_feeds.BOARDS["K-Startup"]
        biz = "https://www.bizinfo.go.kr/sii/siia/selectSIIA200Detail.do"
        for base, raw, normalized in (
            (start, "?pbancSn=1234&schM=view&schStr=AI", "?schM=view&pbancSn=1234"),
            (biz, "?keyword=AI&pblancId=PBLN_1234&cpage=1", "?pblancId=PBLN_1234"),
        ):
            self.assertEqual(canonical(base + raw), base + normalized)
            self.assertNotEqual(canonical(base + raw.replace("1234", "2345")), base + normalized)
            with self.assertRaises(ValueError):
                canonical(base + raw.replace("1234", "invalid"))

    def test_board_adapters_filter_hosts_recap_and_duplicate_links(self):
        cases = {
            "K-Startup": ("javascript:go_view(123);", "?schM=view&pbancSn=123"),
            "기업마당": ("/sii/siia/selectSIIA200Detail.do?keyword=AI&pblancId=PBLN_005", "?pblancId=PBLN_005"),
            "서울대 공과대학": ("/communication/notice/notice?md=v&bbsidx=101", "?bbsidx=101&md=v"),
            "서울대 창업지원단": ("/bbs/board.php?bo_table=sub5_1&wr_id=7", "?wr_id=7&bo_table=sub5_1"),
        }
        for name, (href, end) in cases.items():
            with self.subTest(source=name):
                html = (f'<a href="{href}">생성형 AI 경진대회 모집</a>' * 2
                        + '<a href="https://outside.org/post">AI 해커톤</a>'
                        + '<a href="javascript:go_view(222);">AI 공모전 결과 발표</a>'
                        + '<a href="javascript:go_view(223);">AI 세미나</a>')
                board = Page(html, korean_feeds.BOARDS[name])
                with patch.object(korea, "public_page", return_value=board):
                    results = list(korean_feeds.public_board(name, DAY))
                self.assertEqual(len(results), 1)
                self.assertTrue(results[0]["url"].endswith(end))
                self.assertNotIn(results[0]["url"], pipeline.listing_urls(CONFIG))

    def test_broken_search_uses_general_board_and_rejects_maintenance_page(self):
        name = "기업마당"
        base = korean_feeds.BOARDS[name]
        board = Page('<a href="/sii/siia/selectSIIA200Detail.do?pblancId=PBLN_987">AI 해커톤</a>', base)
        with patch.object(korea, "public_page", side_effect=[OSError(), board]):
            self.assertEqual(list(korean_feeds.public_board(name, DAY))[0]["discovery_url"], base)
        with patch.object(korea, "public_page", return_value=Page("서비스가 중단되었습니다.", base)):
            with self.assertRaises(ValueError):
                list(korean_feeds.public_board(name, DAY))

    def test_retired_feeds_do_not_schedule_direct_or_recovery_jobs(self):
        names = {name for name, _, _ in pipeline.source_jobs(CONFIG, DAY, False)}
        retired = {"서울대 ANCHOR", "계명대 창업지원단"}
        self.assertFalse(names & retired)
        self.assertTrue({"서울대 공과대학", "서울대 창업지원단", "HACK:ON 주최사 링크"} <= names)
        stale = {name: dict(pipeline.source_stats(), errors=["unavailable"]) for name in retired}
        with patch.object(social_search, "available", return_value=True), patch.object(social_search, "search") as search:
            pipeline.recover_discovery(stale, [], DAY)
            search.assert_not_called()
        self.assertEqual(pipeline.due_reviews([
            {"url": url, "review_after": DAY.isoformat()} for url in
            ("https://rise.snu.ac.kr/boards/notice", "https://kubic.kmu.ac.kr/notice")
        ], set(), {}, DAY, {}), [])

    def test_general_search_and_directory_ignore_retired_hosts(self):
        urls = ["https://rise.snu.ac.kr/boards/notice?bbsidx=1&md=v", "https://kubic.kmu.ac.kr/bbs/123",
                "https://www.snu.ac.kr/snunow/events?bbsidx=45&md=v"]
        title = "AI 해커톤 참가 모집"
        rows = [{"url": url, "title": title, "t": title, "until": "2026-12-30"} for url in urls]
        with patch.object(korean_feeds, "directory_rows", return_value=rows):
            self.assertEqual([row["url"] for row in korean_feeds.directory_links(DAY)], urls[2:])
        with patch.object(social_search, "search", return_value={"results": rows}) as search:
            self.assertEqual([row["url"] for row in korea.indexed("AI 해커톤", DAY)], urls[2:])
            self.assertIn("-site:rise.snu.ac.kr", search.call_args.args[0])
            self.assertIn("-site:kubic.kmu.ac.kr", search.call_args.args[0])

    def test_issue_omits_retired_failures_but_keeps_live_warnings(self):
        names = ["서울대 ANCHOR", "계명대 창업지원단", "X", "X · 로그인", "X · SearXNG", "Threads"]
        report = {"date": DAY.isoformat(), "failure_days": {n: {"count": 3} for n in names},
                  "sources": {n: {"errors": ["network_error"]} for n in names}}
        with (patch.object(operations, "read", side_effect=[report, []]),
              patch.dict(operations.os.environ, GITHUB_REPOSITORY="example/test", GITHUB_RUN_ID="123"),
              patch.object(operations, "gh", return_value="[]") as gh):
            operations.issue()
            body = gh.call_args.args[-1]
        self.assertIn("Threads", body)
        for name in names[:-1]:
            self.assertNotIn(name, body)


class SocialRecoveryTests(unittest.TestCase):
    def test_standalone_probe_is_not_counted_as_a_daily_comparison(self):
        report = {"date": DAY.isoformat(), "social_posts": social_search.PostProgress().counts(),
                  "sources": {"Threads · 로그인": {"session_status": "ok", "probe_run": "diagnostic"}}}
        with redirect_stdout(StringIO()) as output:
            operations.social_summary(report)
        self.assertNotIn("로그인 검색과 공개 검색 비교", output.getvalue())
        del report["sources"]["Threads · 로그인"]["probe_run"]
        with redirect_stdout(StringIO()) as output:
            operations.social_summary(report)
        self.assertIn("로그인 검색과 공개 검색 비교", output.getvalue())

    def test_confirmed_signed_search_covers_only_public_threads_failures(self):
        direct = {"errors": ["content_unavailable"], "fallback": {"route": "Threads · SearXNG", "found": 4}}
        signed = {"session_status": "ok", "successful_jobs": 1, "errors": []}
        report = {"date": DAY.isoformat(), "sources": {"Threads": direct, "Threads · 로그인": signed},
                  "failure_days": {"Threads": {"count": 10}}}
        waiting = {"awaiting_schedule": True, "review_after": "2026-12-20", "url": "https://example.org/pending"}
        previous = json.dumps([{"title": operations.TITLE, "author": {"is_bot": True}, "number": 1}])
        with (patch.dict(operations.os.environ, GITHUB_REPOSITORY="example/test", GITHUB_RUN_ID="123"),
              patch.object(operations, "gh", return_value=previous) as gh):
            for status in ("ok", "empty"):
                signed["session_status"] = status
                with patch.object(operations, "read", side_effect=[report, [waiting]]):
                    operations.issue()
                self.assertEqual(gh.call_args.args[:3], ("issue", "close", "1"))
            review = {"message": "날짜 확인", "url": "https://example.org/review"}
            with patch.object(operations, "read", side_effect=[report, [review, waiting]]):
                operations.issue()
            self.assertEqual(gh.call_args.args[:3], ("issue", "edit", "1"))
            self.assertIn("날짜 확인", gh.call_args.args[-1])
            self.assertNotIn("Threads", gh.call_args.args[-1])
        self.assertEqual(report["failure_days"]["Threads"]["count"], 10)

    def test_failed_or_missing_signed_search_never_masks_an_outage(self):
        sources = {"Threads": {"errors": ["network_error"]}}
        self.assertFalse(operations.signed_search_covered("Threads", sources))
        for status in ("not_configured", "login_required", "invalid_session", "rate_limited",
                       "paused", "access_denied", "unexpected_output", "network_error"):
            sources["Threads · 로그인"] = {"session_status": status, "successful_jobs": 1}
            self.assertFalse(operations.signed_search_covered("Threads", sources), status)
        signed = sources["Threads · 로그인"] = {"session_status": "ok", "successful_jobs": 0}
        self.assertFalse(operations.signed_search_covered("Threads", sources))
        signed.update(successful_jobs=1, errors=["timeout"])
        self.assertFalse(operations.signed_search_covered("Threads", sources))
        signed.update(errors=[])
        for name in ("Instagram", "Threads · SearXNG", "Threads · 로그인"):
            self.assertFalse(operations.signed_search_covered(name, sources))
        sources["Threads"]["detail_checks"] = 1
        self.assertFalse(operations.signed_search_covered("Threads", sources))

    def test_only_threads_and_instagram_are_scheduled_even_with_stale_x_failures(self):
        with (patch.object(social_search, "available", return_value=True),
              patch.dict(pipeline.os.environ, ENABLE_INSTALOADER="1")):
            jobs = pipeline.source_jobs(CONFIG, DAY, False)
        names = [name for name, _, _ in jobs]
        self.assertEqual(set(social_search.PLATFORMS), {"Threads", "Instagram"})
        self.assertEqual(names.count("Threads"), 2)
        self.assertEqual(names.count("Instagram"), len(CONFIG["instagram_accounts"]))
        for name in ("Threads", "Instagram"):
            self.assertEqual(names.count(social_search.indexed_name(name)), 2)
        self.assertFalse(any(name.partition(" · ")[0] == "X" for name in names))
        stale = {"X": dict(pipeline.source_stats(), errors=["rate_limited"], paused=True)}
        with patch.object(social_search, "available", return_value=True), patch.object(social_search, "search") as search:
            pipeline.recover_discovery(stale, [], DAY)
            search.assert_not_called()
        discovery = pipeline.discovery_jobs(CONFIG, Mock(key="available"), DAY, stale)
        self.assertEqual(len(discovery), CONFIG["discovery_daily_queries"])
        self.assertNotIn("announced on X", discovery[1][2])

    def test_x_links_never_enter_requests_or_consume_threads_link_slots(self):
        retired = ["https://X.com/org/status/9", "https://mobile.twitter.com./a/status/1",
                   "https://t.co/abcdef", "https://www.x.com/"]
        with patch("socket.getaddrinfo") as resolve:
            for link in retired:
                self.assertTrue(excluded_source(link))
                self.assertIsNone(social_search.platform_for(link))
                with self.assertRaisesRegex(ValueError, "excluded"):
                    public(link)
            resolve.assert_not_called()
        self.assertFalse(excluded_source("https://onoffmix.com/event/123"))
        post = "https://www.threads.com/@event/post/ABCD"
        link = "https://example.org/hackathon"
        rows = [{"url": post, "text": "AI hackathon", "urls": retired + [link]}]
        candidate, = sources.social_records("Threads", rows, "")
        self.assertEqual(candidate["social_links"], [link])
        with patch.object(social_search, "request") as fetch:
            self.assertEqual(list(social_search.official_links({"url": retired[0]})), [])
            fetch.assert_not_called()

    def test_web_discovery_rejects_excluded_citations_and_limits_social_search(self):
        client = OpenAI()
        urls = ["https://x.com/u/status/123", "https://twitter.com/u/status/123", "https://t.co/abc",
                "https://threads.net/@org/post/ABC", "https://www.instagram.com/p/ABC/", "https://example.org/ai"]
        response = [{"annotations": [{"type": "url_citation", "url": url} for url in urls]}]
        with patch.object(client, "authenticate", return_value=response) as call:
            general = list(client.discover("AI hackathon", day=DAY))
            self.assertEqual([lead["url"] for lead in general], urls[-1:])
            social = list(client.discover("AI hackathon", tuple(social_search.PLATFORMS), day=DAY))
            self.assertEqual([lead["url"] for lead in social], urls[3:5])
            domains = call.call_args.kwargs["tools"][0]["filters"]["allowed_domains"]
            self.assertEqual(set(domains), {"threads.com", "threads.net", "instagram.com"})

    def test_public_search_does_not_fetch_posts_during_platform_backoff(self):
        candidate = {"url": "https://threads.com/@user/post/123", "social_context": "City AI Hackathon registration open"}
        with patch.object(social_search, "request") as direct, patch.object(social_search, "available", return_value=True), \
                patch.object(social_search, "search", return_value={"results": [{"url": "https://example.org/city"}]}):
            links = list(social_search.official_links(candidate, allow_direct=False))
        direct.assert_not_called()
        self.assertTrue(links[0]["match_social_context"])

    def test_fallback_tries_second_language_when_first_has_only_recaps(self):
        pages = [{"results": [{"url": "https://threads.com/@org/post/1", "title": "AI 해커톤 수상자 발표"}]},
                 {"results": [{"url": "https://threads.com/@org/post/2", "title": "AI Hackathon apply now"}]}]
        with patch.object(social_search, "search", side_effect=pages):
            candidates = social_search.fallback_posts(DAY)
        progress = social_search.PostProgress()
        chosen = list(progress.select(candidates))
        self.assertEqual(progress.counts()["Threads"]["found"], 2)
        self.assertEqual([post["url"] for post in chosen], ["https://threads.com/@org/post/2"])

    def test_localized_index_requests_and_single_domain_fallback(self):
        with patch.object(social_search, "search", return_value={"results": []}) as search:
            social_search.fallback_posts(DAY)
            self.assertEqual([(call.args[0], call.kwargs["language"]) for call in search.call_args_list],
                             [("site:threads.com AI 해커톤", "ko-KR"), ("site:threads.com AI hackathon", "en-US")])
        self.assertEqual(social_search.query_language("AI ハッカソン"), "ja-JP")
        self.assertEqual(social_search.query_language("AI 黑客松"), "zh-CN")

    def test_query_failure_does_not_cancel_next_query(self):
        jobs = [j for j in pipeline.source_jobs(CONFIG, DAY, False) if j[0] == "Threads"]
        self.assertEqual(len(jobs), 2)
        stats = {}
        with patch.object(sources, "public_posts", side_effect=[sources.SocialError("network_error"), (1, [])]):
            pipeline.collect_direct(jobs, stats, [], DAY, {})
        self.assertEqual(stats["Threads"]["successful_jobs"], 1)
        self.assertEqual(stats["Threads"]["queries"][jobs[1][2]]["result"], "irrelevant")

    def test_threads_limit_respected_across_refreshes(self):
        limited = Mock(side_effect=sources.SocialError("rate_limited"))
        blocked = Mock()
        jobs = [("Threads", limited, "a"), ("Threads", blocked, "b")]
        first = {}
        pipeline.collect_direct(jobs, first, [], DAY, {"sources": {"Threads": {"limit_streak": 1}}})
        self.assertEqual(first["Threads"]["retry_on"], "2026-12-15")
        second = {}
        pipeline.collect_direct(jobs, second, [], DAY + timedelta(days=1), {"sources": first})
        self.assertTrue(second["Threads"]["paused"])
        limited.assert_called_once()
        blocked.assert_not_called()

    def test_threads_exit_codes_are_distinct_from_a_successful_empty_search(self):
        with patch("shutil.which", return_value="th"), patch("subprocess.run") as run:
            for status, expected in [(3, "content_unavailable"), (4, "login_required"), (5, "rate_limited"),
                                     (6, "network_error")]:
                run.return_value = subprocess.CompletedProcess([], status, stdout="", stderr="private text")
                with self.assertRaisesRegex(sources.SocialError, "^" + expected + "$"):
                    sources.public_posts("AI")
            run.return_value = subprocess.CompletedProcess([], 0, stdout="[]", stderr="")
            self.assertEqual(sources.public_posts("AI"), (0, []))

    def test_threads_search_rotates_both_languages_daily(self):
        queries = set()
        for i in range(6):
            jobs = pipeline.source_jobs(CONFIG, DAY + timedelta(days=i), False)
            terms = [q for name, _, q in jobs if name == "Threads"]
            self.assertEqual(len(terms), 2)
            self.assertRegex(terms[0], "[가-힣]")
            self.assertNotRegex(terms[1], "[가-힣]")
            queries.update(terms)
        self.assertEqual(len(queries), 12)

    def test_web_research_keeps_the_existing_korean_slot_without_retired_feeds(self):
        ai = Mock(key="available")
        stats = {name: dict(pipeline.source_stats(), errors=["unavailable"])
                 for name in ("서울대 ANCHOR", "계명대 창업지원단")}
        jobs = pipeline.discovery_jobs(CONFIG, ai, DAY, stats)
        self.assertEqual(len(jobs), 3)
        self.assertEqual(jobs[2][0], korea.OPENAI)
        for name in stats:
            self.assertNotIn(name, jobs[2][2])
        stats["Threads"] = dict(pipeline.source_stats(), errors=["content_unavailable"])
        jobs = pipeline.discovery_jobs(CONFIG, ai, DAY, stats)
        self.assertEqual(len(jobs), 3)
        self.assertIn("Threads", jobs[1][2])

    def test_social_funnel_uses_unique_posts_across_domains_and_links(self):
        progress = social_search.PostProgress()
        one = {"url": "https://threads.net/@user/post/xyz", "social_page": True, "social_context": "AI 해커톤"}
        duplicate = dict(one, url="https://www.threads.com/@user/post/xyz?share=1", social_links=["https://example.org"])
        recap = dict(one, url="https://threads.net/@user/post/abc", social_context="AI 해커톤 수상자 발표")
        selected = list(progress.select([one, duplicate, recap]))
        self.assertEqual(len(selected), 1)
        self.assertIn("social_links", selected[0])
        for stage in ["checked", "linked", "detailed", "detailed", "dated", "verified", "new"]:
            progress.mark(selected[0], stage)
        counts = progress.counts()["Threads"]
        self.assertEqual([counts[k] for k in ("found", "relevant", "detailed", "new")], [2, 1, 1, 1])
        self.assertNotIn("xyz", json.dumps(counts))

    def test_refresh_follows_direct_post_to_an_official_event(self):
        post = "https://threads.com/@example/post/818"
        url = "https://example.org/contest"
        social = list(sources.social_records("Threads", [{"url": post, "text": "AI hackathon " + url}], ""))
        self.assertEqual(len(social), 1)
        jobs = [("Threads", lambda: (1, social), "AI hackathon")]
        with (TemporaryDirectory() as tmp, patch.object(pipeline, "source_jobs", return_value=jobs),
              patch.object(pipeline, "discovery_jobs", return_value=[]), patch.object(pipeline, "today", return_value=DAY),
              patch.object(pipeline, "OpenAI") as client, redirect_stdout(StringIO())):
            ai = client.return_value
            ai.key, ai.model, ai.extraction_requests = "test", "test", 1
            ai.extract.return_value = ({"title": "AI Hackathon", "kind": "hackathon", "official_url": url,
                                        "application_deadline": "2026-12-27"}, [])
            root = Path(tmp) / "data"
            pipeline.work(root, Path(tmp) / "site")
            report = read(root / "report.json", {})
            self.assertEqual(report["detail_checks"], 1)
            self.assertEqual(report["social_posts"]["Threads"]["new"], 1)
            self.assertEqual(load_catalogue(root)["events"][0]["discovery_url"], post)

    def test_comparison_uses_disjoint_seven_day_windows(self):
        report = {"date": DAY.isoformat(), "social_posts": social_search.PostProgress().counts(),
                  "sources": {"Threads · SearXNG": {"found": 4, "new": 1}}}
        with TemporaryDirectory() as tmp, patch.object(operations, "REPORT", Path(tmp) / "report.json"):
            save(Path(tmp) / "reports" / "2026-12-07.json", {"sources": {"Threads · SearXNG": {"found": 1}}})
            save(Path(tmp) / "reports" / "2026-12-06.json", {"sources": {"Threads · SearXNG": {"found": 7}}})
            with redirect_stdout(StringIO()) as output:
                operations.social_summary(report)
        self.assertIn("2026-12-07 ~ 2026-12-13 | Threads | 2/7 | 5", output.getvalue())
        self.assertIn("2026-11-30 ~ 2026-12-06 | Threads | 1/7 | 7", output.getvalue())
