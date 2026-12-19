import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

BOT3_DIR = Path(__file__).resolve().parent
if str(BOT3_DIR) not in sys.path:
    sys.path.insert(0, str(BOT3_DIR))

import utility_commands  # noqa: E402


class UtilityCommandsTests(unittest.TestCase):
    def test_extract_cloud_links_from_text_and_redirects(self):
        sample = (
            'Check <a href="https://mega.nz/folder/AbC123#key456">mega</a> '
            'and https://drive.google.com/file/d/XYZ789/view?usp=sharing '
            'and https://l.instagram.com/?u=https%3A%2F%2Fmega.nz%2Ffile%2FDef456%23k2&e=AT1 '
            'and escaped https:\\/\\/drive.google.com\\/drive\\/folders\\/12345'
        )
        links = utility_commands.extract_cloud_links_from_text(sample)
        urls = [item["url"] for item in links]
        self.assertIn("https://mega.nz/folder/AbC123#key456", urls)
        self.assertIn("https://drive.google.com/file/d/XYZ789/view?usp=sharing", urls)
        self.assertIn("https://mega.nz/file/Def456#k2", urls)
        self.assertIn("https://drive.google.com/drive/folders/12345", urls)
        self.assertEqual(len(urls), 4)

    def test_ssrf_guard_blocks_private_hosts(self):
        self.assertFalse(utility_commands._is_safe_public_url("http://localhost:8080/"))
        self.assertFalse(utility_commands._is_safe_public_url("http://127.0.0.1/"))
        self.assertFalse(utility_commands._is_safe_public_url("file:///etc/passwd"))

    def test_bgremove_uses_removebg_api_when_configured(self):
        class FakeResp:
            status_code = 200
            content = b"PNGDATA"

        with patch("utility_commands.requests.post", return_value=FakeResp()) as mock_post:
            with patch.dict("os.environ", {"REMOVE_BG_API_KEY": "test-key"}):
                out = utility_commands.remove_background_bytes(b"RAWIMG")
        self.assertEqual(out, b"PNGDATA")
        self.assertTrue(mock_post.called)

    def test_v2_views_render(self):
        async def run():
            ext_view = utility_commands.ExtractResultsView(
                [{"provider": "mega", "url": "https://mega.nz/folder/abc#xyz"}],
                source_label="test",
            )
            self.assertTrue(ext_view.to_components())

            studio_view = utility_commands.StudioFeaturesView(
                [{"name": "Link Extractor", "description": "Extract Mega/Drive links"}]
            )
            self.assertTrue(studio_view.to_components())

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
