import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import error_logger
error_logger.setup()

import discord
from discord import app_commands, ui
import math, re
from urllib.parse import urlencode, urlparse
import urllib.error
import urllib.request
from dotenv import load_dotenv
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from itertools import cycle
import asyncio, httplib2
import aiohttp
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo
from search_usage_store import get_daily_search_count, record_search
from star_points_store import add_points, get_points, refund_points, reserve_points, sync_all_points
from bot_access import is_trusted_guild

_BOT3_ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')


def _ensure_private_env_permissions(env_path: str) -> None:
    """Restrict Bot3/.env to owner-only (0600) on local VMs when possible."""
    try:
        if os.path.isfile(env_path):
            mode = os.stat(env_path).st_mode & 0o777
            if (mode & 0o077) != 0:
                os.chmod(env_path, 0o600)
                logging.info("Tightened permissions on %s to 0600", env_path)
    except OSError as error:
        logging.warning("Could not verify or tighten permissions on %s: %s", env_path, error)


_ensure_private_env_permissions(_BOT3_ENV_PATH)
load_dotenv(dotenv_path=_BOT3_ENV_PATH, override=False)
load_dotenv(override=False)

try:
    from secure_credentials_loader import get_secure_credentials
    creds = get_secure_credentials('bot3', ['discord_token'])
    DISCORD_TOKEN = creds.get('discord_token')
except Exception:
    get_secure_credentials = None
    DISCORD_TOKEN = None

if not DISCORD_TOKEN:
    DISCORD_TOKEN = os.getenv("DISCORD_TOKEN").strip() if os.getenv("DISCORD_TOKEN") else None

def _parse_csv_env(name: str) -> list[str]:
    """Parse a comma-separated environment variable into stripped non-empty strings."""
    raw = (os.getenv(name) or "").strip("\"'")
    if any(ch in raw for ch in ("\n", "\r", "\x00")):
        raise ValueError(f"Invalid control characters detected in {name}")
    return [item.strip() for item in raw.split(",") if item.strip()]


def _load_provider_keys(*env_names: str, secret_key: str | None = None) -> list[str]:
    """Load one or more comma-separated API keys from env vars or /run/secrets."""
    for env_name in env_names:
        values = _parse_csv_env(env_name)
        if values:
            return values
    if secret_key and get_secure_credentials is not None:
        try:
            loaded = get_secure_credentials("bot3", [secret_key]).get(secret_key)
            if loaded:
                return [item.strip() for item in str(loaded).strip("\"'").split(",") if item.strip()]
        except Exception:
            pass
    return []


GOOGLE_API_KEYS = _parse_csv_env("GOOGLE_API_KEYS")
SEARCH_ENGINE_IDS = _parse_csv_env("SEARCH_ENGINE_IDS")
BOT_OWNER_ID = int(os.getenv("BOT_OWNER_ID", "849354637861191742"))
MODAL_UPSCALE_URL = (os.getenv("MODAL_UPSCALE_URL") or "").strip()
MODAL_UPLOAD_URL = (os.getenv("MODAL_UPLOAD_URL") or "").strip().rstrip("/")
MODAL_PROXY_TOKEN_ID = (os.getenv("MODAL_PROXY_TOKEN_ID") or "").strip()
MODAL_PROXY_TOKEN_SECRET = (os.getenv("MODAL_PROXY_TOKEN_SECRET") or "").strip()

api_key_cycler = cycle(GOOGLE_API_KEYS)
search_id_cycler = cycle(SEARCH_ENGINE_IDS)
FONT_GOOGLE_API_KEYS = _parse_csv_env("FONT_GOOGLE_API_KEYS")
FONT_SEARCH_ENGINE_IDS = _parse_csv_env("FONT_SEARCH_ENGINE_IDS")
font_api_key_cycler = cycle(FONT_GOOGLE_API_KEYS)
font_search_id_cycler = cycle(FONT_SEARCH_ENGINE_IDS)

# ==============================================================================
# RESOURCE SEARCH PROVIDERS (SCP & AUDIO): EXA -> FIRECRAWL -> SERPER -> TAVILY -> SERP
# ==============================================================================
# Configure EXA_API_KEYS/EXA_API_KEY as primary, and optional fallback keys:
# FIRECRAWL_API_KEYS/FIRECRAWL_API_KEY, SERPER_API_KEYS/SERPER_API_KEY,
# TAVILY_API_KEYS/TAVILY_API_KEY, SERPAPI_API_KEYS/SERPAPI_API_KEY (or SERP_API_KEY).
EXA_API_URL = (os.getenv("EXA_API_URL") or "https://api.exa.ai/search").strip()
EXA_API_KEYS = _load_provider_keys("EXA_API_KEYS", "EXA_API_KEY", secret_key="exa_api_key")
exa_api_key_cycler = cycle(EXA_API_KEYS)

FIRECRAWL_API_URL = (os.getenv("FIRECRAWL_API_URL") or "https://api.firecrawl.dev/v2/search").strip()
FIRECRAWL_API_KEYS = _load_provider_keys("FIRECRAWL_API_KEYS", "FIRECRAWL_API_KEY", secret_key="firecrawl_api_key")
firecrawl_api_key_cycler = cycle(FIRECRAWL_API_KEYS)

SERPER_API_URL = (os.getenv("SERPER_API_URL") or "https://google.serper.dev/search").strip()
SERPER_API_KEYS = _load_provider_keys("SERPER_API_KEYS", "SERPER_API_KEY", secret_key="serper_api_key")
serper_api_key_cycler = cycle(SERPER_API_KEYS)

TAVILY_API_URL = (os.getenv("TAVILY_API_URL") or "https://api.tavily.com/search").strip()
TAVILY_API_KEYS = _load_provider_keys("TAVILY_API_KEYS", "TAVILY_API_KEY", secret_key="tavily_api_key")
tavily_api_key_cycler = cycle(TAVILY_API_KEYS)

SERPAPI_API_URL = (os.getenv("SERPAPI_API_URL") or "https://serpapi.com/search.json").strip()
SERPAPI_API_KEYS = _load_provider_keys(
    "SERPAPI_API_KEYS", "SERPAPI_API_KEY", "SERP_API_KEYS", "SERP_API_KEY", secret_key="serpapi_api_key"
)
serpapi_api_key_cycler = cycle(SERPAPI_API_KEYS)

_DEFAULT_SEARCH_PROVIDER_ORDER = ["exa", "firecrawl", "serper", "tavily", "serp", "google"]
_PROVIDER_ALIASES = {"serpapi": "serp"}
_SUPPORTED_PROVIDERS = {"exa", "firecrawl", "serper", "tavily", "serp", "google"}
SEARCH_PROVIDER_ORDER = [
    _PROVIDER_ALIASES.get(provider.lower(), provider.lower())
    for provider in (_parse_csv_env("SEARCH_PROVIDER_ORDER") or _DEFAULT_SEARCH_PROVIDER_ORDER)
    if _PROVIDER_ALIASES.get(provider.lower(), provider.lower()) in _SUPPORTED_PROVIDERS
] or list(_DEFAULT_SEARCH_PROVIDER_ORDER)

_ALL_SECRET_VALUES = tuple(
    value
    for value in (
        DISCORD_TOKEN,
        *EXA_API_KEYS,
        *FIRECRAWL_API_KEYS,
        *SERPER_API_KEYS,
        *TAVILY_API_KEYS,
        *SERPAPI_API_KEYS,
        *GOOGLE_API_KEYS,
        *FONT_GOOGLE_API_KEYS,
    )
    if value
)


def _redact_secrets(text: object) -> str:
    """Mask configured API keys and query-string key parameters before logging."""
    rendered = str(text or "")
    for secret in _ALL_SECRET_VALUES:
        rendered = rendered.replace(secret, "[REDACTED]")
    rendered = re.sub(r"([?&](?:api_key|key)=)[^&\s]+", r"\1[REDACTED]", rendered, flags=re.IGNORECASE)
    return rendered


_has_google_search = bool(GOOGLE_API_KEYS and SEARCH_ENGINE_IDS)
_has_any_search = any((
    _has_google_search,
    EXA_API_KEYS,
    FIRECRAWL_API_KEYS,
    SERPER_API_KEYS,
    TAVILY_API_KEYS,
    SERPAPI_API_KEYS,
))
if not DISCORD_TOKEN or not _has_any_search:
    print(
        "FATAL: Missing required environment variables "
        "(DISCORD_TOKEN and at least one search provider key)."
    )
    exit()
SEARCH_CHANNEL_IDS = {1455036452525183099, 1261026210301870271}
UPSCALE_MAX_INPUT_BYTES = 100 * 1024 * 1024
UPSCALE_STAR_POINT_COST = 15
UPSCALE_UPLOAD_WAIT_SECONDS = 10 * 60
STARFIND_FREE_SEARCHES_PER_DAY = 4
STARFIND_STAR_POINT_COST = 2
STARFIND_TIMEZONE = ZoneInfo(os.getenv("STARFIND_TIMEZONE", "America/New_York"))
STAR_POINTS_PATH = os.getenv(
    "STAR_POINTS_PATH",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "star_points.json"),
)
STARFIND_USAGE_PATH = os.getenv(
    "STARFIND_USAGE_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "starfind_usage.json"),
)
UPSCALE_ACCESS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "upscale_access.json")
UPSCALE_JOB_LOCK = asyncio.Semaphore(1)
STARFIND_BILLING_LOCK = asyncio.Lock()


def load_upscale_access() -> set[str]:
    """Load the persistent list of user IDs allowed to use /upscale."""
    try:
        with open(UPSCALE_ACCESS_PATH, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return set()

    if isinstance(data, dict):
        data = [user_id for user_id, enabled in data.items() if enabled]
    if not isinstance(data, list):
        return set()
    return {str(user_id) for user_id in data if str(user_id).isdigit()}


def save_upscale_access(user_ids: set[str]) -> None:
    """Persist the allowlist without storing member names or other PII."""
    temporary_path = f"{UPSCALE_ACCESS_PATH}.tmp"
    with open(temporary_path, "w", encoding="utf-8") as file:
        json.dump(sorted(user_ids), file, indent=2)
    os.replace(temporary_path, UPSCALE_ACCESS_PATH)


UPSCALE_ACCESS = load_upscale_access()


def modal_api_url(path: str) -> str:
    """Build an admin API URL and accept the legacy URL ending in /upscale."""
    base_url = MODAL_UPSCALE_URL.rstrip("/")
    if base_url.endswith("/upscale"):
        base_url = base_url[:-len("/upscale")]
    return f"{base_url}/{path.lstrip('/')}"

RESOURCE_KEYWORDS = {
    "audio": "edit audio tiktok",
    "font": (
        "font (site:fonts.google.com OR site:dafont.com OR site:fontspace.com "
        "OR site:fonts.adobe.com OR site:fontsquirrel.com OR site:fontshare.com "
        "OR site:fontesk.com OR site:befonts.com OR site:1001fonts.com)"
    ),
    "scenepack": "scenepack",
}

SCENEPACK_RESULT_DOMAINS = ("instagram.com", "youtube.com", "youtu.be")
SCENEPACK_SEARCH_SCOPES = (("instagram.com",), ("youtube.com", "youtu.be"))
FONT_RESULT_DOMAINS = (
    "dafont.com", "fontspace.com", "fonts.google.com", "fonts.adobe.com",
    "fontsquirrel.com", "fontshare.com", "fontesk.com", "befonts.com", "1001fonts.com",
)


def filter_font_results(results: list) -> list:
    filtered = []
    for item in results:
        link = item.get("link", "")
        if not is_safe_result_url(link):
            continue
        hostname = (urlparse(link).hostname or "").lower()
        path = urlparse(link).path.lower().rstrip('/')
        detail_patterns = {
            "dafont.com": r"/[^/]+\.font$",
            "fontspace.com": r"/[^/]+-f\d+$",
            "fonts.google.com": r"/specimen/[^/]+$",
            "fonts.adobe.com": r"/fonts/[^/]+$",
            "fontsquirrel.com": r"/fonts/(?!list$)[^/]+$",
            "fontshare.com": r"/fonts/[^/]+$",
            "fontesk.com": r"/[^/]+-font$",
            "befonts.com": r"/[^/]+\.html$",
            "1001fonts.com": r"/[^/]+\.font$",
        }
        if any(
            (hostname == domain or hostname.endswith("." + domain)) and re.search(pattern, path)
            for domain, pattern in detail_patterns.items()
        ):
            filtered.append(item)
    return filtered

RESOURCE_ALIASES = {
    "audio": "audio",
    "audios": "audio",
    "edit audio": "audio",
    "edit audios": "audio",
    "scenepack": "scenepack",
    "scenepacks": "scenepack",
    "scene pack": "scenepack",
    "scene packs": "scenepack",
}

def sanitize_text(text: str) -> str:
    """cleans text to prevent markdown injection and mention pings."""
    if not text:
        return ""
    clean = discord.utils.escape_markdown(text)
    clean = clean.replace("@everyone", "@\u200beveryone").replace("@here", "@\u200bhere")
    return clean.lower()

# Community features and resource tools share one Discord connection and token.
import community
from font_finder import handle_findfont_message
from how2 import register_how2_commands
from playlist_maker import register_playlist_commands, register_playlist_views
from utility_commands import register_utility_commands
from watermark_maker import register_watermark_commands
client = community.bot

# Keep Bot3's existing handlers for commands that both bots provided.
for command_name in ("starpoints", "viewbalance", "sync-star-points", "grant-role-stars"):
    client.tree.remove_command(command_name)


@client.listen("on_ready")
async def sync_resource_points():
    await asyncio.to_thread(sync_all_points, STAR_POINTS_PATH)
    register_playlist_views(client)


@client.listen("on_message")
async def on_findfont_message(message: discord.Message):
    await handle_findfont_message(message, font_search_fn=search_resources)


def is_star_admin(interaction: discord.Interaction) -> bool:
    return bool(
        interaction.guild
        and is_trusted_guild(interaction.guild, interaction.client, (1455036452525183099,))
        and (
            interaction.user.id == BOT_OWNER_ID
            or getattr(interaction.user.guild_permissions, "administrator", False)
        )
    )


register_playlist_commands(client, is_star_admin, owner_id=BOT_OWNER_ID)
register_utility_commands(client)
register_watermark_commands(client)


@client.tree.command(name="starpoints", description="check your shared star points balance")
async def starpoints(interaction: discord.Interaction):
    try:
        points = await asyncio.to_thread(get_points, STAR_POINTS_PATH, interaction.user.id)
        await interaction.response.send_message(
            f"you have **{points}** shared star points.",
            ephemeral=True,
        )
    except Exception as error:
        logging.exception("could not read star points")
        await interaction.response.send_message(f"could not read star points: {error}", ephemeral=True)


@client.tree.command(name="viewbalance", description="view a user's star points balance (bot owner only)")
@app_commands.describe(user="the user whose balance you want to check")
async def viewbalance(interaction: discord.Interaction, user: discord.Member):
    """Let only the configured Bot3 owner inspect another user's balance."""
    if interaction.user.id != BOT_OWNER_ID:
        await interaction.response.send_message(
            "only the bot owner can view someone else's star points.",
            ephemeral=True,
        )
        return

    try:
        points = await asyncio.to_thread(get_points, STAR_POINTS_PATH, user.id)
        await interaction.response.send_message(
            f"{user.mention} has **{points}** shared star points.",
            ephemeral=True,
        )
    except Exception as error:
        logging.exception("could not read another user's star points")
        await interaction.response.send_message(
            f"could not read star points: {error}",
            ephemeral=True,
        )


@client.tree.command(name="sync-star-points", description="synchronize the shared star-point database")
@app_commands.default_permissions(administrator=True)
async def sync_star_points(interaction: discord.Interaction):
    if not is_star_admin(interaction):
        await interaction.response.send_message(
            "only a server administrator can sync star points.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        result = await asyncio.to_thread(sync_all_points, STAR_POINTS_PATH)
        await interaction.followup.send(
            f"star points synchronized across Bots 1, 2, and 3. "
            f"tracked users: **{result['users']}** • total points: **{result['total']}**.",
            ephemeral=True,
        )
    except Exception as error:
        logging.exception("star-point synchronization failed")
        await interaction.followup.send(f"star-point sync failed: {error}", ephemeral=True)


@client.tree.command(name="grant-role-stars", description="give every member of a role star points")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(role="the role whose members receive points", amount="points to give each member")
async def grant_role_stars(
    interaction: discord.Interaction,
    role: discord.Role,
    amount: app_commands.Range[int, 1, 1000000],
):
    if not is_star_admin(interaction):
        await interaction.response.send_message(
            "only a server administrator can grant star points.",
            ephemeral=True,
        )
        return

    members = [member for member in role.members if not member.bot]
    if not members:
        await interaction.response.send_message("that role has no non-bot members.", ephemeral=True)
        return

    try:
        for member in members:
            await asyncio.to_thread(add_points, STAR_POINTS_PATH, member.id, amount)
        await interaction.response.send_message(
            f"granted **{amount}** star points to **{len(members)}** members with {role.mention}.",
            ephemeral=True,
        )
    except Exception as error:
        logging.exception("role star-point grant failed")
        await interaction.response.send_message(f"could not grant star points: {error}", ephemeral=True)

def is_safe_result_url(value: str) -> bool:
    """Allow only normal web links from the search provider in Discord embeds."""
    try:
        parsed = urlparse(value or "")
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def get_result_source(item: dict, link: str) -> str:
    display_link = item.get("displayLink", "")
    source = sanitize_text(display_link or urlparse(link).hostname or "unknown")[:100]
    source_text = f"{display_link} {link}".lower()
    if "youtube.com" in source_text or "youtu.be" in source_text:
        return "youtube"
    if "instagram.com" in source_text:
        return "instagram"
    if "tiktok.com" in source_text:
        return "tiktok"
    return source


SCENEPACK_TERM_PATTERN = re.compile(r"\b(?:scenepacks?|scenes)\b", re.IGNORECASE)


def is_scenepack_result_url(
    value: str,
    allowed_domains: tuple[str, ...] = SCENEPACK_RESULT_DOMAINS,
) -> bool:
    """Return whether a scenepack result is hosted by an approved platform."""
    if not is_safe_result_url(value):
        return False
    hostname = (urlparse(value).hostname or "").lower()
    return any(hostname == domain or hostname.endswith(f".{domain}") for domain in allowed_domains)


def has_scenepack_keyword(item: dict) -> bool:
    """Return whether a search result item contains 'scenepack' or 'scenes'."""
    if not isinstance(item, dict):
        return False
    haystack = " ".join(
        str(item.get(field) or "")
        for field in ("title", "snippet", "link")
    )
    return bool(SCENEPACK_TERM_PATTERN.search(haystack))


def filter_scenepack_results(results: list) -> list:
    """Keep only approved scenepack hosts whose text or URL mentions 'scenepack' or 'scenes'."""
    return [
        item
        for item in results
        if is_scenepack_result_url(item.get("link", "")) and has_scenepack_keyword(item)
    ]


# Longer descriptions take priority over individual words. Unknown words and font
# names stay intact so the translator does not limit which styles can be searched.
FONT_STYLE_TERMS = (
    (r"fancy wedding (?:writing|letters|text)", "elegant calligraphy script"),
    (r"old computer (?:writing|letters|text)", "retro pixel monospace"),
    (r"(?:2000s|y2k) magazine", "y2k editorial display"),
    (r"(?:cut out|cut-out|ransom note) (?:letters|text|writing)", "ransom note collage"),
    (r"messy (?:handwriting|handwritten|writing)", "rough handwritten script"),
    (r"(?:cute )?chunky (?:letters|text|writing)", "rounded bold display"),
    (r"(?:bubble letters|bubbly)", "rounded bubble display"),
    (r"(?:joined up|joined-up|connected) (?:writing|letters)", "connected cursive script"),
    (r"(?:like a typewriter|typewriter writing)", "typewriter slab serif monospace"),
    (r"(?:old newspaper|newspaper writing)", "vintage newspaper serif"),
    (r"(?:old english|medieval|gothic writing)", "blackletter gothic"),
    (r"(?:8[- ]bit|video game|arcade)", "retro pixel"),
    (r"(?:sci[- ]fi|space age|futuristic)", "futuristic geometric display"),
    (r"(?:chrome|metallic)", "chrome metal display"),
    (r"(?:scary|spooky|creepy)", "horror distressed display"),
    (r"(?:dripping|bloody)", "dripping horror display"),
    (r"(?:princess|fairytale|fairy tale)", "decorative storybook calligraphy"),
    (r"(?:fancy|wedding)", "elegant calligraphy script"),
    (r"(?:luxury|high fashion)", "elegant high contrast serif"),
    (r"(?:girly|coquette)", "delicate decorative script"),
    (r"(?:cute|soft)", "rounded playful"),
    (r"(?:messy|scribbled|scribbly)", "rough handwritten"),
    (r"(?:handwriting|hand writing)", "handwritten script"),
    (r"(?:clean|simple|minimalist)", "minimal sans serif"),
    (r"(?:thick|chunky)", "bold heavy display"),
    (r"(?:skinny|thin)", "thin light"),
    (r"(?:tall and narrow|squished|narrow)", "condensed"),
    (r"(?:stretched|wide)", "extended wide"),
    (r"(?:worn out|grungy|grunge)", "distressed textured"),
    (r"(?:spray paint|street art)", "graffiti"),
    (r"(?:groovy|psychedelic)", "retro psychedelic display"),
)


def translate_font_style(description: str) -> str:
    """Translate common visual descriptions without needing an AI service."""
    translated = " ".join(description.lower().split())
    # A single pass over original text prevents replacements translating again.
    pattern = "|".join(f"(?P<style{i}>\\b(?:{rule})\\b)" for i, (rule, _) in enumerate(FONT_STYLE_TERMS))
    translated = re.sub(
        pattern,
        lambda match: FONT_STYLE_TERMS[int(match.lastgroup[5:])][1],
        translated,
    )
    # Keep the resulting search short when several descriptions share terms.
    return " ".join(dict.fromkeys(translated.split()))


def _extract_clean_query_and_type(query: str, resource_type: str | None = None) -> tuple[str, str]:
    """Normalize the user query and determine the resolved resource type."""
    normalized_query = " ".join((query or "").split())
    lowered_query = normalized_query.lower()
    resolved_type = resource_type if resource_type in RESOURCE_KEYWORDS else None

    for alias, alias_type in sorted(RESOURCE_ALIASES.items(), key=lambda item: len(item[0]), reverse=True):
        if resolved_type == "font":
            break
        if re.search(rf"\b{re.escape(alias)}\b", lowered_query):
            if resolved_type is None:
                resolved_type = alias_type
            lowered_query = re.sub(rf"\b{re.escape(alias)}\b", " ", lowered_query)

    resolved_type = resolved_type or "scenepack"
    cleaned_query = " ".join(lowered_query.split())
    if resolved_type == "font":
        cleaned_query = translate_font_style(cleaned_query)
    return cleaned_query, resolved_type


def _requested_scenepack_domains(query: str) -> tuple[str, ...]:
    lowered_query = (query or "").lower()
    return tuple(
        domain for domain in SCENEPACK_RESULT_DOMAINS
        if re.search(rf"\bsite:{re.escape(domain)}\b", lowered_query)
    )


def _site_clause(domains: tuple[str, ...]) -> str:
    sites = " OR ".join(f"site:{domain}" for domain in domains)
    return f"site:{domains[0]}" if len(domains) == 1 else f"({sites})"


def resolve_resource_search(query: str, resource_type: str | None = None) -> tuple[str, str]:
    """Build the search query using the selected resource type."""
    cleaned_query, resolved_type = _extract_clean_query_and_type(query, resource_type)
    search_query = f"{cleaned_query} {RESOURCE_KEYWORDS[resolved_type]}".strip()
    if resolved_type == "scenepack":
        domains = _requested_scenepack_domains(cleaned_query) or SCENEPACK_RESULT_DOMAINS
        search_query += f" {_site_clause(domains)}"
    return search_query, resolved_type


def _request_search_json(
    provider_label: str,
    keys: list[str],
    key_cycle,
    build_request,
) -> dict | None:
    """Execute a search HTTP request, rotating through API keys with redacted error logging."""
    if not keys:
        return None
    for _ in range(len(keys)):
        current_key = next(key_cycle)
        request = build_request(current_key)
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            print(f"{provider_label} HTTPError (status={e.code}): {_redact_secrets(e.reason)}")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as e:
            print(f"{provider_label} request failed: {_redact_secrets(e)}")
        except Exception as e:
            print(f"Unexpected {provider_label} error: {_redact_secrets(e)}")
    print(f"All {provider_label} API keys failed.")
    return None


def _post_search_json(provider_label: str, url: str, payload: dict, key_header: str, keys: list[str], key_cycle, *, key_prefix: str = "") -> dict | None:
    """POST a JSON search request, rotating through configured API keys on failure."""
    body = json.dumps(payload).encode("utf-8")

    def make_req(current_key: str) -> urllib.request.Request:
        return urllib.request.Request(
            url,
            data=body,
            headers={
                key_header: f"{key_prefix}{current_key}",
                "Content-Type": "application/json",
                "User-Agent": "StarboundBot3/1.0",
            },
            method="POST",
        )

    return _request_search_json(provider_label, keys, key_cycle, make_req)


def _normalize_search_items(raw_results: list, resolved_type: str, *, url_field: str = "link") -> list[dict]:
    """Normalize provider search items into Bot3's standard result format and apply type filters."""
    normalized = []
    for entry in raw_results or ():
        if not isinstance(entry, dict):
            continue
        url = str(entry.get(url_field) or entry.get("url") or entry.get("link") or "").strip()
        if not is_safe_result_url(url):
            continue
        highlights = entry.get("highlights")
        snippet = ""
        if isinstance(highlights, list) and highlights:
            snippet = str(highlights[0] or "")
        if not snippet:
            snippet = str(
                entry.get("snippet")
                or entry.get("description")
                or entry.get("content")
                or entry.get("summary")
                or entry.get("text")
                or ""
            )
        normalized.append({
            "title": str(entry.get("title") or "").strip(),
            "link": url,
            "displayLink": (urlparse(url).hostname or "").lower(),
            "snippet": snippet.strip(),
        })

    if resolved_type == "scenepack":
        return filter_scenepack_results(normalized)
    if resolved_type == "font":
        return filter_font_results(normalized)
    return normalized


def search_with_exa(query: str, resource_type: str | None):
    """Search for scenepacks or edit audios using the Exa AI Search API."""
    if not EXA_API_KEYS:
        return None
    cleaned_query, resolved_type = _extract_clean_query_and_type(query, resource_type)
    if resolved_type not in {"scenepack", "audio"}:
        return None

    exa_query = f"{cleaned_query} scenepack".strip() if resolved_type == "scenepack" else f"{cleaned_query} edit audio".strip()
    payload = {
        "query": exa_query,
        "type": "auto",
        "numResults": 10,
        "contents": {
            "highlights": {"maxCharacters": 200},
        },
    }
    if resolved_type == "scenepack":
        payload["includeDomains"] = list(
            _requested_scenepack_domains(query) or SCENEPACK_RESULT_DOMAINS
        )

    data = _post_search_json("Exa AI", EXA_API_URL, payload, "x-api-key", EXA_API_KEYS, exa_api_key_cycler)
    if data is None:
        return None
    print("Exa AI search successful.")
    return _normalize_search_items(data.get("results", []), resolved_type, url_field="url")


def search_with_firecrawl(query: str, resource_type: str | None):
    """Fallback search using Firecrawl v2 search API."""
    if not FIRECRAWL_API_KEYS:
        return None
    search_query, resolved_type = resolve_resource_search(query, resource_type)
    data = _post_search_json(
        "Firecrawl",
        FIRECRAWL_API_URL,
        {"query": search_query, "limit": 10},
        "Authorization",
        FIRECRAWL_API_KEYS,
        firecrawl_api_key_cycler,
        key_prefix="Bearer ",
    )
    if data is None:
        return None

    raw_data = data.get("data")
    if isinstance(raw_data, dict):
        raw_items = raw_data.get("web") or []
    elif isinstance(raw_data, list):
        raw_items = raw_data
    else:
        raw_items = []
    results = _normalize_search_items(raw_items, resolved_type, url_field="url")
    if resolved_type == "font" and not results:
        fallback_data = _post_search_json(
            "Firecrawl",
            FIRECRAWL_API_URL,
            {"query": f"{query} font download", "limit": 10},
            "Authorization",
            FIRECRAWL_API_KEYS,
            firecrawl_api_key_cycler,
            key_prefix="Bearer ",
        )
        if fallback_data is not None:
            fb_raw = fallback_data.get("data")
            fb_items = fb_raw.get("web") if isinstance(fb_raw, dict) else (fb_raw if isinstance(fb_raw, list) else [])
            results = _normalize_search_items(fb_items, resolved_type, url_field="url")
    print("Firecrawl search successful.")
    return results


def search_with_serper(query: str, resource_type: str | None):
    """Fallback search using Serper.dev (Google SERP JSON API)."""
    if not SERPER_API_KEYS:
        return None
    search_query, resolved_type = resolve_resource_search(query, resource_type)
    data = _post_search_json(
        "Serper",
        SERPER_API_URL,
        {"q": search_query, "num": 10},
        "X-API-KEY",
        SERPER_API_KEYS,
        serper_api_key_cycler,
    )
    if data is None:
        return None

    results = _normalize_search_items(data.get("organic", []), resolved_type, url_field="link")
    if resolved_type == "font" and not results:
        fallback_data = _post_search_json(
            "Serper",
            SERPER_API_URL,
            {"q": f"{query} font download", "num": 10},
            "X-API-KEY",
            SERPER_API_KEYS,
            serper_api_key_cycler,
        )
        if fallback_data is not None:
            results = _normalize_search_items(fallback_data.get("organic", []), resolved_type, url_field="link")
    print("Serper search successful.")
    return results


def search_with_tavily(query: str, resource_type: str | None):
    """Fallback search using Tavily Search API."""
    if not TAVILY_API_KEYS:
        return None
    cleaned_query, resolved_type = _extract_clean_query_and_type(query, resource_type)
    if resolved_type == "scenepack":
        tavily_query = f"{cleaned_query} scenepack".strip()
        include_domains = list(
            _requested_scenepack_domains(cleaned_query) or SCENEPACK_RESULT_DOMAINS
        )
    elif resolved_type == "font":
        tavily_query = f"{cleaned_query} font download".strip()
        include_domains = list(FONT_RESULT_DOMAINS)
    else:
        tavily_query = f"{cleaned_query} edit audio".strip()
        include_domains = None

    def make_req(current_key: str) -> urllib.request.Request:
        payload = {
            "api_key": current_key,
            "query": tavily_query,
            "max_results": 10,
            "search_depth": "basic",
        }
        if include_domains:
            payload["include_domains"] = include_domains
        return urllib.request.Request(
            TAVILY_API_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": "StarboundBot3/1.0",
            },
            method="POST",
        )

    data = _request_search_json("Tavily", TAVILY_API_KEYS, tavily_api_key_cycler, make_req)
    if data is None:
        return None
    print("Tavily search successful.")
    return _normalize_search_items(data.get("results", []), resolved_type, url_field="url")


def search_with_serpapi(query: str, resource_type: str | None):
    """Fallback search using SerpApi (Google SERP JSON endpoint)."""
    if not SERPAPI_API_KEYS:
        return None
    search_query, resolved_type = resolve_resource_search(query, resource_type)

    def build_get(q_text: str):
        def make_req(current_key: str) -> urllib.request.Request:
            params = urlencode({
                "engine": "google",
                "q": q_text,
                "num": 10,
                "api_key": current_key,
            })
            return urllib.request.Request(
                f"{SERPAPI_API_URL}?{params}",
                headers={"User-Agent": "StarboundBot3/1.0"},
                method="GET",
            )
        return make_req

    data = _request_search_json("SerpApi", SERPAPI_API_KEYS, serpapi_api_key_cycler, build_get(search_query))
    if data is None:
        return None

    results = _normalize_search_items(data.get("organic_results", []), resolved_type, url_field="link")
    if resolved_type == "font" and not results:
        fallback_data = _request_search_json(
            "SerpApi",
            SERPAPI_API_KEYS,
            serpapi_api_key_cycler,
            build_get(f"{query} font download"),
        )
        if fallback_data is not None:
            results = _normalize_search_items(fallback_data.get("organic_results", []), resolved_type, url_field="link")
    print("SerpApi search successful.")
    return results


def search_with_google(query: str, resource_type: str | None):
    """Search for a resource type on the configured Google Programmable Search engines."""
    search_query, resolved_type = resolve_resource_search(query, resource_type)

    if resolved_type == "font":
        if not FONT_GOOGLE_API_KEYS or not FONT_SEARCH_ENGINE_IDS:
            return None
        keys, key_cycle, engine_cycle = FONT_GOOGLE_API_KEYS, font_api_key_cycler, font_search_id_cycler
    else:
        if not GOOGLE_API_KEYS or not SEARCH_ENGINE_IDS:
            return None
        keys, key_cycle, engine_cycle = GOOGLE_API_KEYS, api_key_cycler, search_id_cycler

    for _ in range(len(keys)):
        current_api_key = next(key_cycle)
        current_search_id = next(engine_cycle)

        print(f"Attempting search with API Key ending in '...{current_api_key[-4:]}' and Search ID '{current_search_id}'")

        service = build("customsearch", "v1", developerKey=current_api_key)

        try:
            res = service.cse().list(
                q=search_query,
                cx=current_search_id,
                num=10  # Fetch the maximum allowed results for pagination
            ).execute()

            results = res.get('items', [])
            if resolved_type == "scenepack":
                results = filter_scenepack_results(results)
            elif resolved_type == "font":
                results = filter_font_results(results)

            if resolved_type == "font" and not results:
                # Retry the original description without synonym expansion or the
                # long site restriction, which can overconstrain the provider.
                res = service.cse().list(
                    q=f"{query} font download", cx=current_search_id, num=10,
                ).execute()
                results = filter_font_results(res.get('items', []))
                if not results:
                    return []
            print("Search successful.")
            return results
        except httplib2.HttpLib2Error as e:
            print(f"A network error occurred: {_redact_secrets(e)}")
            continue # Try the next key
        except HttpError as e:
            try:
                content = getattr(e, 'content', None)
                resp = getattr(e, 'resp', None)
                status = getattr(resp, 'status', None)
                ctype = resp.get('content-type') if resp and hasattr(resp, 'get') else None
                print(f"HttpError (status={status}, content-type={ctype}): {_redact_secrets(content)}")
            except Exception:
                print(f"HttpError: {_redact_secrets(e)}")
            continue
        except Exception as e:
            print(f"An API error occurred with the current key/ID: {_redact_secrets(e)}")
            continue

    print("All API keys/Search IDs failed.")
    return None


def search_resources(query: str, resource_type: str | None):
    """Search using configured providers (Exa -> Firecrawl -> Serper -> Tavily -> SerpApi -> Google)."""
    _, resolved_type = _extract_clean_query_and_type(query, resource_type)
    if resolved_type == "font":
        font_handlers = (
            search_with_google,
            search_with_firecrawl,
            search_with_serper,
            search_with_tavily,
            search_with_serpapi,
        )
        any_succeeded = False
        for handler in font_handlers:
            results = handler(query, resource_type)
            if results is not None:
                any_succeeded = True
                if results:
                    return results
        return [] if any_succeeded else None

    provider_handlers = {
        "exa": search_with_exa,
        "firecrawl": search_with_firecrawl,
        "serper": search_with_serper,
        "tavily": search_with_tavily,
        "serp": search_with_serpapi,
        "google": search_with_google,
    }
    if resolved_type == "scenepack":
        combined_results = []
        seen_links = set()
        any_provider_succeeded = False
        for domains in SCENEPACK_SEARCH_SCOPES:
            scoped_query = f"{query} {_site_clause(domains)}"
            for provider_name in SEARCH_PROVIDER_ORDER:
                handler = provider_handlers.get(provider_name)
                if handler is None:
                    continue
                results = handler(scoped_query, resource_type)
                if results is None:
                    continue
                any_provider_succeeded = True
                scoped_results = [
                    item for item in results
                    if is_scenepack_result_url(item.get("link", ""), domains)
                    and has_scenepack_keyword(item)
                ]
                if not scoped_results:
                    continue
                for item in scoped_results:
                    link = item.get("link", "")
                    if link not in seen_links:
                        seen_links.add(link)
                        combined_results.append(item)
                break
        if combined_results:
            return combined_results
        return [] if any_provider_succeeded else None

    any_provider_succeeded = False
    for provider_name in SEARCH_PROVIDER_ORDER:
        handler = provider_handlers.get(provider_name)
        if handler is None:
            continue
        results = handler(query, resource_type)
        if results is not None:
            any_provider_succeeded = True
            if results:
                return results
    return [] if any_provider_succeeded else None


register_how2_commands(
    client,
    (
        search_with_exa,
        search_with_firecrawl,
        search_with_serper,
        search_with_tavily,
        search_with_serpapi,
        search_with_google,
    ),
    star_points_path=STAR_POINTS_PATH,
    timezone=STARFIND_TIMEZONE,
)


class PaginationView(ui.View):
    def __init__(
        self,
        interaction: discord.Interaction,
        results: list,
        query: str,
        resource_type: str,
        results_per_page: int = 3,
        message_content: str | None = None,
    ):
        super().__init__(timeout=900.0)
        self.interaction = interaction
        self.results = results
        self.query = query
        self.resource_type = resource_type
        self.message_content = message_content
        self.results_per_page = results_per_page
        self.total_pages = max(1, math.ceil(len(self.results) / self.results_per_page))
        self.current_page = 1
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.prev_button.disabled = self.current_page <= 1
        self.next_button.disabled = self.current_page >= self.total_pages

    async def create_embed(self) -> discord.Embed:
        """Creates an embed for the current page of results."""
        start_index = (self.current_page - 1) * self.results_per_page
        end_index = start_index + self.results_per_page
        page_results = self.results[start_index:end_index]

        embed = discord.Embed(
            title=f"results for {sanitize_text(self.query)} {self.resource_type} ༉‧₊˚✧",
            color=discord.Color.yellow()  # light yellow color
        )

        for item in page_results:
            raw_snippet = item.get('snippet', '')

            snippet = sanitize_text(raw_snippet)
            link = item.get('link', '')
            if not is_safe_result_url(link):
                link = ""
            source = get_result_source(item, link)

            if len(snippet) > 150:
                snippet = snippet[:147] + "..."

            caption_line = f"> {snippet.lower()}" if snippet else None
            link_label = "click to view post"
            if self.resource_type == "font":
                link_label = "view font"
            post_link = f"**[{link_label}]({link})**" if link else None
            field_parts = (
                f"☆ source: {source.lower()}",
                caption_line,
                post_link,
                "───── ⋆⋅☆⋅⋆ ─────",
            )
            field_lines = list(filter(None, field_parts))
            field_value = "\n".join(field_lines)
            result_title = sanitize_text(item.get("title", "font match"))[:200] if self.resource_type == "font" else "\u200b"
            embed.add_field(name=result_title or "font match", value=field_value, inline=False)

        if self.resource_type == "font":
            embed.description = "Font pages matching your search description. Check each font's license before using it."
        elif self.resource_type == "audio":
            embed.description = "Search matches, not audio recognition. Open a result to listen and check usage rights."

        embed.set_footer(text=f"Page {self.current_page}/{self.total_pages} | Requested by {self.interaction.user.display_name}")
        return embed

    async def update_message(self):
        """Updates the original message with the new embed and button states."""
        self._sync_buttons()
        embed = await self.create_embed()
        await self.interaction.edit_original_response(
            content=self.message_content,
            embed=embed,
            view=self,
        )

    @ui.button(label="previous", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.defer()
        self.current_page = max(1, self.current_page - 1)
        await self.update_message()

    @ui.button(label="next", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.defer()
        self.current_page = min(self.total_pages, self.current_page + 1)
        await self.update_message()


class SceneSearchView(ui.LayoutView):
    def __init__(
        self,
        results: list,
        query: str,
        billing_note: str,
        current_page: int = 1,
        results_per_page: int = 3,
    ):
        super().__init__(timeout=900.0)
        self.results = results
        self.query = query
        self.billing_note = billing_note
        self.results_per_page = results_per_page
        self.total_pages = max(1, math.ceil(len(results) / results_per_page))
        self.current_page = max(1, min(current_page, self.total_pages))
        current_page = self.current_page

        start_index = (current_page - 1) * results_per_page
        page_results = results[start_index:start_index + results_per_page]

        results_container = ui.Container()
        results_container.add_item(
            ui.TextDisplay(f"★ **results for {sanitize_text(query)}**")
        )
        results_container.add_item(ui.Separator())

        for index, item in enumerate(page_results):
            link = item.get("link", "")
            safe_link = link if is_safe_result_url(link) else None
            hostname = (urlparse(link).hostname or "").lower()
            is_instagram = hostname == "instagram.com" or hostname.endswith(".instagram.com")
            raw_title = item.get("snippet", "") if is_instagram else item.get("title", "")
            title = (
                sanitize_text(raw_title).strip()[:200]
                or sanitize_text(item.get("title", "")).strip()[:200]
                or "untitled post"
            )
            source = get_result_source(item, safe_link or link)
            post_button = ui.Button(
                label="view post" if safe_link else "post unavailable",
                style=discord.ButtonStyle.link if safe_link else discord.ButtonStyle.secondary,
                url=safe_link,
                disabled=not safe_link,
            )
            results_container.add_item(
                ui.Section(
                    ui.TextDisplay(f"**{title}**\n⤷ {source}"),
                    accessory=post_button,
                )
            )
            if index < len(page_results) - 1:
                results_container.add_item(ui.Separator())

        results_container.add_item(ui.Separator())
        results_container.add_item(
            ui.TextDisplay("-# [link extractor](https://starchives.cc/extractor)")
        )

        controls = ui.ActionRow()
        previous_button = ui.Button(
            label="previous",
            style=discord.ButtonStyle.secondary,
            custom_id="scene_search_previous",
            disabled=current_page <= 1,
        )
        next_button = ui.Button(
            label="next",
            style=discord.ButtonStyle.secondary,
            custom_id="scene_search_next",
            disabled=current_page >= self.total_pages,
        )
        previous_button.callback = self.previous_page
        next_button.callback = self.next_page
        controls.add_item(previous_button)
        controls.add_item(next_button)
        results_container.add_item(controls)
        self.add_item(results_container)

        controls_container = ui.Container()
        controls_container.add_item(
            ui.TextDisplay(f"-# page {self.current_page}/{self.total_pages} • {billing_note}")
        )
        self.add_item(controls_container)

    async def previous_page(self, interaction: discord.Interaction):
        await self._show_page(interaction, self.current_page - 1)

    async def next_page(self, interaction: discord.Interaction):
        await self._show_page(interaction, self.current_page + 1)

    async def _show_page(self, interaction: discord.Interaction, page: int):
        target_page = max(1, min(page, self.total_pages))
        view = SceneSearchView(
            self.results,
            self.query,
            self.billing_note,
            current_page=target_page,
            results_per_page=self.results_per_page,
        )
        await interaction.response.edit_message(view=view)
        self.stop()

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: ui.Item):
        logging.exception("SceneSearchView interaction error on %s", getattr(item, "custom_id", item))
        message = "could not update search page. please try running `/starfind` again."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            pass


@client.tree.command(
    name="upscale",
    description="upscale a video with adjustable settings (costs 15 star points).",
)
@app_commands.describe(
    scale="how much larger to make the video.",
    sharpening="how strongly to sharpen the upscaled video.",
    denoise="how much source noise to remove before enlarging the video.",
    frame_rate="keep the original frame rate or convert it.",
    quality="choose output quality versus file size and processing time.",
)
@app_commands.choices(
    scale=[
        app_commands.Choice(name="1.5x", value="1.5x"),
        app_commands.Choice(name="2x", value="2x"),
        app_commands.Choice(name="3x", value="3x"),
    ],
    sharpening=[
        app_commands.Choice(name="none", value="none"),
        app_commands.Choice(name="soft", value="soft"),
        app_commands.Choice(name="balanced", value="balanced"),
        app_commands.Choice(name="strong", value="strong"),
    ],
    denoise=[
        app_commands.Choice(name="none (preserve detail)", value="none"),
        app_commands.Choice(name="light", value="light"),
        app_commands.Choice(name="balanced", value="balanced"),
        app_commands.Choice(name="strong", value="strong"),
    ],
    frame_rate=[
        app_commands.Choice(name="original", value="original"),
        app_commands.Choice(name="30 fps", value="30"),
        app_commands.Choice(name="60 fps", value="60"),
    ],
    quality=[
        app_commands.Choice(name="smaller file", value="smaller file"),
        app_commands.Choice(name="balanced", value="balanced"),
        app_commands.Choice(name="best quality", value="best quality"),
    ],
)
async def upscale(
    interaction: discord.Interaction,
    scale: str = "2x",
    sharpening: str = "balanced",
    denoise: str = "none",
    frame_rate: str = "original",
    quality: str = "balanced",
):
    """Create a private B2 upload, process it on Modal, and return a download link."""
    if interaction.user.id != BOT_OWNER_ID and str(interaction.user.id) not in UPSCALE_ACCESS:
        await interaction.response.send_message(
            "you do not have access to the video enhancer yet.",
            ephemeral=True,
        )
        return

    if not all(
        [
            MODAL_UPSCALE_URL,
            MODAL_UPLOAD_URL,
            MODAL_PROXY_TOKEN_ID,
            MODAL_PROXY_TOKEN_SECRET,
        ]
    ):
        await interaction.response.send_message(
            "the B2 upscaler has not been fully configured yet.",
            ephemeral=True,
        )
        return

    try:
        current_points = await asyncio.to_thread(
            get_points,
            STAR_POINTS_PATH,
            interaction.user.id,
        )
    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"Could not read star points for user {interaction.user.id}: {error}")
        await interaction.response.send_message(
            "i couldn't access your star points right now. please try again shortly.",
            ephemeral=True,
        )
        return

    if current_points < UPSCALE_STAR_POINT_COST:
        await interaction.response.send_message(
            (
                f"you need **{UPSCALE_STAR_POINT_COST} star points** to use `/upscale`. "
                f"you currently have **{current_points}**."
            ),
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    headers = {
        "Modal-Key": MODAL_PROXY_TOKEN_ID,
        "Modal-Secret": MODAL_PROXY_TOKEN_SECRET,
    }
    job_id = None
    points_reserved = False
    result_delivered = False

    try:
        create_timeout = aiohttp.ClientTimeout(total=60)
        async with aiohttp.ClientSession(timeout=create_timeout) as session:
            async with session.post(
                modal_api_url("jobs"),
                headers=headers,
                json={
                    "user_id": str(interaction.user.id),
                    "scale": scale,
                    "sharpening": sharpening,
                    "denoise": denoise,
                    "frame_rate": frame_rate,
                    "quality": quality,
                    "upload_base_url": MODAL_UPLOAD_URL,
                },
            ) as response:
                create_data = await response.json(content_type=None)
                if response.status != 200:
                    raise RuntimeError(
                        str(create_data.get("detail") or "Modal could not create the upload")
                    )

        job_id = str(create_data["job_id"])
        upload_url = str(create_data["upload_url"])
        upload_view = ui.View(timeout=None)
        upload_view.add_item(
            ui.Button(
                label="upload video",
                style=discord.ButtonStyle.link,
                url=upload_url,
            )
        )
        await interaction.edit_original_response(
            content=(
                "upload an **mp4, mov, m4v, webm, or mkv** up to **100 MB**. "
                "this private upload link expires in 10 minutes.\n"
                "your 15 star points will only be charged when processing starts."
            ),
            view=upload_view,
        )

        upload_deadline = asyncio.get_running_loop().time() + UPSCALE_UPLOAD_WAIT_SECONDS
        status_data = {}
        while asyncio.get_running_loop().time() < upload_deadline:
            await asyncio.sleep(3)
            status_timeout = aiohttp.ClientTimeout(total=30)
            async with aiohttp.ClientSession(timeout=status_timeout) as session:
                async with session.get(
                    modal_api_url(f"jobs/{job_id}"),
                    headers=headers,
                ) as response:
                    status_data = await response.json(content_type=None)
                    if response.status != 200:
                        raise RuntimeError(
                            str(status_data.get("detail") or "could not check the upload")
                        )

            status = str(status_data.get("status", ""))
            if status == "uploaded":
                break
            if status in {"failed", "expired"}:
                raise RuntimeError(str(status_data.get("error") or "the upload failed"))
        else:
            await interaction.edit_original_response(
                content="the upload link expired before a video was received. no star points were charged.",
                view=None,
            )
            return

        async with UPSCALE_JOB_LOCK:
            points_reserved, remaining_points = await asyncio.to_thread(
                reserve_points,
                STAR_POINTS_PATH,
                interaction.user.id,
                UPSCALE_STAR_POINT_COST,
            )
            if not points_reserved:
                await interaction.edit_original_response(
                    content=(
                        f"you need **{UPSCALE_STAR_POINT_COST} star points** to process this upload. "
                        f"you currently have **{remaining_points}**."
                    ),
                    view=None,
                )
                return

            await interaction.edit_original_response(
                content="upload complete — your video is being upscaled now.",
                view=None,
            )

            process_timeout = aiohttp.ClientTimeout(total=12 * 60)
            async with aiohttp.ClientSession(timeout=process_timeout) as session:
                async with session.post(
                    modal_api_url(f"jobs/{job_id}/process"),
                    headers=headers,
                ) as response:
                    process_data = await response.json(content_type=None)
                    if response.status != 200:
                        raise RuntimeError(
                            str(process_data.get("detail") or "Modal could not upscale the video")
                        )

            processing_deadline = asyncio.get_running_loop().time() + 12 * 60
            while process_data.get("status") == "processing":
                if asyncio.get_running_loop().time() >= processing_deadline:
                    raise asyncio.TimeoutError()
                await asyncio.sleep(3)
                async with aiohttp.ClientSession(timeout=create_timeout) as session:
                    async with session.get(
                        modal_api_url(f"jobs/{job_id}"), headers=headers,
                    ) as response:
                        process_data = await response.json(content_type=None)
                        if response.status != 200:
                            raise RuntimeError("could not check processing status")
            if process_data.get("status") != "complete":
                raise RuntimeError(process_data.get("error") or "processing failed")

            download_url = str(process_data["download_url"])
            output_size_mb = float(process_data.get("output_size", 0)) / 1024 / 1024
            result_view = ui.View(timeout=None)
            result_view.add_item(
                ui.Button(
                    label="download video",
                    style=discord.ButtonStyle.link,
                    url=download_url,
                )
            )
            result_message = (
                f"upscaled by **{scale}** • sharpening: **{sharpening}** • denoise: **{denoise}** • "
                f"fps: **{frame_rate}** • quality: **{quality}**\n"
                f"output: **{output_size_mb:.1f} MB** • "
                f"cost: **{UPSCALE_STAR_POINT_COST} star points** • "
                f"remaining: **{remaining_points}**\n"
                "the private download link expires in 24 hours."
            )
            try:
                await interaction.edit_original_response(
                    content=result_message,
                    view=result_view,
                )
            except discord.HTTPException:
                await interaction.user.send(result_message, view=result_view)
            result_delivered = True
    except asyncio.TimeoutError:
        await interaction.edit_original_response(
            content="the upload or upscaling request timed out. please try a shorter clip or lower settings.",
            view=None,
        )
    except (aiohttp.ClientError, KeyError, RuntimeError, TypeError, ValueError) as error:
        print(f"B2 upscale failed for user {interaction.user.id}: {error}")
        await interaction.edit_original_response(
            content=f"i couldn't finish that upscale: {str(error)[:300]}",
            view=None,
        )
    except (discord.HTTPException, OSError, json.JSONDecodeError) as error:
        print(f"B2 upscale failed for user {interaction.user.id}: {error}")
    finally:
        if job_id and not points_reserved:
            try:
                cleanup_timeout = aiohttp.ClientTimeout(total=30)
                async with aiohttp.ClientSession(timeout=cleanup_timeout) as session:
                    await session.delete(
                        modal_api_url(f"jobs/{job_id}"),
                        headers=headers,
                    )
            except (aiohttp.ClientError, asyncio.TimeoutError):
                pass

        if points_reserved and not result_delivered:
            try:
                restored_points = await asyncio.to_thread(
                    refund_points,
                    STAR_POINTS_PATH,
                    interaction.user.id,
                    UPSCALE_STAR_POINT_COST,
                )
                print(
                    f"Refunded {UPSCALE_STAR_POINT_COST} star points to "
                    f"user {interaction.user.id}; balance is {restored_points}."
                )
            except (OSError, json.JSONDecodeError, ValueError) as refund_error:
                print(
                    f"CRITICAL: Could not refund upscale charge for "
                    f"user {interaction.user.id}: {refund_error}"
                )


@client.tree.command(
    name="upscale_access",
    description="grant or revoke video enhancer access for a member (admin only).",
)
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    user="the member whose enhancer access should change",
    enabled="allow this member to use /upscale",
)
async def upscale_access(
    interaction: discord.Interaction,
    user: discord.Member,
    enabled: bool = True,
):
    """Manage the persistent Bot3 video-enhancer allowlist."""
    if not is_star_admin(interaction):
        await interaction.response.send_message(
            "only a server administrator can manage video enhancer access.",
            ephemeral=True,
        )
        return

    if user.bot:
        await interaction.response.send_message(
            "bot accounts cannot be granted video enhancer access.",
            ephemeral=True,
        )
        return

    user_key = str(user.id)
    if enabled:
        UPSCALE_ACCESS.add(user_key)
        action = "granted to"
    else:
        UPSCALE_ACCESS.discard(user_key)
        action = "revoked from"

    try:
        save_upscale_access(UPSCALE_ACCESS)
    except OSError:
        logging.exception("Could not save upscale access list")
        await interaction.response.send_message(
            "I couldn't save the enhancer access change. Check the bot's file permissions.",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(
        f"video enhancer access {action} {user.mention}.",
        ephemeral=True,
    )

@client.tree.command(
    name="starfind",
    description="search scenepacks or audio (4 free daily; then 2 star points each).",
)
@app_commands.describe(
    query="the topic, character, celebrity, or song to search for.",
    resource_type="choose whether to search for a scenepack or audio.",
)
@app_commands.choices(resource_type=[
    app_commands.Choice(name="scenepack", value="scenepack"),
    app_commands.Choice(name="audio", value="audio"),
])
async def starfind(
    interaction: discord.Interaction,
    query: str,
    resource_type: app_commands.Choice[str],
):
    """The slash command implementation for /starfind."""
    if interaction.channel_id not in SEARCH_CHANNEL_IDS:
        await interaction.response.send_message(
            "resource searches only work in <#1455036452525183099> or <#1261026210301870271>."
        )
        return

    query = " ".join((query or "").split())
    if not query or len(query) > 200:
        await interaction.response.send_message(
            "please enter a search between 1 and 200 characters.",
            ephemeral=True,
        )
        return

    await interaction.response.defer()
    selected_resource_type = resource_type.value
    _, resolved_resource_type = resolve_resource_search(query, selected_resource_type)

    search_day = datetime.now(STARFIND_TIMEZONE).date()
    charged_points = False
    remaining_points = None
    daily_search_count = 0
    async with STARFIND_BILLING_LOCK:
        try:
            previous_searches = await asyncio.to_thread(
                get_daily_search_count,
                STARFIND_USAGE_PATH,
                interaction.user.id,
                search_day,
            )
            if previous_searches >= STARFIND_FREE_SEARCHES_PER_DAY:
                charged_points, remaining_points = await asyncio.to_thread(
                    reserve_points,
                    STAR_POINTS_PATH,
                    interaction.user.id,
                    STARFIND_STAR_POINT_COST,
                )
                if not charged_points:
                    await interaction.followup.send(
                        "you don't have enough star points to make another request. "
                        "go to <#1534941159430946937> to see how to earn points! "
                        "(boosters get unlimited search quota)",
                        ephemeral=True,
                    )
                    return

            try:
                daily_search_count = await asyncio.to_thread(
                    record_search,
                    STARFIND_USAGE_PATH,
                    interaction.user.id,
                    search_day,
                )
            except Exception:
                if charged_points:
                    try:
                        await asyncio.to_thread(
                            refund_points,
                            STAR_POINTS_PATH,
                            interaction.user.id,
                            STARFIND_STAR_POINT_COST,
                        )
                    except Exception:
                        logging.exception(
                            "Could not refund failed /starfind admission for user %s",
                            interaction.user.id,
                        )
                        await interaction.followup.send(
                            "i couldn't save this search after reserving its star points. "
                            "the search did not run; please contact an administrator to "
                            "check the charge.",
                            ephemeral=True,
                        )
                        return
                raise
        except Exception:
            logging.exception("Could not authorize /starfind for user %s", interaction.user.id)
            await interaction.followup.send(
                "i couldn't check your daily searches or star points right now. "
                "you were not charged; please try again shortly.",
                ephemeral=True,
            )
            return

    if charged_points:
        billing_note = (
            f"**{STARFIND_STAR_POINT_COST} star points** were deducted "
            f"(remaining: **{remaining_points}**)."
        )
    else:
        billing_note = (
            f"free search **{daily_search_count}/{STARFIND_FREE_SEARCHES_PER_DAY}** today."
        )

    loop = asyncio.get_running_loop()
    results = await loop.run_in_executor(
        None,
        search_resources,
        query,
        selected_resource_type,
    )

    if results:
        results = [item for item in results if 'mega.nz' not in item.get('link', '')]

    if results is None:
        if resolved_resource_type == "font":
            await interaction.followup.send(
                f"font search is unavailable right now. please try again later.\n\n{billing_note}"
            )
            return
        await interaction.followup.send(
            "all search-provider requests have been used for today. "
            "<@849354637861191742> has been notified. wait until tomorrow, or open a "
            f"<#1456711411177750730> to discuss getting expanded access.\n\n{billing_note}"
        )
        return

    if not results:
        await interaction.followup.send(
            f"couldn't find any {resolved_resource_type}s for '{query}'.\n\n{billing_note}"
        )
        return

    if resolved_resource_type == "scenepack":
        view = SceneSearchView(results, query, billing_note)
        await interaction.edit_original_response(content=None, embeds=[], view=view)
    else:
        view = PaginationView(
            interaction,
            results,
            query,
            resolved_resource_type,
            message_content=billing_note,
        )
        await view.update_message()



FONT_STYLE_SUGGESTIONS = (
    "handwritten", "calligraphy", "serif", "sans serif", "bubble",
    "gothic", "y2k", "retro", "futuristic", "pixel", "graffiti",
    "grunge", "horror", "typewriter", "minimalist",
)


async def font_style_autocomplete(
    interaction: discord.Interaction, current: str,
) -> list[app_commands.Choice[str]]:
    current = current.strip().lower()
    return [
        app_commands.Choice(name=style, value=style)
        for style in FONT_STYLE_SUGGESTIONS if current in style
    ]


@client.tree.command(name="fontfind", description="find fonts by name or style (shares starfind's daily allowance).")
@app_commands.describe(
    style="choose a suggested style or type your own description",
    mood="the feeling: dreamy, playful, dramatic, elegant",
    language="language or alphabet the font should support",
    name="a specific font name or a font you want something similar to",
)
@app_commands.autocomplete(style=font_style_autocomplete)
async def fontfind(
    interaction: discord.Interaction,
    style: str | None = None,
    mood: str | None = None,
    language: str | None = None,
    name: str | None = None,
):
    has_font_provider = bool(
        (FONT_GOOGLE_API_KEYS and FONT_SEARCH_ENGINE_IDS)
        or FIRECRAWL_API_KEYS
        or SERPER_API_KEYS
        or TAVILY_API_KEYS
        or SERPAPI_API_KEYS
    )
    if not has_font_provider:
        await interaction.response.send_message(
            "font search needs FONT_GOOGLE_API_KEYS + FONT_SEARCH_ENGINE_IDS or a fallback key (FIRECRAWL_API_KEY, SERPER_API_KEY, TAVILY_API_KEY, or SERPAPI_API_KEY) in Bot3's environment. "
            "ask the bot owner to configure one and restart Bot3. you were not charged.",
            ephemeral=True,
        )
        return
    parts = [" ".join((value or "").split()) for value in (
        style, mood, language, name,
    )]
    query = " ".join(part for part in parts if part)
    if not query:
        await interaction.response.send_message(
            "fill in at least one font category. you can leave the others blank.", ephemeral=True,
        )
        return
    await starfind.callback(interaction, query, app_commands.Choice(name="font", value="font"))


@client.tree.command(name="audiomatch", description="find edit audios by genre or mood (shares starfind's daily allowance).")
@app_commands.describe(
    genre="a music genre, such as r&b, pop, phonk, or indie",
    mood="the feeling you want, such as dreamy, sad, energetic, or dramatic",
)
async def audiomatch(interaction: discord.Interaction, genre: str | None = None, mood: str | None = None):
    genre = " ".join((genre or "").split())
    mood = " ".join((mood or "").split())
    if not genre and not mood:
        await interaction.response.send_message("enter a genre, a mood, or both to find matching edit audios.", ephemeral=True)
        return
    query = " ".join(part for part in (genre, mood) if part)
    await starfind.callback(interaction, query, app_commands.Choice(name="audio", value="audio"))


if __name__ == "__main__":
    client.run(DISCORD_TOKEN)
