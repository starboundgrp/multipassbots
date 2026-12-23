import asyncio
import sys
import unittest
from pathlib import Path

BOT3_DIR = Path(__file__).resolve().parent
if str(BOT3_DIR) not in sys.path:
    sys.path.insert(0, str(BOT3_DIR))

import how2  # noqa: E402


class How2Tests(unittest.TestCase):
    def test_editing_app_choices(self):
        labels = [label for label, _ in how2.EDITING_APPS]
        self.assertEqual(
            labels,
            ["VideoStar", "After Effects", "Blurrr", "Alight Motion", "CapCut"],
        )

    def test_build_tutorial_query(self):
        self.assertEqual(
            how2._build_tutorial_query("smooth twixtor", "after effects"),
            "smooth twixtor after effects tutorial",
        )
        self.assertEqual(
            how2._build_tutorial_query("masking tutorial", None),
            "masking tutorial",
        )

    def test_search_tutorials_filters_and_interleaves(self):
        def fake_handler(query, resource_type):
            if "site:tiktok.com" in query:
                return [
                    {"title": "TT 1", "link": "https://www.tiktok.com/@user/video/1"},
                    {"title": "Bad", "link": "https://example.com/not-tiktok"},
                    {"title": "TT 2", "link": "https://www.tiktok.com/@user/video/2"},
                ]
            if "site:youtube.com" in query:
                return [
                    {"title": "YT 1", "link": "https://www.youtube.com/watch?v=abc"},
                    {"title": "YT 2", "link": "https://youtu.be/def"},
                ]
            return []

        results = how2.search_tutorials("shake", "capcut", [fake_handler])
        self.assertEqual([r["title"] for r in results], ["TT 1", "YT 1", "TT 2", "YT 2"])
        self.assertEqual([r["platform"] for r in results], ["tiktok", "youtube", "tiktok", "youtube"])

    def test_v2_views_render(self):
        async def run():
            sample = [
                {"title": f"Tut {i}", "snippet": "", "link": f"https://youtu.be/{i}", "platform": "youtube"}
                for i in range(4)
            ]
            v1 = how2.How2ResultsView(sample, "velocity", app_label="After Effects", current_page=1)
            self.assertEqual(v1.total_pages, 2)
            self.assertTrue(v1.to_components())
            controls = v1.children[0].children[-1].children
            self.assertTrue(controls[0].disabled)
            self.assertFalse(controls[1].disabled)

            fallback = how2.How2FallbackView("velocity", app_label="CapCut")
            self.assertTrue(fallback.to_components())

        asyncio.run(run())

    def test_billing_two_free_then_ten_star_points(self):
        import json
        import tempfile
        from datetime import date

        with tempfile.TemporaryDirectory() as tmp:
            usage_path = Path(tmp) / "how2_usage.json"
            points_path = Path(tmp) / "star_points.json"
            points_path.write_text(json.dumps({"42": 15}), encoding="utf-8")
            day = date(2026, 12, 23)

            async def run():
                ok1, note1 = await how2.authorize_how2_search(42, usage_path, points_path, day)
                self.assertTrue(ok1)
                self.assertIn("1/2", note1)

                ok2, note2 = await how2.authorize_how2_search(42, usage_path, points_path, day)
                self.assertTrue(ok2)
                self.assertIn("2/2", note2)

                # 3rd search costs 10 star points (15 -> 5)
                ok3, note3 = await how2.authorize_how2_search(42, usage_path, points_path, day)
                self.assertTrue(ok3)
                self.assertIn("10 star points", note3)
                self.assertIn("5", note3)

                # 4th search blocked (only 5 left, needs 10)
                ok4, note4 = await how2.authorize_how2_search(42, usage_path, points_path, day)
                self.assertFalse(ok4)
                self.assertIn("10 star points", note4)

            asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
