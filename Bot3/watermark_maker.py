"""Animated watermark maker (/watermark) for Bot3 using Pillow + FFmpeg.

Implements all 16 Starchives Studio per-letter motion styles with staggered
delays, ease-out follow-through wobble, pseudo-3D depth / Y-axis flip, and
continuous gentle sine drift after landing.
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands, ui
from PIL import Image, ImageDraw, ImageFilter, ImageFont


STUDIO_URL = "https://starchives.cc/studio/"
MAX_FONT_BYTES = 5 * 1024 * 1024
ALLOWED_FONT_EXTENSIONS = (".ttf", ".otf")

WIDTH = 960
HEIGHT = 540
FPS = 30
FOV = 620.0

BUILTIN_FONTS = {
    "sans": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "serif": "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "mono": "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
}

MOTION_PRESETS = {
    "arc": "Arc motion",
    "wave": "Wave motion",
    "depth": "Depth motion",
    "spiral": "Spiral motion",
    "bounce_scale": "Bounce and scale",
    "flip": "Flip motion",
    "jitter": "Jitter motion",
    "swing": "Swing motion",
    "split_slide": "Split slide",
    "twist": "Twist motion",
    "zoom": "Zoom motion",
    "drop": "Drop motion",
    "fan": "Fan motion",
    "staggered_rise": "Staggered rise",
    "fold": "Fold motion",
    "scatter_gather": "Scatter and gather",
}

GLOW_LEVELS = ("soft", "strong", "none")
LENGTH_OPTIONS = (2, 3, 4, 5)

BG_MODES = {
    "mp4_black": ("MP4 • Black (blend mode)", "mp4", (0, 0, 0, 255)),
    "mp4_dark": ("MP4 • Dark preview", "mp4", (15, 14, 20, 255)),
    "webm_alpha": ("WebM • Transparent", "webm", (0, 0, 0, 0)),
    "gif_dark": ("GIF • Dark preview", "gif", (15, 14, 20, 255)),
}

TEMPLATES = {
    "starbound_glow": {
        "label": "Starbound Glow (Arc)",
        "motion": "arc",
        "glow": "soft",
        "text_color": "#ffffff",
        "glow_color": "#ffffff",
        "font_style": "sans",
        "font_size": 76,
        "letter_spacing": 6,
        "bg_mode": "mp4_black",
    },
    "clean_wave": {
        "label": "Clean Wave (Serif)",
        "motion": "wave",
        "glow": "none",
        "text_color": "#f4f4f5",
        "glow_color": "#ffffff",
        "font_style": "serif",
        "font_size": 72,
        "letter_spacing": 4,
        "bg_mode": "mp4_black",
    },
    "neon_spiral": {
        "label": "Neon Spiral (Strong glow)",
        "motion": "spiral",
        "glow": "strong",
        "text_color": "#ffffff",
        "glow_color": "#a855f7",
        "font_style": "sans",
        "font_size": 76,
        "letter_spacing": 7,
        "bg_mode": "mp4_black",
    },
    "shutter_fold": {
        "label": "Shutter Fold (Mono)",
        "motion": "fold",
        "glow": "soft",
        "text_color": "#e5e7eb",
        "glow_color": "#e5e7eb",
        "font_style": "mono",
        "font_size": 66,
        "letter_spacing": 5,
        "bg_mode": "mp4_black",
    },
}


def _parse_hex_rgb(value: str, fallback: tuple[int, int, int] = (255, 255, 255)) -> tuple[int, int, int]:
    raw = str(value or "").strip().removeprefix("#")
    if len(raw) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in raw):
        return fallback
    return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))


def _normalize_hex(value: str, fallback: str = "#ffffff") -> str:
    raw = str(value or "").strip().removeprefix("#")
    if len(raw) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in raw):
        return fallback
    return f"#{raw.lower()}"


def _get_ffmpeg_exe() -> Optional[str]:
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


@dataclass
class WatermarkConfig:
    text: str = "starbound"
    motion: str = "arc"
    length: int = 3
    glow: str = "soft"
    text_color: str = "#ffffff"
    glow_color: str = "#ffffff"
    font_style: str = "sans"
    font_size: int = 76
    letter_spacing: int = 6
    bg_mode: str = "mp4_black"
    custom_font_bytes: Optional[bytes] = None
    custom_font_name: Optional[str] = None


@dataclass
class _GlyphSpec:
    char: str
    sprite: Image.Image
    rest_x: float  # center x on canvas
    rest_y: float  # center y on canvas
    index: int
    total: int


def _load_font(config: WatermarkConfig, font_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = max(16, min(int(font_size), 220))
    if config.custom_font_bytes:
        try:
            return ImageFont.truetype(io.BytesIO(config.custom_font_bytes), size=size)
        except OSError:
            pass
    font_path = BUILTIN_FONTS.get(config.font_style) or BUILTIN_FONTS["sans"]
    if os.path.exists(font_path):
        try:
            return ImageFont.truetype(font_path, size=size)
        except OSError:
            pass
    return ImageFont.load_default()


def _render_single_glyph_sprite(
    ch: str,
    font,
    text_rgb: tuple[int, int, int],
    glow_rgb: tuple[int, int, int],
    glow: str,
    ascent_top: int,
    line_height: int,
) -> tuple[Image.Image, int]:
    """Pre-render a single letter with optional glow. Returns (sprite, advance_width)."""
    temp = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    tdraw = ImageDraw.Draw(temp)
    bbox = tdraw.textbbox((0, 0), ch, font=font)
    ch_w = max(1, bbox[2] - bbox[0])
    advance = max(ch_w, int(round(tdraw.textlength(ch, font=font))))

    pad = 44 if glow != "none" else 12
    sprite_w = ch_w + pad * 2
    sprite_h = line_height + pad * 2
    draw_x = pad - bbox[0]
    draw_y = pad - ascent_top

    sprite = Image.new("RGBA", (sprite_w, sprite_h), (0, 0, 0, 0))
    if ch.strip():
        if glow in ("soft", "strong"):
            glow_layer = Image.new("RGBA", (sprite_w, sprite_h), (0, 0, 0, 0))
            gdraw = ImageDraw.Draw(glow_layer)
            alpha = 200 if glow == "soft" else 255
            gdraw.text((draw_x, draw_y), ch, font=font, fill=(*glow_rgb, alpha))
            blur_outer = 16 if glow == "soft" else 24
            blur_inner = 6 if glow == "soft" else 10
            outer = glow_layer.filter(ImageFilter.GaussianBlur(radius=blur_outer))
            inner = glow_layer.filter(ImageFilter.GaussianBlur(radius=blur_inner))
            sprite = Image.alpha_composite(sprite, outer)
            if glow == "strong":
                sprite = Image.alpha_composite(sprite, outer)
            sprite = Image.alpha_composite(sprite, inner)

        crisp = Image.new("RGBA", (sprite_w, sprite_h), (0, 0, 0, 0))
        cdraw = ImageDraw.Draw(crisp)
        cdraw.text((draw_x, draw_y), ch, font=font, fill=(*text_rgb, 255))
        sprite = Image.alpha_composite(sprite, crisp)

    return sprite, advance


def _build_glyphs(config: WatermarkConfig) -> list[_GlyphSpec]:
    text = (config.text or "starbound").strip()[:48] or "starbound"
    tracking = max(0, min(int(config.letter_spacing), 40))
    font = _load_font(config, config.font_size)

    # Auto-shrink font size if word is too wide for canvas
    temp = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    tdraw = ImageDraw.Draw(temp)
    full_bbox = tdraw.textbbox((0, 0), text, font=font)
    est_width = tdraw.textlength(text, font=font) + tracking * max(0, len(text) - 1)
    max_text_w = WIDTH - 140
    if est_width > max_text_w and est_width > 0:
        scaled_size = max(20, int(config.font_size * (max_text_w / est_width)))
        font = _load_font(config, scaled_size)
        full_bbox = tdraw.textbbox((0, 0), text, font=font)

    ascent_top = full_bbox[1]
    line_height = max(1, full_bbox[3] - full_bbox[1])
    text_rgb = _parse_hex_rgb(config.text_color, (255, 255, 255))
    glow_rgb = _parse_hex_rgb(config.glow_color, (255, 255, 255))

    rendered: list[tuple[str, Image.Image, int]] = []
    total_w = 0
    for idx, ch in enumerate(text):
        sprite, advance = _render_single_glyph_sprite(
            ch, font, text_rgb, glow_rgb, config.glow, ascent_top, line_height
        )
        rendered.append((ch, sprite, advance))
        total_w += advance + (tracking if idx < len(text) - 1 else 0)

    cursor_x = (WIDTH - total_w) / 2.0
    center_y = HEIGHT / 2.0
    glyphs: list[_GlyphSpec] = []
    n = len(rendered)
    for idx, (ch, sprite, advance) in enumerate(rendered):
        rest_x = cursor_x + advance / 2.0
        glyphs.append(
            _GlyphSpec(
                char=ch,
                sprite=sprite,
                rest_x=rest_x,
                rest_y=center_y,
                index=idx,
                total=n,
            )
        )
        cursor_x += advance + tracking
    return glyphs


def _pseudo_rand(seed: float) -> float:
    """Deterministic value in [-1, 1] for reproducible scatter/jitter."""
    val = math.sin(seed * 127.1 + 311.7) * 43758.5453
    return (val - math.floor(val)) * 2.0 - 1.0


def _ease_out_wobble(p: float) -> float:
    """Ease-out curve with a small follow-through wobble in [0, 1] -> ~[0, 1]."""
    if p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0
    eased = 1.0 - (1.0 - p) ** 3
    wobble = math.sin(p * math.pi * 2.5) * math.exp(-p * 5.2) * 0.14
    return eased + wobble


def _letter_offset_start(
    motion: str,
    idx: int,
    total: int,
) -> tuple[float, float, float, float, float, float]:
    """Return (ox, oy, oz, rot_z_deg, rot_y_deg, start_scale) for a letter."""
    norm = (idx - (total - 1) / 2.0) / max(1.0, (total - 1) / 2.0)  # [-1, 1]
    sign = -1.0 if idx % 2 == 0 else 1.0

    if motion == "arc":
        # Arc from far back in depth, spinning in (spread-out rotation), starting enlarged
        return (norm * 140.0, -145.0 - abs(norm) * 55.0, 520.0, norm * 165.0, 0.0, 1.55)
    if motion == "wave":
        # Rise from below on a wavy offset, left to right, alternating tilt, growing from small
        return (0.0, 140.0 + math.sin(idx * 0.85) * 48.0, 0.0, sign * 28.0, 0.0, 0.35)
    if motion == "depth":
        # Push forward from deep in z, slight sideways spread and tilt
        return (norm * 75.0, _pseudo_rand(idx + 3) * 20.0, 950.0, norm * 18.0, 0.0, 1.0)
    if motion == "spiral":
        # Rotate ~160 deg while spiraling in from a scattered spot at depth
        angle = idx * 1.1 + _pseudo_rand(idx + 11) * 0.6
        radius = 155.0 + abs(_pseudo_rand(idx + 5)) * 65.0
        return (
            math.cos(angle) * radius,
            math.sin(angle) * radius * 0.85,
            480.0,
            160.0 * sign,
            0.0,
            0.7,
        )
    if motion == "bounce_scale":
        # Drop from below at tiny scale, overshoot, and pop down into place
        return (0.0, 130.0, 0.0, 0.0, 0.0, 0.12)
    if motion == "flip":
        # Flip around the y-axis (~155 deg) in alternating directions
        return (0.0, 0.0, 120.0, 0.0, sign * 155.0, 0.88)
    if motion == "jitter":
        # Start scattered, then settle with fast, high-frequency jitter
        return (_pseudo_rand(idx * 3.1) * 140.0, _pseudo_rand(idx * 5.7) * 110.0, 0.0, _pseudo_rand(idx * 2.3) * 35.0, 0.0, 1.0)
    if motion == "split_slide":
        # Slide in from opposite sides (odd/even letters on opposite sides)
        return (sign * 260.0, 0.0, 0.0, sign * 10.0, 0.0, 1.0)
    if motion == "twist":
        # Slide vertically from alternating up/down offsets while rotating around y (~175 deg)
        return (0.0, sign * 150.0, 80.0, 0.0, sign * 175.0, 0.9)
    if motion == "zoom":
        # Start very large (280%) and far back, then zoom into place
        return (norm * 45.0, 0.0, 880.0, 0.0, 0.0, 2.8)
    if motion == "drop":
        # Fall from above on an orbit-shaped path, with rotation
        orbit_x = math.sin(norm * math.pi * 0.7) * 130.0
        return (orbit_x, -210.0 - abs(norm) * 40.0, 140.0, norm * 75.0, 0.0, 1.15)
    if motion == "fan":
        # Fan out horizontally from a spread arrangement, rotating in
        return (norm * 240.0, abs(norm) * 35.0, 0.0, norm * 42.0, 0.0, 0.92)
    if motion == "staggered_rise":
        # Rise from three different vertical heights (repeating every 3 letters)
        heights = (105.0, 185.0, 265.0)
        return (0.0, heights[idx % 3], 0.0, 0.0, 0.0, 0.9)
    if motion == "fold":
        # Rotate forward from the sides like shutters around the y-axis (~135 deg)
        side = -1.0 if idx < total / 2.0 else 1.0
        return (side * 30.0, 0.0, 60.0, 0.0, side * 135.0, 1.0)
    if motion == "scatter_gather":
        # Pulled in from scattered positions toward center, starting oversized
        return (
            _pseudo_rand(idx * 7.3) * 240.0,
            _pseudo_rand(idx * 4.1) * 165.0,
            180.0,
            _pseudo_rand(idx * 9.7) * 65.0,
            0.0,
            1.75,
        )
    # Fallback: Swing motion (pendulum-like rotation from above)
    return (norm * 35.0, -175.0, 0.0, sign * 48.0, 0.0, 1.0)


def _compute_glyph_state(
    motion: str,
    idx: int,
    total: int,
    t_sec: float,
    duration: float,
) -> tuple[float, float, float, float, float, float]:
    """Return (dx, dy, scale_x, scale_y, rot_z_deg, alpha) for a letter at time t_sec."""
    stagger = min(0.085, (duration * 0.32) / max(1, total))
    entry_dur = min(0.85, max(0.45, duration * 0.34))
    delay = idx * stagger
    raw_p = (t_sec - delay) / max(0.001, entry_dur)
    p = max(0.0, min(1.0, raw_p))
    rem = 1.0 - _ease_out_wobble(p)

    ox, oy, oz, rot_z0, rot_y0, s0 = _letter_offset_start(motion, idx, total)

    dx = ox * rem
    dy = oy * rem
    dz = oz * rem
    rot_z = rot_z0 * rem
    rot_y = rot_y0 * rem

    if motion == "bounce_scale":
        # Pronounced overshoot pop into place
        if p < 1.0:
            pop = 1.0 - (1.0 - p) ** 3 + math.sin(p * math.pi * 2.0) * math.exp(-p * 3.8) * 0.32
        else:
            pop = 1.0
        base_scale = s0 + (1.0 - s0) * pop
    else:
        base_scale = s0 + (1.0 - s0) * (1.0 - rem)

    if motion == "jitter" and p < 1.0:
        jitter_amp = (1.0 - p) ** 1.5
        dx += math.sin(t_sec * 62.0 + idx * 4.3) * 26.0 * jitter_amp
        dy += math.cos(t_sec * 57.0 + idx * 3.7) * 20.0 * jitter_amp
        rot_z += math.sin(t_sec * 71.0 + idx * 2.1) * 14.0 * jitter_amp

    if motion == "drop" and p < 1.0:
        # Orbit-shaped curve during descent
        dx += math.sin(p * math.pi) * (1.0 if idx % 2 == 0 else -1.0) * 42.0

    # Gentle continuous sine drift after landing (and subtle swaying on swing)
    drift_phase = t_sec * 2.6 + idx * 0.65
    drift_weight = min(1.0, max(0.0, p))
    dx += math.sin(drift_phase) * 3.5 * drift_weight
    dy += math.cos(drift_phase * 0.9) * 4.5 * drift_weight
    if motion == "swing" or motion not in MOTION_PRESETS:
        rot_z += math.sin(t_sec * 3.4 + idx * 0.5) * 9.0 * drift_weight
    else:
        rot_z += math.sin(drift_phase * 0.7) * 2.2 * drift_weight

    # Perspective z-depth factor
    persp = FOV / max(140.0, FOV + dz)
    scale_y = max(0.05, base_scale * persp)
    # Pseudo-3D Y-axis rotation foreshortening
    y_cos = abs(math.cos(math.radians(rot_y)))
    scale_x = max(0.04, scale_y * max(0.06, y_cos))

    alpha = min(1.0, max(0.0, raw_p / 0.25)) if raw_p < 0.25 else 1.0
    if motion == "zoom":
        alpha = min(1.0, max(0.0, raw_p / 0.35))
    return dx, dy, scale_x, scale_y, rot_z, alpha


def render_watermark_video(config: WatermarkConfig) -> tuple[bytes, str]:
    """Render an animated watermark clip and return (file_bytes, filename)."""
    _, fmt, bg_rgba = BG_MODES.get(config.bg_mode, BG_MODES["mp4_black"])
    duration = max(2, min(int(config.length), 5))
    total_frames = duration * FPS
    glyphs = _build_glyphs(config)
    motion = config.motion if config.motion in MOTION_PRESETS else "swing"

    frames_rgba: list[Image.Image] = []
    for i in range(total_frames):
        t_sec = i / FPS
        canvas = Image.new("RGBA", (WIDTH, HEIGHT), bg_rgba)

        for g in glyphs:
            if not g.char.strip():
                continue
            dx, dy, scale_x, scale_y, rot_z, alpha = _compute_glyph_state(
                motion, g.index, g.total, t_sec, float(duration)
            )
            if alpha <= 0.01:
                continue

            spr = g.sprite
            sw = max(1, int(round(spr.width * scale_x)))
            sh = max(1, int(round(spr.height * scale_y)))
            if sw != spr.width or sh != spr.height:
                spr = spr.resize((sw, sh), Image.Resampling.BILINEAR)

            if abs(rot_z) > 0.25:
                spr = spr.rotate(-rot_z, resample=Image.Resampling.BICUBIC, expand=True)

            if alpha < 0.99:
                spr = spr.copy()
                a = spr.getchannel("A").point(lambda v: int(v * alpha))
                spr.putalpha(a)

            paste_x = int(round(g.rest_x + dx - spr.width / 2.0))
            paste_y = int(round(g.rest_y + dy - spr.height / 2.0))
            if paste_x >= WIDTH or paste_y >= HEIGHT or paste_x + spr.width <= 0 or paste_y + spr.height <= 0:
                continue
            canvas.alpha_composite(spr, (paste_x, paste_y))

        frames_rgba.append(canvas)

    safe_slug = "".join(c for c in config.text.lower() if c.isalnum() or c in "-_")[:24] or "watermark"

    if fmt == "gif":
        out = io.BytesIO()
        gif_frames = [f.convert("RGB") for f in frames_rgba[::2]]
        gif_frames[0].save(
            out,
            format="GIF",
            save_all=True,
            append_images=gif_frames[1:],
            duration=int(1000 / (FPS / 2)),
            loop=0,
            optimize=True,
        )
        return out.getvalue(), f"{safe_slug}-{motion}.gif"

    ffmpeg = _get_ffmpeg_exe()
    if not ffmpeg:
        raise RuntimeError("ffmpeg is not installed on this server (install `imageio-ffmpeg` or `ffmpeg`).")

    with tempfile.TemporaryDirectory() as tmp:
        out_path = os.path.join(tmp, f"out.{fmt}")
        raw_path = os.path.join(tmp, "frames.rgba")
        with open(raw_path, "wb") as fh:
            for f in frames_rgba:
                fh.write(f.tobytes())

        if fmt == "webm":
            cmd = [
                ffmpeg,
                "-y",
                "-f", "rawvideo",
                "-pix_fmt", "rgba",
                "-s", f"{WIDTH}x{HEIGHT}",
                "-r", str(FPS),
                "-i", raw_path,
                "-c:v", "libvpx-vp9",
                "-pix_fmt", "yuva420p",
                "-b:v", "1M",
                "-auto-alt-ref", "0",
                out_path,
            ]
        else:
            cmd = [
                ffmpeg,
                "-y",
                "-f", "rawvideo",
                "-pix_fmt", "rgba",
                "-s", f"{WIDTH}x{HEIGHT}",
                "-r", str(FPS),
                "-i", raw_path,
                "-c:v", "libx264",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                "-crf", "20",
                out_path,
            ]

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0 or not os.path.exists(out_path):
            raise RuntimeError(f"ffmpeg render failed: {(proc.stderr or '')[-250:]}")

        return Path(out_path).read_bytes(), f"{safe_slug}-{motion}.{fmt}"


class WatermarkTextModal(ui.Modal, title="edit watermark text & style"):
    wm_text = ui.TextInput(label="watermark text", max_length=48)
    text_color = ui.TextInput(label="text color (hex)", max_length=7)
    glow_color = ui.TextInput(label="glow color (hex)", max_length=7)
    font_size = ui.TextInput(label="font size (24-160)", max_length=3)
    letter_spacing = ui.TextInput(label="letter spacing (0-30)", max_length=2)

    def __init__(self, editor: "WatermarkEditorView"):
        super().__init__()
        self.editor = editor
        cfg = editor.config
        self.wm_text.default = cfg.text
        self.text_color.default = cfg.text_color
        self.glow_color.default = cfg.glow_color
        self.font_size.default = str(cfg.font_size)
        self.letter_spacing.default = str(cfg.letter_spacing)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            new_size = max(24, min(160, int(self.font_size.value.strip())))
        except ValueError:
            new_size = self.editor.config.font_size
        try:
            new_spacing = max(0, min(30, int(self.letter_spacing.value.strip())))
        except ValueError:
            new_spacing = self.editor.config.letter_spacing

        new_cfg = replace(
            self.editor.config,
            text=self.wm_text.value.strip() or "starbound",
            text_color=_normalize_hex(self.text_color.value, self.editor.config.text_color),
            glow_color=_normalize_hex(self.glow_color.value, self.editor.config.glow_color),
            font_size=new_size,
            letter_spacing=new_spacing,
        )
        await interaction.response.edit_message(
            view=WatermarkEditorView(new_cfg, owner_id=self.editor.owner_id)
        )


class WatermarkEditorView(ui.LayoutView):
    """Interactive Components V2 watermark editor."""

    def __init__(self, config: WatermarkConfig, owner_id: int, status_note: Optional[str] = None):
        super().__init__(timeout=900.0)
        self.config = config
        self.owner_id = owner_id

        bg_label = BG_MODES.get(config.bg_mode, BG_MODES["mp4_black"])[0]
        motion_label = MOTION_PRESETS.get(config.motion, config.motion)
        font_label = config.custom_font_name or f"built-in ({config.font_style})"

        summary = (
            "## watermark editor\n"
            f"**text:** `{config.text}`\n"
            f"**motion:** {motion_label} • **length:** {config.length}s • **glow:** {config.glow}\n"
            f"**color:** `{config.text_color}` • **glow color:** `{config.glow_color}`\n"
            f"**font:** {font_label} ({config.font_size}px, spacing {config.letter_spacing})\n"
            f"**export:** {bg_label}"
        )
        if status_note:
            summary += f"\n\n-# {status_note}"

        motion_select = ui.Select(
            placeholder="choose motion style (16 presets)…",
            options=[
                discord.SelectOption(label=label, value=key, default=(key == config.motion))
                for key, label in MOTION_PRESETS.items()
            ],
        )
        motion_select.callback = self._on_motion

        bg_select = ui.Select(
            placeholder="choose export format…",
            options=[
                discord.SelectOption(label=info[0], value=key, default=(key == config.bg_mode))
                for key, info in BG_MODES.items()
            ],
        )
        bg_select.callback = self._on_bg

        template_select = ui.Select(
            placeholder="apply template…",
            options=[
                discord.SelectOption(label=tpl["label"], value=key)
                for key, tpl in TEMPLATES.items()
            ],
        )
        template_select.callback = self._on_template

        edit_btn = ui.Button(label="edit text & style", style=discord.ButtonStyle.secondary)
        len_btn = ui.Button(label=f"length: {config.length}s", style=discord.ButtonStyle.secondary)
        glow_btn = ui.Button(label=f"glow: {config.glow}", style=discord.ButtonStyle.secondary)
        render_btn = ui.Button(label="render & download", style=discord.ButtonStyle.success)
        web_btn = ui.Button(label="studio web", style=discord.ButtonStyle.link, url=STUDIO_URL)

        edit_btn.callback = self._on_edit
        len_btn.callback = self._on_cycle_length
        glow_btn.callback = self._on_cycle_glow
        render_btn.callback = self._on_render

        self.add_item(
            ui.Container(
                ui.TextDisplay(summary),
                ui.Separator(),
                ui.ActionRow(motion_select),
                ui.ActionRow(bg_select),
                ui.ActionRow(template_select),
                ui.ActionRow(edit_btn, len_btn, glow_btn, render_btn, web_btn),
                accent_color=0xF5C451,
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "run `/watermark` to open your own watermark editor!",
                ephemeral=True,
            )
            return False
        return True

    async def _on_motion(self, interaction: discord.Interaction):
        chosen = interaction.data["values"][0]
        await interaction.response.edit_message(
            view=WatermarkEditorView(replace(self.config, motion=chosen), self.owner_id)
        )

    async def _on_bg(self, interaction: discord.Interaction):
        chosen = interaction.data["values"][0]
        await interaction.response.edit_message(
            view=WatermarkEditorView(replace(self.config, bg_mode=chosen), self.owner_id)
        )

    async def _on_template(self, interaction: discord.Interaction):
        chosen = interaction.data["values"][0]
        tpl = TEMPLATES.get(chosen)
        if not tpl:
            return
        new_cfg = replace(
            self.config,
            motion=tpl["motion"],
            glow=tpl["glow"],
            text_color=tpl["text_color"],
            glow_color=tpl["glow_color"],
            font_style=tpl["font_style"],
            font_size=tpl["font_size"],
            letter_spacing=tpl["letter_spacing"],
            bg_mode=tpl["bg_mode"],
        )
        await interaction.response.edit_message(
            view=WatermarkEditorView(new_cfg, self.owner_id, status_note=f"applied template: {tpl['label']}")
        )

    async def _on_edit(self, interaction: discord.Interaction):
        await interaction.response.send_modal(WatermarkTextModal(self))

    async def _on_cycle_length(self, interaction: discord.Interaction):
        idx = LENGTH_OPTIONS.index(self.config.length) if self.config.length in LENGTH_OPTIONS else 1
        new_len = LENGTH_OPTIONS[(idx + 1) % len(LENGTH_OPTIONS)]
        await interaction.response.edit_message(
            view=WatermarkEditorView(replace(self.config, length=new_len), self.owner_id)
        )

    async def _on_cycle_glow(self, interaction: discord.Interaction):
        idx = GLOW_LEVELS.index(self.config.glow) if self.config.glow in GLOW_LEVELS else 0
        new_glow = GLOW_LEVELS[(idx + 1) % len(GLOW_LEVELS)]
        await interaction.response.edit_message(
            view=WatermarkEditorView(replace(self.config, glow=new_glow), self.owner_id)
        )

    async def _on_render(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            data, filename = await asyncio.to_thread(render_watermark_video, self.config)
            await interaction.followup.send(
                content=f"rendered **{self.config.text}** (`{MOTION_PRESETS.get(self.config.motion, self.config.motion)}`, {self.config.length}s)!",
                file=discord.File(io.BytesIO(data), filename=filename),
                ephemeral=True,
            )
        except Exception as error:
            logging.exception("watermark render failed")
            await interaction.followup.send(f"couldn't render watermark: {error}", ephemeral=True)


def register_watermark_commands(client: discord.Client) -> None:
    """Register /watermark on Bot3's command tree."""

    @client.tree.command(
        name="watermark",
        description="create an animated watermark video (mp4, transparent webm, or gif).",
    )
    @app_commands.describe(
        text="your watermark text (default: starbound)",
        font="optional custom .ttf or .otf font file (max 5 MB)",
    )
    async def watermark_command(
        interaction: discord.Interaction,
        text: str = "starbound",
        font: Optional[discord.Attachment] = None,
    ):
        custom_font_bytes = None
        custom_font_name = None
        if font is not None:
            fname = (font.filename or "").lower()
            if not fname.endswith(ALLOWED_FONT_EXTENSIONS):
                await interaction.response.send_message(
                    "please upload a `.ttf` or `.otf` font file.",
                    ephemeral=True,
                )
                return
            if font.size and font.size > MAX_FONT_BYTES:
                await interaction.response.send_message(
                    "that font file is too large (max 5 MB).",
                    ephemeral=True,
                )
                return
            await interaction.response.defer(ephemeral=True)
            custom_font_bytes = await font.read()
            custom_font_name = font.filename
            cfg = WatermarkConfig(
                text=text.strip()[:48] or "starbound",
                custom_font_bytes=custom_font_bytes,
                custom_font_name=custom_font_name,
            )
            await interaction.followup.send(
                view=WatermarkEditorView(cfg, owner_id=interaction.user.id),
                ephemeral=True,
            )
            return

        cfg = WatermarkConfig(text=text.strip()[:48] or "starbound")
        await interaction.response.send_message(
            view=WatermarkEditorView(cfg, owner_id=interaction.user.id),
            ephemeral=True,
        )
