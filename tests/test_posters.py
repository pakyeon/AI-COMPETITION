import io
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from collect.network import Page
from collect.pipeline import save
from collect.posters import Candidate, inspect, previews, read_candidates, research, update
from collect.verify import validate


def image_file(format):
    file = io.BytesIO()
    image = Image.new("RGB", (720, 960), "#055ba1")
    image.save(file, format)
    return file.getvalue()


class PosterTests(unittest.TestCase):
    def test_main_image_and_relative_attachment(self):
        official = "https://contest.devpost.com/"
        page = Page("""
        <meta property="og:title" content="Test Hackathon">
        <meta property="og:image" content="/small.jpg">
        <script type="application/ld+json">
          {"@graph":[{"@type":"Event","image":{"contentUrl":"/poster.png?size=full"}}]}
        </script>
        <a href="/attachments?id=3">포스터 PDF</a>
        """, official)
        candidates = read_candidates(page, {"title": "Test Hackathon"})
        self.assertEqual(candidates[0].url, official + "poster.png?size=full")
        self.assertTrue(candidates[2].attachment)
        self.assertEqual(candidates[2].url, official + "attachments?id=3")

    def test_rejects_known_generic_images_and_comparison_source(self):
        page = Page("""
        <meta property="og:image" content="/og/pages/landing.png">
        <meta property="twitter:image" content="https://devevent.app/poster.png">
        <img src="/logo.png" alt="공식 포스터">
        """, "https://daker.ai/public/hackathons/test")
        self.assertEqual(read_candidates(page, {"title": "Test"}), [])

    def test_prefers_public_organizer_attachment_over_optimized_logo(self):
        official = "https://contest.example/"
        notice = "https://www.nipa.kr/home/2-1/17003"
        event = {"title": "Test Contest", "official_url": official, "discovery_url": notice}
        responses = [
            ('<img src="/_next/image?url=%2Fassets%2FLOGO-01.png" alt="Test Contest">', official),
            ('<h1>Test Contest</h1><a href="https://contest.example/">공식 사이트</a>'
             '<a href="/comm/file?id=1">대회 포스터.png</a>', notice),
        ]
        with patch("collect.posters.request", side_effect=responses):
            candidates, _ = inspect(event)
        self.assertEqual([(item.rank, item.url) for item in candidates],
                         [(0, "https://www.nipa.kr/comm/file?id=1")])

    def test_pdf_page_is_an_image_candidate(self):
        pdf = Candidate("https://contest.example/rules.pdf", "https://contest.example/", "포스터 PDF", 4, True)
        with patch("collect.posters.request", return_value=(image_file("PDF"), pdf.url)):
            result = previews([pdf])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][:2], (pdf, 1))
        self.assertTrue(result[0][2].startswith("data:image/jpeg;base64,"))

    def test_budget_and_permissions_are_enforced_across_runs(self):
        now = date(2026, 12, 6)
        titles = ["First Hackathon", "Second Hackathon"]
        events = [{"id": str(i), "title": title, "kind": "hackathon", "status": "open",
                   "official_url": f"https://contest.example/notice/{i}", "first_seen": now.isoformat(),
                   "last_verified": now.isoformat(), "application_deadline": "2026-12-14"}
                  for i, title in enumerate(titles)]
        ai = Mock(key="present", model="gpt-6-luna")
        ai.authenticate.return_value = [{"text": json.dumps({"choice": 1, "evidence": titles[0]})}]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state, site = root / "state", root / "site"
            catalogue = site / "events.json"
            manifest = site / "posters.json"
            save(catalogue, {"events": events, "updated_at": now.isoformat()})

            def fixture(url, *, binary=False, **kwargs):
                if binary:
                    return image_file("PNG"), url
                return '<meta property="og:image" content="/maybe.png">', url

            candidate = "https://contest.example/maybe.png"
            approval = {"url": candidate, "source": events[0]["official_url"],
                        "rights": "https://contest.example/reuse", "credit": "Organizer"}
            with patch("collect.posters.request", side_effect=fixture):
                first = update(state, site, current=now, ai=ai, approvals={}, budget=1)
                self.assertEqual(first["ai_calls"], 1)
                self.assertEqual(first["pending"], 1)
                self.assertEqual(json.loads(manifest.read_text()), {})
                second = update(state, site, current=now, ai=ai, approvals={"0": approval}, budget=1)
                self.assertEqual(second["published"], 1)
                self.assertEqual(ai.authenticate.call_count, 1)
                record = json.loads(manifest.read_text())["0"]
                self.assertTrue((site / record["file"]).is_file())
                validate(catalogue)
                third = update(state, site, current=now + timedelta(days=1), ai=ai, approvals={}, budget=1)
                self.assertEqual(third["published"], 0)
                self.assertFalse((site / record["file"]).exists())

    def test_research_requires_an_organizer_citation(self):
        ai = Mock()
        ai.authenticate.return_value = [{"annotations": [
            {"type": "url_citation", "url": "https://photos.example/poster"},
            {"type": "url_citation", "url": "https://contest.example/notice"},
        ]}]
        with patch("collect.posters.request") as request:
            self.assertIsNone(research(ai, {"official_url": "https://contest.example/notice", "title": "Test"}))
        request.assert_not_called()
        self.assertEqual(ai.authenticate.call_args.kwargs["max_tool_calls"], 1)


if __name__ == "__main__":
    unittest.main()
