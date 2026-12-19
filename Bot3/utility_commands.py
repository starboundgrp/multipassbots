"""Utility slash commands for Bot3: /extract, /bgremove, and /studio."""

from __future__ import annotations

import asyncio
import html
import io
import ipaddress
import json
import logging
import os
import re
import socket
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

import discord
from discord import app_commands, ui
import requests


MAX_EXTRACT_BYTES = 2 * 1024 * 1024
MAX_BG_IMAGE_BYTES = 10 * 1024 * 1024
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")
STUDIO_URL = "https://starchives.cc/studio/"
EXTRACTOR_FALLBACK_URL = "https://starchives.cc/extractor"
STUDIO_FEATURES_FILE = Path(__file__).resolve().parent / "studio_features.json"

CLOUD_LINK_PATTERN = re.compile(
    r"https?://(?:www\.)?(?:mega\.nz|mega\.co\.nz|drive\.google\.com|docs\.google\.com)/[^\s\"'<>\\\)\]]+",
    re.IGNORECASE,
)


def _read_env_fallback(key_name: str) -> str:
    env_path = Path(__file__).resolve().parent / ".env"
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            if k.strip() == key_name:
                return v.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def _is_safe_public_url(url: str) -> bool:
    """Block non-HTTP(S) schemes and private/loopback/link-local hosts (SSRF guard)."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            return False
    return True


def _clean_extracted_url(url: str) -> str:
    cleaned = html.unescape(url).replace(r"\/", "/").strip()
    cleaned = cleaned.rstrip(".,;:)'\"]}>")
    return cleaned


def extract_cloud_links_from_text(text: str) -> list[dict]:
    """Extract unique Mega and Google Drive links from raw text or HTML."""
    normalized = html.unescape(text or "").replace(r"\/", "/")
    candidates: list[str] = []

    for match in CLOUD_LINK_PATTERN.findall(normalized):
        candidates.append(_clean_extracted_url(match))

    # Also unwrap common redirect parameters (e.g., l.instagram.com/?u=...)
    for enc_match in re.findall(r"[?&](?:u|url|target|redirect)=([^&\"'<>\\\s]+)", normalized, re.IGNORECASE):
        decoded = unquote(enc_match)
        for match in CLOUD_LINK_PATTERN.findall(decoded):
            candidates.append(_clean_extracted_url(match))

    seen: set[str] = set()
    results: list[dict] = []
    for url in candidates:
        if url in seen:
            continue
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if "mega.nz" in host or "mega.co.nz" in host:
            provider = "mega"
        elif "drive.google.com" in host or "docs.google.com" in host:
            provider = "google drive"
        else:
            continue
        # Handle Google Drive redirect URLs cleanly
        if parsed.path == "/url" and "q" in parse_qs(parsed.query):
            target = parse_qs(parsed.query)["q"][0]
            if CLOUD_LINK_PATTERN.match(target):
                url = _clean_extracted_url(target)
        if url in seen:
            continue
        seen.add(url)
        results.append({"provider": provider, "url": url})
    return results


def fetch_and_extract_links(source_input: str) -> tuple[list[dict], Optional[str]]:
    """Extract Mega/Google Drive links directly from input text or by fetching a public URL."""
    direct = extract_cloud_links_from_text(source_input)
    stripped = source_input.strip()
    if not stripped.startswith(("http://", "https://")):
        return direct, None

    first_url = stripped.split()[0]
    parsed = urlparse(first_url)
    host = (parsed.hostname or "").lower()
    # If the user pasted a direct Mega/Drive link itself, return it right away
    if any(d in host for d in ("mega.nz", "mega.co.nz", "drive.google.com", "docs.google.com")):
        return direct, None

    if not _is_safe_public_url(first_url):
        return direct, "that URL is not a valid public HTTP(S) address."

    try:
        resp = requests.get(
            first_url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (compatible; StarboundBot/1.0; +https://starchives.cc)"
                ),
                "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.8",
            },
            timeout=12,
            stream=True,
            allow_redirects=True,
        )
        if not _is_safe_public_url(resp.url):
            return direct, "redirect target is not a public HTTP(S) address."
        chunks = []
        total = 0
        for chunk in resp.iter_content(chunk_size=16384):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_EXTRACT_BYTES:
                break
            chunks.append(chunk)
        body = b"".join(chunks).decode(resp.encoding or "utf-8", errors="replace")
        if resp.status_code >= 400:
            return direct, f"could not fetch that page (HTTP {resp.status_code})."
        found = extract_cloud_links_from_text(body)
        seen = {item["url"] for item in direct}
        merged = list(direct)
        for item in found:
            if item["url"] not in seen:
                seen.add(item["url"])
                merged.append(item)
        return merged, None
    except requests.RequestException as error:
        return direct, f"could not fetch that page ({error})."


class ExtractResultsView(ui.LayoutView):
    """Components V2 card showing extracted Mega / Google Drive links with pagination."""

    def __init__(self, links: list[dict], source_label: str, page: int = 0, per_page: int = 5):
        super().__init__(timeout=600.0)
        self.links = links
        self.source_label = source_label
        self.per_page = per_page
        self.total_pages = max(1, (len(links) + per_page - 1) // per_page)
        self.page = max(0, min(page, self.total_pages - 1))

        start = self.page * per_page
        page_items = links[start : start + per_page]

        children: list[ui.Item] = [
            ui.TextDisplay(f"★ **extracted links ({len(links)})**\n-# source: {source_label[:120]}"),
            ui.Separator(),
        ]
        for idx, item in enumerate(page_items, start=start + 1):
            short_url = item["url"] if len(item["url"]) <= 90 else item["url"][:87] + "..."
            children.append(
                ui.Section(
                    ui.TextDisplay(f"**{idx}. {item['provider']}**\n⤷ `{short_url}`"),
                    accessory=ui.Button(
                        label="open link",
                        style=discord.ButtonStyle.link,
                        url=item["url"],
                    ),
                )
            )
            if idx < start + len(page_items):
                children.append(ui.Separator())

        if self.total_pages > 1:
            children.append(ui.Separator())
            prev_btn = ui.Button(
                label="previous",
                style=discord.ButtonStyle.secondary,
                disabled=self.page <= 0,
            )
            next_btn = ui.Button(
                label="next",
                style=discord.ButtonStyle.secondary,
                disabled=self.page >= self.total_pages - 1,
            )
            prev_btn.callback = self._prev
            next_btn.callback = self._next
            children.append(ui.ActionRow(prev_btn, next_btn))

        self.add_item(ui.Container(*children, accent_color=0x2B2D31))
        self.add_item(
            ui.Container(
                ui.TextDisplay(
                    f"-# page {self.page + 1}/{self.total_pages} • [web extractor]({EXTRACTOR_FALLBACK_URL})"
                ),
                accent_color=0x2B2D31,
            )
        )

    async def _prev(self, interaction: discord.Interaction):
        await interaction.response.edit_message(
            view=ExtractResultsView(self.links, self.source_label, self.page - 1, self.per_page)
        )
        self.stop()

    async def _next(self, interaction: discord.Interaction):
        await interaction.response.edit_message(
            view=ExtractResultsView(self.links, self.source_label, self.page + 1, self.per_page)
        )
        self.stop()


def remove_background_bytes(image_bytes: bytes) -> bytes:
    """Remove background using remove.bg API (if configured) or local rembg (if installed)."""
    removebg_key = (os.getenv("REMOVE_BG_API_KEY", "") or _read_env_fallback("REMOVE_BG_API_KEY")).strip()
    if removebg_key:
        resp = requests.post(
            "https://api.remove.bg/v1.0/removebg",
            headers={"X-Api-Key": removebg_key},
            files={"image_file": ("image.png", image_bytes)},
            data={"size": "auto"},
            timeout=30,
        )
        if resp.status_code == 200:
            return resp.content
        raise RuntimeError(f"remove.bg returned HTTP {resp.status_code}: {resp.text[:160]}")

    try:
        from rembg import remove  # type: ignore
    except ImportError:
        raise RuntimeError(
            "background removal isn't configured yet. add `REMOVE_BG_API_KEY` (free tier at https://www.remove.bg/api) "
            "to `Bot3/.env`, or install `rembg[cpu]` in `.venv`."
        )
    return remove(image_bytes)


def load_studio_features() -> list[dict]:
    """Load editable Starchives Studio features from Bot3/studio_features.json."""
    if not STUDIO_FEATURES_FILE.exists():
        return []
    try:
        raw = json.loads(STUDIO_FEATURES_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [item for item in raw if isinstance(item, dict) and item.get("name")]
        if isinstance(raw, dict) and isinstance(raw.get("features"), list):
            return [item for item in raw["features"] if isinstance(item, dict) and item.get("name")]
    except (OSError, json.JSONDecodeError):
        pass
    return []


class StudioFeaturesView(ui.LayoutView):
    """Components V2 card listing Starchives Studio features."""

    def __init__(self, features: list[dict]):
        super().__init__(timeout=600.0)
        children: list[ui.Item] = [
            ui.TextDisplay("★ **starchives studio features**"),
            ui.Separator(),
        ]
        if features:
            lines = []
            for feat in features[:30]:
                name = str(feat.get("name", "")).strip()
                desc = str(feat.get("description", "")).strip()
                if desc:
                    lines.append(f"• **{name}** — {desc}")
                else:
                    lines.append(f"• **{name}**")
            children.append(ui.TextDisplay("\n".join(lines)[:3800]))
        else:
            children.append(
                ui.TextDisplay(
                    "no features have been added to `Bot3/studio_features.json` yet.\n"
                    f"visit **[starchives.cc/studio]({STUDIO_URL})** directly to browse all studio features!"
                )
            )
        children.append(ui.Separator())
        children.append(
            ui.ActionRow(
                ui.Button(
                    label="open starchives studio",
                    style=discord.ButtonStyle.link,
                    url=STUDIO_URL,
                )
            )
        )
        self.add_item(ui.Container(*children, accent_color=0x2B2D31))


def register_utility_commands(client: discord.Client) -> None:
    """Register /extract, /bgremove, and /studio on Bot3's command tree."""

    @client.tree.command(
        name="extract",
        description="extract mega or google drive links from a page url or text.",
    )
    @app_commands.describe(source="a public link (e.g. carrd, linktree, post) or text containing links")
    async def extract_command(interaction: discord.Interaction, source: str):
        await interaction.response.defer()
        links, error = await asyncio.to_thread(fetch_and_extract_links, source)
        if not links:
            extra = f"\n\n({error})" if error else ""
            await interaction.followup.send(
                "i couldn't find any mega or google drive links there."
                f"{extra}\n\ntry the web extractor: {EXTRACTOR_FALLBACK_URL}",
                ephemeral=True,
            )
            return
        view = ExtractResultsView(links, source_label=source.strip())
        await interaction.followup.send(view=view)

    @client.tree.command(
        name="bgremove",
        description="remove the background from an attached photo.",
    )
    @app_commands.describe(image="the photo you want the background removed from")
    async def bgremove_command(interaction: discord.Interaction, image: discord.Attachment):
        filename = (image.filename or "").lower()
        content_type = (image.content_type or "").lower()
        if not (content_type.startswith("image/") or filename.endswith(IMAGE_EXTENSIONS)):
            await interaction.response.send_message(
                "please attach a valid image (`.png`, `.jpg`, `.jpeg`, or `.webp`).",
                ephemeral=True,
            )
            return
        if image.size and image.size > MAX_BG_IMAGE_BYTES:
            await interaction.response.send_message("that image is too large (max 10 MB).", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        try:
            raw_bytes = await image.read()
            result_bytes = await asyncio.to_thread(remove_background_bytes, raw_bytes)
            out_name = f"{Path(image.filename or 'image').stem}-nobg.png"
            await interaction.followup.send(
                content="background removed!",
                file=discord.File(io.BytesIO(result_bytes), filename=out_name),
            )
        except Exception as error:
            logging.exception("/bgremove failed")
            await interaction.followup.send(f"couldn't remove background: {error}", ephemeral=True)

    @client.tree.command(
        name="studio",
        description="list all starchives studio features from starchives.cc/studio/.",
    )
    async def studio_command(interaction: discord.Interaction):
        features = load_studio_features()
        await interaction.response.send_message(view=StudioFeaturesView(features))
