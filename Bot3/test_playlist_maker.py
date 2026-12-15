import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

BOT3_DIR = Path(__file__).resolve().parent
if str(BOT3_DIR) not in sys.path:
    sys.path.insert(0, str(BOT3_DIR))

import playlist_maker  # noqa: E402


class PlaylistMakerTests(unittest.TestCase):
    def test_store_panel_and_option_crud(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = playlist_maker.PlaylistMakerStore(Path(tmp) / "panels.json")
            panel = store.create_panel("My Playlists", title="starbound playlists", accent_color="#330AAB")
            self.assertEqual(panel["id"], "my-playlists")
            self.assertEqual(panel["accent_color"], "#330aab")

            opt = store.add_option(
                "my-playlists",
                label="Late Night Vibes",
                description="chill edits",
                response_title="late night vibes",
                response_body="spotify link here",
                button_label="open playlist",
                button_url="https://open.spotify.com/playlist/123",
            )
            self.assertIsNotNone(opt)
            self.assertEqual(opt["id"], "late-night-vibes")

            updated = store.update_option("my-playlists", opt["id"], emoji="🎵", response_color="#ff00aa")
            self.assertEqual(updated["emoji"], "🎵")
            self.assertEqual(updated["response_color"], "#ff00aa")

            panel_after = store.get_panel("my-playlists")
            text = playlist_maker.build_panel_container_text(panel_after)
            self.assertIn("## starbound playlists", text)
            self.assertIn("🎵 **Late Night Vibes** — chill edits", text)

            self.assertTrue(store.remove_option("my-playlists", opt["id"]))
            self.assertEqual(store.get_panel("my-playlists")["options"], [])
            self.assertTrue(store.delete_panel("my-playlists"))
            self.assertIsNone(store.get_panel("my-playlists"))

    def test_audio_submissions_and_pagination(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = playlist_maker.PlaylistMakerStore(Path(tmp) / "panels.json")
            store.create_panel("Playlists", title="playlists")
            opt = store.add_option("playlists", label="Chill", response_body="chill tracks")
            for idx in range(7):
                added = store.add_audio(
                    "playlists",
                    opt["id"],
                    title=f"Track {idx + 1}",
                    url=f"https://example.com/track-{idx + 1}.mp3",
                    added_by=123456,
                    notes="120 bpm",
                )
                self.assertIsNotNone(added)

            panel = store.get_panel("playlists")

            async def run():
                parsed = playlist_maker.parse_links_block(
                    "First | https://open.spotify.com/track/1\nhttps://youtu.be/abc",
                    added_by=99,
                )
                self.assertEqual(len(parsed), 2)
                self.assertEqual(parsed[0]["title"], "First")
                self.assertEqual(parsed[1]["title"], "youtu.be")

                v1 = playlist_maker.PlaylistResponseView(panel["options"], current_index=0, audio_page=0)
                self.assertEqual(v1.total_audio_pages, 3)
                sections_1 = [
                    item for item in v1.children[0].children
                    if isinstance(item, playlist_maker.ui.Section)
                ]
                self.assertEqual(len(sections_1), 3)
                self.assertIn("Track 1", sections_1[0].children[0].content)
                self.assertEqual(sections_1[0].accessory.url, "https://example.com/track-1.mp3")
                controls_1 = v1.children[0].children[-1].children
                self.assertTrue(controls_1[0].disabled)
                self.assertFalse(controls_1[1].disabled)

                v3 = playlist_maker.PlaylistResponseView(panel["options"], current_index=0, audio_page=2)
                sections_3 = [
                    item for item in v3.children[0].children
                    if isinstance(item, playlist_maker.ui.Section)
                ]
                self.assertEqual(len(sections_3), 1)
                self.assertIn("Track 7", sections_3[0].children[0].content)
                controls_3 = v3.children[0].children[-1].children
                self.assertFalse(controls_3[0].disabled)
                self.assertTrue(controls_3[1].disabled)

            asyncio.run(run())

    def test_v2_views_render(self):
        async def run():
            panel = {
                "id": "demo",
                "title": "demo panel",
                "description": "pick one",
                "footer": "footer",
                "accent_color": "#330aab",
                "image_url": "https://example.com/banner.png",
                "dropdown_placeholder": "choose…",
                "show_options": True,
                "options": [
                    {
                        "id": "opt-1",
                        "label": "Option 1",
                        "description": "desc",
                        "emoji": None,
                        "response_title": "Option 1",
                        "response_body": "here is the playlist",
                        "response_color": "#330aab",
                        "response_image_url": None,
                        "button_label": "open",
                        "button_url": "https://example.com/list",
                    }
                ],
            }
            panel_view = playlist_maker.PlaylistPanelView(panel)
            self.assertTrue(panel_view.is_persistent())
            self.assertTrue(panel_view.to_components())

            resp_options = [
                panel["options"][0],
                {
                    "id": "opt-2",
                    "label": "Option 2",
                    "description": "desc 2",
                    "emoji": None,
                    "response_title": "Option 2",
                    "response_body": "second playlist",
                    "response_color": "#330aab",
                    "response_image_url": None,
                    "button_label": None,
                    "button_url": None,
                },
            ]
            resp_view = playlist_maker.PlaylistResponseView(resp_options, current_index=0)
            self.assertTrue(resp_view.to_components())
            controls = resp_view.children[0].children[-1].children
            self.assertEqual([c.label for c in controls], ["previous", "next"])
            self.assertTrue(controls[0].disabled)
            self.assertFalse(controls[1].disabled)

            resp_view_2 = playlist_maker.PlaylistResponseView(resp_options, current_index=1)
            controls_2 = resp_view_2.children[0].children[-1].children
            self.assertFalse(controls_2[0].disabled)
            self.assertTrue(controls_2[1].disabled)

            builder_view = playlist_maker.PlaylistBuilderView()
            self.assertTrue(builder_view.to_components())

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
