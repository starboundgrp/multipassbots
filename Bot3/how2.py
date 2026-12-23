"""Tutorial search command (/how2) for Bot3 searching TikTok and YouTube."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import math
import os
from pathlib import Path
from typing import Callable, Iterable, Optional
from urllib.parse import quote_plus, urlparse
from zoneinfo import ZoneInfo

import discord
from discord import app_commands, ui
import requests

from search_usage_store import get_daily_search_count, record_search
from star_points_store import refund_points, reserve_points


HOW2_FREE_SEARCHES_PER_DAY = 2
HOW2_STAR_POINT_COST = 10
HOW2_BILLING_LOCK = asyncio.Lock()
DEFAULT_HOW2_USAGE_PATH = Path(__file__).resolve().parent / "how2_usage.json"


EDITING_APPS = (
    ("VideoStar", "videostar"),
    ("After Effects", "after effects"),
    ("Blurrr", "blurrr"),
    ("Alight Motion", "alight motion"),
    ("CapCut", "capcut"),
)

TUTORIAL_SCOPES = (
    ("tiktok", ("tiktok.com",)),
    ("youtube", ("youtube.com", "youtu.be")),
)


def _truncate(value: object, max_len: int, fallback: str = "") -> str:
    text = " ".join(str(value or "").split())
    if not text:
        return fallback
    return text if len(text) <= max_len else text[: max_len - 3].rstrip() + "..."


def _matches_domain(url: str, domains: tuple[str, ...]) -> bool:
    try:
        parsed = urlparse(url or "")
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    return any(host == d or host.endswith(f".{d}") for d in domains)


def _build_tutorial_query(query: str, app_name: Optional[str] = None) -> str:
    cleaned = " ".join((query or "").split())
    parts = [cleaned]
    if app_name and app_name.lower() not in cleaned.lower():
        parts.append(app_name)
    if "tutorial" not in cleaned.lower() and "how to" not in cleaned.lower():
        parts.append("tutorial")
    return " ".join(p for p in parts if p)


def _site_clause(domains: tuple[str, ...]) -> str:
    if len(domains) == 1:
        return f"site:{domains[0]}"
    return "(" + " OR ".join(f"site:{d}" for d in domains) + ")"


def _read_env_key(*names: str) -> str:
    for name in names:
        val = (os.getenv(name) or "").strip().strip('"').strip("'")
        if val:
            return val.split(",")[0].strip()
    env_path = Path(__file__).resolve().parent / ".env"
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            if k.strip() in names:
                cleaned = v.strip().strip('"').strip("'")
                if cleaned:
                    return cleaned.split(",")[0].strip()
    except OSError:
        pass
    return ""


def _search_serper_raw(query: str, _resource_type: Optional[str] = None) -> Optional[list]:
    key = _read_env_key("SERPER_API_KEY", "SERPER_API_KEYS")
    if not key:
        return None
    try:
        resp = requests.post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": key, "Content-Type": "application/json"},
            json={"q": query, "num": 10},
            timeout=12,
        )
        if resp.status_code != 200:
            return None
        return [
            {
                "title": item.get("title", ""),
                "snippet": item.get("snippet", ""),
                "link": item.get("link", ""),
            }
            for item in (resp.json().get("organic") or [])
        ]
    except Exception:
        return None


def _search_tavily_raw(query: str, _resource_type: Optional[str] = None) -> Optional[list]:
    key = _read_env_key("TAVILY_API_KEY", "TAVILY_API_KEYS")
    if not key:
        return None
    try:
        resp = requests.post(
            "https://api.tavily.com/search",
            headers={"Content-Type": "application/json"},
            json={"api_key": key, "query": query, "max_results": 10},
            timeout=12,
        )
        if resp.status_code != 200:
            return None
        return [
            {
                "title": item.get("title", ""),
                "snippet": item.get("content", ""),
                "link": item.get("url", ""),
            }
            for item in (resp.json().get("results") or [])
        ]
    except Exception:
        return None


def _search_exa_raw(query: str, _resource_type: Optional[str] = None) -> Optional[list]:
    key = _read_env_key("EXA_API_KEY", "EXA_API_KEYS")
    if not key:
        return None
    try:
        domains = ["tiktok.com"] if "tiktok.com" in query else ["youtube.com", "youtu.be"]
        clean_q = query.replace("site:tiktok.com", "").replace("(site:youtube.com OR site:youtu.be)", "").strip()
        resp = requests.post(
            "https://api.exa.ai/search",
            headers={"x-api-key": key, "Content-Type": "application/json"},
            json={"query": clean_q, "numResults": 10, "includeDomains": domains},
            timeout=12,
        )
        if resp.status_code != 200:
            return None
        return [
            {
                "title": item.get("title", ""),
                "snippet": item.get("text", ""),
                "link": item.get("url", ""),
            }
            for item in (resp.json().get("results") or [])
        ]
    except Exception:
        return None


DEFAULT_TUTORIAL_HANDLERS = (_search_serper_raw, _search_tavily_raw, _search_exa_raw)


def search_tutorials(
    query: str,
    app_name: Optional[str],
    provider_handlers: Optional[Iterable[Callable[[str, Optional[str]], Optional[list]]]] = None,
) -> list[dict]:
    """Search TikTok and YouTube for tutorials and interleave results from both."""
    base_query = _build_tutorial_query(query, app_name)
    handlers = list(provider_handlers) if provider_handlers is not None else list(DEFAULT_TUTORIAL_HANDLERS)
    buckets: dict[str, list[dict]] = {"tiktok": [], "youtube": []}
    seen_links: set[str] = set()

    for platform, domains in TUTORIAL_SCOPES:
        scoped_query = f"{base_query} {_site_clause(domains)}"
        for handler in handlers:
            try:
                raw_results = handler(scoped_query, "tutorial")
            except Exception:
                continue
            if not raw_results:
                continue
            matched = []
            for item in raw_results:
                link = str(item.get("link") or "").strip()
                if not link or link in seen_links or not _matches_domain(link, domains):
                    continue
                seen_links.add(link)
                raw_title = (
                    item.get("title")
                    or item.get("snippet")
                    or f"{platform} tutorial"
                )
                title = _truncate(raw_title, 180, f"{platform} tutorial")
                snippet = _truncate(item.get("snippet"), 110, "")
                matched.append({
                    "title": title,
                    "snippet": snippet,
                    "link": link,
                    "platform": platform,
                })
            if matched:
                buckets[platform].extend(matched[:9])
                break

    # Interleave TikTok and YouTube so page 1 shows both platforms
    combined: list[dict] = []
    max_len = max(len(buckets["tiktok"]), len(buckets["youtube"]))
    for i in range(max_len):
        if i < len(buckets["tiktok"]):
            combined.append(buckets["tiktok"][i])
        if i < len(buckets["youtube"]):
            combined.append(buckets["youtube"][i])
    return combined


class How2ResultsView(ui.LayoutView):
    """Components V2 paginated card for /how2 TikTok & YouTube tutorials."""

    def __init__(
        self,
        results: list[dict],
        query: str,
        app_label: Optional[str] = None,
        current_page: int = 1,
        results_per_page: int = 3,
        billing_note: Optional[str] = None,
    ):
        super().__init__(timeout=900.0)
        self.results = results
        self.query = query
        self.app_label = app_label
        self.results_per_page = results_per_page
        self.billing_note = billing_note
        self.total_pages = max(1, math.ceil(len(results) / results_per_page))
        self.current_page = max(1, min(current_page, self.total_pages))

        start = (self.current_page - 1) * results_per_page
        page_items = results[start : start + results_per_page]

        header = f"★ **how2: {_truncate(query, 120, query)}**"
        if app_label:
            header += f" • *{app_label}*"

        children: list[ui.Item] = [
            ui.TextDisplay(header),
            ui.Separator(),
        ]
        for idx, item in enumerate(page_items):
            link = item["link"]
            body = f"**{item['title']}**\n⤷ {item['platform']}"
            children.append(
                ui.Section(
                    ui.TextDisplay(body),
                    accessory=ui.Button(
                        label="watch tutorial",
                        style=discord.ButtonStyle.link,
                        url=link,
                    ),
                )
            )
            if idx < len(page_items) - 1:
                children.append(ui.Separator())

        children.append(ui.Separator())
        prev_btn = ui.Button(
            label="previous",
            style=discord.ButtonStyle.secondary,
            disabled=self.current_page <= 1,
        )
        next_btn = ui.Button(
            label="next",
            style=discord.ButtonStyle.secondary,
            disabled=self.current_page >= self.total_pages,
        )
        prev_btn.callback = self._prev
        next_btn.callback = self._next
        children.append(ui.ActionRow(prev_btn, next_btn))

        self.add_item(ui.Container(*children, accent_color=0x2B2D31))
        footer = f"-# page {self.current_page}/{self.total_pages} • {len(results)} tutorial(s) • tiktok & youtube"
        if self.billing_note:
            footer += f"\n-# {self.billing_note}"
        self.add_item(
            ui.Container(
                ui.TextDisplay(footer),
                accent_color=0x2B2D31,
            )
        )

    async def _prev(self, interaction: discord.Interaction):
        await self._show(interaction, self.current_page - 1)

    async def _next(self, interaction: discord.Interaction):
        await self._show(interaction, self.current_page + 1)

    async def _show(self, interaction: discord.Interaction, page: int):
        view = How2ResultsView(
            self.results,
            self.query,
            self.app_label,
            current_page=page,
            results_per_page=self.results_per_page,
            billing_note=self.billing_note,
        )
        await interaction.response.edit_message(view=view)
        self.stop()


class How2FallbackView(ui.LayoutView):
    """Direct search links when providers return no results."""

    def __init__(
        self,
        query: str,
        app_label: Optional[str] = None,
        billing_note: Optional[str] = None,
    ):
        super().__init__(timeout=300.0)
        search_text = _build_tutorial_query(query, app_label)
        yt_url = f"https://www.youtube.com/results?search_query={quote_plus(search_text)}"
        tt_url = f"https://www.tiktok.com/search?q={quote_plus(search_text)}"
        header = f"couldn't find direct tutorial links for **{_truncate(query, 100, query)}**"
        if app_label:
            header += f" ({app_label})"
        header += ".\ntry searching directly below:"
        if billing_note:
            header += f"\n\n-# {billing_note}"
        self.add_item(
            ui.Container(
                ui.TextDisplay(header),
                ui.Separator(),
                ui.ActionRow(
                    ui.Button(label="search tiktok", style=discord.ButtonStyle.link, url=tt_url),
                    ui.Button(label="search youtube", style=discord.ButtonStyle.link, url=yt_url),
                ),
                accent_color=0x2B2D31,
            )
        )


async def authorize_how2_search(
    user_id: int,
    usage_path: Path,
    star_points_path: Path,
    search_day,
) -> tuple[bool, str]:
    """Enforce 2 free /how2 searches per day, then charge 10 star points each."""
    async with HOW2_BILLING_LOCK:
        previous = await asyncio.to_thread(get_daily_search_count, usage_path, user_id, search_day)
        charged_points = False
        remaining_points = None

        if previous >= HOW2_FREE_SEARCHES_PER_DAY:
            charged_points, remaining_points = await asyncio.to_thread(
                reserve_points, star_points_path, user_id, HOW2_STAR_POINT_COST
            )
            if not charged_points:
                return (
                    False,
                    f"you've used your **{HOW2_FREE_SEARCHES_PER_DAY}** free `/how2` searches today and need "
                    f"**{HOW2_STAR_POINT_COST} star points** for another one. "
                    "go to <#1534941159430946937> to see how to earn points!",
                )

        try:
            daily_count = await asyncio.to_thread(record_search, usage_path, user_id, search_day)
        except Exception:
            if charged_points:
                try:
                    await asyncio.to_thread(refund_points, star_points_path, user_id, HOW2_STAR_POINT_COST)
                except Exception:
                    logging.exception("Could not refund failed /how2 charge for user %s", user_id)
            raise

    if charged_points:
        return True, f"**{HOW2_STAR_POINT_COST} star points** were deducted (remaining: **{remaining_points}**)."
    return True, f"free how2 search **{daily_count}/{HOW2_FREE_SEARCHES_PER_DAY}** today."


def register_how2_commands(
    client: discord.Client,
    provider_handlers: Optional[Iterable[Callable[[str, Optional[str]], Optional[list]]]] = None,
    star_points_path: Optional[Path] = None,
    usage_path: Path = DEFAULT_HOW2_USAGE_PATH,
    timezone: Optional[ZoneInfo] = None,
) -> None:
    """Register /how2 on Bot3's command tree."""
    handlers = tuple(provider_handlers) if provider_handlers is not None else DEFAULT_TUTORIAL_HANDLERS
    resolved_points_path = Path(star_points_path) if star_points_path else (Path(__file__).resolve().parents[1] / "star_points.json")
    resolved_tz = timezone or ZoneInfo("America/New_York")

    @client.tree.command(
        name="how2",
        description="search tiktok and youtube for editing tutorials (2 free daily; then 10 star points).",
    )
    @app_commands.describe(
        query="what tutorial are you looking for?",
        app="optional editing app to filter tutorials for",
    )
    @app_commands.choices(
        app=[app_commands.Choice(name=label, value=value) for label, value in EDITING_APPS]
    )
    async def how2_command(
        interaction: discord.Interaction,
        query: str,
        app: Optional[app_commands.Choice[str]] = None,
    ):
        cleaned = " ".join((query or "").split())
        if not cleaned or len(cleaned) > 200:
            await interaction.response.send_message(
                "please enter a tutorial search between 1 and 200 characters.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        search_day = datetime.now(resolved_tz).date()
        try:
            allowed, billing_note = await authorize_how2_search(
                interaction.user.id,
                usage_path=usage_path,
                star_points_path=resolved_points_path,
                search_day=search_day,
            )
        except Exception:
            logging.exception("Could not authorize /how2 for user %s", interaction.user.id)
            await interaction.followup.send(
                "i couldn't check your daily searches or star points right now. "
                "you were not charged; please try again shortly.",
                ephemeral=True,
            )
            return

        if not allowed:
            await interaction.followup.send(billing_note, ephemeral=True)
            return

        app_label = app.name if app else None
        app_value = app.value if app else None

        results = await asyncio.to_thread(search_tutorials, cleaned, app_value, handlers)
        if not results:
            await interaction.followup.send(
                view=How2FallbackView(cleaned, app_label=app_label, billing_note=billing_note)
            )
            return

        await interaction.followup.send(
            view=How2ResultsView(results, query=cleaned, app_label=app_label, billing_note=billing_note)
        )
