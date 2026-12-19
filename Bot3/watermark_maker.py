"""Animated watermark maker (/watermark) for Bot3 using Pillow + FFmpeg."""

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

BUILTIN_FONTS = {
    "sans": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "serif": "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "mono": "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
}

MOTION_PRESETS = {
    "arc": "Arc motion",
    "float": "Float",
    "fade": "Fade in / out",
    "pulse": "Zoom pulse",
    "slide": "Slide",
    "bounce": "Soft bounce",
    "wave": "Gentle wave",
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
    "clean_fade": {
        "label": "Clean Fade (Serif)",
        "motion": "fade",
        "glow": "none",
        "text_color": "#f4f4f5",
        "glow_color": "#ffffff",
        "font_style": "serif",
        "font_size": 72,
        "letter_spacing": 4,
        "bg_mode": "mp4_black",
    },
    "neon_pulse": {
        "label": "Neon Pulse (Strong glow)",
        "motion": "pulse",
        "glow": "strong",
        "text_color": "#ffffff",
        "glow_color": "#a855f7",
        "font_style": "sans",
        "font_size": 78,
        "letter_spacing": 8,
        "bg_mode": "mp4_black",
    },
    "minimal_float": {
        "label": "Minimal Float (Mono)",
        "motion": "float",
        "glow": "soft",
        "text_color": "#e5e7eb",
        "glow_color": "#e5e7eb",
        "font_style": "mono",
        "font_size": 64,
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


def _measure_tracked_text(draw: ImageDraw.ImageDraw, text: str, font, tracking: int) -> tuple[int, int]:
    if not text:
        return (0, 0)
    total_w = 0
    max_h = 0
    for idx, ch in enumerate(text):
        bbox = draw.textbbox((0, 0), ch, font=font)
        ch_w = bbox[2] - bbox[0]
        ch_h = bbox[3] - bbox[1]
        total_w += ch_w + (tracking if idx < len(text) - 1 else 0)
        if ch_h > max_h:
            max_h = ch_h
    return (total_w, max_h)


def _draw_tracked_text(
    draw: ImageDraw.ImageDraw,
    pos: tuple[float, float],
    text: str,
    font,
    fill: tuple[int, int, int, int],
    tracking: int,
) -> None:
    x, y = pos
    for idx, ch in enumerate(text):
        bbox = draw.textbbox((0, 0), ch, font=font)
        draw.text((x - bbox[0], y), ch, font=font, fill=fill)
        x += (bbox[2] - bbox[0]) + (tracking if idx < len(text) - 1 else 0)


def _render_text_sprite(config: WatermarkConfig) -> Image.Image:
    """Pre-render the glowing text sprite once for fast per-frame compositing."""
    text = (config.text or "starbound").strip()[:64] or "starbound"
    font = _load_font(config, config.font_size)
    tracking = max(0, min(int(config.letter_spacing), 40))

    temp = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    tdraw = ImageDraw.Draw(temp)
    text_w, text_h = _measure_tracked_text(tdraw, text, font, tracking)

    # Extra padding so Gaussian glow is never clipped
    pad = 64
    sprite_w = max(1, text_w + pad * 2)
    sprite_h = max(1, text_h + pad * 2)

    # Vertically anchor text using full string ascent/descent
    full_bbox = tdraw.textbbox((0, 0), text, font=font)
    draw_x = pad
    draw_y = pad - full_bbox[1]

    sprite = Image.new("RGBA", (sprite_w, sprite_h), (0, 0, 0, 0))
    text_rgb = _parse_hex_rgb(config.text_color, (255, 255, 255))
    glow_rgb = _parse_hex_rgb(config.glow_color, (255, 255, 255))

    if config.glow in ("soft", "strong"):
        glow_layer = Image.new("RGBA", (sprite_w, sprite_h), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(glow_layer)
        alpha = 200 if config.glow == "soft" else 255
        _draw_tracked_text(gdraw, (draw_x, draw_y), text, font, (*glow_rgb, alpha), tracking)
        blur_outer = 18 if config.glow == "soft" else 28
        blur_inner = 7 if config.glow == "soft" else 12
        outer = glow_layer.filter(ImageFilter.GaussianBlur(radius=blur_outer))
        inner = glow_layer.filter(ImageFilter.GaussianBlur(radius=blur_inner))
        sprite = Image.alpha_composite(sprite, outer)
        if config.glow == "strong":
            sprite = Image.alpha_composite(sprite, outer)
        sprite = Image.alpha_composite(sprite, inner)

    crisp = Image.new("RGBA", (sprite_w, sprite_h), (0, 0, 0, 0))
    cdraw = ImageDraw.Draw(crisp)
    _draw_tracked_text(cdraw, (draw_x, draw_y), text, font, (*text_rgb, 255), tracking)
    sprite = Image.alpha_composite(sprite, crisp)
    return sprite


def _compute_transform(motion: str, t: float) -> tuple[float, float, float, float]:
    """Return (dx, dy, scale, alpha) for normalized progress t in [0, 1]."""
    angle = t * 2.0 * math.pi
    if motion == "arc":
        # Smooth horizontal sweep along a gentle vertical arc with soft fade
        dx = math.sin(angle) * 140.0
        dy = -math.sin(t * math.pi) * 48.0 + 18.0
        scale = 0.96 + 0.08 * math.sin(t * math.pi)
        fade = min(1.0, t / 0.12) * min(1.0, (1.0 - t) / 0.12)
        return dx, dy, scale, fade
    if motion == "float":
        dx = math.sin(angle) * 28.0
        dy = math.cos(angle) * 22.0
        return dx, dy, 1.0, 1.0
    if motion == "fade":
        fade = math.sin(t * math.pi) ** 0.7
        return 0.0, 0.0, 0.98 + 0.04 * math.sin(t * math.pi), fade
    if motion == "pulse":
        scale = 0.92 + 0.16 * (0.5 - 0.5 * math.cos(angle))
        return 0.0, 0.0, scale, 1.0
    if motion == "slide":
        # Ease-in from left, hold center, ease-out right
        if t < 0.25:
            p = t / 0.25
            ease = 1.0 - (1.0 - p) ** 3
            return -280.0 * (1.0 - ease), 0.0, 1.0, p
        if t > 0.75:
            p = (t - 0.75) / 0.25
            ease = p ** 3
            return 280.0 * ease, 0.0, 1.0, 1.0 - p
        return 0.0, 0.0, 1.0, 1.0
    if motion == "bounce":
        dy = -abs(math.sin(angle * 1.5)) * 45.0 + 15.0
        return 0.0, dy, 1.0, 1.0
    if motion == "wave":
        dx = math.sin(angle) * 55.0
        dy = math.sin(angle * 2.0) * 20.0
        return dx, dy, 1.0, 1.0
    return 0.0, 0.0, 1.0, 1.0


def render_watermark_video(config: WatermarkConfig) -> tuple[bytes, str]:
    """Render an animated watermark clip and return (file_bytes, filename)."""
    bg_label, fmt, bg_rgba = BG_MODES.get(config.bg_mode, BG_MODES["mp4_black"])
    duration = max(2, min(int(config.length), 5))
    total_frames = duration * FPS
    sprite = _render_text_sprite(config)

    # Fit sprite cleanly if text is very wide
    max_w = WIDTH - 120
    if sprite.width > max_w:
        ratio = max_w / sprite.width
        sprite = sprite.resize(
            (max(1, int(sprite.width * ratio)), max(1, int(sprite.height * ratio))),
            Image.Resampling.LANCZOS,
        )

    frames_rgba: list[Image.Image] = []
    for i in range(total_frames):
        t = i / max(1, total_frames - 1)
        dx, dy, scale, alpha = _compute_transform(config.motion, t)

        frame_sprite = sprite
        if abs(scale - 1.0) > 0.005:
            sw = max(1, int(sprite.width * scale))
            sh = max(1, int(sprite.height * scale))
            frame_sprite = sprite.resize((sw, sh), Image.Resampling.LANCZOS)

        if alpha < 0.995:
            frame_sprite = frame_sprite.copy()
            a = frame_sprite.getchannel("A").point(lambda v: int(v * max(0.0, min(1.0, alpha))))
            frame_sprite.putalpha(a)

        canvas = Image.new("RGBA", (WIDTH, HEIGHT), bg_rgba)
        paste_x = int((WIDTH - frame_sprite.width) / 2 + dx)
        paste_y = int((HEIGHT - frame_sprite.height) / 2 + dy)
        canvas.alpha_composite(frame_sprite, (paste_x, paste_y))
        frames_rgba.append(canvas)

    safe_slug = "".join(c for c in config.text.lower() if c.isalnum() or c in "-_")[:24] or "watermark"

    if fmt == "gif":
        out = io.BytesIO()
        gif_frames = [f.convert("RGB") for f in frames_rgba[::2]]  # 15 fps for compact GIF
        gif_frames[0].save(
            out,
            format="GIF",
            save_all=True,
            append_images=gif_frames[1:],
            duration=int(1000 / (FPS / 2)),
            loop=0,
            optimize=True,
        )
        return out.getvalue(), f"{safe_slug}-{config.motion}.gif"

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

        return Path(out_path).read_bytes(), f"{safe_slug}-{config.motion}.{fmt}"


class WatermarkTextModal(ui.Modal, title="edit watermark text & style"):
    wm_text = ui.TextInput(label="watermark text", max_length=64)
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
            placeholder="choose motion style…",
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
                text=text.strip()[:64] or "starbound",
                custom_font_bytes=custom_font_bytes,
                custom_font_name=custom_font_name,
            )
            await interaction.followup.send(
                view=WatermarkEditorView(cfg, owner_id=interaction.user.id),
                ephemeral=True,
            )
            return

        cfg = WatermarkConfig(text=text.strip()[:64] or "starbound")
        await interaction.response.send_message(
            view=WatermarkEditorView(cfg, owner_id=interaction.user.id),
            ephemeral=True,
        )
