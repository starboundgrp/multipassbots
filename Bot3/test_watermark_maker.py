import asyncio
import sys
import unittest
from pathlib import Path

BOT3_DIR = Path(__file__).resolve().parent
if str(BOT3_DIR) not in sys.path:
    sys.path.insert(0, str(BOT3_DIR))

import watermark_maker  # noqa: E402


class WatermarkMakerTests(unittest.TestCase):
    def test_all_16_motion_styles_compute_states(self):
        expected = {
            "arc",
            "wave",
            "depth",
            "spiral",
            "bounce_scale",
            "flip",
            "jitter",
            "swing",
            "split_slide",
            "twist",
            "zoom",
            "drop",
            "fan",
            "staggered_rise",
            "fold",
            "scatter_gather",
        }
        self.assertEqual(set(watermark_maker.MOTION_PRESETS.keys()), expected)

        for motion in expected:
            for t_sec in (0.0, 0.25, 0.6, 2.0):
                dx, dy, sx, sy, rz, alpha = watermark_maker._compute_glyph_state(
                    motion, idx=2, total=9, t_sec=t_sec, duration=3.0
                )
                self.assertGreater(sx, 0.0)
                self.assertGreater(sy, 0.0)
                self.assertGreaterEqual(alpha, 0.0)
                self.assertLessEqual(alpha, 1.0)

    def test_render_mp4_and_gif(self):
        cfg_mp4 = watermark_maker.WatermarkConfig(
            text="starbound",
            motion="arc",
            length=2,
            glow="soft",
            bg_mode="mp4_black",
        )
        data_mp4, name_mp4 = watermark_maker.render_watermark_video(cfg_mp4)
        self.assertTrue(name_mp4.endswith(".mp4"))
        self.assertGreater(len(data_mp4), 5000)

        cfg_gif = watermark_maker.WatermarkConfig(
            text="starbound",
            motion="flip",
            length=2,
            glow="none",
            bg_mode="gif_dark",
        )
        data_gif, name_gif = watermark_maker.render_watermark_video(cfg_gif)
        self.assertTrue(name_gif.endswith(".gif"))
        self.assertGreater(len(data_gif), 2000)

    def test_editor_view_renders(self):
        async def run():
            cfg = watermark_maker.WatermarkConfig(text="starbound")
            view = watermark_maker.WatermarkEditorView(cfg, owner_id=12345)
            self.assertTrue(view.to_components())

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
