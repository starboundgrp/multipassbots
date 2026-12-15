import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

BOT3_DIR = Path(__file__).resolve().parent
if str(BOT3_DIR) not in sys.path:
    sys.path.insert(0, str(BOT3_DIR))

import font_finder  # noqa: E402


class FontFinderTests(unittest.TestCase):
    def test_parse_vision_font_response_json_and_fallback(self):
        raw_json = """```json
        {
          "detected_text": "STARBOUND",
          "matches": [
            {"name": "Cinzel", "style": "serif", "confidence": "high", "reason": "sharp serifs"},
            {"name": "Playfair Display", "style": "serif", "confidence": "medium", "reason": "high contrast"}
          ]
        }
        ```"""
        parsed = font_finder.parse_vision_font_response(raw_json)
        self.assertEqual(parsed["detected_text"], "STARBOUND")
        self.assertEqual(len(parsed["matches"]), 2)
        self.assertEqual(parsed["matches"][0]["name"], "Cinzel")

        fallback = font_finder.parse_vision_font_response("1. Helvetica\n2. Futura")
        self.assertEqual(len(fallback["matches"]), 2)
        self.assertEqual(fallback["matches"][0]["name"], "Helvetica")

    def test_identify_fonts_and_v2_view(self):
        class FakeResp:
            status_code = 200

            def json(self):
                return {
                    "choices": [{
                        "message": {
                            "content": '{"detected_text": "Hello", "matches": [{"name": "Lobster", "style": "script", "confidence": "high", "reason": "bold cursive"}]}'
                        }
                    }]
                }

        with patch("font_finder.requests.post", return_value=FakeResp()):
            parsed = font_finder.identify_fonts_from_image(b"fake-png-bytes", "image/png", api_key="test-key")
        self.assertEqual(parsed["matches"][0]["name"], "Lobster")

        async def run():
            view = font_finder.FontMatchView(parsed, requester_name="khloem")
            self.assertTrue(view.to_components())
            sections = [item for item in view.children[0].children if isinstance(item, font_finder.ui.Section)]
            self.assertEqual(len(sections), 1)
            self.assertEqual(sections[0].accessory.label, "view font")

        asyncio.run(run())

    def test_rate_limiter_cooldown_daily_and_global(self):
        from datetime import date
        limiter = font_finder.FontRateLimiter(cooldown_seconds=20.0, daily_limit=2, global_per_minute=3)
        today = date(2026, 12, 14)

        self.assertIsNone(limiter.check_and_record(1, now=100.0, today=today))
        # Cooldown blocks immediate retry
        self.assertIsNotNone(limiter.check_and_record(1, now=105.0, today=today))
        # Allowed after cooldown
        self.assertIsNone(limiter.check_and_record(1, now=125.0, today=today))
        # Daily limit blocks 3rd call even after cooldown
        self.assertIsNotNone(limiter.check_and_record(1, now=150.0, today=today))
        # Different user hits global limit (3 calls in <60s)
        self.assertIsNone(limiter.check_and_record(2, now=151.0, today=today))
        self.assertIsNotNone(limiter.check_and_record(3, now=152.0, today=today))
        # Owner bypasses cooldown/daily
        self.assertIsNone(limiter.check_and_record(99, is_owner=True, now=220.0, today=today))
        self.assertIsNone(limiter.check_and_record(99, is_owner=True, now=221.0, today=today))


if __name__ == "__main__":
    unittest.main()
