"""Image-based font finder (?findfont) for Bot3 using OpenRouter Vision + font search."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
from typing import Any, Callable, Optional
from urllib.parse import quote_plus

import discord
from discord import ui
import requests


IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
MAX_IMAGE_BYTES = 10 * 1024 * 1024
GEMINI_FREE_MODELS = (
    "gemini-2.5-flash",
    "gemini-2.0-flash",
)
OPENROUTER_FREE_VISION_MODELS = (
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
)
_OPENROUTER_MODELS_CACHE: dict[str, Any] = {"expires": 0.0, "models": []}


def _truncate(value: Any, max_len: int, fallback: str = "") -> str:
    text = str(value or "").strip()
    if not text:
        return fallback
    return text if len(text) <= max_len else text[: max_len - 3].rstrip() + "..."


def _is_image_attachment(attachment: discord.Attachment) -> bool:
    content_type = (getattr(attachment, "content_type", None) or "").lower()
    filename = (getattr(attachment, "filename", None) or "").lower()
    return content_type.startswith("image/") or filename.endswith(IMAGE_EXTENSIONS)


def _guess_mime_type(attachment: discord.Attachment) -> str:
    content_type = (getattr(attachment, "content_type", None) or "").split(";")[0].strip().lower()
    if content_type.startswith("image/"):
        return content_type
    filename = (getattr(attachment, "filename", None) or "").lower()
    if filename.endswith(".png"):
        return "image/png"
    if filename.endswith(".webp"):
        return "image/webp"
    if filename.endswith(".gif"):
        return "image/gif"
    return "image/jpeg"


def parse_vision_font_response(raw_content: str) -> dict:
    """Parse JSON (or fallback text) returned by the vision model into structured font matches."""
    cleaned = str(raw_content or "").strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        brace_match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if brace_match:
            cleaned = brace_match.group(0)

    try:
        data = json.loads(cleaned)
        if isinstance(data, dict) and isinstance(data.get("matches"), list):
            matches = []
            for item in data["matches"][:5]:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                matches.append({
                    "name": _truncate(name, 100, "unknown font"),
                    "style": _truncate(item.get("style"), 80, "display / custom"),
                    "confidence": _truncate(item.get("confidence"), 40, ""),
                    "reason": _truncate(item.get("reason"), 160, ""),
                })
            if matches:
                return {
                    "detected_text": _truncate(data.get("detected_text"), 120, ""),
                    "matches": matches,
                }
    except (json.JSONDecodeError, TypeError, ValueError):
        pass

    lines = [line.strip(" -•*0123456789.") for line in str(raw_content or "").splitlines() if line.strip()]
    fallback_matches = [
        {"name": _truncate(line, 100, "font"), "style": "possible match", "confidence": "", "reason": ""}
        for line in lines[:5]
        if len(line) >= 2
    ]
    return {"detected_text": "", "matches": fallback_matches}


def _build_font_prompt(hint: str = "") -> str:
    hint_line = f"\nUser hint: {hint.strip()}" if hint and hint.strip() else ""
    return (
        "Identify the font(s) used in this image. Return ONLY valid JSON with this exact schema:\n"
        '{"detected_text": "text seen in image", "matches": ['
        '{"name": "Exact Font Name", "style": "e.g. serif / script / y2k display", '
        '"confidence": "high / medium / low", "reason": "short visual reason"}'
        "]}\n"
        "List up to 5 most likely font matches ordered from best to least likely. "
        "Prefer real, searchable font names (Google Fonts, DaFont, Adobe Fonts, commercial classics)."
        + hint_line
    )


def _identify_with_gemini(image_bytes: bytes, mime_type: str, prompt: str, gemini_key: str) -> tuple[Optional[dict], Optional[str]]:
    b64 = base64.b64encode(image_bytes).decode("ascii")
    last_error = None
    for model in GEMINI_FREE_MODELS:
        try:
            response = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": gemini_key},
                headers={"Content-Type": "application/json"},
                json={
                    "contents": [{
                        "parts": [
                            {"text": prompt},
                            {"inline_data": {"mime_type": mime_type, "data": b64}},
                        ]
                    }],
                    "generationConfig": {"temperature": 0.2, "maxOutputTokens": 500},
                },
                timeout=30,
            )
            if response.status_code != 200:
                last_error = f"{model}: HTTP {response.status_code}"
                continue
            payload = response.json()
            parts = payload.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            content = "\n".join(str(p.get("text") or "") for p in parts)
            parsed = parse_vision_font_response(content)
            if parsed["matches"]:
                return parsed, None
            last_error = f"{model}: empty matches"
        except Exception as error:
            last_error = f"{model}: {error}"
    return None, last_error


def _get_openrouter_free_vision_models() -> tuple[str, ...]:
    """Fetch currently active :free vision models from OpenRouter, with fallback."""
    import time
    now = time.monotonic()
    if _OPENROUTER_MODELS_CACHE["models"] and now < _OPENROUTER_MODELS_CACHE["expires"]:
        return tuple(_OPENROUTER_MODELS_CACHE["models"])
    try:
        resp = requests.get("https://openrouter.ai/api/v1/models", timeout=10)
        if resp.status_code == 200:
            live = [
                m["id"]
                for m in resp.json().get("data", [])
                if str(m.get("id", "")).endswith(":free")
                and "image" in (m.get("architecture", {}).get("input_modalities") or [])
            ]
            if live:
                # Prefer gemma / nemotron first when present
                preferred = [m for m in live if "gemma" in m or "nemotron" in m]
                ordered = preferred + [m for m in live if m not in preferred]
                _OPENROUTER_MODELS_CACHE["models"] = ordered
                _OPENROUTER_MODELS_CACHE["expires"] = now + 900.0
                return tuple(ordered)
    except Exception:
        pass
    return OPENROUTER_FREE_VISION_MODELS


def identify_fonts_from_image(
    image_bytes: bytes,
    mime_type: str = "image/png",
    hint: str = "",
    api_key: Optional[str] = None,
    gemini_api_key: Optional[str] = None,
) -> dict:
    """Identify possible font matches using free Gemini API or free OpenRouter vision models."""
    prompt = _build_font_prompt(hint)
    gemini_key = (gemini_api_key or os.getenv("GEMINI_API_KEY", "")).strip().strip('"').strip("'")
    or_key = (api_key or os.getenv("OR_API_KEY", "")).strip().strip('"').strip("'")

    if not gemini_key and not or_key:
        raise RuntimeError(
            "no free vision key configured. add a free `GEMINI_API_KEY` from Google AI Studio "
            "(https://aistudio.google.com/apikey) or `OR_API_KEY` to `Bot3/.env`."
        )

    last_error = None
    if gemini_key:
        parsed, err = _identify_with_gemini(image_bytes, mime_type, prompt, gemini_key)
        if parsed is not None:
            return parsed
        last_error = err

    if or_key:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        data_url = f"data:{mime_type};base64,{b64}"
        for model in _get_openrouter_free_vision_models():
            try:
                response = requests.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {or_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": prompt},
                                    {"type": "image_url", "image_url": {"url": data_url}},
                                ],
                            }
                        ],
                        "max_tokens": 500,
                        "temperature": 0.2,
                    },
                    timeout=30,
                )
                if response.status_code != 200:
                    last_error = f"{model}: HTTP {response.status_code}"
                    continue
                payload = response.json()
                content = (
                    payload.get("choices", [{}])[0]
                    .get("message", {})
                    .get("content", "")
                )
                parsed = parse_vision_font_response(content)
                if parsed["matches"]:
                    return parsed
                last_error = f"{model}: empty matches"
            except Exception as error:
                last_error = f"{model}: {error}"

    raise RuntimeError(f"couldn't identify font from image ({last_error or 'unknown error'}).")


def _fallback_font_search_url(font_name: str) -> str:
    return f"https://www.dafont.com/search.php?q={quote_plus(font_name)}"


class FontMatchView(ui.LayoutView):
    """Components V2 card displaying possible font matches with link buttons."""

    def __init__(self, parsed: dict, requester_name: str):
        super().__init__(timeout=600.0)
        detected_text = parsed.get("detected_text") or ""
        header = "★ **possible font matches**"
        if detected_text:
            header += f"\n-# detected text: `{detected_text}`"

        children: list[ui.Item] = [
            ui.TextDisplay(header),
            ui.Separator(),
        ]

        matches = parsed.get("matches") or []
        for idx, match in enumerate(matches[:5]):
            name = match["name"]
            style = match.get("style") or ""
            confidence = match.get("confidence") or ""
            reason = match.get("reason") or ""
            link = match.get("url") or _fallback_font_search_url(name)

            meta = " • ".join(part for part in (style, confidence) if part)
            body = f"**{name}**"
            if meta:
                body += f" ({meta})"
            if reason:
                body += f"\n⤷ {reason}"

            children.append(
                ui.Section(
                    ui.TextDisplay(body),
                    accessory=ui.Button(
                        label="view font",
                        style=discord.ButtonStyle.link,
                        url=link,
                    ),
                )
            )
            if idx < len(matches[:5]) - 1:
                children.append(ui.Separator())

        self.add_item(ui.Container(*children, accent_color=0x2B2D31))
        self.add_item(
            ui.Container(
                ui.TextDisplay(f"-# requested by {requester_name} • powered by ?findfont"),
                accent_color=0x2B2D31,
            )
        )


async def _find_image_attachment(message: discord.Message) -> Optional[discord.Attachment]:
    for att in message.attachments:
        if _is_image_attachment(att):
            return att
    if message.reference and message.reference.message_id:
        try:
            ref_msg = message.reference.resolved
            if not isinstance(ref_msg, discord.Message):
                ref_msg = await message.channel.fetch_message(message.reference.message_id)
            for att in ref_msg.attachments:
                if _is_image_attachment(att):
                    return att
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass
    return None


async def handle_findfont_message(
    message: discord.Message,
    font_search_fn: Optional[Callable[[str, str], Optional[list]]] = None,
) -> bool:
    """Handle `?findfont` prefix messages with an attached (or replied-to) image."""
    if message.author.bot:
        return False
    raw = (message.content or "").strip()
    if not re.match(r"^\?findfont(?:\s+|$)", raw, re.IGNORECASE):
        return False

    hint = re.sub(r"^\?findfont\s*", "", raw, count=1, flags=re.IGNORECASE).strip()
    attachment = await _find_image_attachment(message)
    if attachment is None:
        await message.reply(
            "attach a picture of the font with `?findfont` (or reply `?findfont` to a message with an image).",
            mention_author=False,
        )
        return True

    if attachment.size and attachment.size > MAX_IMAGE_BYTES:
        await message.reply("that image is too large (max 10 MB).", mention_author=False)
        return True

    status_msg = await message.reply("analyzing image for font matches…", mention_author=False)
    try:
        image_bytes = await attachment.read()
        mime_type = _guess_mime_type(attachment)
        parsed = await asyncio.to_thread(identify_fonts_from_image, image_bytes, mime_type, hint)

        if font_search_fn is not None and parsed.get("matches"):
            top_name = parsed["matches"][0]["name"]
            try:
                search_results = await asyncio.to_thread(font_search_fn, top_name, "font")
                if search_results and isinstance(search_results, list):
                    first_link = search_results[0].get("link")
                    if isinstance(first_link, str) and first_link.startswith(("https://", "http://")):
                        parsed["matches"][0]["url"] = first_link
            except Exception:
                pass

        view = FontMatchView(parsed, requester_name=message.author.display_name)
        await status_msg.edit(content=None, view=view)
    except Exception as error:
        logging.exception("?findfont failed")
        await status_msg.edit(content=f"couldn't identify that font: {error}")

    return True
