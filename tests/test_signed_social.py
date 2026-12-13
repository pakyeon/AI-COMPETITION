import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import nullcontext, redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from collect import operations, pipeline, signed_social as signed, social_search, sources
from collect.storage import load_catalogue, read
from tools import connect_social

DAY = date(2026, 12, 13)
CONFIG = read(pipeline.ROOT / "config/sources.json", {})
URL = "https://example.org/ai-contest"
SECRET = "fake-secret-never-export"
X = "https://x.com/org/status/157"
THREAD = "https://www.threads.com/@org/post/ABC"
TEXT = "AI 해커톤 모집 nonpublic-body"


def state(platform="X", expires=-1):
    domain, names = ("x.com", ["auth_token", "ct0"]) if platform == "X" else ("threads.com", ["sessionid"])
    return json.dumps({"cookies": [{"name": name, "domain": "." + domain, "value": SECRET, "expires": expires}
                                   for name in names], "origins": []})


def result(url=X):
    return {"status": "ok", "rows": 10, "queries": 2, "posts": [{"url": url, "links": [URL]}]}


class SocialLoginTests(unittest.TestCase):
    def test_blank_popup_never_triggers_upload_and_allows_retry(self):
        browser = Mock()
        context = browser.new_context.return_value
        context.pages = [Mock(url="https://x.com/i/flow/login"), Mock(url="about:blank")]
        with (patch.object(connect_social, "open_browser", return_value=browser),
              patch.object(connect_social, "github") as gh,
              patch("builtins.input", side_effect=["YES", ""]) as prompt,
              redirect_stdout(io.StringIO()) as output):
            self.assertFalse(connect_social.connect(None, "X"))
            self.assertEqual(prompt.call_count, 2)
            self.assertIn("빈 창", output.getvalue())
            context.storage_state.assert_not_called()
            gh.assert_not_called()

    def test_popup_can_navigate_while_terminal_is_waiting(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("requires Playwright")
        path = signed.shutil.which("google-chrome") or signed.shutil.which("chromium")
        if not path:
            self.skipTest("requires Chromium")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=path)
            try:
                context = browser.new_context()
                context.route("**/*", lambda route: route.fulfill(
                    status=200, content_type="text/html", body="<title>Local test</title>"))
                page = context.new_page()
                page.goto("https://service.test/")
                arrived = Event()
                def check_destination(frame):
                    if urlsplit(frame.url).hostname == "provider.test":
                        arrived.set()

                context.on("page", lambda popup: popup.on("framenavigated", check_destination))
                page.evaluate("""() => {
                    const popup = window.open('about:blank');
                    setTimeout(() => popup.location = 'https://provider.test/?code=PRIVATE', 900);
                }""")

                def confirm(_prompt):
                    return "YES" if arrived.wait(5) else ""

                with (patch("builtins.input", side_effect=confirm),
                      patch.object(connect_social, "BLANK_SECONDS", 0),
                      redirect_stdout(io.StringIO()) as output):
                    self.assertTrue(connect_social.confirm_login(context, "X", "TEST"))
                self.assertEqual(output.getvalue().count("about:blank"), 1)
                self.assertNotIn("PRIVATE", output.getvalue())
                self.assertNotIn("provider.test", output.getvalue())
            finally:
                browser.close()

    def test_probe_process_writes_private_results_and_summary_removes_them(self):
        with TemporaryDirectory() as root:
            env = dict(os.environ, SOCIAL_RESULTS_DIR=root, CALENDAR_SESSION="")
            args = [sys.executable, "-m", "collect.signed_social"]
            for platform in ("X", "Threads"):
                subprocess.run([*args, platform, "--probe"], env=env, check=True)
                if os.name == "posix":
                    self.assertEqual((Path(root) / f"{platform}.json").stat().st_mode & 0o777, 0o600)
            output = subprocess.check_output([*args, "summary"], env=env, text=True)
            self.assertEqual(output.count("not_configured"), 2)
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_setup_only_uploads_after_consent_and_filters_unrelated_state(self):
        browser = Mock()
        context = browser.new_context.return_value
        context.pages = [Mock(url="https://www.threads.com/")]
        values = json.loads(state("Threads"))
        values["cookies"].append({"domain": ".instagram.com", "name": "sessionid", "value": "not-for-upload"})
        values["origins"].append({"origin": "https://www.threads.com"})
        context.storage_state.return_value = values
        with (patch.object(connect_social, "open_browser", return_value=browser),
              patch.object(connect_social, "github", return_value=True) as gh,
              patch("builtins.input", side_effect=["no", "YES"]), redirect_stdout(io.StringIO()) as out):
            self.assertFalse(connect_social.connect(None, "Threads"))
            context.storage_state.assert_not_called()
            gh.assert_not_called()
            self.assertTrue(connect_social.connect(None, "Threads"))
            self.assertEqual(json.loads(gh.call_args.kwargs["data"]), json.loads(state("Threads")))
            self.assertNotIn(SECRET, str(gh.call_args.args) + out.getvalue())
            self.assertEqual(browser.close.call_count, 2)

    def test_missing_expired_invalid_and_wrong_platform_do_not_start_search(self):
        with patch.object(signed, "x_client") as client:
            for raw, status in (("", "not_configured"), ("bad", "invalid_session"),
                                (state(expires=1), "login_required"), (state("Threads"), "login_required")):
                response = signed.run("X", raw, DAY, CONFIG, {})
                self.assertEqual(response["status"], status)
                self.assertNotIn(SECRET, json.dumps(response))
            client.assert_not_called()

    def test_rate_limit_stops_second_query_and_cooldown_survives_rerun(self):
        search = Mock(side_effect=sources.SocialError("rate_limited"))
        with patch.object(signed, "x_client", return_value=nullcontext(search)):
            first = signed.run("X", state(), DAY, CONFIG, {})
            self.assertEqual(first["retry_on"], "2026-12-14")
            prior = {"sources": {signed.name("X"): first}}
            self.assertEqual(signed.run("X", state(), DAY, CONFIG, prior)["status"], "paused")
            search.assert_called_once()
            again = signed.run("X", state(), DAY + timedelta(days=1), CONFIG, prior)
            self.assertEqual(again["retry_on"], "2026-12-16")

    def test_probes_are_bounded_and_do_not_export_text_or_credentials(self):
        search = Mock(return_value=[
            {"url": X + "?ref=foo", "text": TEXT, "urls": [URL]},
            {"url": X, "text": TEXT, "urls": [URL]},
            {"url": X + "8", "text": "AI 해커톤 수상자 발표", "urls": [URL]},
            {"url": X + "9", "text": "AI meetup", "urls": [URL]},
        ])
        with patch.object(signed, "x_client", return_value=nullcontext(search)):
            response = signed.run("X", state(), DAY, CONFIG, {}, probe=True)
            self.assertEqual(response["posts"], result()["posts"])
            self.assertEqual(response["queries"], 1)
            self.assertNotIn("nonpublic-body", str(response))
            self.assertNotIn(SECRET, str(response))
            search.side_effect = ValueError(SECRET)
            failure = signed.run("X", state(), DAY, CONFIG, {})
            self.assertNotIn(SECRET, str(failure))
            self.assertNotEqual(failure["status"], "ok")

    def test_link_handling_avoids_restricted_and_tokenized_targets(self):
        for url in ["http://example.org", "https://kubic.kmu.ac.kr/details", "https://devevent.app/posts",
                    "https://example.org/?access_token=123", "https://u:p@example.org/", "https://x.com/user"]:
            self.assertIsNone(signed.public_link(url))
        link = "https://l.threads.com/?u=https%3A%2F%2Fexample.org%2Fai-contest"
        posts = list(signed.leads("Threads", [{"url": THREAD, "text": TEXT, "urls": [link]}]))
        self.assertEqual(posts[0]["links"], [URL])

    def test_mixed_channels_are_deduplicated_and_counted_once(self):
        progress = social_search.PostProgress()
        direct = {"url": X, "social_page": True, "source": "X"}
        logged = {**direct, "source": signed.name("X"), "signed": True, "social_links": [URL]}
        selected = list(progress.select([direct, logged, dict(logged, url=X + "2"), dict(direct, url=X + "3")]))
        self.assertEqual(len(selected), 3)
        self.assertEqual(selected[0]["social_links"], [URL])
        for item in selected:
            progress.mark(item, "new")
        row = progress.counts()["X"]
        for key in ["signed_only", "public_only", "both"]:
            self.assertEqual((row[key], row[key + "_new"]), (1, 1))
        self.assertEqual(row["new"], 3)

    def test_worker_missing_does_not_stop_public_collection(self):
        with TemporaryDirectory() as root:
            stats, posts = signed.results(Path(root), "Threads")
            self.assertEqual(stats["errors"], ["unexpected_output"])
            self.assertEqual(posts, [])
        self.assertEqual(CONFIG["discovery_daily_queries"], 3)
        self.assertEqual(CONFIG["detail_daily_limit"], 16)
        for platform in signed.PLATFORMS:
            self.assertEqual(len(signed.queries(platform, CONFIG, DAY)), 2)

    def test_full_pipeline_only_publishes_verified_organizer_details(self):
        with (TemporaryDirectory() as tmp, patch.dict(os.environ, SOCIAL_RESULTS_DIR=tmp),
              patch.object(pipeline, "source_jobs", return_value=[]),
              patch.object(pipeline, "discovery_jobs", return_value=[]),
              patch.object(pipeline, "today", return_value=DAY),
              patch.object(pipeline, "OpenAI") as client, redirect_stdout(io.StringIO()) as log):
            root = Path(tmp)
            (root / "X.json").write_text(json.dumps(result()))
            (root / "Threads.json").write_text(json.dumps({**result(), "posts": [], "status": "login_required",
                                                           "queries": 0, "rows": 0}))
            ai = client.return_value
            ai.key, ai.model, ai.extraction_requests = "test", "test", 1
            ai.extract.return_value = ({"title": "AI hackathon", "kind": "hackathon", "official_url": URL,
                                        "application_deadline": "2026-12-29"}, [])
            pipeline.work(root / "data", root / "site")
            ai.extract.assert_called_once()
            self.assertEqual(ai.extract.call_args.args[0]["url"], URL)
            self.assertFalse((root / "X.json").exists())
            report = read(root / "data/report.json", {})
            self.assertEqual(report["social_posts"]["X"]["signed_only_new"], 1)
            self.assertEqual(report["sources"][signed.name("Threads")]["errors"], ["login_required"])
            event, = load_catalogue(root / "data")["events"]
            self.assertEqual(event["discovery_url"], URL)
            operations.social_summary(report)
            self.assertNotIn(X, log.getvalue() + str(event))
            self.assertNotIn(SECRET, log.getvalue() + str(event))

    def test_signed_and_public_keep_slots_on_busy_days(self):
        queue = [{"source": "DACON", "url": f"https://example.org/contest/{i}"} for i in range(20)]
        queue += [{"source": signed.name("X"), "url": X + "3", "social_page": True, "signed": True},
                  {"source": signed.name("X"), "url": X, "social_page": True, "signed": True, "social_links": [URL]},
                  {"source": social_search.indexed_name("X"), "url": X + "2", "social_page": True}]
        priority, _ = pipeline.prioritize_details(queue, {}, DAY)
        self.assertEqual({i["url"] for i in priority if i.get("social_page")}, {X, X + "2"})


class AdapterTests(unittest.TestCase):
    def test_twitter_library_builds_recent_search_without_browser_discovery(self):
        try:
            from twitter_cli.client import TwitterClient
            from twitter_cli.models import Author, Metrics, Tweet
        except ImportError:
            self.skipTest("requires the isolated social requirements")
        tweet = Tweet("157", TEXT, Author("1", "org", "org"), Metrics(), "", urls=[URL])
        with patch("twitter_cli.client.TwitterClient", spec=TwitterClient) as api:
            fetch = api.return_value.fetch_search
            fetch.return_value = [tweet]
            results = signed.run("X", state(), DAY, CONFIG, {})
            self.assertEqual(results["posts"], result()["posts"])
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(fetch.call_args.kwargs["product"], "Latest")
            self.assertIn("since:2026-12-06", fetch.call_args.args[0])
            self.assertIn("filter:links", fetch.call_args.args[0])

    def test_threads_search_with_browser_fixture(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("requires Playwright")
        browser_path = signed.shutil.which("google-chrome") or signed.shutil.which("chromium")
        if not browser_path:
            self.skipTest("requires Chromium")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=browser_path)
            try:
                page = browser.new_page()
                html = f"""<a href="/activity">Activity</a>
                    <article><a href="/@org/post/ABC"><time datetime="2026-12-13">today</time></a>
                    <span>{TEXT}</span><a href="{URL}">Enter</a></article>
                    <article><a href="/@org/post/DEF"><time datetime="2025-01-01">old</time></a>
                    <span>{TEXT}</span></article>"""
                page.route("**/*", lambda route: route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html))
                rows = signed.threads_page(page, "AI 해커톤", DAY)
                self.assertEqual(parse_qs(urlsplit(page.url).query)["q"], ["AI 해커톤"])
                self.assertEqual(list(signed.leads("Threads", rows)), result(THREAD)["posts"])
                html = '<a href="/login">Log in</a>'
                with self.assertRaisesRegex(sources.SocialError, "login_required"):
                    signed.threads_page(page, "AI", DAY)
            finally:
                browser.close()
