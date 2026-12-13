import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import error_logger
error_logger.setup()

import discord
from discord import app_commands, ui
import math, re
from urllib.parse import urlparse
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

load_dotenv(dotenv_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'), override=False)
load_dotenv(override=False)

try:
    from secure_credentials_loader import get_secure_credentials
    creds = get_secure_credentials('bot3', ['discord_token'])
    DISCORD_TOKEN = creds.get('discord_token')
except Exception:
    DISCORD_TOKEN = None

if not DISCORD_TOKEN:
    DISCORD_TOKEN = os.getenv("DISCORD_TOKEN").strip() if os.getenv("DISCORD_TOKEN") else None

GOOGLE_API_KEYS_STR = os.getenv("GOOGLE_API_KEYS")
SEARCH_ENGINE_IDS_STR = os.getenv("SEARCH_ENGINE_IDS")
BOT_OWNER_ID = int(os.getenv("BOT_OWNER_ID", "849354637861191742"))
MODAL_UPSCALE_URL = (os.getenv("MODAL_UPSCALE_URL") or "").strip()
MODAL_UPLOAD_URL = (os.getenv("MODAL_UPLOAD_URL") or "").strip().rstrip("/")
MODAL_PROXY_TOKEN_ID = (os.getenv("MODAL_PROXY_TOKEN_ID") or "").strip()
MODAL_PROXY_TOKEN_SECRET = (os.getenv("MODAL_PROXY_TOKEN_SECRET") or "").strip()

if not all([DISCORD_TOKEN, GOOGLE_API_KEYS_STR, SEARCH_ENGINE_IDS_STR]):
    print("FATAL: Missing one or more required environment variables (DISCORD_TOKEN, GOOGLE_API_KEYS, SEARCH_ENGINE_IDS).")
    exit()

GOOGLE_API_KEYS = [key.strip() for key in GOOGLE_API_KEYS_STR.strip('\"\'').split(',')]
SEARCH_ENGINE_IDS = [id.strip() for id in SEARCH_ENGINE_IDS_STR.strip('\"\'').split(',')]

api_key_cycler = cycle(GOOGLE_API_KEYS)
search_id_cycler = cycle(SEARCH_ENGINE_IDS)
FONT_GOOGLE_API_KEYS = [value.strip() for value in (os.getenv("FONT_GOOGLE_API_KEYS") or "").strip("\"'").split(',') if value.strip()]
FONT_SEARCH_ENGINE_IDS = [value.strip() for value in (os.getenv("FONT_SEARCH_ENGINE_IDS") or "").strip("\"'").split(',') if value.strip()]
font_api_key_cycler = cycle(FONT_GOOGLE_API_KEYS)
font_search_id_cycler = cycle(FONT_SEARCH_ENGINE_IDS)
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
client = community.bot

# Keep Bot3's existing handlers for commands that both bots provided.
for command_name in ("starpoints", "viewbalance", "sync-star-points", "grant-role-stars"):
    client.tree.remove_command(command_name)


@client.listen("on_ready")
async def sync_resource_points():
    await asyncio.to_thread(sync_all_points, STAR_POINTS_PATH)


def is_star_admin(interaction: discord.Interaction) -> bool:
    return bool(
        interaction.guild
        and is_trusted_guild(interaction.guild, interaction.client, (1455036452525183099,))
        and (
            interaction.user.id == BOT_OWNER_ID
            or getattr(interaction.user.guild_permissions, "administrator", False)
        )
    )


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


def is_scenepack_result_url(value: str) -> bool:
    """Return whether a scenepack result is hosted by an approved platform."""
    if not is_safe_result_url(value):
        return False
    hostname = (urlparse(value).hostname or "").lower()
    return any(hostname == domain or hostname.endswith(f".{domain}") for domain in SCENEPACK_RESULT_DOMAINS)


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


def resolve_resource_search(query: str, resource_type: str | None = None) -> tuple[str, str]:
    """Build the search query using the selected resource type."""
    normalized_query = " ".join((query or "").split())[:200]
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
    search_query = f"{cleaned_query} {RESOURCE_KEYWORDS[resolved_type]}".strip()
    if resolved_type == "scenepack":
        search_query += " (site:instagram.com OR site:youtube.com OR site:youtu.be)"
    return search_query, resolved_type


def search_resources(query: str, resource_type: str | None):
    """
    Searches for a resource type on the configured Google Programmable Search engines.
    """
    search_query, resolved_type = resolve_resource_search(query, resource_type)

    if resolved_type == "font":
        if not FONT_GOOGLE_API_KEYS or not FONT_SEARCH_ENGINE_IDS:
            return None
        keys, key_cycle, engine_cycle = FONT_GOOGLE_API_KEYS, font_api_key_cycler, font_search_id_cycler
    else:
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
                results = [item for item in results if is_scenepack_result_url(item.get("link", ""))]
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
            print(f"A network error occurred: {e}")
            continue # Try the next key
        except HttpError as e:
            try:
                content = getattr(e, 'content', None)
                resp = getattr(e, 'resp', None)
                status = getattr(resp, 'status', None)
                ctype = resp.get('content-type') if resp and hasattr(resp, 'get') else None
                print(f"HttpError (status={status}, content-type={ctype}): {content}")
            except Exception:
                print(f"HttpError: {e}")
            continue
        except Exception as e:
            print(f"An API error occurred with the current key/ID: {e}")
            continue

    print("All API keys/Search IDs failed.")
    return None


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
        super().__init__(timeout=180.0)
        self.interaction = interaction
        self.results = results
        self.query = query
        self.resource_type = resource_type
        self.message_content = message_content
        self.results_per_page = results_per_page
        self.total_pages = math.ceil(len(self.results) / self.results_per_page)
        self.current_page = 1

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
            display_link = item.get('displayLink', '')
            source = sanitize_text(display_link or urlparse(link).hostname or "unknown")[:100]
            source_text = f"{display_link} {link}".lower()
            if 'youtube.com' in source_text or 'youtu.be' in source_text:
                source = "youtube"
            elif 'instagram.com' in source_text:
                source = "instagram"
            elif 'tiktok.com' in source_text:
                source = "tiktok"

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

        if self.resource_type == "scenepack":
            extractor_link = "**☆ [extract scp links here](https://starchives.cc/extractor)**"
            embed.add_field(name="───── ⋆⋅☆⋅⋆ ─────", value=extractor_link, inline=False)
        elif self.resource_type == "font":
            embed.description = "Font pages matching your search description. Check each font's license before using it."
        elif self.resource_type == "audio":
            embed.description = "Search matches, not audio recognition. Open a result to listen and check usage rights."

        embed.set_footer(text=f"Page {self.current_page}/{self.total_pages} | Requested by {self.interaction.user.display_name}")
        return embed

    async def update_message(self):
        """Updates the original message with the new embed and button states."""
        embed = await self.create_embed()
        await self.interaction.edit_original_response(
            content=self.message_content,
            embed=embed,
            view=self,
        )

    @ui.button(label="previous", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.defer()
        self.current_page -= 1
        await self.update_message()

    @ui.button(label="next", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.defer()
        self.current_page += 1
        await self.update_message()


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
    if not FONT_GOOGLE_API_KEYS or not FONT_SEARCH_ENGINE_IDS:
        await interaction.response.send_message(
            "font search needs FONT_GOOGLE_API_KEYS and FONT_SEARCH_ENGINE_IDS in Bot3's environment. "
            "ask the bot owner to configure them and restart Bot3. you were not charged.",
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
