import sys
import os
_bot2_dir = os.path.dirname(os.path.abspath(__file__))
if _bot2_dir not in sys.path:
    sys.path.insert(0, _bot2_dir)
sys.path.append(os.path.dirname(_bot2_dir))
import error_logger
error_logger.setup()

from dotenv import load_dotenv
if not os.path.exists('/run/secrets'):
    load_dotenv(dotenv_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'), override=False)
    load_dotenv(override=False)

from security_config import (
    security_config, rate_limiter, audit_logger, 
    require_permission, check_rate_limit, SecurityAuditLogger
)

import discord
from discord import app_commands, Interaction
from discord.ext import commands, tasks
import random
import string
import os
import aiohttp
from urllib.parse import urlparse, unquote
import json
import time
from typing import Any, Callable, Optional, cast
from utils import sanitize_text, load_json, save_json
from bot_access import is_trusted_guild
from shared_star_points import (
    add_points_for_users as add_shared_points_for_users,
    add_points as add_shared_points,
    get_points as get_shared_points,
    load_points as load_shared_points,
    remove_points as remove_shared_points,
    save_points as save_shared_points,
    sync_points as sync_shared_points,
)
import hashlib
import logging
import ipaddress
import re
import socket

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler()
    ]
)

script_dir = os.path.dirname(os.path.abspath(__file__))

def validate_url(url: str, allow_localhost: bool = False) -> bool:
    """
    Validate URL to prevent SSRF attacks and other security issues
    """
    if not url or not isinstance(url, str):
        return False
    url = url.strip()
    if len(url) > 2048 or any(ch in url for ch in ("\r", "\n", "\t")):
        return False

    # Basic URL format validation
    if not re.match(r'^https?://', url, re.IGNORECASE):
        return False

    try:
        parsed = urlparse(url)
        
        # Check for valid scheme
        if parsed.scheme.lower() not in ['http', 'https']:
            return False
        if parsed.username or parsed.password:
            return False
        if parsed.port is not None and parsed.port not in (80, 443):
            return False
        
        # Check for hostname
        if not parsed.hostname:
            return False
        
        # Resolve hostname to IP to check for private networks
        try:
            addr_infos = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
            resolved_ips = {info[4][0] for info in addr_infos}
            if not resolved_ips:
                return False
            
            # Block private, loopback, and multicast addresses unless explicitly allowed
            if not allow_localhost:
                for ip in resolved_ips:
                    ip_obj = ipaddress.ip_address(ip)
                    if (ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or
                        ip_obj.is_multicast or ip_obj.is_reserved or ip_obj.is_unspecified):
                        audit_logger.log_security_event("BLOCKED_PRIVATE_IP", {
                            "url": url,
                            "resolved_ip": str(ip)
                        })
                        return False
                    
        except (socket.gaierror, ValueError, ipaddress.AddressValueError):
            # If we can't resolve, block it
            return False
        
        # Block dangerous protocols and fragments
        dangerous_patterns = [
            'javascript:', 'data:', 'file:', 'ftp:', 'gopher:',
            'ldap:', 'dict:', 'sftp:', 'imap:', 'pop3:'
        ]
        
        if any(url.lower().startswith(pattern) for pattern in dangerous_patterns):
            return False
            
        # Additional hostname validation
        if any(char in parsed.hostname for char in ['<', '>', '"', "'", '&']):
            return False
            
        return True
        
    except Exception as e:
        audit_logger.log_security_event("URL_VALIDATION_ERROR", {
            "url": url,
            "error": str(e)
        })
        return False

def normalize_public_url(raw_url: Any, allow_localhost: bool = False) -> Optional[str]:
    """Return a validated public HTTP(S) URL, adding https:// for bare domains."""
    if raw_url is None:
        return None
    url = str(raw_url).strip()
    if not url:
        return None
    if not re.match(r'^https?://', url, re.IGNORECASE):
        url = f"https://{url}"
    return url if validate_url(url, allow_localhost=allow_localhost) else None


def extract_markdown_url(value: Any) -> str:
    """Extract the URL from simple [label](url) markdown, otherwise return text."""
    text = str(value or "").strip()
    match = re.fullmatch(r"\[[^\]]+\]\(([^)\r\n]+)\)", text)
    return match.group(1).strip() if match else text

def sanitize_filename(filename: str) -> str:
    """
    Sanitize filename to prevent path traversal attacks
    """
    if not filename:
        return ""

    # Remove path components
    filename = os.path.basename(filename)

    # Remove dangerous characters
    dangerous_chars = ['<', '>', ':', '"', '|', '?', '*', '\\', '/', '\0']
    for char in dangerous_chars:
        filename = filename.replace(char, '_')
    
    # Limit length
    if len(filename) > 255:
        filename = filename[:255]
    
    return filename

try:
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from secure_credentials_loader import get_secure_credentials
    creds = get_secure_credentials('bot2', ['discord_token'])
    DISCORD_TOKEN = creds.get('discord_token')
except Exception:
    DISCORD_TOKEN = None

if not DISCORD_TOKEN:
    DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
OR_API_KEY = os.getenv("OR_API_KEY")
MODEL = os.getenv("MODEL", "anthropic/claude-3-haiku")
BOT_OWNER_ID = os.getenv("BOT_OWNER_ID", "").strip()

def check_bot_owner_permission(interaction):
    """Check if user has bot owner permissions using security framework"""
    user_roles = {role.id for role in getattr(interaction.user, 'roles', [])}
    return security_config.has_permission(interaction.user.id, user_roles, 'admin_commands')


def is_bot_owner(interaction):
    """Return true only for the configured owner, not delegated admins."""
    return interaction.user.id == security_config.bot_owner_id


def check_star_admin_permission(interaction):
    """Allow the bot owner or a Discord server administrator to manage stars."""
    if interaction.guild is None:
        return False
    if not is_trusted_guild(interaction.guild, interaction.client, (REQUEST_MONITOR_FORUM_ID,)):
        return False
    return (
        check_bot_owner_permission(interaction)
        or bool(getattr(interaction.user.guild_permissions, "administrator", False))
    )

def check_moderator_permission(interaction):
    """Check if user has moderator permissions"""
    if interaction.guild is None:
        return False
    if not is_trusted_guild(interaction.guild, interaction.client, (REQUEST_MONITOR_FORUM_ID,)):
        return False
    user_roles = {role.id for role in getattr(interaction.user, 'roles', [])}
    return (check_star_admin_permission(interaction) or
            security_config.has_permission(interaction.user.id, user_roles, 'manage_tickets') or
            interaction.user.id == interaction.guild.owner_id or
            any(role.id == PRESET_MODERATOR_ROLE_ID for role in getattr(interaction.user, 'roles', [])))


async def trusted_admin_app_check(interaction):
    if check_star_admin_permission(interaction):
        return True
    await interaction.response.send_message(
        "only administrators in the trusted home server can use this command.", ephemeral=True,
    )
    return False

def safe_int_env(var_name: str, default: int = 0) -> int:
    """Safely convert environment variable to int, handling malformed values."""
    value = os.getenv(var_name, str(default))
    try:
        return int(value)
    except ValueError:
        print(f"Warning: Invalid value for {var_name}: '{value}'. Using default: {default}")
        return default

SUGGESTION_CHANNEL_ID = safe_int_env("SUGGESTION_CHANNEL_ID")
PRESET_APPROVAL_CHANNEL_ID = safe_int_env("PRESET_APPROVAL_CHANNEL_ID")
PRESET_MODERATOR_ROLE_ID = safe_int_env("PRESET_MODERATOR_ROLE_ID")
SHINE_CHANNEL_ID = safe_int_env("SHINE_CHANNEL_ID")
HELP_CHANNEL_ID = safe_int_env("HELP_CHANNEL_ID")
OPINIONS_CHANNEL_ID = safe_int_env("OPINIONS_CHANNEL_ID")
RESOURCE_REQUEST_CHANNEL_ID = safe_int_env("RESOURCE_REQUEST_CHANNEL_ID")
STAFF_APPLY_CHANNEL_ID = safe_int_env("STAFF_APPLY_CHANNEL_ID")
SUPERNOVA_INFO_CHANNEL_ID = safe_int_env("SUPERNOVA_INFO_CHANNEL_ID")
SUPERNOVA_APPROVAL_CHANNEL_ID = safe_int_env("SUPERNOVA_APPROVAL_CHANNEL_ID")
OPINIONS_ROLE_ID = safe_int_env("OPINIONS_ROLE_ID")
WORK_AD_THREAD_ID = safe_int_env("WORK_AD_THREAD_ID")
WORK_AD_CHANNEL_ID = safe_int_env("WORK_AD_CHANNEL_ID")
WORK_AD_APPROVAL_CHANNEL_ID = safe_int_env("WORK_AD_APPROVAL_CHANNEL_ID")
HELP_EDIT_ROLE_ID = safe_int_env("HELP_EDIT_ROLE_ID")
TRIVIA_GAMES_CHANNEL_ID = safe_int_env("TRIVIA_GAMES_CHANNEL_ID")
CATEGORY_CAPCUT_CHANNEL_ID = safe_int_env("CATEGORY_CAPCUT_CHANNEL_ID")
CATEGORY_ALIGHT_MOTION_CHANNEL_ID = safe_int_env("CATEGORY_ALIGHT_MOTION_CHANNEL_ID")
CATEGORY_VIDEOSTAR_CHANNEL_ID = safe_int_env("CATEGORY_VIDEOSTAR_CHANNEL_ID")
CATEGORY_AFTER_EFFECTS_CHANNEL_ID = safe_int_env("CATEGORY_AFTER_EFFECTS_CHANNEL_ID")
CATEGORY_BLURRR_CHANNEL_ID = safe_int_env("CATEGORY_BLURRR_CHANNEL_ID")
AUDIO_SFX_CHANNEL_ID = safe_int_env("AUDIO_SFX_CHANNEL_ID")
AUDIO_AESTHETIC_CHANNEL_ID = safe_int_env("AUDIO_AESTHETIC_CHANNEL_ID")
AUDIO_MASHUP_CHANNEL_ID = safe_int_env("AUDIO_MASHUP_CHANNEL_ID")
AUDIO_VELOCITY_CHANNEL_ID = safe_int_env("AUDIO_VELOCITY_CHANNEL_ID")
AUDIO_SOFT_CHANNEL_ID = safe_int_env("AUDIO_SOFT_CHANNEL_ID")
AUDIO_HOT_CHANNEL_ID = safe_int_env("AUDIO_HOT_CHANNEL_ID")
# New channel IDs as specified
SCENEPACK_MOVIES_CHANNEL_ID = 1525959864269013174
SCENEPACK_TV_CHANNEL_ID = 1525959918711210024
SCENEPACK_CELEB_CHANNEL_ID = 1525960040618524822

SCENEPACK_CHANNELS = {
    "movie": SCENEPACK_MOVIES_CHANNEL_ID,
    "movies": SCENEPACK_MOVIES_CHANNEL_ID,
    "tv": SCENEPACK_TV_CHANNEL_ID,
    "celeb": SCENEPACK_CELEB_CHANNEL_ID,
    "misc": SCENEPACK_CELEB_CHANNEL_ID,
}

SCENEPACK_CATEGORY_LABELS = {
    "movie": "movie scenes",
    "movies": "movie scenes",
    "tv": "tv scenes",
    "celeb": "celeb / misc scenes", 
    "misc": "celeb / misc scenes",
}

def resolve_scenepack_category(raw: str):
    """Return (key, label, channel_id) for a raw category string, or (None, None, None)."""
    r = raw.lower().strip()
    # Check for exact matches first, then partial matches
    for key in ("movie", "movies", "tv", "celeb", "misc"):
        if key == r or key in r:
            return key, SCENEPACK_CATEGORY_LABELS[key], SCENEPACK_CHANNELS[key]
    return None, None, None

def make_scenepack_code(category_key: str, title: str) -> str:
    """Generate a short code like TV-STRTHNGS-A1B2 from category + title."""
    prefix_map = {
        "movie": "MOV", 
        "movies": "MOV",
        "tv": "TV", 
        "celeb": "CLB", 
        "misc": "MSC"
    }
    prefix = prefix_map.get(category_key, "SCP")
    slug = "".join(c.upper() for c in title if c.isalnum())[:8]
    suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return f"{prefix}-{slug}-{suffix}"
SUPERNOVA_PRIORITY_CHANNEL_ID = safe_int_env("SUPERNOVA_PRIORITY_CHANNEL_ID")

AUDIO_CATEGORY_CHANNELS = {
    "sound effects": AUDIO_SFX_CHANNEL_ID,
    "aesthetic": AUDIO_AESTHETIC_CHANNEL_ID,
    "mashup": AUDIO_MASHUP_CHANNEL_ID,
    "velocity": AUDIO_VELOCITY_CHANNEL_ID,
    "soft": AUDIO_SOFT_CHANNEL_ID,
    "hot": AUDIO_HOT_CHANNEL_ID,
}

MASTERLIST_FILE = os.path.join(script_dir, "masterlist.json")
CUSTOM_COMMANDS_FILE = os.path.join(script_dir, "commands.json")
EDITJAR_FILE = os.path.join(script_dir, "editjar.json")
SCENEPACKS_FILE = os.path.join(script_dir, "scenepacks.json")
AUDIOS_FILE = os.path.join(script_dir, "audios.json")
TRIVIA_PATH = os.path.join(script_dir, "trivia_questions.json")
TRIVIA_DROP_CONFIG_PATH = os.path.join(script_dir, "trivia_drop_config.json")
RESOURCE_CHANNEL_CONFIG_PATH = os.path.join(script_dir, "resource_channel_config.json")
STAR_POINTS_PATH = os.getenv(
    "STAR_POINTS_PATH",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "star_points.json"),
)
LEGACY_BOT4_STAR_POINTS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Bot4", "star_points.json")
REQUEST_MONITOR_FORUM_ID = 1542310667615473674
_request_monitor_posted_threads = set()
EMOJIS = ["", "", "", "", "", "", "️", ""]

_recent_posts = {}

def _make_post_key(channel_id: int, content: str) -> str:
    h = hashlib.sha256()
    h.update(f"{channel_id}:{content}".encode('utf-8'))
    return h.hexdigest()

def is_recent_duplicate(channel_id: int, content: str, window_seconds: int = 300) -> bool:
    """Return True if the same content was posted to the same channel within window_seconds.
    If not a duplicate, record the post and return False.
    """
    try:
        key = _make_post_key(channel_id, content)
        now = time.time()
        ts = _recent_posts.get(key)
        if ts and now - ts < window_seconds:
            return True
        _recent_posts[key] = now
        if len(_recent_posts) > 2000:
            cutoff = now - (window_seconds * 4)
            for k, v in list(_recent_posts.items()):
                if v < cutoff:
                    del _recent_posts[k]
        return False
    except Exception:
        logging.exception("is_recent_duplicate encountered an unexpected error")
        return False

def _normalize_star_points(data: dict) -> dict:
    normalized = {}
    for user_id, points in (data or {}).items():
        try:
            normalized[str(user_id)] = int(points)
        except (TypeError, ValueError):
            normalized[str(user_id)] = 0
    return normalized


def load_star_points():
    """Load shared star points, merging any legacy Bot4 points file."""
    star_data = _normalize_star_points(load_shared_points(STAR_POINTS_PATH))
    legacy_data = _normalize_star_points(load_json(LEGACY_BOT4_STAR_POINTS_PATH))

    changed = False
    for user_id, points in legacy_data.items():
        if points > star_data.get(user_id, 0):
            star_data[user_id] = points
            changed = True

    if changed:
        save_star_points(star_data)

    return star_data

def save_star_points(data: dict):
    str_data = _normalize_star_points(data)
    save_shared_points(str_data, STAR_POINTS_PATH)


def load_trivia_questions() -> list:
    """Load only valid trivia question records from Bot2's question bank."""
    data = load_json(TRIVIA_PATH)
    if not isinstance(data, list):
        return []
    return [
        question for question in data
        if isinstance(question, dict)
        and isinstance(question.get("question"), str)
        and isinstance(question.get("answer"), str)
        and isinstance(question.get("options"), dict)
        and question["answer"] in question["options"]
    ]


def load_trivia_drop_config() -> dict:
    defaults = {
        "enabled": False,
        "guild_id": 0,
        "channel_id": 0,
        "interval_minutes": 5,
        "chance_percent": 5.0,
        "next_allowed_at": 0.0,
    }
    data = load_json(TRIVIA_DROP_CONFIG_PATH)
    if not isinstance(data, dict):
        return defaults
    config = {**defaults, **data}
    try:
        config["guild_id"] = int(config["guild_id"] or 0)
        config["channel_id"] = int(config["channel_id"] or 0)
        config["interval_minutes"] = max(1, min(10080, int(config["interval_minutes"])))
        config["chance_percent"] = max(0.1, min(100.0, float(config["chance_percent"])))
        config["next_allowed_at"] = float(config["next_allowed_at"] or 0.0)
        config["enabled"] = bool(config["enabled"])
    except (TypeError, ValueError):
        return defaults
    return config


def is_messageable(channel: Any) -> bool:
    return channel is not None and hasattr(channel, "send")


def get_messageable_channel(channel: Any) -> Optional[discord.abc.Messageable]:
    if not is_messageable(channel):
        return None
    return cast(discord.abc.Messageable, channel)


def get_interaction_member(interaction: Interaction) -> Optional[discord.Member]:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return None
    return interaction.user


def load_resource_channel_config() -> dict:
    """Load per-server resource post-channel overrides."""
    data = load_json(RESOURCE_CHANNEL_CONFIG_PATH)
    return data if isinstance(data, dict) else {}


def get_configured_resource_channel_id(guild_id: Optional[int], resource_type: str) -> Optional[int]:
    """Return a server's configured channel for a resource type, if present."""
    if not guild_id or resource_type not in {"preset", "audio", "scenepack"}:
        return None
    guild_config = load_resource_channel_config().get(str(guild_id), {})
    if not isinstance(guild_config, dict):
        return None
    try:
        channel_id = int(guild_config.get(resource_type) or 0)
    except (TypeError, ValueError):
        return None
    return channel_id or None


def get_resource_post_channel_id(
    guild_id: Optional[int],
    resource_type: str,
    fallback_channel_id: Optional[int] = None,
) -> Optional[int]:
    """Use a server override first, then the existing category destination."""
    return get_configured_resource_channel_id(guild_id, resource_type) or fallback_channel_id


def set_resource_post_channel(guild_id: int, resource_type: str, channel_id: Optional[int]) -> bool:
    """Set or clear one per-server resource post-channel override."""
    config = load_resource_channel_config()
    guild_key = str(guild_id)
    guild_config = config.get(guild_key, {})
    if not isinstance(guild_config, dict):
        guild_config = {}

    if channel_id:
        guild_config[resource_type] = int(channel_id)
    else:
        guild_config.pop(resource_type, None)

    if guild_config:
        config[guild_key] = guild_config
    else:
        config.pop(guild_key, None)
    return bool(save_json(RESOURCE_CHANNEL_CONFIG_PATH, config))


def get_messageable_channel_from_guild(interaction: Interaction, channel_id: int) -> Optional[discord.abc.Messageable]:
    if interaction.guild is None:
        return None
    channel = interaction.guild.get_channel(channel_id)
    return get_messageable_channel(channel)


async def get_messageable_client_channel(channel_id: int, client: Any) -> Optional[discord.abc.Messageable]:
    channel = client.get_channel(channel_id)
    if channel is None:
        try:
            channel = await client.fetch_channel(channel_id)
        except Exception:
            return None
    return get_messageable_channel(channel)


def get_audio_category_channel_id(category: str) -> Optional[int]:
    if not category:
        return None
    cat_lower = str(category).lower().strip()
    for key, val in AUDIO_CATEGORY_CHANNELS.items():
        if not val:
            continue
        if key == cat_lower or key in cat_lower or cat_lower in key:
            return val
    return None



def convert_drive_url(u: str) -> str:
    try:
        from urllib.parse import urlparse, parse_qs
        p = urlparse(u)
        if 'drive.google.com' in p.netloc:
            if '/file/d/' in p.path:
                file_id = p.path.split('/file/d/')[1].split('/')[0]
                return f'https://drive.google.com/uc?export=download&id={file_id}'
            qs = parse_qs(p.query)
            fid = qs.get('id', [None])[0]
            if fid:
                return f'https://drive.google.com/uc?export=download&id={fid}'
    except Exception:
        pass
    return u

def is_direct_audio_url(url: str) -> bool:
    lower = str(url or "").lower()
    return lower.endswith((".mp3", ".wav", ".ogg", ".m4a"))

intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True
intents.members = True

class MyBot(commands.Bot):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.config = {
            "BOT_OWNER_ID": BOT_OWNER_ID,
        }
        self.session = None
        self.custom_commands = self.load_custom_commands()
        self.sticky_messages = {}
        self.trivia_questions = load_trivia_questions()
        self.trivia_drop_config = load_trivia_drop_config()

    async def setup_hook(self):
        self.session = aiohttp.ClientSession()

        # Bot4 games and features are now integrated directly into star.py
        # The following commands are available:
        # - Trivia: /editq, /leaderboard
        # - Games: /guessnumber, /wordscramble, /editquiz, /techidentify
        # - Custom Games: /makegame, /addquestion, /listgames, /playgame, /deletegame
        # - Requests: /req
        # - Tutorial Search: /how2
        # - Service Editor: /freeservice, /service_menu
        # - Work Ads: /post_work_ad_button
        # - Star Points: /balance, /addstar, /removestar, /viewbalance
        # - Shop: /shop, /showshop, /earnedit, /earnq

        try:
            synced = await self.tree.sync()
            print(f"Slash commands synced during startup: {len(synced)}")
        except Exception as e:
            print(f"Failed to sync slash commands during startup: {e}")

    async def close(self):
        if self.session and not self.session.closed:
            await self.session.close()
        await super().close()

    def load_custom_commands(self):
        return load_json(CUSTOM_COMMANDS_FILE)

    def save_custom_commands(self):
        save_json(CUSTOM_COMMANDS_FILE, self.custom_commands)

bot = MyBot(command_prefix="!", intents=intents)

def load_masterlist():
    data = load_json(MASTERLIST_FILE)
    if not data:
        return []
    return data if isinstance(data, list) else []

def url_has_video_extension(url):
    parsed = urlparse(url)
    path = unquote(parsed.path)
    ext = os.path.splitext(path)[1].lower()
    return ext in ['.mp4', '.mov']

def stylize_response(text):
    emoji_tail = " ".join(random.sample(EMOJIS, k=random.randint(1, 2)))
    return text.lower().strip() + " " + emoji_tail

async def get_or_response(prompt):
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {OR_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 300,
        "temperature": 0.7
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, json=payload) as response:
            if response.status == 200:
                try:
                    data = await response.json()
                    return data["choices"][0]["message"]["content"]
                except (KeyError, IndexError, json.JSONDecodeError):
                    return "couldn’t parse the response "
            else:
                print(f"error: {response.status}, {await response.text()}")
                return "couldn’t get a response "

async def download_file_from_url(url, dest_path):
    """
    Securely download file from URL with validation
    """
    # Validate URL first
    safe_url = normalize_public_url(url)
    if not safe_url:
        audit_logger.log_security_event("BLOCKED_MALICIOUS_URL", {
            "url": url,
            "dest_path": dest_path
        })
        raise ValueError("Invalid or potentially malicious URL")
    
    # Sanitize destination path
    sanitized_dest = sanitize_filename(os.path.basename(dest_path))
    if not sanitized_dest:
        raise ValueError("Invalid destination filename")
    
    dest_path = os.path.join(os.path.dirname(dest_path), sanitized_dest)
    
    # Ensure destination is within allowed directory
    script_dir = os.path.dirname(os.path.abspath(__file__))
    abs_dest = os.path.abspath(dest_path)
    allowed_prefix = script_dir if script_dir.endswith(os.sep) else script_dir + os.sep
    if not abs_dest.startswith(allowed_prefix):
        audit_logger.log_security_event("PATH_TRAVERSAL_ATTEMPT", {
            "requested_path": dest_path,
            "sanitized_path": abs_dest
        })
        raise ValueError("Destination path not allowed")
    
    max_bytes = 100 * 1024 * 1024
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        async with session.get(safe_url, allow_redirects=False) as resp:
            if resp.status == 200:
                # Check content length to prevent huge downloads
                content_length = resp.headers.get('content-length')
                if content_length and int(content_length) > max_bytes:
                    raise ValueError("File too large")
                
                bytes_written = 0
                with open(abs_dest, 'wb') as f:
                    async for chunk in resp.content.iter_chunked(1024 * 1024):
                        bytes_written += len(chunk)
                        if bytes_written > max_bytes:
                            raise ValueError("File too large")
                        f.write(chunk)
            else:
                raise Exception(f"Failed to download file: {resp.status}")

class PresetRequestModal(discord.ui.Modal, title="submit a preset"):
    preset_title = discord.ui.TextInput(
        label="title of preset",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )

    social_media = discord.ui.TextInput(
        label="creator's socials & description",
        required=True,
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    category = discord.ui.TextInput(
        label="category",
        required=True,
        style=discord.TextStyle.short,
        max_length=50,
    )

    urls = discord.ui.TextInput(
        label="picture & preset links",
        required=True,
        style=discord.TextStyle.paragraph,
    )

    star_points = discord.ui.TextInput(
        label="star points for download (optional)",
        required=False,
        style=discord.TextStyle.short,
        max_length=5,
    )

    async def on_submit(self, interaction: Interaction):
        # Rate limiting for submissions
        user_identifier = f"preset_submit_{interaction.user.id}"
        if rate_limiter.is_rate_limited(user_identifier, max_attempts=3, time_window=300):
            await interaction.response.send_message(
                "You're submitting too frequently. Please wait before trying again.", 
                ephemeral=True
            )
            return
        
        approval_channel = get_messageable_channel_from_guild(interaction, PRESET_APPROVAL_CHANNEL_ID)
        if not approval_channel:
            await interaction.response.send_message(
                "Error: Preset approval channel not found or not messageable. Please contact an admin.",
                ephemeral=True
            )
            return

        url_lines = self.urls.value.strip().split('\n')
        picture_url = url_lines[0].strip() if len(url_lines) > 0 else ""
        preset_url = url_lines[1].strip() if len(url_lines) > 1 else ""

        # Validate URLs
        safe_picture_url = normalize_public_url(picture_url) if picture_url else None
        safe_preset_url = normalize_public_url(preset_url) if preset_url else None
        if picture_url and not safe_picture_url:
            await interaction.response.send_message(
                "Invalid picture URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
                ephemeral=True
            )
            return
            
        if preset_url and not safe_preset_url:
            await interaction.response.send_message(
                "Invalid preset URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
                ephemeral=True
            )
            return

        star_points_value = None
        if self.star_points.value and self.star_points.value.strip():
            try:
                star_points_value = int(self.star_points.value.strip())
                if star_points_value < 0 or star_points_value > 1000:  # Add upper limit
                    star_points_value = None
            except ValueError:
                pass

        embed = discord.Embed(
            title="new preset submission",
            color=discord.Color.dark_grey()
        )
        embed.add_field(name="title of preset", value=sanitize_text(self.preset_title.value).lower(), inline=False)
        embed.add_field(name="creator / socials", value=sanitize_text(self.social_media.value).lower(), inline=False)
        embed.add_field(name="category", value=sanitize_text(self.category.value).lower(), inline=False)
        embed.add_field(name="preset url", value=safe_preset_url or "n/a", inline=False)
        
        if star_points_value is not None:
            embed.add_field(name="star points reward", value=f"**{star_points_value}** points", inline=False)

        if safe_picture_url:
            embed.set_image(url=safe_picture_url)

        embed.set_footer(text=f"submitted by: {interaction.user.name} | id: {interaction.user.id}")

        view = PresetApprovalView()
        await approval_channel.send(embed=embed, view=view)

        await interaction.response.send_message(
            "your preset has been submitted for review",
            ephemeral=True
        )


class PresetDownloadView(discord.ui.View):
    def __init__(self, preset_url: Optional[str], preset_id: str, star_points_reward: Optional[int] = None):
        super().__init__(timeout=None)
        self.preset_url = normalize_public_url(preset_url)
        self.preset_id = preset_id
        self.star_points_reward = star_points_reward
        self.downloaded_users = set()
        
        if self.star_points_reward and self.star_points_reward > 0:
            star_button = discord.ui.Button(
                label=f"claim {self.star_points_reward} star points to download",
                style=discord.ButtonStyle.blurple,
                custom_id=f"claim_stars_{preset_id}".lower()
            )
            star_button.callback = self.claim_stars_callback
            self.add_item(star_button)
        else:
            if self.preset_url:
                dl_button = discord.ui.Button(label="download preset", url=self.preset_url, style=discord.ButtonStyle.link)
                self.add_item(dl_button)

    async def claim_stars_callback(self, interaction: discord.Interaction):
        user_id = interaction.user.id
        if user_id in self.downloaded_users:
            await interaction.response.send_message(
                f"you already claimed **{self.star_points_reward}** star points for this preset!",
                ephemeral=True
            )
            return
        
        reward = int(self.star_points_reward or 0)
        balance = add_shared_points(user_id, reward, STAR_POINTS_PATH)
        
        self.downloaded_users.add(user_id)
        
        new_view = discord.ui.View()
        if self.preset_url:
            dl_button = discord.ui.Button(label="download preset", url=self.preset_url, style=discord.ButtonStyle.link)
            new_view.add_item(dl_button)
        
        await interaction.response.send_message(
            f"awesome! you claimed **{reward}** star points! you now have **{balance}** total.\n\nclick the download button below to get your preset:",
            view=new_view,
            ephemeral=True
        )


class PresetApprovalView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def check_permissions(self, interaction: Interaction) -> bool:
        """Checks if the user has the moderator role."""
        member = get_interaction_member(interaction)
        if member is None:
            await interaction.response.send_message("This interaction must be used in a server.", ephemeral=True)
            return False

        if member.guild.owner_id == member.id:
            return True
            
        mod_role = member.guild.get_role(PRESET_MODERATOR_ROLE_ID)
        if mod_role is None:
            await interaction.response.send_message("Moderator role is not configured correctly.", ephemeral=True)
            return False
        if mod_role not in member.roles:
            await interaction.response.send_message("You don't have permission to do this.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success, custom_id="preset_approve")
    async def approve_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction):
            return

        message = interaction.message
        if message is None or not message.embeds:
            await interaction.response.send_message("Could not read the original message.", ephemeral=True)
            return

        original_embed = message.embeds[0]
        
        footer_text = original_embed.footer.text if original_embed.footer else ""
        try:
            footer_text = footer_text or ""
            if "ID: " in footer_text:
                submitter_id = int(footer_text.split("ID: ")[1])
            elif "id: " in footer_text:
                submitter_id = int(footer_text.split("id: ")[1])
            else:
                submitter_id = 0
        except (IndexError, ValueError):
            submitter_id = 0
        
        preset_id = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        
        star_points_value = None
        star_points_field = next((field for field in original_embed.fields if (field.name or "").lower() == "star points reward"), None)
        if star_points_field:
            try:
                points_text = str(star_points_field.value or "").replace("**", "").replace(" points", "").strip()
                star_points_value = int(points_text)
            except (ValueError, IndexError):
                pass
        
        preset_data = {
            "preset_id": preset_id,
            "title": next((field.value for field in original_embed.fields if (field.name or "").lower() == "title of preset"), "n/a"),
            "social_media": next((field.value for field in original_embed.fields if (field.name or "").lower() == "creator / socials"), "n/a"),
            "category": next((field.value for field in original_embed.fields if (field.name or "").lower() == "category"), None),
            "preset_url": normalize_public_url(extract_markdown_url(next((field.value for field in original_embed.fields if (field.name or "").lower() == "preset url"), None))),
            "picture_url": original_embed.image.url if original_embed.image else None,
            "submitter_id": submitter_id,
            "approved_by": interaction.user.id,
            "message_id": None,
            "channel_id": None,
            "star_points_reward": star_points_value
        }
        CATEGORY_CHANNELS = {
            "capcut": CATEGORY_CAPCUT_CHANNEL_ID,
            "alight motion": CATEGORY_ALIGHT_MOTION_CHANNEL_ID,
            "videostar": CATEGORY_VIDEOSTAR_CHANNEL_ID,
            "after effects": CATEGORY_AFTER_EFFECTS_CHANNEL_ID,
            "blurrr": CATEGORY_BLURRR_CHANNEL_ID
        }
        cat_str = preset_data["category"] or ""
        cat_lower = cat_str.lower().strip()
        category_channel_id = None
        for key, val in CATEGORY_CHANNELS.items():
            if key in cat_lower:
                category_channel_id = val
                break
        target_channel_id = get_resource_post_channel_id(
            interaction.guild_id,
            "preset",
            category_channel_id,
        )
        
        warn_msg = ""
        if target_channel_id:
            target_channel = await get_messageable_client_channel(target_channel_id, interaction.client)
            if target_channel is not None:
                preset_title = preset_data.get('title', 'n/a')
                submitter_id = preset_data.get('submitter_id', '')
                creator = preset_data.get('social_media', 'n/a')

                description_text = (
                    f"⤷ submitted by: <@{submitter_id}>\n"
                    f"⤷ title of preset: {preset_title}\n"
                    f"⤷ creator’s social media: {creator}"
                ).lower()

                public_embed = discord.Embed(
                    title="「new preset released! 」",
                    description=description_text,
                    color=discord.Color.og_blurple()
                )
                
                if normalize_public_url(preset_data.get('picture_url')):
                    public_embed.set_image(url=preset_data['picture_url'])
                
                public_embed.set_footer(text=f"preset id: {preset_id}")
                
                view = PresetDownloadView(preset_data.get('preset_url'), preset_id, preset_data.get('star_points_reward'))

                
                try:
                    category_msg = await target_channel.send(embed=public_embed, view=view)
                    preset_data["message_id"] = category_msg.id
                    preset_data["channel_id"] = getattr(target_channel, "id", None)
                except Exception as e:
                    warn_msg = f"\n️ Error sending to category channel: {e}"
            else:
                warn_msg = "\n️ Could not find the mapped category channel (Bot might not have access)."
        else:
            if cat_str:
                warn_msg = f"\n️ Category '{cat_str}' did not match any of the automated channels."
            else:
                warn_msg = "\n️ This preset had no Category listed (Likely an old submission)."

        try:
            with open(MASTERLIST_FILE, 'r+') as f:
                masterlist = json.load(f)
                masterlist.append(preset_data)
                f.seek(0)
                json.dump(masterlist, f, indent=4)
        except (FileNotFoundError, json.JSONDecodeError):
            with open(MASTERLIST_FILE, 'w') as f:
                json.dump([preset_data], f, indent=4)

        new_embed = original_embed.copy()
        new_embed.title = " preset approved"
        new_embed.color = discord.Color.green()
        new_embed.add_field(name="approved by", value=interaction.user.mention, inline=False)
        new_embed.set_footer(text=f"preset id: {preset_id}")
        
        for item in self.children:
            if hasattr(item, "disabled"):
                setattr(item, "disabled", True)
        message = interaction.message
        if message is not None:
            await message.edit(embed=new_embed, view=self)
        await interaction.response.send_message(f"Preset approved and added to the masterlist with ID `{preset_id}`.{warn_msg}", ephemeral=True)

    @discord.ui.button(label="Deny", style=discord.ButtonStyle.danger, custom_id="preset_deny")
    async def deny_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction):
            return

        message = interaction.message
        if message is None or not message.embeds:
            await interaction.response.send_message("Could not read the original message.", ephemeral=True)
            return

        original_embed = message.embeds[0]
        new_embed = original_embed.copy()
        new_embed.title = " preset denied"
        new_embed.color = discord.Color.red()
        new_embed.add_field(name="denied by", value=interaction.user.mention, inline=False)

        for item in self.children:
            if hasattr(item, "disabled"):
                setattr(item, "disabled", True)
        await message.edit(embed=new_embed, view=self)
        await interaction.response.send_message("Preset denied.", ephemeral=True)


class RequestMonitorView(discord.ui.View):
    """Admin-only status controls attached to each monitored forum request."""

    def __init__(self):
        super().__init__(timeout=None)

    async def _set_status(self, interaction: Interaction, status: str, button: discord.ui.Button):
        if not check_star_admin_permission(interaction):
            await interaction.response.send_message(
                "only Bot2 admins can update request status.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        message = interaction.message
        if message is None:
            await interaction.followup.send("I couldn't find the monitored request message.", ephemeral=True)
            return

        if message.embeds:
            updated_embed = message.embeds[0].copy()
            base_description = (updated_embed.description or "").split("\n\nstatus: ", 1)[0]
            updated_embed.description = f"{base_description}\n\nstatus: {status}"
        else:
            base_content = message.content.split("\n\nstatus: ", 1)[0]
            updated_embed = discord.Embed(description=f"{base_content}\n\nstatus: {status}")
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = False
                item.style = discord.ButtonStyle.secondary
        button.style = discord.ButtonStyle.success
        button.disabled = True

        try:
            await message.edit(content=None, embed=updated_embed, view=self)
            await interaction.followup.send(f"request marked as **{status}**.", ephemeral=True)
        except discord.HTTPException:
            logging.exception("could not update monitored request status")
            await interaction.followup.send("I couldn't update that request right now.", ephemeral=True)

    @discord.ui.button(
        label="mark as priority",
        style=discord.ButtonStyle.secondary,
        custom_id="request_monitor_priority",
    )
    async def mark_priority(self, interaction: Interaction, button: discord.ui.Button):
        await self._set_status(interaction, "priority", button)

    @discord.ui.button(
        label="in progress",
        style=discord.ButtonStyle.secondary,
        custom_id="request_monitor_in_progress",
    )
    async def mark_in_progress(self, interaction: Interaction, button: discord.ui.Button):
        await self._set_status(interaction, "in progress", button)

    @discord.ui.button(
        label="complete",
        style=discord.ButtonStyle.secondary,
        custom_id="request_monitor_complete",
    )
    async def mark_complete(self, interaction: Interaction, button: discord.ui.Button):
        await self._set_status(interaction, "complete", button)

def _is_new_monitored_request(message: discord.Message) -> bool:
    """Match only a forum post's starter message, not later thread replies."""
    channel = message.channel
    if not isinstance(channel, discord.Thread):
        return False
    if channel.parent_id != REQUEST_MONITOR_FORUM_ID:
        return False
    return (
        message.id == channel.id
        or message.type == discord.MessageType.thread_starter_message
    )


def _request_monitor_description(user_mention: str, request_text: str, attachments=()) -> str:
    description = discord.utils.escape_mentions((request_text or "").strip())
    if not description:
        description = "*no description provided*"

    attachment_lines = [
        discord.utils.escape_mentions(attachment.url)
        for attachment in attachments
    ]
    if attachment_lines:
        description = f"{description}\n\n" + "\n".join(attachment_lines)

    return (
        f"## ★ new request by {user_mention}\n\n"
        f"{description}"
    )


def _request_monitor_embed(message: discord.Message) -> discord.Embed:
    return discord.Embed(
        description=_request_monitor_description(
            message.author.mention,
            message.content,
            message.attachments,
        )
    )


async def _post_request_monitor(message: discord.Message):
    thread_id = getattr(message.channel, "id", None)
    if thread_id in _request_monitor_posted_threads:
        return
    _request_monitor_posted_threads.add(thread_id)

    try:
        await message.reply(
            embed=_request_monitor_embed(message),
            view=RequestMonitorView(),
            mention_author=False,
        )
    except discord.HTTPException:
        _request_monitor_posted_threads.discard(thread_id)
        logging.exception("could not post request monitor reply in forum %s", REQUEST_MONITOR_FORUM_ID)


async def monitor_request_forum_post(message: discord.Message):
    """Reply to each new post in the configured request forum exactly once."""
    if not _is_new_monitored_request(message):
        return

    await _post_request_monitor(message)


async def monitor_request_forum_thread(thread: discord.Thread):
    """Fetch a forum post's starter message when the thread-created event fires."""
    if thread.parent_id != REQUEST_MONITOR_FORUM_ID:
        return

    starter_message = None
    for attempt in range(3):
        try:
            starter_message = await thread.fetch_message(thread.id)
            break
        except discord.NotFound:
            if attempt < 2:
                await asyncio.sleep(1)
        except discord.HTTPException:
            logging.exception("could not fetch new request forum starter message")
            return

    if starter_message is not None:
        await _post_request_monitor(starter_message)


@bot.tree.command(name="test-request-monitor", description="post a test request monitor message")
@app_commands.default_permissions(administrator=True)
async def test_request_monitor(interaction: Interaction):
    """Post a sample monitor message so admins can test its status buttons."""
    if not check_star_admin_permission(interaction):
        await interaction.response.send_message(
            "only Bot2 admins can use this command.",
            ephemeral=True,
        )
        return

    channel = interaction.channel
    if not isinstance(channel, discord.Thread) or channel.parent_id != REQUEST_MONITOR_FORUM_ID:
        await interaction.response.send_message(
            "run this command inside a post in the monitored request forum.",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(
        embed=discord.Embed(
            description=_request_monitor_description(
                interaction.user.mention,
                "this is a test request monitor message.",
            )
        ),
        view=RequestMonitorView(),
    )


def create_masterlist_embed(preset: dict, page_num: int, total_pages: int) -> discord.Embed:
    """Creates an embed for a single preset in the masterlist."""
    preset_title = preset.get('title', 'n/a')
    creator = preset.get('social_media', 'n/a')
    
    description = (
        f"⤷ title of preset: {preset_title}\n"
        f"⤷ creator’s social media: {creator}"
    ).lower()
    
    embed = discord.Embed(description=description, color=discord.Color.og_blurple())
    
    if preset.get('picture_url'):
        safe_picture = normalize_public_url(preset.get('picture_url'))
        if safe_picture:
            embed.set_image(url=safe_picture)
    
    if preset.get('preset_url'):
        url = normalize_public_url(preset.get('preset_url'))
        if url:
            embed.add_field(name="download", value=url, inline=False)
        
    embed.set_footer(text=f"page {page_num}/{total_pages}")
    return embed


class MasterlistView(discord.ui.View):
    def __init__(self, presets: list):
        super().__init__(timeout=180.0)
        self.presets = presets
        self.current_page = 0
        self.total_pages = len(presets)
        
        self.prev_button.disabled = True
        if self.total_pages <= 1:
            self.next_button.disabled = True

    async def update_message(self, interaction: Interaction):
        embed = create_masterlist_embed(self.presets[self.current_page], self.current_page + 1, self.total_pages)
        self.prev_button.disabled = self.current_page == 0
        self.next_button.disabled = self.current_page >= self.total_pages - 1
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="️ Previous", style=discord.ButtonStyle.grey, custom_id="ml_prev")
    async def prev_button(self, interaction: Interaction, button: discord.ui.Button):
        self.current_page -= 1
        await self.update_message(interaction)

    @discord.ui.button(label="Next ️", style=discord.ButtonStyle.grey, custom_id="ml_next")
    async def next_button(self, interaction: Interaction, button: discord.ui.Button):
        self.current_page += 1
        await self.update_message(interaction)


@bot.event
async def on_ready():
    bot.add_view(PresetApprovalView())
    bot.add_view(ShineView())
    bot.add_view(ResourceRequestView())
    bot.add_view(StaffApplicationView())
    bot.add_view(SupernovaInfoView())
    bot.add_view(ScenepackApprovalView())
    bot.add_view(AudioApprovalView())
    bot.add_view(WorkAdView())
    bot.add_view(WorkAdApprovalView(applicant_id=0, post_title="", description="", portfolio="", username="", extra=None))
    bot.add_view(WorkAdInterestedView(applicant_id=0))
    if not getattr(bot, "_request_monitor_view_registered", False):
        bot.add_view(RequestMonitorView())
        bot._request_monitor_view_registered = True

    print(f"{bot.user} is online.")
    try:
        synced = await bot.tree.sync()
        print(f"Slash commands synced: {len(synced)}")
    except Exception as e:
        print(f"Failed to sync slash commands: {e}")

class ShineView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.upvotes = 0
        self.downvotes = 0

    @discord.ui.button(label="upvote (0)", style=discord.ButtonStyle.success, custom_id="shine_upvote")
    async def upvote_button(self, interaction: Interaction, button: discord.ui.Button):
        self.upvotes += 1
        button.label = f"upvote ({self.upvotes})"
        message = interaction.message
        if message is not None:
            await message.edit(view=self)
        await interaction.response.send_message("you upvoted this post!", ephemeral=True)

    @discord.ui.button(label="downvote (0)", style=discord.ButtonStyle.danger, custom_id="shine_downvote")
    async def downvote_button(self, interaction: Interaction, button: discord.ui.Button):
        self.downvotes += 1
        button.label = f"downvote ({self.downvotes})"
        message = interaction.message
        if message is not None:
            await message.edit(view=self)
        await interaction.response.send_message("you downvoted this post.", ephemeral=True)

class ShineModal(discord.ui.Modal, title="submit to shine"):
    def __init__(self, video_url: str):
        super().__init__()
        self.video_url = video_url

    social_media = discord.ui.TextInput(
        label="your social media handle",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )

    async def on_submit(self, interaction: Interaction):
        shine_channel = get_messageable_channel_from_guild(interaction, SHINE_CHANNEL_ID)
        if not shine_channel:
            await interaction.response.send_message(
                "oops, the shine channel isn't set up or not messageable. please tell an admin.",
                ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)

        safe_social = sanitize_text(self.social_media.value).lower()
        message_content = f"new shine submission from {safe_social}!\n{self.video_url}"
        try:
            if is_recent_duplicate(SHINE_CHANNEL_ID, message_content, window_seconds=300):
                await interaction.followup.send("A similar shine submission was posted recently. Please wait before reposting.", ephemeral=True)
                return
            await shine_channel.send(message_content, view=ShineView())
            await interaction.followup.send("thanks! your submission is now in the shine channel.", ephemeral=True)
        except Exception as e:
            print(f"Failed to send shine submission: {e}")
            await interaction.followup.send("sorry, something went wrong while posting your submission.", ephemeral=True)


@bot.tree.command(name="shine", description="submit your edit to get featured!")
@app_commands.describe(video="the video you want to submit (mp4 or mov)")
async def shine(interaction: Interaction, video: discord.Attachment):
    """opens a form for users to submit their social media and a video."""
    if not video.content_type or not video.content_type.startswith("video/"):
        await interaction.response.send_message("that doesn't look like a video file. please attach a video!", ephemeral=True)
        return

    if not url_has_video_extension(video.url):
        await interaction.response.send_message("please use a .mp4 or .mov video file.", ephemeral=True)
        return

    modal = ShineModal(video_url=video.url)
    await interaction.response.send_modal(modal)


@bot.tree.command(name="suggest", description="Post an anonymous suggestion with upvote/downvote in the suggestion channel.")
@app_commands.describe(suggestion="Your suggestion (max 400 characters)")
async def suggest(interaction: Interaction, suggestion: str):
    if len(suggestion) > 400:
        await interaction.response.send_message("Suggestion too long! Max 400 characters.", ephemeral=True)
        return
    channel = get_messageable_channel(bot.get_channel(SUGGESTION_CHANNEL_ID))
    if channel is None:
        await interaction.response.send_message("Suggestion channel not found (check config).", ephemeral=True)
        return
    embed = discord.Embed(
        title=" New Anonymous Suggestion",
        description=sanitize_text(suggestion),
        color=discord.Color.blurple()
    )
    embed.set_footer(text="Vote below! /")
    if is_recent_duplicate(SUGGESTION_CHANNEL_ID, sanitize_text(suggestion), window_seconds=300):
        await interaction.response.send_message("A similar suggestion was posted recently. Please wait before posting again.", ephemeral=True)
        return
    msg = await channel.send(embed=embed)
    await msg.add_reaction("")
    await msg.add_reaction("")
    await interaction.response.send_message("Your anonymous suggestion has been posted!", ephemeral=True)


@bot.tree.command(name="presetreq", description="Submit a preset to the masterlist.")
async def presetreq(interaction: Interaction):
    """Shows a modal to submit a preset."""
    modal = PresetRequestModal()
    await interaction.response.send_modal(modal)


class ScenepackRequestModal(discord.ui.Modal, title="submit a scenepack"):
    category = discord.ui.TextInput(
        label="category: (movie, tv, celeb / misc)",
        required=True,
        style=discord.TextStyle.short,
        max_length=50,
    )

    scenepack_title = discord.ui.TextInput(
        label="show / movie / celeb name",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )

    social_media = discord.ui.TextInput(
        label="creator (socials):",
        required=True,
        style=discord.TextStyle.short,
        max_length=200,
    )

    description = discord.ui.TextInput(
        label="description:",
        required=True,
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    links = discord.ui.TextInput(
        label="thumbnail url + download link (one per line)",
        required=True,
        style=discord.TextStyle.paragraph,
    )

    async def on_submit(self, interaction: Interaction):
        # Rate limiting for scenepack submissions
        user_identifier = f"scenepack_submit_{interaction.user.id}"
        if rate_limiter.is_rate_limited(user_identifier, max_attempts=3, time_window=300):
            await interaction.response.send_message(
                "You're submitting too frequently. Please wait before trying again.", 
                ephemeral=True
            )
            return
            
        approval_channel = get_messageable_channel_from_guild(interaction, PRESET_APPROVAL_CHANNEL_ID)
        if not approval_channel:
            await interaction.response.send_message("error: scenepack approval channel not found or not messageable.", ephemeral=True)
            return

        lines = self.links.value.strip().split('\n')
        thumbnail_url = lines[0].strip() if lines else ""
        file_url = lines[1].strip() if len(lines) > 1 else ""

        # Validate URLs
        safe_thumbnail = normalize_public_url(thumbnail_url) if thumbnail_url else None
        safe_file_url = normalize_public_url(file_url) if file_url else None
        if thumbnail_url and not safe_thumbnail:
            await interaction.response.send_message(
                "Invalid thumbnail URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
                ephemeral=True
            )
            return
            
        if file_url and not safe_file_url:
            await interaction.response.send_message(
                "Invalid download URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
                ephemeral=True
            )
            return

        safe_title = sanitize_text(self.scenepack_title.value).lower()
        safe_category = sanitize_text(self.category.value).lower()
        embed = discord.Embed(
            title=f"new scenepack: {safe_title} [{safe_category}]",
            color=discord.Color.dark_grey()
        )
        embed.add_field(name="show / movie / celeb", value=safe_title, inline=False)
        embed.add_field(name="creator", value=sanitize_text(self.social_media.value).lower(), inline=False)
        embed.add_field(name="description", value=sanitize_text(self.description.value).lower(), inline=False)
        embed.add_field(name="category", value=safe_category, inline=False)
        embed.add_field(name="download link", value=safe_file_url or "n/a", inline=False)

        if safe_thumbnail:
            embed.set_image(url=safe_thumbnail)

        preview_code = make_scenepack_code(
            resolve_scenepack_category(sanitize_text(self.category.value).lower().strip())[0] or "misc",
            sanitize_text(self.scenepack_title.value)
        )
        embed.set_footer(text=f"submitted by: {interaction.user.name} | user id: {interaction.user.id} | preview code: {preview_code}")

        view = ScenepackApprovalView()
        await approval_channel.send(embed=embed, view=view)
        await interaction.response.send_message("your scenepack has been submitted for review", ephemeral=True)

class ScenepackApprovalView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def check_permissions(self, interaction: Interaction) -> bool:
        if interaction.guild is None:
            await interaction.response.send_message("This interaction must be used in a server.", ephemeral=True)
            return False
        member = get_interaction_member(interaction)
        if member is None:
            await interaction.response.send_message("This interaction must be used as a guild member.", ephemeral=True)
            return False

        if interaction.user.id == interaction.guild.owner_id:
            return True
        mod_role = interaction.guild.get_role(PRESET_MODERATOR_ROLE_ID)
        if not mod_role or mod_role not in member.roles:
            await interaction.response.send_message("you don't have permission to do this.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="approve", style=discord.ButtonStyle.success, custom_id="scenepack_approve")
    async def approve_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction): return

        if interaction.message is None or not interaction.message.embeds:
            await interaction.response.send_message("Could not read the original message.", ephemeral=True)
            return

        original_embed = interaction.message.embeds[0]

        footer_text = str(original_embed.footer.text) if original_embed.footer and original_embed.footer.text is not None else ""
        try:
            submitter_id = int(footer_text.split("user id: ")[1].split(" |")[0]) if "user id: " in footer_text else 0
        except (IndexError, ValueError):
            submitter_id = 0

        def field(name):
            return next((f.value for f in original_embed.fields if f.name == name), "") or ""

        subject   = field("show / movie / celeb")
        creator   = field("creator")
        desc      = field("description")
        cat_raw   = field("category")
        file_link = field("download link")

        cat_key, cat_label, _ = resolve_scenepack_category(cat_raw)
        if not cat_key:
            await interaction.response.send_message(
                f"category '{cat_raw}' didn't match movie, tv, celeb, or misc.", ephemeral=True
            )
            return

        scenepack_code = make_scenepack_code(cat_key, subject)
        raw_url = normalize_public_url(extract_markdown_url(file_link))
        if not raw_url:
            await interaction.response.send_message("saved download link is invalid or blocked.", ephemeral=True)
            return

        scenepack_data = {
            "id": scenepack_code,
            "subject": subject,
            "creator": creator,
            "description": desc,
            "category": cat_label,
            "url": raw_url,
            "picture": normalize_public_url(original_embed.image.url) if original_embed.image else None,
            "submitter": submitter_id,
            "type": "scenepack",
        }

        try:
            with open(SCENEPACKS_FILE, 'r+') as f:
                data = json.load(f)
                data.append(scenepack_data)
                f.seek(0)
                json.dump(data, f, indent=4)
        except (FileNotFoundError, json.JSONDecodeError):
            with open(SCENEPACKS_FILE, 'w') as f:
                json.dump([scenepack_data], f, indent=4)

        new_embed = original_embed.copy()
        new_embed.title = "scenepack approved"
        new_embed.color = discord.Color.green()
        new_embed.add_field(name="approved by", value=interaction.user.mention, inline=False)
        new_embed.add_field(name="code", value=f"`{scenepack_code}`", inline=False)

        for item in self.children:
            if hasattr(item, "disabled"):
                setattr(item, "disabled", True)
        if interaction.message:
            await interaction.message.edit(embed=new_embed, view=self)
        await interaction.response.send_message(
            f"scenepack saved. use `/postscenepack` with code `{scenepack_code}` to post it.", ephemeral=True
        )

    @discord.ui.button(label="deny", style=discord.ButtonStyle.danger, custom_id="scenepack_deny")
    async def deny_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction): return
        
        message = interaction.message
        if message is None or not message.embeds:
            await interaction.response.send_message("Could not read the original message.", ephemeral=True)
            return

        original_embed = message.embeds[0]
        new_embed = original_embed.copy()
        new_embed.title = "scenepack denied"
        new_embed.color = discord.Color.red()
        new_embed.add_field(name="denied by", value=interaction.user.mention, inline=False)

        for item in self.children:
            if hasattr(item, "disabled"):
                setattr(item, "disabled", True)
        await message.edit(embed=new_embed, view=self)
        await interaction.response.send_message("scenepack denied.", ephemeral=True)

@bot.tree.command(name="scenepackreq", description="request a scenepack to be added.")
async def scenepackreq(interaction: Interaction):
    """Shows a modal to submit a scenepack."""
    await interaction.response.send_modal(ScenepackRequestModal())


@bot.tree.command(name="postscenepack", description="post a saved scenepack to its configured channel (owner only).")
@app_commands.describe(
    scenepack_id="the scenepack code (e.g. TV-EUPHORIA-A1B2)",
    channel_id="optional channel or thread id that overrides the server configuration",
)
async def postscenepack(interaction: Interaction, scenepack_id: str, channel_id: str | None = None):
    if not check_bot_owner_permission(interaction):
        audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "postscenepack")
        await interaction.response.send_message("you don't have permission to use this command.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)

    try:
        scenepacks = load_json(SCENEPACKS_FILE)
        if not isinstance(scenepacks, list):
            scenepacks = []
    except Exception:
        scenepacks = []

    scp = next((s for s in scenepacks if s.get("id", "").upper() == scenepack_id.strip().upper()), None)
    if not scp:
        await interaction.followup.send(f"no scenepack found with id `{scenepack_id}`.", ephemeral=True)
        return

    subject = scp.get("subject", "n/a")
    creator = scp.get("creator", "n/a")
    desc = scp.get("description", "")
    cat_label = scp.get("category", "")
    raw_url = scp.get("url", "")
    picture = scp.get("picture")
    code = scp.get("id", scenepack_id)

    # Build all content inside the embed
    full_description = (
        f"({cat_label}) scenepack ★\n\n"
        f"### show / movie / celeb : {subject}\n"
        f"### creator : {creator}\n"
        f"**description : {desc}**"
    )

    scenepack_embed = discord.Embed(
        title=f"{cat_label} scenepack ★",
        description=full_description,
        color=discord.Color.og_blurple()
    )
    
    safe_picture = normalize_public_url(picture)
    if safe_picture:
        scenepack_embed.set_image(url=safe_picture)
    
    scenepack_embed.set_footer(text=f"code: {code}")

    dl_view = discord.ui.View()
    if raw_url:
        safe_url = normalize_public_url(raw_url)
        if safe_url:
            dl_view.add_item(discord.ui.Button(label="download link", url=safe_url, style=discord.ButtonStyle.link))
        else:
            print(f"[SECURITY] Blocked invalid scenepack download URL: {raw_url}")

    _, _, legacy_channel_id = resolve_scenepack_category(str(cat_label))
    target_channel_id = None
    if channel_id:
        try:
            target_channel_id = int(channel_id)
        except ValueError:
            await interaction.followup.send("channel id must be a valid number.", ephemeral=True)
            return
    else:
        target_channel_id = get_resource_post_channel_id(
            interaction.guild_id,
            "scenepack",
            legacy_channel_id,
        )

    if not target_channel_id:
        await interaction.followup.send(
            "no scenepack post channel is configured for this server. use `/set-resource-channel` first.",
            ephemeral=True,
        )
        return

    try:
        target = interaction.client.get_channel(target_channel_id)
        if target is None:
            target = await interaction.client.fetch_channel(target_channel_id)
    except Exception as e:
        await interaction.followup.send(f"could not find channel/thread with id `{target_channel_id}`: {e}", ephemeral=True)
        return

    try:
        if isinstance(target, discord.Thread):
            dest = target
            await dest.send(embed=scenepack_embed, view=dl_view)
        elif isinstance(target, discord.ForumChannel):
            result = await target.create_thread(
                name=f"{subject} [{code}]",
                content=None
            )
            dest = result.thread
            await dest.send(embed=scenepack_embed, view=dl_view)
        elif hasattr(target, "create_thread"):
            dest = await cast(Any, target).create_thread(
                name=f"{subject} [{code}]",
                type=discord.ChannelType.public_thread
            )
            await dest.send(embed=scenepack_embed, view=dl_view)
        else:
            dest = cast(discord.abc.Messageable, target)
            await dest.send(embed=scenepack_embed, view=dl_view)
    except Exception as e:
        await interaction.followup.send(f"failed to post: {e}", ephemeral=True)
        return

    dest_mention = f"<#{target.id}>"
    await interaction.followup.send(
        f"scenepack `{code}` posted to {dest_mention}.", ephemeral=True
    )


class AudioRequestModal(discord.ui.Modal, title="submit an audio"):
    song_title = discord.ui.TextInput(
        label="song title:",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )

    social_media = discord.ui.TextInput(
        label="socials and description:",
        required=True,
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    category = discord.ui.TextInput(
        label="category: (soft, hot, velocity, etc)",
        required=True,
        style=discord.TextStyle.short,
        max_length=50,
    )

    thumbnail_url = discord.ui.TextInput(
        label="thumbnail link (optional):",
        required=False,
        style=discord.TextStyle.short,
    )

    audio_url = discord.ui.TextInput(
        label="link to audio:",
        required=True,
        style=discord.TextStyle.short,
    )

    async def on_submit(self, interaction: Interaction):
        # Rate limiting for audio submissions
        user_identifier = f"audio_submit_{interaction.user.id}"
        if rate_limiter.is_rate_limited(user_identifier, max_attempts=3, time_window=300):
            await interaction.response.send_message(
                "You're submitting too frequently. Please wait before trying again.", 
                ephemeral=True
            )
            return
            
        approval_channel = get_messageable_channel_from_guild(interaction, PRESET_APPROVAL_CHANNEL_ID)
        if not approval_channel:
            await interaction.response.send_message("error: audio approval channel not found or not messageable.", ephemeral=True)
            return

        # Validate URLs
        safe_audio_url = normalize_public_url(self.audio_url.value) if self.audio_url.value else None
        safe_thumbnail_url = normalize_public_url(self.thumbnail_url.value) if self.thumbnail_url.value else None
        if self.audio_url.value and not safe_audio_url:
            await interaction.response.send_message(
                "Invalid audio URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
                ephemeral=True
            )
            return
            
        if self.thumbnail_url.value and not safe_thumbnail_url:
            await interaction.response.send_message(
                "Invalid thumbnail URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
                ephemeral=True
            )
            return

        audio_id = "".join(__import__("random").choices(__import__("string").ascii_uppercase + __import__("string").digits, k=6))
        embed = discord.Embed(
            title="new audio submission",
            color=discord.Color.dark_grey()
        )
        embed.add_field(name="song title", value=sanitize_text(self.song_title.value).lower(), inline=False)
        embed.add_field(name="creator / socials", value=sanitize_text(self.social_media.value).lower(), inline=False)
        embed.add_field(name="category", value=sanitize_text(self.category.value).lower(), inline=False)
        embed.add_field(name="audio url", value=safe_audio_url or "n/a", inline=False)
        
        if safe_thumbnail_url:
            embed.set_image(url=safe_thumbnail_url)

        embed.set_footer(text=f"submitted by: {interaction.user.name} | id: {interaction.user.id} | audio id: {audio_id}")

        view = AudioApprovalView()
        await approval_channel.send(embed=embed, view=view)

        await interaction.response.send_message(f"your audio has been submitted for review. audio id: `{audio_id}`", ephemeral=True)


class AudioApprovalView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def check_permissions(self, interaction: Interaction) -> bool:
        if interaction.guild is None:
            await interaction.response.send_message("This interaction must be used in a server.", ephemeral=True)
            return False
        member = get_interaction_member(interaction)
        if member is None:
            await interaction.response.send_message("This interaction must be used as a guild member.", ephemeral=True)
            return False

        if member.id == interaction.guild.owner_id:
            return True
        mod_role = interaction.guild.get_role(PRESET_MODERATOR_ROLE_ID)
        if not mod_role or mod_role not in member.roles:
            await interaction.response.send_message("you don't have permission to do this.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="approve", style=discord.ButtonStyle.success, custom_id="audio_approve")
    async def approve_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction): return

        if interaction.message is None or not interaction.message.embeds:
            await interaction.response.send_message("Could not read the original message.", ephemeral=True)
            return

        original_embed = interaction.message.embeds[0]
        
        footer_text = str(original_embed.footer.text) if original_embed.footer and original_embed.footer.text is not None else ""
        try:
            if "id: " in footer_text:
                submitter_id = int(footer_text.split("id: ")[1].split(" |")[0])
            else:
                submitter_id = 0
        except (IndexError, ValueError):
            submitter_id = 0
        try:
            if "audio id: " in footer_text:
                audio_id = footer_text.split("audio id: ")[1].strip()
            else:
                audio_id = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        except (IndexError, ValueError):
            audio_id = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))

        cat_val = (next((f.value for f in original_embed.fields if f.name == "category"), None) or "").lower().strip()
        target_id = get_resource_post_channel_id(
            interaction.guild_id,
            "audio",
            get_audio_category_channel_id(cat_val),
        )
        if not target_id:
            await interaction.response.send_message(
                f"category '{cat_val}' did not match any automated channels. "
                "Please verify the category or use /postaudio in the desired channel.",
                ephemeral=True
            )
            return

        target_channel = interaction.client.get_channel(target_id)
        if not target_channel:
            await interaction.response.send_message("could not find the category channel.", ephemeral=True)
            return

        song_title = next((f.value for f in original_embed.fields if f.name == "song title"), "n/a")
        creator = next((f.value for f in original_embed.fields if f.name == "creator / socials"), "n/a")
        audio_link = next((f.value for f in original_embed.fields if (f.name or "").lower() == "audio url"), "") or ""
        
        raw_url = normalize_public_url(extract_markdown_url(audio_link))
        if not raw_url:
            await interaction.response.send_message("saved audio link is invalid or blocked.", ephemeral=True)
            return

        description_text = (
            f"⤷ submitted by: <@{submitter_id}>\n"
            f"⤷ song title: {song_title}\n"
            f"⤷ creator’s social media: {creator}"
        ).lower()

        release_embed = discord.Embed(
            title="「new audio released」",
            description=description_text,
            color=discord.Color.og_blurple()
        )
        safe_image = normalize_public_url(original_embed.image.url) if original_embed.image else None
        if safe_image:
            release_embed.set_image(url=safe_image)
        release_embed.set_footer(text=f"audio id: {audio_id}")
        
        dl_view = discord.ui.View()
        safe_audio_button_url = normalize_public_url(raw_url)
        if safe_audio_button_url:
            dl_view.add_item(discord.ui.Button(label="download link", url=safe_audio_button_url, style=discord.ButtonStyle.link))
        else:
            print(f"[SECURITY] Blocked invalid audio download URL: {raw_url}")

        dup_content = raw_url or description_text
        if is_recent_duplicate(target_channel.id, dup_content, window_seconds=120):
            await interaction.response.send_message("A similar audio was posted recently to that channel. Aborting to avoid duplicates.", ephemeral=True)
            return

        if not isinstance(target_channel, discord.abc.Messageable):
            await interaction.response.send_message("target channel is not messageable.", ephemeral=True)
            return
        posted_msg = await target_channel.send(embed=release_embed, view=dl_view)

        audio_data = {
            "id": audio_id,
            "title": song_title,
            "creator": creator,
            "category": cat_val,
            "url": raw_url,
            "picture": safe_image,
            "submitter": submitter_id,
            "type": "audio",
            "message_id": posted_msg.id,
            "channel_id": target_channel.id,
            "preview_url": None
        }
        
        try:
            auds = load_json(AUDIOS_FILE)
            if not isinstance(auds, list):
                auds = []
        except (FileNotFoundError, json.JSONDecodeError):
            auds = []
        except Exception:
            logging.exception("Unexpected error loading audios file")
            auds = []
        auds.append(audio_data)
        save_json(AUDIOS_FILE, auds)

        new_embed = original_embed.copy()
        new_embed.title = "audio approved"
        new_embed.color = discord.Color.green()
        new_embed.add_field(name="approved by", value=interaction.user.mention, inline=False)
        
        for item in self.children:
            if hasattr(item, "disabled"):
                setattr(item, "disabled", True)
        message = interaction.message
        if message is not None:
            await message.edit(embed=new_embed, view=self)
        await interaction.response.send_message(f"audio approved and released. audio id: `{audio_id}`", ephemeral=True)

    @discord.ui.button(label="deny", style=discord.ButtonStyle.danger, custom_id="audio_deny")
    async def deny_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction): return
        
        message = interaction.message
        if message is None or not message.embeds:
            await interaction.response.send_message("Could not read the original message.", ephemeral=True)
            return

        original_embed = message.embeds[0]
        new_embed = original_embed.copy()
        new_embed.title = "audio denied"
        new_embed.color = discord.Color.red()
        new_embed.add_field(name="denied by", value=interaction.user.mention, inline=False)

        for item in self.children:
            if hasattr(item, "disabled"):
                setattr(item, "disabled", True)
        await message.edit(embed=new_embed, view=self)
        await interaction.response.send_message("audio denied.", ephemeral=True)

@bot.tree.command(name="audioreq", description="request an audio to be added.")
async def audioreq(interaction: Interaction):
    """shows a modal to submit an audio."""
    await interaction.response.send_modal(AudioRequestModal())


async def _resolve_audio_message_from_record(audio: dict, client: Any) -> tuple:
    """Resolve (channel, msg) from a known audio record. Returns (None, None) with an error string on failure."""
    channel_id = audio.get("channel_id")
    message_id = audio.get("message_id")
    if not channel_id or not message_id:
        return None, None, "this audio post has no tracked message to edit."
    channel = await get_messageable_client_channel(int(channel_id), client)
    if channel is None:
        return None, None, "could not find the audio channel."
    try:
        msg = await channel.fetch_message(message_id)
        return channel, msg, None
    except discord.NotFound:
        return None, None, "could not find the original post message."


async def _search_message_by_id(mid: int, audios: list, hint_channel_id: Optional[str], client: Any) -> tuple:
    """Search candidate channels for a message by ID. Returns (channel, msg, error_str)."""
    candidate_channels: set = set(cid for cid in AUDIO_CATEGORY_CHANNELS.values() if cid)
    if hint_channel_id:
        try:
            candidate_channels.add(int(hint_channel_id))
        except ValueError:
            pass
    for a in audios or []:
        cid = a.get("channel_id")
        if cid:
            candidate_channels.add(cid)

    candidate_list = list(candidate_channels)[:12]
    print(f"addsound: searching {len(candidate_list)} candidate channels for message id {mid}")

    for cid in candidate_list:
        ch = await get_messageable_client_channel(cid, client)
        if ch is None:
            continue
        try:
            msg = await ch.fetch_message(mid)
            return ch, msg, None
        except discord.NotFound:
            continue
    return None, None, f"could not find a message with id `{mid}` to embed preview into."


@bot.tree.command(name="addsound", description="embed a preview audio url into a posted audio by id (owner only).")
@app_commands.describe(audio_id="the unique id of the audio post or message id", preview_url="direct url to the audio file for preview", channel_id="(optional) channel id when providing a message id")
async def addsound(interaction: Interaction, audio_id: str, preview_url: str, channel_id: str | None = None):
    if not check_bot_owner_permission(interaction):
        audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "addsound")
        await interaction.response.send_message("you don't have permission to use this command.", ephemeral=True)
        return

    audio_id = audio_id.strip()
    preview_url = preview_url.strip()
    if len(preview_url) > 2048:
        await interaction.response.send_message("Preview URL is too long.", ephemeral=True)
        return

    try:
        await interaction.response.defer(ephemeral=True)
    except discord.HTTPException:
        logging.exception("Failed to defer addsound interaction")

    audios = cast(list, load_json(AUDIOS_FILE))
    audio = next((a for a in audios if a.get("id") == audio_id), None)

    if audio:
        channel, msg, err = await _resolve_audio_message_from_record(audio, interaction.client)
        if err:
            await interaction.followup.send(err, ephemeral=True)
            return
    else:
        try:
            mid = int(audio_id)
        except ValueError:
            await interaction.followup.send(f"no audio found with id `{audio_id}` and it is not a message id.", ephemeral=True)
            return
        channel, msg, err = await _search_message_by_id(mid, audios, channel_id, interaction.client)
        if err:
            await interaction.followup.send(err, ephemeral=True)
            return

    user_preview = preview_url.strip()
    if 'drive.google.com' in user_preview:
        user_preview = convert_drive_url(user_preview)

    safe_preview = normalize_public_url(user_preview)
    if not safe_preview or not is_direct_audio_url(safe_preview):
        await interaction.followup.send("Please provide a direct audio URL (mp3/wav/ogg) for preview. Google Drive links are accepted and will be converted; Mega links are not supported for direct preview.", ephemeral=True)
        return
    user_preview = safe_preview

    download_url = audio.get("url", "") if audio else ""
    dl_view = discord.ui.View()
    if download_url:
        safe_dl_url = normalize_public_url(download_url)
        if safe_dl_url:
            dl_view.add_item(discord.ui.Button(label="download link", url=safe_dl_url, style=discord.ButtonStyle.link))
        else:
            print(f"[SECURITY] Blocked invalid audio download URL in addsound: {download_url}")

    if msg is None:
        await interaction.followup.send("could not find the original post message.", ephemeral=True)
        return
    try:
        await msg.edit(content=user_preview, view=dl_view)
    except discord.HTTPException as e:
        logging.exception("Failed to edit message in addsound")
        await interaction.followup.send(f"Failed to embed preview audio: {e}", ephemeral=True)
        return

    if audio:
        audio["preview_url"] = user_preview
        save_json(AUDIOS_FILE, audios)
        await interaction.followup.send(f"preview audio embedded into audio `{audio_id}` and saved.", ephemeral=True)
    else:
        await interaction.followup.send(f"preview audio embedded into message `{msg.id}` (no audio record to update).", ephemeral=True)


@bot.tree.command(name="postaudio", description="Post a saved audio embed in the current channel (owner only).")
@app_commands.describe(audio_id="the saved audio ID to post")
async def postaudio(interaction: Interaction, audio_id: str):
    if not check_bot_owner_permission(interaction):
        audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "postaudio")
        await interaction.response.send_message("you don't have permission to use this command.", ephemeral=True)
        return

    audio_id = audio_id.strip().upper()
    if not audio_id or len(audio_id) > 64:
        await interaction.response.send_message("Please provide a valid audio ID.", ephemeral=True)
        return

    try:
        await interaction.response.defer(ephemeral=True)
    except Exception:
        pass

    audios = load_json(AUDIOS_FILE)
    if not isinstance(audios, list):
        audios = []
    audio = next(
        (a for a in audios if str(a.get("id", "")).strip().upper() == audio_id),
        None,
    )
    if not audio:
        await interaction.followup.send(
            f"No saved audio was found with ID `{audio_id}`.",
            ephemeral=True,
        )
        return

    configured_channel_id = get_configured_resource_channel_id(interaction.guild_id, "audio")
    if configured_channel_id:
        current_channel = await get_messageable_client_channel(configured_channel_id, interaction.client)
    else:
        current_channel = interaction.channel if is_messageable(interaction.channel) else None

    if current_channel is None:
        await interaction.followup.send("Current channel is not messageable.", ephemeral=True)
        return

    title = sanitize_text(str(audio.get("title") or "untitled audio")).strip() or "untitled audio"
    creator = sanitize_text(str(audio.get("creator") or "unknown creator")).strip() or "unknown creator"
    submitter = audio.get("submitter")
    submitter_text = f"<@{submitter}>" if str(submitter).isdigit() else "unknown"

    audio_embed = discord.Embed(
        title="「new audio released」",
        description=(
            f"⤷ submitted by: {submitter_text}\n"
            f"⤷ song title: {title}\n"
            f"⤷ creator’s social media: {creator}"
        )[:4096],
        color=discord.Color.og_blurple(),
    )

    safe_image = normalize_public_url(str(audio.get("picture") or ""))
    if safe_image:
        audio_embed.set_image(url=safe_image)
    audio_embed.set_footer(text=f"audio id: {audio_id}")

    dl_view = discord.ui.View()
    safe_download_url = normalize_public_url(str(audio.get("url") or ""))
    if safe_download_url:
        dl_view.add_item(discord.ui.Button(label="download link", url=safe_download_url, style=discord.ButtonStyle.link))
    else:
        print(f"[SECURITY] Blocked invalid audio download URL in postaudio: {audio.get('url')!r}")

    if not isinstance(current_channel, discord.abc.Messageable):
        await interaction.followup.send("Current channel is not messageable.", ephemeral=True)
        return
    try:
        posted = await current_channel.send(embed=audio_embed, view=dl_view)
    except Exception as e:
        logging.exception("Failed to post audio embed in current channel")
        await interaction.followup.send(f"Failed to post audio in this channel: {e}", ephemeral=True)
        return

    audio["posted_via_postaudio"] = True
    audio["posted_channel_id"] = current_channel.id
    audio["posted_message_id"] = posted.id
    save_json(AUDIOS_FILE, audios)

    ch_mention = current_channel.mention if isinstance(current_channel, discord.abc.GuildChannel) else "this channel"
    await interaction.followup.send(f"Audio preview posted in {ch_mention}.", ephemeral=True)


@bot.tree.command(name="search", description="search for a preset, scenepack, or audio by title.")
@app_commands.describe(query="what title are you looking for?", category="filter by type (optional)")
@app_commands.choices(category=[
    app_commands.Choice(name="all", value="all"),
    app_commands.Choice(name="presets", value="presets"),
    app_commands.Choice(name="scenepacks", value="scenepacks"),
    app_commands.Choice(name="audios", value="audios")
])
async def search(interaction: Interaction, query: str, category: str = "all"):
    """searches through all saved resources by title."""
    query = query.lower()
    results = []

    if category in ["all", "presets"]:
        presets = load_masterlist()
        for p in presets:
            if query in p.get("title", "").lower():
                results.append({"title": p.get("title"), "creator": p.get("social_media"), "url": p.get("preset_url"), "pic": p.get("picture_url"), "type": "preset"})

    if category in ["all", "scenepacks"]:
        try:
            with open(SCENEPACKS_FILE, 'r') as f:
                scps = json.load(f)
                for s in scps:
                    if query in s.get("title", "").lower():
                        results.append({"title": s.get("title"), "creator": s.get("creator"), "url": s.get("url"), "pic": s.get("picture"), "type": "scenepack"})
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        except Exception:
            logging.exception("Unexpected error loading scenepacks for search")

    if category in ["all", "audios"]:
        try:
            with open(AUDIOS_FILE, 'r') as f:
                auds = json.load(f)
                for a in auds:
                    if query in a.get("title", "").lower():
                        results.append({"title": a.get("title"), "creator": a.get("creator"), "url": a.get("url"), "pic": a.get("picture"), "type": "audio"})
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        except Exception:
            logging.exception("Unexpected error loading audios for search")
    if not results:
        await interaction.response.send_message(f"no results found for '{query}'.", ephemeral=True)
        return

@bot.tree.command(name="editlink", description="Edit the download link for a specific preset.")
@app_commands.describe(preset_id="The unique ID of the preset", new_url="The new download URL")
async def editlink(interaction: Interaction, preset_id: str, new_url: str):
    if not check_bot_owner_permission(interaction):
        audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "editlink")
        await interaction.response.send_message("you don't have permission to use this command.", ephemeral=True)
        return

    # Validate the new URL
    safe_new_url = normalize_public_url(new_url)
    if not safe_new_url:
        await interaction.response.send_message(
            "Invalid URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
            ephemeral=True
        )
        return
    
    # Sanitize preset_id to prevent injection
    preset_id = sanitize_text(preset_id).strip()
    if not preset_id:
        await interaction.response.send_message("Invalid preset ID provided.", ephemeral=True)
        return

    presets = load_masterlist()
    found = False
    
    for preset in presets:
        if preset.get("preset_id") == preset_id:
            found = True
            preset["preset_url"] = safe_new_url
            
            channel_id = preset.get("channel_id")
            message_id = preset.get("message_id")
            
            if channel_id and message_id:
                try:
                    channel = get_messageable_channel_from_guild(interaction, channel_id)
                    if channel is not None:
                        msg = await channel.fetch_message(message_id)
                        if msg is not None:
                            view = PresetDownloadView(safe_new_url, preset_id, preset.get('star_points_reward'))
                            await msg.edit(view=view)
                except Exception as e:
                    print(f"Error editing message for editlink: {e}")
            break

    if found:
        with open(MASTERLIST_FILE, 'w') as f:
            json.dump(presets, f, indent=4)
        await interaction.response.send_message(f"Successfully updated the download link for preset `{preset_id}`.", ephemeral=True)
    else:
        await interaction.response.send_message(f"Could not find a preset with the ID `{preset_id}`.", ephemeral=True)

@bot.tree.command(name="postpreset", description="Manually post a preset drop to its category channel by ID.")
@app_commands.describe(preset_id="The unique ID of the preset to post")
async def postpreset(interaction: Interaction, preset_id: str):
    if not check_bot_owner_permission(interaction):
        audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "postpreset")
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return

    presets = load_masterlist()
    target_preset = next((p for p in presets if p.get("preset_id") == preset_id), None)
    
    if not target_preset:
        await interaction.response.send_message(f"Could not find a preset with the ID `{preset_id}`.", ephemeral=True)
        return

    CATEGORY_CHANNELS = {
        "capcut": CATEGORY_CAPCUT_CHANNEL_ID,
        "alight motion": CATEGORY_ALIGHT_MOTION_CHANNEL_ID,
        "videostar": CATEGORY_VIDEOSTAR_CHANNEL_ID,
        "after effects": CATEGORY_AFTER_EFFECTS_CHANNEL_ID,
        "blurrr": CATEGORY_BLURRR_CHANNEL_ID
    }

    cat_str = target_preset.get("category", "")
    cat_lower = cat_str.lower().strip()
    category_channel_id = None
    for key, val in CATEGORY_CHANNELS.items():
        if key in cat_lower:
            category_channel_id = val
            break
    target_channel_id = get_resource_post_channel_id(
        interaction.guild_id,
        "preset",
        category_channel_id,
    )
            
    if not target_channel_id:
        await interaction.response.send_message(f"The category '{cat_str}' does not map to a known channel.", ephemeral=True)
        return

    target_channel: Any = bot.get_channel(target_channel_id)
    if target_channel is None or not is_messageable(target_channel):
        await interaction.response.send_message(f"Could not find the target channel ({target_channel_id}). Please check bot permissions and channel existence.", ephemeral=True)
        return
    send_channel = cast(discord.abc.Messageable, target_channel)

    preset_title = target_preset.get('title', 'n/a')
    submitter_id = target_preset.get('submitter_id', '')
    creator = target_preset.get('social_media', 'n/a')

    description_text = (
        f"⤷ submitted by: <@{submitter_id}>\n"
        f"⤷ title of preset: {preset_title}\n"
        f"⤷ creator’s social media: {creator}"
    ).lower()

    public_embed = discord.Embed(
        title="「new preset released! 」",
        description=description_text,
        color=discord.Color.og_blurple()
    )
    
    safe_picture_url = normalize_public_url(target_preset.get("picture_url"))
    if safe_picture_url:
        public_embed.set_image(url=safe_picture_url)
    
    public_embed.set_footer(text=f"preset id: {preset_id}")
    
    # Validate preset URL before creating view
    safe_preset_url = normalize_public_url(target_preset.get("preset_url"))
    if target_preset.get("preset_url") and not safe_preset_url:
        print(f"[SECURITY] Blocked invalid preset URL in postpreset: {target_preset.get('preset_url')}")

    view = PresetDownloadView(safe_preset_url, preset_id, target_preset.get('star_points_reward'))

    msg = await send_channel.send(embed=public_embed, view=view)
    
    target_preset["message_id"] = msg.id
    target_preset["channel_id"] = getattr(target_channel, "id", None)
    
    with open(MASTERLIST_FILE, 'w') as f:
        json.dump(presets, f, indent=4)
        
    await interaction.response.send_message(f"Successfully posted preset `{preset_id}` to {getattr(target_channel, 'mention', f'<#{target_channel_id}>')}.", ephemeral=True)

class ResourceRequestView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="request here! ・*。", style=discord.ButtonStyle.primary, custom_id="resource_request_button")
    async def request_button(self, interaction: Interaction, button: discord.ui.Button):
        if interaction.channel_id != RESOURCE_REQUEST_CHANNEL_ID:
            channel_mention = f"<#{RESOURCE_REQUEST_CHANNEL_ID}>"
            await interaction.response.send_message(f"Please use the request button in the {channel_mention} channel.", ephemeral=True)
            return
        await interaction.response.send_modal(ResourceRequestModal())

class ResourceRequestModal(discord.ui.Modal, title="Request an Editing Resource"):
    editing_app = discord.ui.TextInput(
        label="What editing app do you use? (Optional)",
        required=False,
        style=discord.TextStyle.short,
    )

    resource_needed = discord.ui.TextInput(
        label="What kind of editing resource you want?",
        required=True,
        style=discord.TextStyle.paragraph,
        max_length=1024,
    )

    reference_photo = discord.ui.TextInput(
        label="Reference Photo URL (Optional)",
        required=False,
        style=discord.TextStyle.short,
    )

    async def on_submit(self, interaction: Interaction):
        request_channel = get_messageable_channel_from_guild(interaction, RESOURCE_REQUEST_CHANNEL_ID)
        if not request_channel:
            await interaction.response.send_message(
                "Error: Resource request channel not found or not messageable. Please contact an admin.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="New Resource Request",
            color=discord.Color.orange()
        )
        embed.set_author(name=f"Request from {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
        
        if self.editing_app.value:
            embed.add_field(name="Editing App", value=sanitize_text(self.editing_app.value), inline=False)
        
        embed.add_field(name="Resource Needed", value=sanitize_text(self.resource_needed.value), inline=False)
        
        # Validate the optional reference photo URL when one is provided.
        reference_photo = self.reference_photo.value.strip()
        if reference_photo:
            safe_ref_url = normalize_public_url(reference_photo)
            if safe_ref_url and safe_ref_url.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
                embed.set_image(url=safe_ref_url)
            else:
                embed.add_field(
                    name="Reference Photo (Invalid URL or not an image)",
                    value=sanitize_text(reference_photo),
                    inline=False,
                )

        embed.set_footer(text=f"Submitted by: {interaction.user.name} | ID: {interaction.user.id}")

        await request_channel.send(embed=embed)

        await interaction.response.send_message(
            "Thanks for your resource request! It has been posted in the channel.",
            ephemeral=True
        )


class LibrarySubmissionView(discord.ui.View):
    """One place for users to submit or request library resources."""
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="upload preset", style=discord.ButtonStyle.secondary)
    async def upload_preset(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PresetRequestModal())

    @discord.ui.button(label="upload scenepack", style=discord.ButtonStyle.secondary)
    async def upload_scenepack(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ScenepackRequestModal())

    @discord.ui.button(label="upload audio", style=discord.ButtonStyle.secondary)
    async def upload_audio(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AudioRequestModal())

    @discord.ui.button(label="request a resource", style=discord.ButtonStyle.secondary)
    async def request_resource(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ResourceRequestModal())


@bot.tree.command(name="library", description="Upload a resource or request one for the library.")
async def library(interaction: Interaction):
    """Open the unified resource upload and request menu."""
    embed = discord.Embed(
        title="add to the resource library",
        description=(
            "**already have a resource to share?**\n"
            "choose preset, scenepack, or audio below. fill out the short form and "
            "your upload will be sent to staff for review before it is added to the library.\n\n"
            "**looking for something that is missing?**\n"
            "choose **request a resource** and tell us what you need. a reference image is optional."
        ),
        color=discord.Color.from_rgb(255, 244, 163),
    )
    embed.set_footer(text="the original resource submission commands still work too")
    await interaction.response.send_message(
        embed=embed,
        view=LibrarySubmissionView(),
        ephemeral=True,
    )


RESOURCE_TYPE_CHOICES = [
    app_commands.Choice(name="preset", value="preset"),
    app_commands.Choice(name="audio", value="audio"),
    app_commands.Choice(name="scenepack", value="scenepack"),
]


def can_configure_resource_channels(interaction: Interaction) -> bool:
    member = get_interaction_member(interaction)
    return bool(
        member
        and (member.guild_permissions.manage_guild or check_bot_owner_permission(interaction))
    )


@bot.tree.command(name="set-resource-channel", description="set a resource post channel for this server.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(resource_type="the resource type to configure", channel="the channel where posts should go")
@app_commands.choices(resource_type=RESOURCE_TYPE_CHOICES)
async def set_resource_channel_command(
    interaction: Interaction,
    resource_type: app_commands.Choice[str],
    channel: discord.TextChannel,
):
    if interaction.guild is None:
        await interaction.response.send_message("this command can only be used in a server.", ephemeral=True)
        return
    if not can_configure_resource_channels(interaction):
        await interaction.response.send_message("you need manage server permission to use this command.", ephemeral=True)
        return

    if not set_resource_post_channel(interaction.guild.id, resource_type.value, channel.id):
        await interaction.response.send_message("could not save the resource channel configuration.", ephemeral=True)
        return

    await interaction.response.send_message(
        f"{resource_type.value} posts for this server will now go to {channel.mention}.",
        ephemeral=True,
    )


@bot.tree.command(name="clear-resource-channel", description="clear a resource post-channel override for this server.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(resource_type="the resource type whose override should be cleared")
@app_commands.choices(resource_type=RESOURCE_TYPE_CHOICES)
async def clear_resource_channel_command(
    interaction: Interaction,
    resource_type: app_commands.Choice[str],
):
    if interaction.guild is None:
        await interaction.response.send_message("this command can only be used in a server.", ephemeral=True)
        return
    if not can_configure_resource_channels(interaction):
        await interaction.response.send_message("you need manage server permission to use this command.", ephemeral=True)
        return

    if not set_resource_post_channel(interaction.guild.id, resource_type.value, None):
        await interaction.response.send_message("could not clear the resource channel configuration.", ephemeral=True)
        return

    await interaction.response.send_message(
        f"the {resource_type.value} override was cleared. category defaults will be used.",
        ephemeral=True,
    )


@bot.tree.command(name="resource-channels", description="show this server's resource post channels.")
@app_commands.default_permissions(manage_guild=True)
async def resource_channels_command(interaction: Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("this command can only be used in a server.", ephemeral=True)
        return
    if not can_configure_resource_channels(interaction):
        await interaction.response.send_message("you need manage server permission to use this command.", ephemeral=True)
        return

    embed = discord.Embed(
        title="resource post channels",
        description="configured overrides for this server:",
        color=discord.Color.from_rgb(255, 244, 163),
    )
    for resource_type in ("preset", "audio", "scenepack"):
        channel_id = get_configured_resource_channel_id(interaction.guild.id, resource_type)
        value = f"<#{channel_id}>" if channel_id else "not configured — using existing category defaults"
        embed.add_field(name=resource_type, value=value, inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="commands", description="show all commands available to members.")
async def member_commands(interaction: Interaction):
    """Show a lowercase, member-friendly command directory."""
    embed = discord.Embed(
        title="member commands",
        description="here are all of the commands regular members can use:",
        color=discord.Color.from_rgb(255, 244, 163),
    )
    embed.add_field(
        name="resources",
        value=(
            "`/commands` — show this member command list\n"
            "`/library` — upload or request a library resource\n"
            "`/search` — search presets, scenepacks, and audios\n"
            "`/presetreq` — submit a preset\n"
            "`/scenepackreq` — submit a scenepack\n"
            "`/audioreq` — submit an audio\n"
            "`/how2` — search for editing tutorials"
        ),
        inline=False,
    )
    embed.add_field(
        name="community",
        value=(
            "`/shine` — submit an edit to be featured\n"
            "`/suggest` — post an anonymous suggestion\n"
            "`/opinions` — ask for opinions on your edit\n"
            "`/editjar` — submit an edit to the edit jar\n"
            "`/req` — submit a general request\n"
            "`/freeservice` — request a free service editor"
        ),
        inline=False,
    )
    embed.add_field(
        name="games",
        value=(
            "`/editq` — play editors trivia\n"
            "`/leaderboard` — view the trivia leaderboard\n"
            "`/guessnumber` — play the number guessing game\n"
            "`/wordscramble` — play word scramble\n"
            "`/editquiz` — take the editing terms quiz\n"
            "`/listgames` — list custom games\n"
            "`/playgame` — play a custom game"
        ),
        inline=False,
    )
    embed.add_field(
        name="star points and shop",
        value=(
            "`/starpoints` — check your star points\n"
            "`/balance` — check your star points balance\n"
            "`/showshop` — view the star shop\n"
            "`/earnq` — learn how to earn star points"
        ),
        inline=False,
    )
    embed.set_footer(text="staff and owner-only commands are not shown")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="postresourcereq", description="Posts the persistent resource request message.")
@app_commands.default_permissions(administrator=True)
@app_commands.check(trusted_admin_app_check)
async def post_resource_req(interaction: Interaction):
    """Posts the embed and button for resource requests."""
    channel: Any = bot.get_channel(RESOURCE_REQUEST_CHANNEL_ID)
    if channel is None or not is_messageable(channel):
        await interaction.response.send_message(f"Error: Channel with ID {RESOURCE_REQUEST_CHANNEL_ID} not found or not messageable.", ephemeral=True)
        return

    embed = discord.Embed(
        description=(
            "୨୧￤do you want a . . .\n"
            "- personal coloring\n"
            "- scenepack\n"
            "- topaz adding, or more?"
        ),
        color=discord.Color.from_rgb(255, 183, 197) # A nice pink color
    )

    bot.sticky_messages[channel.id] = {
        "embed": embed,
        "view": ResourceRequestView(),
        "last_message_id": None # Will be set on first post
    }

    sticky_message = await channel.send(embed=embed, view=bot.sticky_messages[channel.id]["view"])
    bot.sticky_messages[channel.id]["last_message_id"] = sticky_message.id

    await interaction.response.send_message(
        f"Sticky resource request message has been set up in {getattr(channel, 'mention', f'<#{RESOURCE_REQUEST_CHANNEL_ID}>')}.", ephemeral=True
    )

@bot.tree.command(name="poststicky", description="Posts and pins the help message in the help channel.")
@app_commands.default_permissions(administrator=True)
@app_commands.check(trusted_admin_app_check)
async def post_sticky(interaction: Interaction):
    """Posts and pins a sticky message in a specific channel."""
    channel: Any = bot.get_channel(HELP_CHANNEL_ID)
    if channel is None or not is_messageable(channel):
        await interaction.response.send_message(f"Error: Channel with ID {HELP_CHANNEL_ID} not found or not messageable.", ephemeral=True)
        return

    sticky_message_content = (
        "‧₊˚ how 2 use this channel ˚₊‧\n\n"
        f"**ping <@&{HELP_EDIT_ROLE_ID}> or any\n"
        "editing role (ex: @/capcut) for faster help .ᐟ**\n"
        "—\n"
        "**ONLY PING ONE OF THE EDITING ROLES PER DAY (excluding edit tutor)**\n"
        "—\n"
        "**piracy convos are prohibited, including where to get\n"
        "\tsoftware or plugins.**"
    )

    try:
        message = await channel.send(sticky_message_content)
        await message.pin(reason="Channel help sticky.")
        await interaction.response.send_message(f"Sticky message posted and pinned in {getattr(channel, 'mention', f'<#{HELP_CHANNEL_ID}>')}.", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message("I don't have permissions to send messages or pin them in that channel.", ephemeral=True)
    except discord.HTTPException as e:
        logging.exception("HTTP error posting sticky message")
        await interaction.response.send_message(f"An error occurred: {e}", ephemeral=True)

@bot.event
async def on_message(message):
    if message.author == bot.user:
        return

    await monitor_request_forum_post(message)
    await maybe_random_trivia_drop(message)

    if message.channel.id in bot.sticky_messages:
        sticky_info = bot.sticky_messages[message.channel.id]
        last_sticky_id = sticky_info.get("last_message_id")

        if last_sticky_id:
            try:
                old_message = await message.channel.fetch_message(last_sticky_id)
                await old_message.delete()
            except (discord.NotFound, discord.Forbidden):
                pass

        new_sticky_message = await message.channel.send(
            embed=sticky_info["embed"],
            view=sticky_info["view"]
        )
        bot.sticky_messages[message.channel.id]["last_message_id"] = new_sticky_message.id

    if message.content.startswith("!"):
        command_name = message.content[1:].split(" ")[0].lower()
        for cmd in bot.custom_commands:
            if cmd["name"].lower() == command_name and cmd["type"] == "normal":
                await message.channel.send(cmd["response"])
                return

    await bot.process_commands(message)

    content = message.content.lower()
    
    if content.startswith("!scps"):
        await message.channel.send(
            "**TIPS TO FIND SCENEPACKS:**\n\n"
            "1: go on instagram and search up “#(insert show/movie/character scenes)scenepack)”\n"
            "Ex: #reginageorgescenepack\n"
            "#meangirlsscenes\n"
            "#euphoriascenepack\n\n"
            "2: look up the show/movie/character scenepack on google/youtube + use a downloader (ask if needed)\n\n"
            "3: look at https://rentry.co/scp-masters for what you need, it’s probably there."
        )
        return # Stop processing
    elif content.startswith("!format"):
        await message.channel.send("Here are both mobile and pc export settings for tiktok/instagram\n\nhttps://youtube.com/playlist?list=PLdI38aNjLGgUBpyPA-IDd_g4QayC7PUvG&si=Fksbu9a0JZruz6OO")
        return # Stop processing
    elif content.startswith("!overlays"):
        await message.channel.send("Here’s a playlist of many overlays you can use\n\nhttps://youtube.com/playlist?list=PLdI38aNjLGgXxQaIIdYJVlYnHPGo-5_Re&si=1i7cz5qwovYyQMVk")
        return # Stop processing
    elif content.startswith("!transitions"):
        await message.channel.send("Transition tutorials for all apps\n\nhttps://youtube.com/playlist?list=PLdI38aNjLGgW2z4TZq8F5vBJFLxZgUCJ3&si=cs2IeH_2-kImpQ7N")
        return # Stop processing
    elif content.startswith("!velocity"):
        await message.channel.send("Velocity tutorials for all apps\n\nhttps://youtube.com/playlist?list=PLdI38aNjLGgVRyU1igttZBYD6YTBuGEeZ&si=m53zJSwfA-dfbnWc")
        return # Stop processing
    elif message.content.startswith("!ask"):
        question = message.content[len("!ask "):].strip()
        if not question:
            await message.channel.send("please ask me something ")
            return # Stop processing
        async with message.channel.typing():
            response = await get_or_response(question)
        await message.channel.send(stylize_response(response))
        return # Stop processing
    elif content.startswith("!videolink"):
        if not message.attachments:
            await message.channel.send("please attach a video file.")
            return

        attachment = message.attachments[0]
        if not url_has_video_extension(attachment.url):
            await message.channel.send("only mp4 and mov videos are supported.")
            return
        await message.channel.send(f"here's your video link:\n{attachment.url}")
        return

    await bot.process_commands(message)


@bot.event
async def on_thread_create(thread):
    await monitor_request_forum_thread(thread)

@bot.tree.command(name="opinions", description="Get opinions on your video edit.")
@app_commands.describe(
    video="The video you want opinions on (mp4 or mov).",
    ping_me="Select True to be notified when your thread is created."
)
async def opinions(interaction: Interaction, video: discord.Attachment, ping_me: bool = False):
    """Creates a thread for a user's video to get opinions."""
    if interaction.channel_id != OPINIONS_CHANNEL_ID:
        opinions_channel = bot.get_channel(OPINIONS_CHANNEL_ID)
        channel_mention = f"<#{OPINIONS_CHANNEL_ID}>" if opinions_channel else "the designated opinions channel"
        await interaction.response.send_message(
            f"This command can only be used in {channel_mention}.",
            ephemeral=True
        )
        return

    if not video.content_type or not video.content_type.startswith("video/"):
        await interaction.response.send_message("That doesn't look like a video file. Please attach a video!", ephemeral=True)
        return

    if not url_has_video_extension(video.url):
        await interaction.response.send_message("Please use a .mp4 or .mov video file.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)

    if is_recent_duplicate(OPINIONS_CHANNEL_ID, video.url, window_seconds=300):
        await interaction.followup.send("A similar opinions request was posted recently. Please wait before posting again.", ephemeral=True)
        return

    thread_name = f"Opinions on {interaction.user.display_name}'s Edit"
    channel = interaction.channel
    if channel is None or not hasattr(channel, "create_thread"):
        await interaction.followup.send("I can't create a thread in this channel.", ephemeral=True)
        return
    try:
        thread = await cast(Any, channel).create_thread(
            name=thread_name,
            type=discord.ChannelType.public_thread
        )
    except discord.Forbidden as e:
        await interaction.followup.send(f"An error occurred while creating the thread: {e}", ephemeral=True)
        return
    except discord.HTTPException as e:
        logging.exception("HTTP error creating opinions thread")
        await interaction.followup.send(f"An error occurred while creating the thread: {e}", ephemeral=True)
        return

    message_content = (
        f"<@&{OPINIONS_ROLE_ID}> New opinion request from {interaction.user.mention} for their edit:\n"
        f"{video.url}"
    )

    await thread.send(message_content)
    if ping_me:
        await thread.send(f"Hey {interaction.user.mention}, your thread is ready!")

    await interaction.followup.send(f"Your thread has been created: {thread.mention}", ephemeral=True)

class StaffApplicationView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label="apply 2", style=discord.ButtonStyle.link, url="https://forms.gle/14cD7CvUroFnWSKm9"))

    @discord.ui.button(label="overview", style=discord.ButtonStyle.secondary, custom_id="staff_app_overview")
    async def overview_button(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "**RESOURCE STAFF**\n"
            "╰┈ **scenepack creator**\n"
            "making scenepacks for the server/scenepack account.\n\n"
            "╰┈ **resource/design contributer** \n"
            "being a verified creator for the starbound website (presets, colorings, banners, images, more)\n\n"
            "╰┈ **beta tester** \n"
            "responsible for creating, testing, and sharing early access ideas for any part of starbound.\n\n"
            "**SERVER STAFF**\n"
            "╰┈ **moderator** \n"
            "directing members to where to go & what they need, and working closely with the owner (isa) on server improvements and conflict.\n\n"
            "╰┈ **actives monitor** \n"
            "keeping the server active by pinging roles & asking questions/delivering info by a decent amount.",
            ephemeral=True
        )

    @discord.ui.button(label="apply", style=discord.ButtonStyle.primary, custom_id="staff_app_apply")
    async def apply_button(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(StaffApplicationInitialModal())

class StaffApplicationInitialModal(discord.ui.Modal, title="staff application: choose position"):
    position_choice = discord.ui.TextInput(
        label="which position are you applying for?",
        required=True,
        style=discord.TextStyle.short,
    )

    async def on_submit(self, interaction: Interaction):
        """Handles the submission of the initial position choice."""
        choice = sanitize_text(self.position_choice.value).lower().strip()

        if "moderator" in choice:
            view = discord.ui.View(timeout=300)
            button = discord.ui.Button(label="continue moderator application", style=discord.ButtonStyle.primary)

            async def moderator_callback(interaction: Interaction):
                await interaction.response.send_modal(ModeratorApplicationModal())

            button.callback = moderator_callback
            view.add_item(button)
            await interaction.response.send_message("great! please continue to the moderator application.", view=view, ephemeral=True)

        elif "resource creator" in choice or "other" in choice:
            view = discord.ui.View(timeout=300)
            button = discord.ui.Button(label="continue resource creator application", style=discord.ButtonStyle.primary)

            async def resource_creator_callback(interaction: Interaction):
                await interaction.response.send_modal(ResourceCreatorApplicationModal())

            button.callback = resource_creator_callback
            view.add_item(button)
            await interaction.response.send_message("great! please continue to the resource creator application.", view=view, ephemeral=True)

        else:
            await interaction.response.send_message(
                "please choose 'moderator', 'resource creator', or 'other'.",
                ephemeral=True
            )

class ModeratorApplicationModal(discord.ui.Modal, title="staff application: moderator"):
    discord_username = discord.ui.TextInput(
        label="discord username?",
        required=True,
        style=discord.TextStyle.short,
    )
    activity_level = discord.ui.TextInput(
        label="how active are you on discord?",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    rule_break_scenario = discord.ui.TextInput(
        label="rule break/raid scenario: what do you do?",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    server_ideas = discord.ui.TextInput(
        label="what ideas do you have for the server?",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    additional_questions = discord.ui.TextInput(
        label="additional questions?",
        required=False,
        style=discord.TextStyle.paragraph,
    )

    async def on_submit(self, interaction: Interaction):
        approval_channel = get_messageable_channel_from_guild(interaction, PRESET_APPROVAL_CHANNEL_ID)
        if not approval_channel:
            await interaction.response.send_message(
                "error: application approval channel not found or not messageable. please contact an admin.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="new moderator application",
            color=discord.Color.blue()
        )
        embed.add_field(name="applicant", value=interaction.user.mention, inline=False)
        embed.add_field(name="discord username", value=sanitize_text(self.discord_username.value), inline=False)
        embed.add_field(name="activity level", value=sanitize_text(self.activity_level.value), inline=False)
        embed.add_field(name="rule break scenario", value=sanitize_text(self.rule_break_scenario.value), inline=False)
        embed.add_field(name="server ideas", value=sanitize_text(self.server_ideas.value), inline=False)
        if self.additional_questions.value:
            embed.add_field(name="additional questions", value=sanitize_text(self.additional_questions.value), inline=False)
        
        embed.set_footer(text=f"user id: {interaction.user.id}")

        try:
            await approval_channel.send(embed=embed)
            await interaction.response.send_message(
                "your moderator application has been submitted for review!",
                ephemeral=True
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "i don't have permission to send messages in the approval channel.",
                ephemeral=True
            )
        except discord.HTTPException as e:
            logging.exception("HTTP error submitting moderator application")
            await interaction.response.send_message(f"an error occurred: {e}", ephemeral=True)

class ResourceCreatorApplicationModal(discord.ui.Modal, title="staff application: resource creator/other"):
    discord_username = discord.ui.TextInput(
        label="discord username?",
        required=True,
        style=discord.TextStyle.short,
    )
    editing_apps = discord.ui.TextInput(
        label="what editing apps do you use?",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    resource_types = discord.ui.TextInput(
        label="what kind of resources would you provide?",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    contribution_frequency = discord.ui.TextInput(
        label="how often can you contribute?",
        required=True,
        style=discord.TextStyle.short,
    )
    additional_questions = discord.ui.TextInput(
        label="web design experience / additional questions?",
        required=False,
        style=discord.TextStyle.paragraph,
    )

    async def on_submit(self, interaction: Interaction):
        approval_channel = get_messageable_channel_from_guild(interaction, PRESET_APPROVAL_CHANNEL_ID)
        if not approval_channel:
            await interaction.response.send_message(
                "error: application approval channel not found or not messageable. please contact an admin.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="new resource creator/other application",
            color=discord.Color.purple()
        )
        embed.add_field(name="applicant", value=interaction.user.mention, inline=False)
        embed.add_field(name="discord username", value=sanitize_text(self.discord_username.value), inline=False)
        embed.add_field(name="editing apps", value=sanitize_text(self.editing_apps.value), inline=False)
        embed.add_field(name="resource types", value=sanitize_text(self.resource_types.value), inline=False)
        embed.add_field(name="contribution frequency", value=sanitize_text(self.contribution_frequency.value), inline=False)
        if self.additional_questions.value:
            embed.add_field(name="web design/additional info", value=sanitize_text(self.additional_questions.value), inline=False)
        
        embed.set_footer(text=f"user id: {interaction.user.id}")

        try:
            await approval_channel.send(embed=embed)
            await interaction.response.send_message(
                "your resource creator/other application has been submitted for review!",
                ephemeral=True
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "i don't have permission to send messages in the approval channel.",
                ephemeral=True
            )
        except discord.HTTPException as e:
            logging.exception("HTTP error submitting resource creator application")
            await interaction.response.send_message(f"an error occurred: {e}", ephemeral=True)

@bot.tree.command(name="post_apply_message", description="Posts the staff application message.")
@app_commands.default_permissions(administrator=True)
@app_commands.check(trusted_admin_app_check)
async def post_apply_message(interaction: Interaction):
    """Posts the staff application embed to the designated channel."""
    channel = await get_messageable_client_channel(STAFF_APPLY_CHANNEL_ID, interaction.client)
    if not channel:
        await interaction.response.send_message(f"Error: Channel with ID {STAFF_APPLY_CHANNEL_ID} not found or not messageable.", ephemeral=True)
        return

    embed = discord.Embed(
        title="join our staff team ‧₊˚",
        description=(
            "applications are always open and looked over on a frequent basis.\n\n"
            "for moderators, you will be put on a trial to determine your abilities to become apart of staff.\n\n"
            "**requirements for mod/activity monitor**\n"
            "- atleast level 3 on arcane\n"
            "- can be active atleast twice per week\n\n"
            "click on the “overview” button for available staff descriptions\n\n"
            "click on the “apply” button to start the application button through our bot\n\n"
            "click on “apply 2” to apply using our google form\n\n"
            "**(please ping @isabellaa.173 in the thread attached if you apply using the google form)**"
        ),
        color=discord.Color.light_grey()
    )

    view = StaffApplicationView()

    try:
        await channel.send(embed=embed, view=view)
        await interaction.response.send_message(f"Application message posted in {getattr(channel, 'mention', f'<#{STAFF_APPLY_CHANNEL_ID}>')}.", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message("I don't have permission to send messages in that channel.", ephemeral=True)
    except discord.HTTPException as e:
        logging.exception("HTTP error posting staff apply message")
        await interaction.response.send_message(f"An error occurred: {e}", ephemeral=True)


class SupernovaApplicationModal(discord.ui.Modal, title="Supernova Unit Application"):
    sample_of_edits = discord.ui.TextInput(
        label="Sample of edits:",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    social_media = discord.ui.TextInput(
        label="Social media:",
        required=True,
        style=discord.TextStyle.short,
    )
    facts_about_you = discord.ui.TextInput(
        label="Facts about you:",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    rank_applying_for = discord.ui.TextInput(
        label="What rank you’re applying for (1, 2, or 3):",
        required=True,
        style=discord.TextStyle.short,
        max_length=5,
    )

    async def on_submit(self, interaction: Interaction):
        approval_channel = get_messageable_channel_from_guild(interaction, SUPERNOVA_APPROVAL_CHANNEL_ID)
        if not approval_channel:
            await interaction.response.send_message(
                f"Error: Application approval channel ({SUPERNOVA_APPROVAL_CHANNEL_ID}) not found or not messageable. Please contact an admin.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="New Supernova Unit Application",
            color=discord.Color.dark_grey()
        )
        embed.set_author(name=f"Applicant: {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
        embed.add_field(name="Social Media", value=sanitize_text(self.social_media.value), inline=False)
        embed.add_field(name="Rank Applying For", value=sanitize_text(self.rank_applying_for.value), inline=False)
        embed.add_field(name="Facts About Applicant", value=sanitize_text(self.facts_about_you.value), inline=False)
        embed.add_field(name="Sample of Edits", value=sanitize_text(self.sample_of_edits.value), inline=False)
        embed.set_footer(text=f"User ID: {interaction.user.id}")

        try:
            await approval_channel.send(embed=embed)
            await interaction.response.send_message(
                "Your Supernova application has been submitted for review! ",
                ephemeral=True
            )
        except discord.Forbidden:
            await interaction.response.send_message("I don't have permission to send messages in the approval channel.", ephemeral=True)
        except discord.HTTPException as e:
            logging.exception("HTTP error submitting supernova application")
            await interaction.response.send_message(f"An error occurred: {e}", ephemeral=True)

class SupernovaInfoView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="apply", style=discord.ButtonStyle.secondary, custom_id="supernova_apply_button")
    async def apply_button(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SupernovaApplicationModal())

@bot.tree.command(name="post_supernova_info", description="Posts the supernova unit info embed.")
@app_commands.default_permissions(administrator=True)
@app_commands.check(trusted_admin_app_check)
async def post_supernova_info(interaction: Interaction):
    """Posts the supernova unit info embed to the designated channel."""
    channel = await get_messageable_client_channel(SUPERNOVA_INFO_CHANNEL_ID, interaction.client)
    if not channel:
        await interaction.response.send_message(f"Error: Channel with ID {SUPERNOVA_INFO_CHANNEL_ID} not found or not messageable.", ephemeral=True)
        return

    embed = discord.Embed(
        description=(
            "**want to get premium access without contributing to the starbound site or boosting?**\n\n"
            "⋆˚࿔ join the supernova unit 𝜗𝜚˚⋆\n\n"
            "rank levels:\n\n"
            "1 - most advanced editors\n"
            "2 - high following (1k+)\n"
            "3 - general rank\n\n\n"
            "perks of all rank levels\n\n"
            "- Custom rank role + 1 personal role\n"
            "- image perms in general chat\n"
            "- presets without gateway access\n\n\n"
            "rank 2 perks:\n\n"
            "- Everything in rank 3\n"
            "    - Private channel gallery to share edits\n\n"
            "Rank 1 perks:\n"
            "    - Everything in rank 2 + \n"
            f"    - priority scenepack/resource requests in <#{SUPERNOVA_PRIORITY_CHANNEL_ID}>"
        ),
        color=discord.Color.dark_grey()
    )

    view = SupernovaInfoView()
    try:
        await channel.send(embed=embed, view=view)
        await interaction.response.send_message(f"Supernova info posted in {getattr(channel, 'mention', f'<#{SUPERNOVA_INFO_CHANNEL_ID}>')}.", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message("I don't have permission to send messages in that channel.", ephemeral=True)
    except discord.HTTPException as e:
        logging.exception("HTTP error posting supernova info")
        await interaction.response.send_message(f"An error occurred: {e}", ephemeral=True)

@bot.tree.command(name="editjar", description="Submit your edit to the edit jar!")
@app_commands.describe(
    video="The video you want to submit (mp4 or mov).",
    username="Your social media username (e.g., @username)."
)
async def editjar(interaction: Interaction, video: discord.Attachment, username: str):
    """Allows a user to submit a video and username to the edit jar."""
    if not video.content_type or not video.content_type.startswith("video/"):
        await interaction.response.send_message("That doesn't look like a video file. Please attach a video!", ephemeral=True)
        return

    if not url_has_video_extension(video.url):
        await interaction.response.send_message("Please use a .mp4 or .mov video file.", ephemeral=True)
        return

    try:
        with open(EDITJAR_FILE, 'r') as f:
            jar_entries = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        jar_entries = []

    new_entry = {
        "submitter_id": interaction.user.id,
        "submitter_name": interaction.user.display_name,
        "username": sanitize_text(username),
        "video_url": video.url
    }
    jar_entries.append(new_entry)

    with open(EDITJAR_FILE, 'w') as f:
        json.dump(jar_entries, f, indent=4)

    await interaction.response.send_message("Your edit has been successfully added to the jar! Good luck ", ephemeral=True)


@bot.tree.command(name="spin", description="Spin the edit jar to pick a random winner.")
async def spin(interaction: Interaction):
    """Picks a random entry from the edit jar. (Bot owner only)"""
    if not check_bot_owner_permission(interaction):
        audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "spin")
        await interaction.response.send_message("Sorry, only the bot owner can spin the jar.", ephemeral=True)
        return

    try:
        with open(EDITJAR_FILE, 'r+') as f:
            jar_entries = json.load(f)
            if not jar_entries:
                await interaction.response.send_message("The edit jar is empty!", ephemeral=True)
                return

            winner = random.choice(jar_entries)
            jar_entries.remove(winner)
            f.seek(0)
            json.dump(jar_entries, f, indent=4)
            f.truncate()
            await interaction.response.send_message(f" Congrats to **{winner['username']}**! \n{winner['video_url']}")
    except (FileNotFoundError, json.JSONDecodeError):
        await interaction.response.send_message("The edit jar is empty!", ephemeral=True)

class WorkAdModal(discord.ui.Modal, title="work ad application"):
    discord_username = discord.ui.TextInput(
        label="discord username",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )
    post_title = discord.ui.TextInput(
        label="title for post",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )
    description = discord.ui.TextInput(
        label="description of services",
        required=True,
        style=discord.TextStyle.paragraph,
        max_length=1000,
    )
    portfolio_link = discord.ui.TextInput(
        label="portfolio link (must have 3+ reviews)",
        required=True,
        style=discord.TextStyle.short,
        max_length=500,
    )
    extra_comments = discord.ui.TextInput(
        label="extra comments",
        required=False,
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    async def on_submit(self, interaction: Interaction):
        await interaction.response.defer(ephemeral=True)

        approval_channel = None
        try:
            fetched = await interaction.client.fetch_channel(WORK_AD_APPROVAL_CHANNEL_ID)
            if isinstance(fetched, discord.abc.Messageable):
                approval_channel = fetched
        except (discord.NotFound, discord.Forbidden):
            pass
        if approval_channel is None:
            await interaction.followup.send(
                "something went wrong finding the review channel. ping a mod!",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="new work ad submission",
            color=discord.Color.light_grey()
        )
        embed.add_field(name="discord username", value=sanitize_text(self.discord_username.value), inline=False)
        embed.add_field(name="title for post", value=sanitize_text(self.post_title.value), inline=False)
        embed.add_field(name="description of services", value=sanitize_text(self.description.value), inline=False)
        # Validate portfolio URL
        safe_portfolio = normalize_public_url(self.portfolio_link.value)
        if not safe_portfolio:
            await interaction.followup.send(
                "Invalid portfolio URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
                ephemeral=True
            )
            return

        embed.add_field(name="portfolio link", value=sanitize_text(safe_portfolio), inline=False)
        if self.extra_comments.value:
            embed.add_field(name="extra comments", value=sanitize_text(self.extra_comments.value), inline=False)
        embed.set_footer(text=f"submitted by: {interaction.user.name} | user id: {interaction.user.id}")

        view = WorkAdApprovalView(
            applicant_id=interaction.user.id,
            post_title=sanitize_text(self.post_title.value),
            description=sanitize_text(self.description.value),
            portfolio=sanitize_text(safe_portfolio),
            username=sanitize_text(self.discord_username.value),
            extra=sanitize_text(self.extra_comments.value) if self.extra_comments.value else None,
        )

        try:
            await approval_channel.send(embed=embed, view=view)
        except discord.Forbidden:
            await interaction.followup.send(
                "i don't have permission to send messages in the review channel.",
                ephemeral=True
            )
            return

        await interaction.followup.send(
            "your work ad has been sent! please wait until verification is complete to promote.",
            ephemeral=True
        )


class WorkAdApprovalView(discord.ui.View):
    def __init__(self, applicant_id, post_title, description, portfolio, username, extra):
        super().__init__(timeout=None)
        self.applicant_id = applicant_id
        self.post_title = post_title
        self.description = description
        self.portfolio = portfolio
        self.username = username
        self.extra = extra

    async def interaction_check(self, interaction: Interaction) -> bool:
        if check_moderator_permission(interaction):
            return True
        await interaction.response.send_message(
            "only authorized staff in the home server can approve or deny work ads.", ephemeral=True,
        )
        return False

    @discord.ui.button(label="accept", style=discord.ButtonStyle.success, custom_id="work_ad_accept")
    async def accept_button(self, interaction: Interaction, _button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)

        try:
            channel = await interaction.client.fetch_channel(WORK_AD_CHANNEL_ID)
        except (discord.NotFound, discord.Forbidden):
            await interaction.followup.send("couldn't find the work ad channel.", ephemeral=True)
            return

        if not isinstance(channel, (discord.TextChannel, discord.ForumChannel)):
            await interaction.followup.send(
                "work ad channel is not a thread-capable text channel.",
                ephemeral=True,
            )
            return

        thread_channel = cast(discord.TextChannel, channel)

        # Validate portfolio URL before posting
        safe_portfolio = normalize_public_url(self.portfolio)
        if not safe_portfolio:
            await interaction.followup.send(
                "Invalid portfolio URL detected during approval. Aborting post.",
                ephemeral=True
            )
            return

        header = f"**<@{self.applicant_id}>'s service**"
        content_lines = [header, self.description, f"\nportfolio: {safe_portfolio}"]
        if self.extra:
            content_lines.append(f"\n{self.extra}")
        post_content = "\n".join(content_lines)

        thread = None
        try:
            thread = await thread_channel.create_thread(name=self.post_title)
            await thread.send(post_content)
        except discord.Forbidden:
            await interaction.followup.send("i don't have permission to create posts in that channel.", ephemeral=True)
            return
        except Exception as e:
            await interaction.followup.send(f"something went wrong creating the post: {e}", ephemeral=True)
            return

        interested_view = WorkAdInterestedView(applicant_id=self.applicant_id)
        try:
            await thread.send(view=interested_view)
        except Exception:
            pass

        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        try:
            if interaction.message:
                await interaction.message.edit(view=self)
        except Exception:
            pass

        await interaction.followup.send(f"accepted — post created: {thread.mention}", ephemeral=True)

    @discord.ui.button(label="deny", style=discord.ButtonStyle.danger, custom_id="work_ad_deny")
    async def deny_button(self, interaction: Interaction, _button: discord.ui.Button):
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        await interaction.response.edit_message(content="application denied.", view=self)


class WorkAdInterestedView(discord.ui.View):
    def __init__(self, applicant_id):
        super().__init__(timeout=None)
        self.applicant_id = applicant_id

    @discord.ui.button(label="i'm interested", style=discord.ButtonStyle.secondary, custom_id="work_ad_interested")
    async def interested_button(self, interaction: Interaction, _button: discord.ui.Button):
        await interaction.response.send_message(
            f"꒰ <@{self.applicant_id}> , {interaction.user.mention} would like to talk to you! ꒱"
        )


class WorkAdView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="apply here ", style=discord.ButtonStyle.secondary, custom_id="work_ad_apply_button")
    async def apply_button(self, interaction: Interaction, _button: discord.ui.Button):
        await interaction.response.send_modal(WorkAdModal())


@bot.tree.command(name="post_work_ad_button", description="posts the work ad apply button in the designated thread.")
@app_commands.default_permissions(administrator=True)
@app_commands.check(trusted_admin_app_check)
async def post_work_ad_button(interaction: Interaction):
    """Posts the WorkAdView button into the designated thread."""
    channel = bot.get_channel(WORK_AD_CHANNEL_ID)
    if channel is None:
        await interaction.response.send_message(
            f"couldn't find channel `{WORK_AD_CHANNEL_ID}`.",
            ephemeral=True,
        )
        return

    thread: Optional[discord.Thread] = None
    get_thread = getattr(channel, "get_thread", None)
    if callable(get_thread):
        try:
            _t = get_thread(WORK_AD_THREAD_ID)
            thread = _t if isinstance(_t, discord.Thread) else None
        except Exception:
            thread = None

    if thread is None:
        try:
            obj = await bot.fetch_channel(WORK_AD_THREAD_ID)
            if isinstance(obj, discord.Thread):
                thread = obj
            else:
                thread = None
        except discord.NotFound:
            thread = None
        except discord.Forbidden:
            thread = None
        except Exception:
            thread = None

    if thread is None:
        await interaction.response.send_message(
            "couldn't find the target thread (or the bot lacks access).",
            ephemeral=True,
        )
        return

    view = WorkAdView()
    try:
        await thread.send(view=view)
    except discord.Forbidden:
        await interaction.response.send_message(
            "I don't have permission to send in that thread.",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(
        f"apply button posted in {thread.mention}.",
        ephemeral=True,
    )



@bot.tree.command(name="starpoints", description="check your star points balance.")
async def starpoints(interaction: Interaction):
    """Check how many star points you have (shared with Bot4)."""
    balance = get_shared_points(interaction.user.id, STAR_POINTS_PATH)
    await interaction.response.send_message(
        f"you have **{balance}** star points. earn more through trivia and games in <#{TRIVIA_GAMES_CHANNEL_ID}>!",
        ephemeral=True
    )


@bot.tree.command(name="sync-star-points", description="synchronize the shared star-point database.")
@app_commands.default_permissions(administrator=True)
async def sync_star_points_command(interaction: Interaction):
    """Normalize and synchronize the shared store used by Bots 1, 2, and 3."""
    if not check_star_admin_permission(interaction):
        await interaction.response.send_message("only a server administrator can sync star points.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        result = await asyncio.to_thread(
            sync_shared_points,
            STAR_POINTS_PATH,
            legacy_paths=(LEGACY_BOT4_STAR_POINTS_PATH,),
        )
        await interaction.followup.send(
            f"star points synchronized across Bots 1, 2, and 3. "
            f"tracked users: **{result['users']}** • total points: **{result['total']}**.",
            ephemeral=True,
        )
    except Exception as error:
        logging.exception("star-point synchronization failed")
        await interaction.followup.send(f"star-point sync failed: {error}", ephemeral=True)


@bot.tree.command(name="grant-role-stars", description="give every member of a role star points.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(role="the role whose members receive points", amount="points to give each member")
async def grant_role_stars_command(
    interaction: Interaction,
    role: discord.Role,
    amount: app_commands.Range[int, 1, 1000000],
):
    """Grant the same number of points to every member of a selected role."""
    if not check_star_admin_permission(interaction):
        await interaction.response.send_message("only a server administrator can grant star points.", ephemeral=True)
        return

    members = [member for member in role.members if not member.bot]
    if not members:
        await interaction.response.send_message("that role has no non-bot members.", ephemeral=True)
        return

    try:
        balances = add_shared_points_for_users(
            (member.id for member in members),
            amount,
            STAR_POINTS_PATH,
        )
        await interaction.response.send_message(
            f"granted **{amount}** star points to **{len(balances)}** members with {role.mention}.",
            ephemeral=True,
        )
    except Exception as error:
        logging.exception("role star-point grant failed")
        await interaction.response.send_message(f"could not grant star points: {error}", ephemeral=True)


@bot.tree.command(name="addstars", description="add star points to a user (owner only).")
@app_commands.describe(user="The user to add points to", amount="Amount of points to add")
async def addstars(interaction: Interaction, user: discord.Member, amount: int):
    """Add star points to a user. Owner only."""
    if not check_bot_owner_permission(interaction):
        audit_logger.log_access_denied(interaction.user.id, str(interaction.user), "addstars")
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    if amount <= 0:
        await interaction.response.send_message("amount must be positive.", ephemeral=True)
        return
    balance = add_shared_points(user.id, amount, STAR_POINTS_PATH)
    await interaction.response.send_message(
        f"added **{amount}** star points to {user.mention}. they now have **{balance}** points.",
        ephemeral=True
    )


@bot.tree.command(name="removestars", description="remove star points from a user (owner only).")
@app_commands.describe(user="The user to remove points from", amount="Amount of points to remove")
async def removestars(interaction: Interaction, user: discord.Member, amount: int):
    """Remove star points from a user. Owner only."""
    if not check_bot_owner_permission(interaction):
        audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "removestars")
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    if amount <= 0:
        await interaction.response.send_message("amount must be positive.", ephemeral=True)
        return
    current = get_shared_points(user.id, STAR_POINTS_PATH)
    if amount > current:
        await interaction.response.send_message(
            f"cannot remove more points than {user.mention} has ({current}).", ephemeral=True
        )
        return
    balance = remove_shared_points(user.id, amount, STAR_POINTS_PATH)
    await interaction.response.send_message(
        f"removed **{amount}** star points from {user.mention}. they now have **{balance}** points.",
        ephemeral=True
    )


# ============================================================================
# BOT4 GAMES INTEGRATION
# ============================================================================

# Bot4 Game State Tracking
bot.active_number_games = getattr(bot, 'active_number_games', {})
bot.active_word_games = getattr(bot, 'active_word_games', {})
bot.active_edit_quiz_games = getattr(bot, 'active_edit_quiz_games', {})
bot.active_trivia_players = getattr(bot, 'active_trivia_players', set())
bot.user_question_pools = getattr(bot, 'user_question_pools', {})
bot.trivia_scores = getattr(bot, 'trivia_scores', {})
bot.leaderboard_names = getattr(bot, 'leaderboard_names', {})


# ============================================================================
# TRIVIA GAME
# ============================================================================

class TriviaQuestionView(discord.ui.View):
    """A view that displays the buttons for a single trivia question."""
    def __init__(self, question_data: dict):
        super().__init__(timeout=180)
        self.question_data = question_data
        self.correct_answer = question_data["answer"]
        self.interaction = None
        self.result = None

        for key, value in question_data["options"].items():
            button = discord.ui.Button(label=value.lower(), style=discord.ButtonStyle.secondary, custom_id=key)
            button.callback = self.button_callback
            self.add_item(button)

    async def button_callback(self, interaction: discord.Interaction):
        user_id = interaction.user.id
        user_key = str(user_id)
        chosen_answer = interaction.data["custom_id"]

        for item in self.children:
            item.disabled = True

        if chosen_answer == self.correct_answer:
            self.result = True
            bot.trivia_scores[user_id] = bot.trivia_scores.get(user_id, 0) + 1
            balance = add_shared_points(user_id, 1, STAR_POINTS_PATH)
            response_message = f"correct! you earned a star point. you now have **{balance}** star point(s)."
        else:
            self.result = False
            bot.trivia_scores[user_id] = max(0, bot.trivia_scores.get(user_id, 0) - 1)
            balance = remove_shared_points(user_id, 1, STAR_POINTS_PATH)
            correct_option_text = self.question_data["options"][self.correct_answer].lower()
            response_message = f"that's not right. correct answer: **{correct_option_text}**. you lost a star point and now have **{balance}** star point(s)."

        next_view = NextOrQuitView()

        await interaction.response.edit_message(content=response_message, view=next_view)

        await next_view.wait()

        if next_view.next_question:
            self.result = 'next'
        else:
            self.result = 'quit'

        self.stop()

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.interaction and not self.interaction.response.is_done():
            await self.interaction.edit_original_response(content="you took too long to answer! the game has ended.", view=self)


class NextOrQuitView(discord.ui.View):
    """A view with a 'Next Question' and a 'Quit' button."""
    def __init__(self):
        super().__init__(timeout=60)
        self.next_question = False

    @discord.ui.button(label="Next Question", style=discord.ButtonStyle.green, custom_id="next_question")
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.next_question = True
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="Quit", style=discord.ButtonStyle.red, custom_id="quit_trivia")
    async def quit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="you have quit the trivia game. see you next time!", view=None)
        self.stop()


class TriviaView(discord.ui.View):
    def __init__(self, questions: list):
        super().__init__(timeout=None)
        self.questions = questions

    @discord.ui.button(label="Start Trivia", style=discord.ButtonStyle.green, custom_id="start_trivia_button")
    async def start_trivia(self, interaction: discord.Interaction, button: discord.ui.Button):
        user_id = interaction.user.id

        if not self.questions:
            await interaction.response.send_message(
                "sorry, there are no trivia questions loaded right now.",
                ephemeral=True
            )
            return

        if user_id in bot.active_trivia_players:
            await interaction.response.send_message(
                "you already have a trivia question active! please answer it before starting a new one.",
                ephemeral=True
            )
            return

        bot.active_trivia_players.add(user_id)
        bot.user_question_pools[user_id] = self.questions.copy()
        await ask_question(interaction)


async def ask_question(interaction: discord.Interaction):
    """Selects a random question and presents it to the user."""
    user_id = interaction.user.id

    if not bot.user_question_pools.get(user_id):
        await interaction.response.edit_message(content="you've answered all the available questions! great job! play again to restart.", view=None)
        if user_id in bot.active_trivia_players:
            bot.active_trivia_players.remove(user_id)
        if user_id in bot.user_question_pools:
            del bot.user_question_pools[user_id]
        return

    question_data = bot.user_question_pools[user_id].pop(random.randrange(len(bot.user_question_pools[user_id])))

    question_text = f"**{question_data['difficulty'].lower()} question:**\n> {question_data['question']}"

    question_view = TriviaQuestionView(question_data)

    if interaction.response.is_done():
        await interaction.followup.send(question_text, view=question_view, ephemeral=True)
    else:
        await interaction.response.send_message(question_text, view=question_view, ephemeral=True)

    await question_view.wait()

    if question_view.result == 'next':
        await ask_question(question_view.interaction)
    else:
        if user_id in bot.active_trivia_players:
            bot.active_trivia_players.remove(user_id)
        if user_id in bot.user_question_pools:
            del bot.user_question_pools[user_id]
        if question_view.result is None and not interaction.response.is_done():
            await interaction.edit_original_response(content="you took too long to answer! the game has ended.", view=None)


class TriviaDropView(discord.ui.View):
    """Public trivia drop: up to three users can answer each question."""
    def __init__(self, question_data: dict):
        super().__init__(timeout=60)
        self.question_data = question_data
        self.correct_answer = question_data["answer"]
        self.answered_users = set()
        self.max_answers = 3

        for key, value in question_data["options"].items():
            button = discord.ui.Button(
                label=sanitize_text(str(value))[:80],
                style=discord.ButtonStyle.secondary,
                custom_id=f"trivia_drop_{key}",
            )
            button.callback = self._make_callback(key)
            self.add_item(button)

    def _make_callback(self, chosen_key: str):
        async def callback(interaction: discord.Interaction):
            user_id = interaction.user.id
            if user_id in self.answered_users:
                await interaction.response.send_message("you already answered this one!", ephemeral=True)
                return
            if len(self.answered_users) >= self.max_answers:
                await interaction.response.send_message("all spots for this question have been taken!", ephemeral=True)
                return

            self.answered_users.add(user_id)
            if chosen_key == self.correct_answer:
                balance = add_shared_points(user_id, 1, STAR_POINTS_PATH)
                result = f"right, {interaction.user.mention}. +1 star point (total: {balance})"
            else:
                result = f"wrong, {interaction.user.mention}."

            if len(self.answered_users) >= self.max_answers:
                for item in self.children:
                    item.disabled = True
                await interaction.response.edit_message(view=self)
                await interaction.followup.send(result)
                self.stop()
            else:
                await interaction.response.send_message(result)

        return callback

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        message = getattr(self, "message", None)
        if message:
            try:
                await message.edit(content="time's up! no more answers accepted.", view=self)
            except (discord.NotFound, discord.HTTPException):
                pass


async def maybe_random_trivia_drop(message: discord.Message):
    """Use Bot4-style chance/cooldown drops in the configured channel."""
    config = bot.trivia_drop_config
    if not config.get("enabled") or message.guild is None:
        return
    if message.guild.id != config.get("guild_id") or message.channel.id != config.get("channel_id"):
        return
    if not bot.trivia_questions or time.time() < config.get("next_allowed_at", 0):
        return
    if random.random() >= config.get("chance_percent", 5.0) / 100:
        return

    config["next_allowed_at"] = time.time() + (config["interval_minutes"] * 60)
    save_json(TRIVIA_DROP_CONFIG_PATH, config)
    question_data = random.choice(bot.trivia_questions)
    options_text = "\n".join(
        f"**{sanitize_text(str(key))}.** {sanitize_text(str(value))}"
        for key, value in question_data["options"].items()
    )
    content = f"pop quiz! {sanitize_text(question_data['question'])}\n\n{options_text}"
    view = TriviaDropView(question_data)
    try:
        view.message = await message.channel.send(content, view=view)
    except (discord.Forbidden, discord.HTTPException):
        logging.exception("Could not send trivia drop")


@bot.tree.command(name="scheduletrivia", description="configure random public trivia drops (admin only).")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    channel="the channel where trivia drops may appear",
    interval_minutes="minimum minutes between successful drops",
    chance_percent="chance per message after the interval, from 0.1 to 100",
    enabled="turn trivia drops on or off",
)
async def scheduletrivia_command(
    interaction: Interaction,
    channel: discord.TextChannel,
    interval_minutes: int,
    chance_percent: float = 5.0,
    enabled: bool = True,
):
    if not check_star_admin_permission(interaction):
        await interaction.response.send_message("only home-server administrators can configure trivia.", ephemeral=True)
        return
    if interval_minutes < 1 or interval_minutes > 10080:
        await interaction.response.send_message("interval must be between 1 minute and 7 days.", ephemeral=True)
        return
    if chance_percent < 0.1 or chance_percent > 100:
        await interaction.response.send_message("chance must be between 0.1 and 100 percent.", ephemeral=True)
        return

    config = {
        "enabled": enabled,
        "guild_id": interaction.guild.id,
        "channel_id": channel.id,
        "interval_minutes": interval_minutes,
        "chance_percent": chance_percent,
        "next_allowed_at": time.time() + (interval_minutes * 60) if enabled else 0.0,
    }
    bot.trivia_drop_config = config
    save_json(TRIVIA_DROP_CONFIG_PATH, config)
    status = "enabled" if enabled else "disabled"
    await interaction.response.send_message(
        f"random trivia drops {status} in {channel.mention}. "
        f"They have a {chance_percent:g}% chance per message after a {interval_minutes}-minute cooldown.",
        ephemeral=True,
    )


@bot.tree.command(name="editq", description="start a game of editors trivia!")
async def editq_command(interaction: Interaction):
    """Starts the Editors Trivia game with an explanation."""

    intro_text = (
        "welcome to starbound's editors trivia! these questions are mostly focused on known terms in the fan editing community, "
        "but it can also have a few pop culture and tv questions too!\n\n"
        "- every time you answer a question correctly, you earn a star point.\n"
        "- for every question you get wrong, you lose a star, which can go in the negatives.\n"
        "- every 5 stars will get you a prize."
    )

    view = TriviaView(bot.trivia_questions)
    await interaction.response.send_message(
        intro_text,
        view=view
    )


@bot.tree.command(name="leaderboard", description="shows the trivia leaderboard.")
async def leaderboard_command(interaction: Interaction):
    """Displays the top 10 trivia scores."""
    if not bot.trivia_scores:
        await interaction.response.send_message("The leaderboard is empty! Play some trivia to get on it.", ephemeral=True)
        return

    sorted_scores = sorted(bot.trivia_scores.items(), key=lambda item: item[1], reverse=True)

    embed = discord.Embed(
        title=" Trivia Leaderboard ",
        description="Top 10 players with the most star points!",
        color=discord.Color.gold()
    )

    for i, (user_id, score) in enumerate(sorted_scores[:10]):
        try:
            name = bot.leaderboard_names.get(user_id)
            if not name:
                user = await bot.fetch_user(user_id)
                name = user.display_name
                bot.leaderboard_names[user_id] = name
                save_json(NAMES_PATH if 'NAMES_PATH' in dir() else os.path.join(script_dir, "names.json"), bot.leaderboard_names)

            embed.add_field(name=f"{i + 1}. {name}", value=f" {score} Stars", inline=False)
        except discord.NotFound:
            embed.add_field(name=f"{i + 1}. Unknown User (ID: {user_id})", value=f" {score} Stars", inline=False)

    embed.set_footer(text="This is a snapshot. For a live leaderboard, check the dedicated channel!")
    await interaction.response.send_message(embed=embed)


# ============================================================================
# NUMBER GUESSING GAME
# ============================================================================

class NumberGuessView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=180)
        self.user_id = user_id

    @discord.ui.button(label="1-10", style=discord.ButtonStyle.primary, custom_id="guess_1_10")
    async def guess_1_10(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_guess(interaction, 1, 10)

    @discord.ui.button(label="11-20", style=discord.ButtonStyle.primary, custom_id="guess_11_20")
    async def guess_11_20(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_guess(interaction, 11, 20)

    @discord.ui.button(label="21-30", style=discord.ButtonStyle.primary, custom_id="guess_21_30")
    async def guess_21_30(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_guess(interaction, 21, 30)

    @discord.ui.button(label="31-40", style=discord.ButtonStyle.primary, custom_id="guess_31_40")
    async def guess_31_40(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_guess(interaction, 31, 40)

    @discord.ui.button(label="41-50", style=discord.ButtonStyle.primary, custom_id="guess_41_50")
    async def guess_41_50(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_guess(interaction, 41, 50)

    async def handle_guess(self, interaction: discord.Interaction, min_range: int, max_range: int):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("this isn't your game!", ephemeral=True)
            return

        game_data = bot.active_number_games.get(self.user_id)
        if not game_data:
            await interaction.response.send_message("your game has ended. start a new one with /guessnumber", ephemeral=True)
            return

        target_number = game_data['number']
        game_data['attempts'] += 1

        if min_range <= target_number <= max_range:
            if target_number == min_range or target_number == max_range:
                response = f"correct! the number was **{target_number}**! you guessed it in **{game_data['attempts']}** attempts!"
                balance = add_shared_points(self.user_id, 2, STAR_POINTS_PATH)
                response += f"\n\nyou earned **2 star points**! you now have **{balance}** points."
                del bot.active_number_games[self.user_id]
                await interaction.response.edit_message(content=response, view=None)
            else:
                if target_number - min_range <= max_range - target_number:
                    new_min = min_range
                    new_max = target_number - 1
                else:
                    new_min = target_number + 1
                    new_max = max_range

                response = f"getting warmer! the number is between **{new_min}** and **{new_max}**!\n\nattempts: **{game_data['attempts']}**"
                await interaction.response.edit_message(content=response, view=self)
        else:
            response = f" cold! the number is not between **{min_range}** and **{max_range}**.\n\nattempts: **{game_data['attempts']}**"
            await interaction.response.edit_message(content=response, view=self)


@bot.tree.command(name="guessnumber", description="guess the mystery number and earn star points!")
async def guessnumber_command(interaction: Interaction):
    """Start a number guessing game."""
    user_id = interaction.user.id

    if user_id in bot.active_number_games:
        await interaction.response.send_message("you already have a number guessing game active!", ephemeral=True)
        return

    target_number = random.randint(1, 50)
    bot.active_number_games[user_id] = {'number': target_number, 'attempts': 0}

    embed = discord.Embed(
        title="mystery number game",
        description="i'm thinking of a number between **1** and **50**!\n\nclick the range buttons to guess. you'll earn **2 star points** if you guess correctly!",
        color=discord.Color.purple()
    )

    view = NumberGuessView(user_id)
    await interaction.response.send_message(embed=embed, view=view)


# ============================================================================
# WORD SCRAMBLE GAME
# ============================================================================

WORD_LIST = [
    "fancam", "heated rivalry", "sitcom", "emowhofromwhoville", "after effects", "videostar", "alight motion",
    "scenepack", "euphoria", "instagram", "magic bullet looks", "twixtor", "sapphire", "stranger things",
    "welcome to derry", "velocity edit", "beat drop", "masking", "overlay", "coloring", "shakes", "glitches",
    "4k upscale", "sync", "fancam", "edit fixer", "ae basics", "vs basics"
]


class WordScrambleModal(discord.ui.Modal, title='word scramble guess'):
    def __init__(self, user_id: int, correct_word: str):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.correct_word = correct_word

    guess = discord.ui.TextInput(
        label='your guess',
        placeholder='type your unscrambled word here...',
        style=discord.TextStyle.short,
        required=True,
        max_length=20
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("wrong game.", ephemeral=True)
            return

        game_data = bot.active_word_games.get(self.user_id)
        if not game_data:
            await interaction.response.send_message("your game has ended. start a new one with /wordscramble", ephemeral=True)
            return

        user_guess = sanitize_text(self.guess.value).lower().strip()
        game_data['attempts'] += 1

        if user_guess == self.correct_word:
            points = max(3, 6 - game_data['attempts'])
            balance = add_shared_points(self.user_id, points, STAR_POINTS_PATH)

            embed = discord.Embed(
                title="word scramble solved!",
                description=f"congratulations! the word was **{self.correct_word}**!\n\nyou solved it in **{game_data['attempts']}** attempts and earned **{points} star points**!",
                color=discord.Color.green()
            )
            embed.set_footer(text=f"you now have {balance} star points")

            del bot.active_word_games[self.user_id]
            await interaction.response.send_message(embed=embed)
        else:
            hints = []
            if game_data['attempts'] >= 2:
                hints.append(f"first letter: **{self.correct_word[0].upper()}**")
            if game_data['attempts'] >= 3:
                hints.append(f"last letter: **{self.correct_word[-1].upper()}**")
            if game_data['attempts'] >= 4:
                hints.append(f"word length: **{len(self.correct_word)}** letters")

            hint_text = "\n".join(hints) if hints else "no hints yet. keep trying!"

            embed = discord.Embed(
                title="incorrect",
                description=f"**{user_guess}** is not the correct word.\n\n{hint_text}\n\nattempts: **{game_data['attempts']}**",
                color=discord.Color.red()
            )

            await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="wordscramble", description="unscramble the word to earn star points!")
async def wordscramble_command(interaction: Interaction):
    """Start a word scramble game."""
    user_id = interaction.user.id

    if user_id in bot.active_word_games:
        await interaction.response.send_message("you already have an active word scramble game!", ephemeral=True)
        return

    word = random.choice(WORD_LIST)
    scrambled = ''.join(random.sample(word, len(word)))

    while scrambled == word:
        scrambled = ''.join(random.sample(word, len(word)))

    bot.active_word_games[user_id] = {'word': word, 'scrambled': scrambled, 'attempts': 0}

    embed = discord.Embed(
        title="word scramble challenge",
        description=f"unscramble this word: **{scrambled.upper()}**\n\ntype your guess in the modal below!\n\nearn **3-6 star points** based on how many attempts it takes.",
        color=discord.Color.orange()
    )
    embed.add_field(name="hints", value="after 2 attempts: first letter\nafter 3 attempts: last letter\nafter 4 attempts: word length", inline=False)

    modal = WordScrambleModal(user_id, word)
    await interaction.response.send_modal(modal)


# ============================================================================
# EDITING TERMS QUIZ
# ============================================================================

EDITING_TERMS = {
    "fancam": "short video focused on one person/character with effects and music",
    "velocity edit": "changing clip speed (slow→fast→slow) synced to music for drama",
    "beat drop": "when the bass hits hard - perfect moment for big transitions",
    "sync": "making movements like clips match the music beat perfectly",
    "masking": "isolating part of a clip (like just a face) to add effects around it",
    "overlay": "extra visual layers like sparkles, particles, or text on top of video",
    "coloring": "changing video colors/mood (bloom, hue, high contrast, etc.)",
    "shakes": "adding intentional screen movement to make edits more intense",
    "glitches": "digital distortion effects for dramatic or edgy transitions",
    "4k upscale": "making low-quality clips look sharper and clearer"
}


class EditQuizView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=120)
        self.user_id = user_id
        self.score = 0
        self.questions_asked = 0
        self.max_questions = 5
        self.current_term = None
        self.correct_answer = None

        bot.active_edit_quiz_games = getattr(bot, 'active_edit_quiz_games', {})
        bot.active_edit_quiz_games[user_id] = {
            'score': 0,
            'questions_asked': 0,
            'terms_used': []
        }

        self.next_question()

    def next_question(self):
        """Select next random term that hasn't been used"""
        available_terms = [term for term in EDITING_TERMS.keys()
                          if term not in bot.active_edit_quiz_games[self.user_id]['terms_used']]

        if not available_terms:
            return False

        self.current_term = random.choice(available_terms)
        self.correct_answer = EDITING_TERMS[self.current_term]
        bot.active_edit_quiz_games[self.user_id]['terms_used'].append(self.current_term)
        return True

    def create_answer_buttons(self):
        """Create buttons for multiple choice answers"""
        self.clear_items()

        all_definitions = list(EDITING_TERMS.values())
        wrong_answers = [defn for defn in all_definitions if defn != self.correct_answer]
        random.shuffle(wrong_answers)

        selected_wrong = wrong_answers[:3]
        all_options = selected_wrong + [self.correct_answer]
        random.shuffle(all_options)

        for i, option in enumerate(all_options):
            is_correct = option == self.correct_answer
            button = discord.ui.Button(
                label=f"option {i+1}",
                style=discord.ButtonStyle.primary,
                custom_id=f"quiz_{i}_{'correct' if is_correct else 'wrong'}"
            )
            button.callback = self.create_button_callback(option, is_correct)
            self.add_item(button)

    def create_button_callback(self, option_text: str, is_correct: bool):
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != self.user_id:
                await interaction.response.send_message("this isn't your quiz!", ephemeral=True)
                return

            game_data = bot.active_edit_quiz_games.get(self.user_id)
            if not game_data:
                await interaction.response.send_message("quiz ended. start new one with /editquiz", ephemeral=True)
                return

            game_data['questions_asked'] += 1

            if is_correct:
                game_data['score'] += 1
                result_text = f"correct! **{self.current_term}** means: {option_text}"
                color = discord.Color.green()
            else:
                result_text = f"incorrect, **{self.current_term}** actually means: {self.correct_answer}"
                color = discord.Color.red()

            if game_data['questions_asked'] >= self.max_questions:
                points = game_data['score'] * 2
                balance = add_shared_points(self.user_id, points, STAR_POINTS_PATH)

                embed = discord.Embed(
                    title="editing quiz complete",
                    description=f"{result_text}\n\nfinal score: **{game_data['score']}/{self.max_questions}**\n\nyou earned **{points} star points**!",
                    color=color
                )
                embed.set_footer(text=f"you now have {balance} star points")

                del bot.active_edit_quiz_games[self.user_id]
                await interaction.response.edit_message(embed=embed, view=None)
            else:
                if self.next_question():
                    embed = discord.Embed(
                        title="editing terms quiz",
                        description=f"{result_text}\n\nnext question: what does **{self.current_term}** mean?",
                        color=color
                    )
                    embed.set_footer(text=f"score: {game_data['score']}/{game_data['questions_asked']} | question {game_data['questions_asked']+1}/{self.max_questions}")

                    self.create_answer_buttons()
                    await interaction.response.edit_message(embed=embed, view=self)
                else:
                    await interaction.response.edit_message(content="quiz completed!", view=None)

        return button_callback


@bot.tree.command(name="editquiz", description="test your knowledge of editing terms!")
async def editquiz_command(interaction: Interaction):
    """Start an editing terms quiz."""
    user_id = interaction.user.id

    bot.active_edit_quiz_games = getattr(bot, 'active_edit_quiz_games', {})
    if user_id in bot.active_edit_quiz_games:
        await interaction.response.send_message("you already have an active quiz!", ephemeral=True)
        return

    embed = discord.Embed(
        title="editing terms quiz",
        description="test your knowledge of video editing terms!\n\nyou'll get **5 multiple-choice questions** about editing terminology.\n\nearn **2 star points** for each correct answer!",
        color=discord.Color.purple()
    )

    view = EditQuizView(user_id)
    view.create_answer_buttons()

    await interaction.response.send_message(embed=embed, view=view)


# ============================================================================
# CUSTOM GAMES FRAMEWORK
# ============================================================================

# Load custom games
CUSTOM_GAMES_SEED_PATH = os.path.join(script_dir, "custom_games.json")
CUSTOM_GAMES_PATH = os.path.join(script_dir, "runtime_data", "custom_games.json")


def load_custom_games() -> dict:
    """Load mutable game data, seeding it once from the bundled game file."""
    if os.path.exists(CUSTOM_GAMES_PATH):
        data = load_json(CUSTOM_GAMES_PATH)
    else:
        data = load_json(CUSTOM_GAMES_SEED_PATH)
        if not save_json(CUSTOM_GAMES_PATH, data):
            logging.error("Could not create persistent custom-game data at %s", CUSTOM_GAMES_PATH)

    if not isinstance(data, dict):
        logging.error("Custom-game data must be a JSON object; ignoring invalid data")
        return {}
    return {str(key): value for key, value in data.items()}


def save_custom_games() -> bool:
    """Persist the in-memory custom games and report failures to callers."""
    saved = save_json(CUSTOM_GAMES_PATH, bot.custom_games)
    if not saved:
        logging.error("Could not persist custom games to %s", CUSTOM_GAMES_PATH)
    return saved


bot.custom_games = load_custom_games()
bot.active_custom_games = getattr(bot, 'active_custom_games', {})


class CreateGameModal(discord.ui.Modal, title='create a custom game'):
    game_name = discord.ui.TextInput(
        label='game name',
        placeholder='e.g., Guess the Movie',
        style=discord.TextStyle.short,
        required=True,
        max_length=50
    )

    description = discord.ui.TextInput(
        label='game description',
        placeholder='brief description of how the game works',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=500
    )

    points_reward = discord.ui.TextInput(
        label='points reward for correct answer',
        placeholder='e.g., 5',
        style=discord.TextStyle.short,
        required=True,
        max_length=3
    )

    link_to_stars = discord.ui.TextInput(
        label='link to star points? (yes/no)',
        placeholder='yes or no',
        style=discord.TextStyle.short,
        required=True,
        max_length=3
    )

    async def on_submit(self, interaction: Interaction):
        if not check_bot_owner_permission(interaction):
            await interaction.response.send_message("only the bot owner can create games!", ephemeral=True)
            return

        try:
            points = int(self.points_reward.value)
            if points < 0:
                await interaction.response.send_message("points must be a positive number!", ephemeral=True)
                return
        except ValueError:
            await interaction.response.send_message("points must be a valid number!", ephemeral=True)
            return

        link_stars = self.link_to_stars.value.lower() in ['yes', 'y', 'true']

        game_id = sanitize_text(self.game_name.value).lower().replace(' ', '_')

        if game_id in bot.custom_games:
            await interaction.response.send_message(f"a game with the name '{self.game_name.value}' already exists!", ephemeral=True)
            return

        game_data = {
            'name': sanitize_text(self.game_name.value),
            'description': sanitize_text(self.description.value),
            'points': points,
            'link_to_stars': link_stars,
            'questions': []
        }

        bot.custom_games[game_id] = game_data
        if not save_custom_games():
            del bot.custom_games[game_id]
            await interaction.response.send_message(
                "I couldn't save that game. Check the bot host's file permissions and persistent storage.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="game created!",
            description=f"**{game_data['name']}** has been created.\n\npoints per correct answer: **{points}**\nlinked to star points: **{'yes' if link_stars else 'no'}**\n\nuse `/addquestion {game_id}` to add questions.",
            color=discord.Color.green()
        )

        await interaction.response.send_message(embed=embed, ephemeral=True)


class AddQuestionModal(discord.ui.Modal, title='add a question'):
    def __init__(self, game_id: str):
        super().__init__()
        self.game_id = game_id

    question = discord.ui.TextInput(
        label='question text',
        placeholder='ask a question',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=300
    )

    correct_answer = discord.ui.TextInput(
        label='correct answer',
        placeholder='the correct answer',
        style=discord.TextStyle.short,
        required=True,
        max_length=100
    )

    wrong_answer_1 = discord.ui.TextInput(
        label='wrong answer 1',
        placeholder='a wrong answer',
        style=discord.TextStyle.short,
        required=True,
        max_length=100
    )

    wrong_answer_2 = discord.ui.TextInput(
        label='wrong answer 2',
        placeholder='another wrong answer',
        style=discord.TextStyle.short,
        required=True,
        max_length=100
    )

    wrong_answer_3 = discord.ui.TextInput(
        label='wrong answer 3',
        placeholder='another wrong answer',
        style=discord.TextStyle.short,
        required=True,
        max_length=100
    )

    async def on_submit(self, interaction: Interaction):
        if not check_bot_owner_permission(interaction):
            await interaction.response.send_message("only the bot owner can add questions!", ephemeral=True)
            return

        game_id = self.game_id

        if game_id not in bot.custom_games:
            await interaction.response.send_message(f"game '{game_id}' not found!", ephemeral=True)
            return

        question_data = {
            'question': sanitize_text(self.question.value),
            'correct': sanitize_text(self.correct_answer.value),
            'wrong': [
                sanitize_text(self.wrong_answer_1.value),
                sanitize_text(self.wrong_answer_2.value),
                sanitize_text(self.wrong_answer_3.value)
            ]
        }

        bot.custom_games[game_id]['questions'].append(question_data)
        if not save_custom_games():
            bot.custom_games[game_id]['questions'].pop()
            await interaction.response.send_message(
                "I couldn't save that question. Check the bot host's persistent storage.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="question added!",
            description=f"question has been added to **{bot.custom_games[game_id]['name']}**.\ntotal questions: **{len(bot.custom_games[game_id]['questions'])}**",
            color=discord.Color.green()
        )

        await interaction.response.send_message(embed=embed, ephemeral=True)


class AddQuestion2Modal(discord.ui.Modal, title='add another question type'):
    """Collect a non-standard custom-game question in Bot4-compatible format."""

    def __init__(self, game_id: str):
        super().__init__()
        self.game_id = game_id

    question = discord.ui.TextInput(
        label='question text',
        placeholder='ask a question',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=400,
    )

    question_type = discord.ui.TextInput(
        label='question type',
        placeholder='short_response, fill_blank, true_false, essay, typing',
        style=discord.TextStyle.short,
        required=True,
        max_length=50,
    )

    correct_answer = discord.ui.TextInput(
        label='correct answer (optional)',
        placeholder='the correct answer, if applicable',
        style=discord.TextStyle.short,
        required=False,
        max_length=200,
    )

    media_url = discord.ui.TextInput(
        label='media URL (optional)',
        placeholder='https://example.com/image.png',
        style=discord.TextStyle.short,
        required=False,
        max_length=200,
    )

    extra = discord.ui.TextInput(
        label='extra answers or metadata',
        placeholder='wrong1 | wrong2 | wrong3, if needed',
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=500,
    )

    async def on_submit(self, interaction: Interaction):
        if not check_bot_owner_permission(interaction):
            await interaction.response.send_message("only the bot owner can add questions!", ephemeral=True)
            return

        game_id = self.game_id.lower().replace(' ', '_')
        if game_id not in bot.custom_games:
            await interaction.response.send_message(
                f"game '{self.game_id}' not found. use `/listgames` to see available games.",
                ephemeral=True,
            )
            return

        media_url = normalize_public_url(self.media_url.value)
        if self.media_url.value.strip() and not media_url:
            await interaction.response.send_message("please provide a valid public http(s) media URL.", ephemeral=True)
            return

        qtype = sanitize_text(self.question_type.value).lower().replace(' ', '_')
        wrong = [sanitize_text(value.strip()) for value in self.extra.value.split('|') if value.strip()]
        question_data = {
            'question': sanitize_text(self.question.value),
            'type': qtype,
            'correct': sanitize_text(self.correct_answer.value) or None,
            'wrong': wrong,
        }
        if media_url:
            question_data['media_url'] = media_url

        bot.custom_games[game_id]['questions'].append(question_data)
        if not save_custom_games():
            bot.custom_games[game_id]['questions'].pop()
            await interaction.response.send_message(
                "I couldn't save that question. Check the bot host's persistent storage.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="question added!",
            description=(
                f"{qtype} question has been added to **{bot.custom_games[game_id]['name']}**.\n"
                f"total questions: **{len(bot.custom_games[game_id]['questions'])}**"
            ),
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="makegame", description="create a custom game (owner only).")
async def makegame_command(interaction: Interaction):
    """Create a custom game."""
    modal = CreateGameModal()
    await interaction.response.send_modal(modal)


@bot.tree.command(name="addquestion", description="add a question to a custom game (owner only).")
@app_commands.describe(game_id="The game ID to add a question to")
async def addquestion_command(interaction: Interaction, game_id: str):
    """Add a question to a custom game."""
    modal = AddQuestionModal(game_id)
    await interaction.response.send_modal(modal)


@bot.tree.command(name="addquestion2", description="add another question type to a custom game (owner only).")
@app_commands.describe(game_id="The game ID to add a question to")
async def addquestion2_command(interaction: Interaction, game_id: str):
    """Open the Bot4-compatible non-multiple-choice question modal."""
    if not check_bot_owner_permission(interaction):
        await interaction.response.send_message("only the bot owner can add questions!", ephemeral=True)
        return

    game_id_lower = game_id.lower().replace(' ', '_')
    if game_id_lower not in bot.custom_games:
        await interaction.response.send_message(
            f"game '{game_id}' not found. use `/listgames` to see available games.",
            ephemeral=True,
        )
        return

    await interaction.response.send_modal(AddQuestion2Modal(game_id_lower))


@bot.tree.command(name="listgames", description="list all available custom games.")
async def listgames_command(interaction: Interaction):
    """Shows all available custom games."""
    if not bot.custom_games:
        await interaction.response.send_message("no custom games available yet.", ephemeral=True)
        return

    embed = discord.Embed(
        title="custom games",
        color=discord.Color.purple()
    )

    for game_id, game_data in bot.custom_games.items():
        embed.add_field(
            name=game_data['name'],
            value=f"**{len(game_data['questions'])}** questions | **{game_data['points']}** points | stars: {'yes' if game_data.get('link_to_stars') else 'no'}\n`/playgame {game_id}`",
            inline=False
        )

    await interaction.response.send_message(embed=embed, ephemeral=True)


class CustomGameQuestionView(discord.ui.View):
    def __init__(
        self,
        user_id: int,
        game_id: str,
        question_index: int,
        options: list,
        timeout: Optional[float] = None,
    ):
        super().__init__(timeout=timeout)
        self.user_id = user_id
        self.game_id = game_id
        self.question_index = question_index
        self.game_data = bot.custom_games[game_id]

        # Keep the shuffled display order on the view. Previously the labels were
        # shuffled, but handle_answer rebuilt the original correct-first order,
        # causing the displayed correct option to be graded as a different answer.
        self.options = options[:4]
        for option_index, option_text in enumerate(self.options):
            button = discord.ui.Button(
                label=str(option_text)[:80],
                style=discord.ButtonStyle.secondary,
                custom_id=f"custom_game_{question_index}_{option_index}",
            )
            button.callback = self._make_answer_callback(option_index)
            self.add_item(button)

    def _make_answer_callback(self, option_index: int):
        async def callback(interaction: discord.Interaction):
            await self.handle_answer(interaction, option_index)

        return callback

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        try:
            await self.message.edit(view=self)
        except:
            pass

    async def handle_answer(self, interaction: discord.Interaction, option_index: int):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("this isn't your game!", ephemeral=True)
            return

        current_question = self.game_data['questions'][self.question_index]
        correct_answer = str(current_question['correct']).casefold().strip()
        selected = str(self.options[option_index]).casefold().strip()

        if selected == correct_answer:
            balance = add_shared_points(self.user_id, self.game_data['points'], STAR_POINTS_PATH)

            response = f"correct! you earned **{self.game_data['points']}** points!"
            bot.active_custom_games[self.user_id]['correct'] += 1
        else:
            response = f"incorrect! the correct answer was: **{current_question['correct']}**"
            bot.active_custom_games[self.user_id]['incorrect'] += 1

        next_view = CustomGameNextView(self.user_id, self.game_id, self.question_index, self.game_data)
        await interaction.response.edit_message(content=response, view=next_view)
        await next_view.wait()


class CustomGameNextView(discord.ui.View):
    def __init__(self, user_id: int, game_id: str, question_index: int, game_data: dict):
        super().__init__(timeout=30)
        self.user_id = user_id
        self.game_id = game_id
        self.question_index = question_index
        self.game_data = game_data

    @discord.ui.button(label="Next Question", style=discord.ButtonStyle.green, custom_id="custom_game_next")
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        next_index = self.question_index + 1
        if next_index >= len(self.game_data['questions']):
            # Game complete
            embed = discord.Embed(
                title="game complete!",
                description=f"you scored **{bot.active_custom_games[self.user_id]['correct']}** correct out of **{len(self.game_data['questions'])}** questions!",
                color=discord.Color.gold()
            )
            balance = load_star_points().get(str(self.user_id), 0)
            embed.set_footer(text=f"you now have {balance} star points")
            await interaction.response.edit_message(embed=embed, view=None)
            if self.user_id in bot.active_custom_games:
                del bot.active_custom_games[self.user_id]
        else:
            # Next question
            current_question = self.game_data['questions'][next_index]
            options = [current_question['correct']] + current_question['wrong']
            random.shuffle(options)

            embed = discord.Embed(
                title=self.game_data['name'],
                color=discord.Color.purple()
            )
            embed.add_field(
                name=f"question {next_index + 1} of {len(self.game_data['questions'])}",
                value=f"**{current_question['question']}**",
                inline=False
            )

            view = CustomGameQuestionView(
                self.user_id,
                self.game_id,
                next_index,
                options,
            )

            await interaction.response.edit_message(embed=embed, view=view)
        self.stop()

    @discord.ui.button(label="Quit", style=discord.ButtonStyle.red, custom_id="custom_game_quit")
    async def quit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="you have quit the game. see you next time!", view=None)
        if self.user_id in bot.active_custom_games:
            del bot.active_custom_games[self.user_id]
        self.stop()


@bot.tree.command(name="playgame", description="play a custom game.")
@app_commands.describe(game_id="The game ID to play")
async def playgame_command(interaction: Interaction, game_id: str):
    """Start playing a custom game."""
    game_id_lower = game_id.lower().replace(' ', '_')

    if game_id_lower not in bot.custom_games:
        await interaction.response.send_message(f"game '{game_id}' not found. use `/listgames` to see available games.", ephemeral=True)
        return

    game_data = bot.custom_games[game_id_lower]

    if not game_data['questions']:
        await interaction.response.send_message(f"**{game_data['name']}** has no questions yet!", ephemeral=True)
        return

    user_id = interaction.user.id

    if user_id in bot.active_custom_games:
        await interaction.response.send_message("you already have a game active! finish it first.", ephemeral=True)
        return

    bot.active_custom_games[user_id] = {'correct': 0, 'incorrect': 0}

    current_question = game_data['questions'][0]
    options = [current_question['correct']] + current_question['wrong']
    random.shuffle(options)

    embed = discord.Embed(
        title=game_data['name'],
        description=game_data['description'],
        color=discord.Color.purple()
    )
    embed.add_field(
        name=f"question 1 of {len(game_data['questions'])}",
        value=f"**{current_question['question']}**",
        inline=False
    )

    view = CustomGameQuestionView(user_id, game_id_lower, 0, options)

    await interaction.response.send_message(embed=embed, view=view)


@bot.tree.command(name="deletegame", description="delete a custom game (owner only).")
@app_commands.describe(game_id="The game ID to delete")
async def deletegame_command(interaction: Interaction, game_id: str):
    """Delete a custom game."""
    if not check_bot_owner_permission(interaction):
        await interaction.response.send_message("only the bot owner can delete games!", ephemeral=True)
        return

    game_id_lower = game_id.lower().replace(' ', '_')

    if game_id_lower not in bot.custom_games:
        await interaction.response.send_message(f"game '{game_id}' not found.", ephemeral=True)
        return

    deleted_game = bot.custom_games.pop(game_id_lower)
    game_name = deleted_game['name']
    if not save_custom_games():
        bot.custom_games[game_id_lower] = deleted_game
        await interaction.response.send_message(
            "I couldn't save that deletion. Check the bot host's persistent storage.",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(f"**{game_name}** has been deleted.", ephemeral=True)


# ============================================================================
# REQUEST SYSTEM
# ============================================================================

class RequestModal(discord.ui.Modal, title='new request'):
    request_type = discord.ui.TextInput(
        label='request type',
        placeholder='e.g., coloring, preset, audio, scenepack, overlay',
        style=discord.TextStyle.short,
        required=True
    )

    socials = discord.ui.TextInput(
        label='socials',
        placeholder='e.g., @username on tiktok, instagram',
        style=discord.TextStyle.short,
        required=True
    )

    needs = discord.ui.TextInput(
        label='describe your needs',
        placeholder='a summary of what you want in detail.',
        style=discord.TextStyle.paragraph,
        required=True
    )

    reference = discord.ui.TextInput(
        label='reference picture',
        placeholder='https://example.com/image.png',
        style=discord.TextStyle.short,
        required=False
    )

    async def on_submit(self, interaction: Interaction):
        embed = discord.Embed(
            title="new request",
            color=discord.Color.blue()
        )
        embed.add_field(name="name", value=interaction.user.display_name, inline=False)
        embed.add_field(name="request type", value=sanitize_text(self.request_type.value), inline=False)
        embed.add_field(name="socials", value=sanitize_text(self.socials.value), inline=False)
        embed.add_field(name="needs", value=sanitize_text(self.needs.value), inline=False)
        if sanitize_text(self.reference.value):
            embed.add_field(name="reference", value=sanitize_text(self.reference.value), inline=False)

        embed.set_footer(text=f"submitted by: {interaction.user.display_name}")

        await interaction.response.send_message(
            f"thanks for your submission, {interaction.user.mention}!",
            ephemeral=True
        )

        # Send to requests channel (configure this in your environment)
        REQUESTS_CHANNEL_ID = safe_int_env("REQUESTS_CHANNEL_ID")
        if REQUESTS_CHANNEL_ID:
            channel = interaction.client.get_channel(REQUESTS_CHANNEL_ID)
            if channel:
                await channel.send(embed=embed)


@bot.tree.command(name="req", description="submit a request.")
async def req_command(interaction: Interaction):
    """Opens a modal for the user to submit a request."""
    modal = RequestModal()
    await interaction.response.send_modal(modal)


# ============================================================================
# TUTORIAL SEARCH
# ============================================================================

async def search_videos(query: str, app: str) -> list:
    """Search for videos using Google Programmable Search."""
    videos = []
    search_query = f"{query} {app} tutorial"

    # Get Google API keys from config
    try:
        with open(os.path.join(script_dir, "config.json"), "r") as f:
            config = json.load(f)

        google_api_keys = config.get("GOOGLE_API_KEYS", [])
        google_search_engine_ids = config.get("GOOGLE_SEARCH_ENGINE_IDS", [])

        if not google_api_keys:
            single_key = config.get("GOOGLE_API_KEY")
            if single_key:
                google_api_keys = [single_key]

        if not google_search_engine_ids:
            single_id = config.get("GOOGLE_SEARCH_ENGINE_ID")
            if single_id:
                google_search_engine_ids = [single_id]

        if not google_api_keys or not google_search_engine_ids:
            print("ERROR: google api keys or search engine ids not configured in config.json")
            return videos

        api_key = random.choice(google_api_keys)
        search_engine_id = random.choice(google_search_engine_ids)

        url = "https://www.googleapis.com/customsearch/v1"

        headers = {
            "User-Agent": "Discord-Bot/1.0",
            "Referer": "https://discord.com"
        }

        params = {
            "q": search_query,
            "cx": search_engine_id,
            "key": api_key,
            "num": 6
        }

        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, headers=headers, timeout=10) as response:
                if response.status == 200:
                    result = await response.json()

                    if 'items' in result:
                        for item in result['items']:
                            link = item.get('link', '')
                            title = item.get('title', 'Unknown')

                            safe_link = normalize_public_url(link)
                            if not safe_link:
                                continue
                            host = urlparse(safe_link).hostname or ""
                            host = host.lower()
                            if host == "youtu.be" or host.endswith(".youtube.com") or host == "youtube.com":
                                platform = 'YouTube'
                            elif host.endswith(".tiktok.com") or host == "tiktok.com":
                                platform = 'TikTok'
                            else:
                                continue

                            videos.append({
                                'title': sanitize_text(title),
                                'url': safe_link,
                                'platform': platform
                            })

                    return videos
                else:
                    print(f"Error searching with Google API: {response.status}")
                    return videos
    except Exception as e:
        print(f"Error searching with Google API: {e}")
        return videos


@bot.tree.command(name="how2", description="search for tutorials on tiktok and youtube")
@app_commands.describe(
    query="What do you want to learn? (e.g., 'cool transition effect')",
    app="Which app? (after effects, videostar, blurrr, capcut, or alight motion)"
)
async def how2_command(interaction: Interaction, query: str, app: str):
    """Searches TikTok and YouTube for tutorials matching the query and app."""

    valid_apps = ['after effects', 'videostar', 'blurrr', 'capcut', 'alight motion']
    app_lower = app.lower().strip()

    if app_lower not in valid_apps:
        await interaction.response.send_message(
            f"invalid app! please choose from: {', '.join(valid_apps)}",
            ephemeral=True
        )
        return

    await interaction.response.defer()

    try:
        videos = await search_videos(query, app)

        if not videos:
            await interaction.followup.send(
                f"sorry, i couldn't find any tutorials for \"{query}\" using {app}. try a different search term!",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title=f"tutorial results: {query} in {app}",
            description=f"found {len(videos)} result(s)",
            color=discord.Color.blurple()
        )

        for i, video in enumerate(videos, 1):
            embed.add_field(
                name=f"{i}. {video['platform']} - {sanitize_text(video['title'])[:50]}...",
                value=video['url'],
                inline=False
            )

        await interaction.followup.send(embed=embed)

    except Exception as e:
        print(f"Error in /how2 command: {e}")
        await interaction.followup.send(
            "an error occurred while searching for videos. please try again later.",
            ephemeral=True
        )


# ============================================================================
# WORK AD SYSTEM
# ============================================================================

class WorkAdModal(discord.ui.Modal, title='apply for work ad'):
    applicant_name = discord.ui.TextInput(
        label='your name',
        placeholder='e.g., John Doe',
        style=discord.TextStyle.short,
        required=True
    )

    portfolio = discord.ui.TextInput(
        label='portfolio link',
        placeholder='e.g., https://example.com/portfolio',
        style=discord.TextStyle.short,
        required=True
    )

    experience = discord.ui.TextInput(
        label='relevant experience',
        placeholder='describe your relevant experience',
        style=discord.TextStyle.paragraph,
        required=True
    )

    async def on_submit(self, interaction: discord.Interaction):
        safe_portfolio = normalize_public_url(self.portfolio.value)
        if not safe_portfolio:
            await interaction.response.send_message(
                "Invalid portfolio URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="new work ad application",
            color=discord.Color.blurple()
        )
        embed.add_field(name="applicant", value=interaction.user.mention, inline=False)
        embed.add_field(name="name", value=sanitize_text(self.applicant_name.value), inline=False)
        embed.add_field(name="portfolio", value=safe_portfolio, inline=False)
        embed.add_field(name="experience", value=sanitize_text(self.experience.value), inline=False)
        embed.set_footer(text=f"applied by: {interaction.user.name} | id: {interaction.user.id}")

        WORK_AD_CHANNEL_ID = safe_int_env("WORK_AD_CHANNEL_ID")
        if WORK_AD_CHANNEL_ID:
            channel = interaction.client.get_channel(WORK_AD_CHANNEL_ID)
            if channel:
                await channel.send(embed=embed)
                await interaction.response.send_message("your application has been submitted!", ephemeral=True)
                return

        await interaction.response.send_message("application submitted (channel not configured).", ephemeral=True)


class WorkAdView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="apply here ", style=discord.ButtonStyle.secondary, custom_id="work_ad_apply_button")
    async def apply_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(WorkAdModal())


# ============================================================================
# STAR POINTS MANAGEMENT
# ============================================================================

@bot.tree.command(name="balance", description="check your star points balance.")
async def balance_command(interaction: Interaction):
    """Check your star points balance."""
    balance = get_shared_points(interaction.user.id, STAR_POINTS_PATH)
    await interaction.response.send_message(f"you have **{balance}** star points.", ephemeral=True)


@bot.tree.command(name="addstar", description="add star points to a user (owner only).")
@app_commands.describe(user="The user to add points to", amount="Amount of points to add")
async def addstar_command(interaction: Interaction, user: discord.Member, amount: int):
    """Add star points to a user. Owner only."""
    if not check_bot_owner_permission(interaction):
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    if amount <= 0:
        await interaction.response.send_message("amount must be positive.", ephemeral=True)
        return
    balance = add_shared_points(user.id, amount, STAR_POINTS_PATH)
    await interaction.response.send_message(
        f"added **{amount}** star points to {user.mention}. they now have **{balance}** points.",
        ephemeral=True
    )


@bot.tree.command(name="removestar", description="remove star points from a user (owner only).")
@app_commands.describe(user="The user to remove points from", amount="Amount of points to remove")
async def removestar_command(interaction: Interaction, user: discord.Member, amount: int):
    """Remove star points from a user. Owner only."""
    if not check_bot_owner_permission(interaction):
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    if amount <= 0:
        await interaction.response.send_message("amount must be positive.", ephemeral=True)
        return
    star_data = load_star_points()
    current = star_data.get(str(user.id), 0)
    if amount > current:
        await interaction.response.send_message(
            f"cannot remove more points than {user.mention} has ({current}).", ephemeral=True
        )
        return
    balance = remove_shared_points(user.id, amount, STAR_POINTS_PATH)
    await interaction.response.send_message(
        f"removed **{amount}** star points from {user.mention}. they now have **{balance}** points.",
        ephemeral=True
    )


@bot.tree.command(name="viewbalance", description="view any user's star points balance (owner only).")
@app_commands.describe(user="The user to check balance for")
async def viewbalance_command(interaction: Interaction, user: discord.Member):
    """View any user's star points balance. Owner only."""
    if not is_bot_owner(interaction):
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    balance = get_shared_points(user.id, STAR_POINTS_PATH)
    await interaction.response.send_message(f"{user.mention} has **{balance}** star points.", ephemeral=True)


# ============================================================================
# SHOP SYSTEM
# ============================================================================

SHOP_EMBED_PATH = os.path.join(script_dir, "shop_embed.json")
EARN_EMBED_PATH = os.path.join(script_dir, "earn_embed.json")

bot.shop_embed_data = load_json(SHOP_EMBED_PATH) if os.path.exists(SHOP_EMBED_PATH) else None
bot.earn_embed_data = load_json(EARN_EMBED_PATH) if os.path.exists(EARN_EMBED_PATH) else None


class ShopModal(discord.ui.Modal, title='create shop embed'):
    shop_title = discord.ui.TextInput(
        label='shop title',
        placeholder='e.g., star shop',
        required=True
    )
    shop_description = discord.ui.TextInput(
        label='shop description',
        placeholder='welcome to the star shop!',
        style=discord.TextStyle.paragraph,
        required=True
    )
    items = discord.ui.TextInput(
        label='shop items (one per line)',
        placeholder='item name | price | description',
        style=discord.TextStyle.paragraph,
        required=True
    )

    async def on_submit(self, interaction: Interaction):
        if not check_bot_owner_permission(interaction):
            await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
            return

        bot.shop_embed_data = {
            'title': sanitize_text(self.shop_title.value),
            'description': sanitize_text(self.shop_description.value),
            'items': sanitize_text(self.items.value)
        }
        save_json(SHOP_EMBED_PATH, bot.shop_embed_data)
        await interaction.response.send_message("shop embed created successfully! use /showshop to display it.", ephemeral=True)


class EarnModal(discord.ui.Modal, title='edit earn star points'):
    earn_description = discord.ui.TextInput(
        label='how to earn star points',
        placeholder='list ways to earn points...',
        style=discord.TextStyle.paragraph,
        required=True
    )

    async def on_submit(self, interaction: Interaction):
        if not check_bot_owner_permission(interaction):
            await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
            return

        bot.earn_embed_data = {'description': sanitize_text(self.earn_description.value)}
        save_json(EARN_EMBED_PATH, bot.earn_embed_data)
        await interaction.response.send_message("earn embed updated successfully!", ephemeral=True)


@bot.tree.command(name="shop", description="create the shop embed (owner only).")
async def shop_command(interaction: Interaction):
    """Create the shop embed. Owner only."""
    if not check_bot_owner_permission(interaction):
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    await interaction.response.send_modal(ShopModal())


@bot.tree.command(name="showshop", description="display the star shop.")
async def showshop_command(interaction: Interaction):
    """Display the star shop."""
    if not bot.shop_embed_data:
        await interaction.response.send_message("the shop hasn't been set up yet. ask the owner to use /shop first.", ephemeral=True)
        return
    embed = discord.Embed(
        title=bot.shop_embed_data.get('title', 'star shop'),
        description=bot.shop_embed_data.get('description', ''),
        color=discord.Color.gold()
    )
    items_text = bot.shop_embed_data.get('items', '')
    for line in items_text.split('\n'):
        if '|' in line and line.strip():
            parts = [p.strip() for p in line.split('|')]
            if len(parts) >= 3:
                embed.add_field(name=f"{parts[0]} - {parts[1]} points", value=parts[2], inline=False)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="earnedit", description="create/edit how to earn star points (owner only).")
async def earnedit_command(interaction: Interaction):
    """Create/edit how to earn star points. Owner only."""
    if not check_bot_owner_permission(interaction):
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    await interaction.response.send_modal(EarnModal())


@bot.tree.command(name="earnq", description="show how to earn star points.")
async def earnq_command(interaction: Interaction):
    """Show how to earn star points."""
    if not bot.earn_embed_data:
        await interaction.response.send_message("the earn info hasn't been set up yet.", ephemeral=True)
        return
    embed = discord.Embed(
        title="﹒🪐﹒how to earn star points :: ﹑⋆",
        description=bot.earn_embed_data.get('description', ''),
        color=discord.Color.gold()
    )
    await interaction.response.send_message(embed=embed)


# ============================================================================
# SERVICE EDITOR SYSTEM
# ============================================================================

class ServiceEditorModal(discord.ui.Modal, title='service editor request'):
    paid_or_free = discord.ui.TextInput(
        label='paid or free request?',
        placeholder='e.g., paid',
        required=True
    )
    discord_user = discord.ui.TextInput(
        label='discord user?',
        placeholder='e.g., yourusername#0000',
        required=True
    )
    description = discord.ui.TextInput(
        label='detailed description on what you need:',
        style=discord.TextStyle.paragraph,
        placeholder='describe the service you are looking for in detail.',
        required=True
    )
    references = discord.ui.TextInput(
        label='references:',
        placeholder='https://example.com/image.png or video link',
        required=False
    )
    comments = discord.ui.TextInput(
        label='additional comments/accomodations:',
        style=discord.TextStyle.paragraph,
        placeholder='any other details, deadlines, or specific needs.',
        required=False
    )

    async def on_submit(self, interaction: Interaction):
        embed = discord.Embed(
            title="new service request",
            color=discord.Color.from_rgb(173, 216, 230)
        )
        embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.display_avatar.url)
        embed.add_field(name="requested by", value=f"{interaction.user.mention} (`@{interaction.user.name}`)", inline=False)
        embed.add_field(name="paid or free", value=sanitize_text(self.paid_or_free.value), inline=True)
        embed.add_field(name="discord user", value=sanitize_text(self.discord_user.value), inline=True)
        embed.add_field(name="description", value=sanitize_text(self.description.value), inline=False)
        if sanitize_text(self.references.value):
            embed.add_field(name="references", value=sanitize_text(self.references.value), inline=False)
        if sanitize_text(self.comments.value):
            embed.add_field(name="comments/accomodations", value=sanitize_text(self.comments.value), inline=False)
        embed.set_footer(text=f"submitted by @{interaction.user.name} ({interaction.user.id})")

        try:
            await interaction.response.send_message(embed=embed)
        except Exception as e:
            print(f"ERROR: Failed to send service request response: {e}")
            await interaction.response.send_message("an error occurred while submitting your request.", ephemeral=True)


class FreeServiceModal(discord.ui.Modal, title='free service editor'):
    discord_user = discord.ui.TextInput(
        label='discord user',
        placeholder='e.g., yourusername#0000',
        required=True
    )
    description = discord.ui.TextInput(
        label='description of service',
        style=discord.TextStyle.paragraph,
        placeholder='describe what you need',
        required=True
    )
    references = discord.ui.TextInput(
        label='references',
        placeholder='https://example.com/image.png or video link',
        required=False
    )
    comments = discord.ui.TextInput(
        label='additional comments',
        style=discord.TextStyle.paragraph,
        placeholder='any other details',
        required=False
    )

    async def on_submit(self, interaction: Interaction):
        embed = discord.Embed(
            title="free service request",
            color=discord.Color.green()
        )
        embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.display_avatar.url)
        embed.add_field(name="requested by", value=f"{interaction.user.mention} (`@{interaction.user.name}`)", inline=False)
        embed.add_field(name="discord user", value=sanitize_text(self.discord_user.value), inline=False)
        embed.add_field(name="description", value=sanitize_text(self.description.value), inline=False)
        if sanitize_text(self.references.value):
            embed.add_field(name="references", value=sanitize_text(self.references.value), inline=False)
        if sanitize_text(self.comments.value):
            embed.add_field(name="comments", value=sanitize_text(self.comments.value), inline=False)
        embed.set_footer(text=f"submitted by @{interaction.user.name} ({interaction.user.id})")
        await interaction.response.send_message(embed=embed)


class ServiceEditorView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="request", style=discord.ButtonStyle.blurple, custom_id="service_editor_request_button")
    async def request_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ServiceEditorModal())


class FreeServiceView(discord.ui.View):
    def __init__(self, label="request"):
        super().__init__(timeout=None)
        btn = discord.ui.Button(label=label, style=discord.ButtonStyle.blurple, custom_id="free_service_request_button")
        btn.callback = self.request_callback
        self.add_item(btn)

    async def request_callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(FreeServiceModal())


@bot.tree.command(name="freeservice", description="request a free service editor.")
async def freeservice_command(interaction: Interaction):
    """Request a free service editor."""
    await interaction.response.send_modal(FreeServiceModal())


@bot.tree.command(name="service_menu", description="posts the service editor request menu.")
async def service_menu_command(interaction: Interaction):
    """Admin command to post the service editor request message."""
    if not check_bot_owner_permission(interaction):
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    view = ServiceEditorView()
    await interaction.channel.send("need a service editor? press the button below to request!", view=view)
    await interaction.response.send_message("service menu posted", ephemeral=True)


# ============================================================================
# TECH IDENTIFY GAME (OWNER ONLY)
# ============================================================================

EDITING_SCENARIOS = [
    {
        "scenario": "a character blinks exactly when the drum hits in the music",
        "technique": "sync",
        "description": "matching movements to music beats"
    },
    {
        "scenario": "the video suddenly speeds up then slows down dramatically during the chorus",
        "technique": "velocity edit",
        "description": "changing clip speed for dramatic effect"
    },
    {
        "scenario": "only the character's face is visible while the background changes colors",
        "technique": "masking",
        "description": "isolating part of a clip"
    },
    {
        "scenario": "sparkles and light particles float across the whole video",
        "technique": "overlay",
        "description": "extra visual layers on top"
    },
    {
        "scenario": "the whole video has a warm orange tint like sunset",
        "technique": "coloring",
        "description": "changing video colors/mood"
    },
    {
        "scenario": "the screen shakes violently during an action scene",
        "technique": "shakes",
        "description": "adding screen movement for intensity"
    },
    {
        "scenario": "the video glitches and distorts like a damaged computer screen",
        "technique": "glitches",
        "description": "digital distortion effects"
    },
    {
        "scenario": "a blurry clip suddenly becomes crystal clear and sharp",
        "technique": "4k upscale",
        "description": "enhancing video quality"
    }
]


class TechIdentifyModal(discord.ui.Modal, title='identify the technique'):
    def __init__(self, user_id: int, correct_answer: str, scenario: str):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.correct_answer = correct_answer
        self.scenario = scenario

    guess = discord.ui.TextInput(
        label='what editing technique is this?',
        placeholder='type your answer (e.g., sync, masking, velocity edit)...',
        style=discord.TextStyle.short,
        required=True,
        max_length=30
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("wrong game.", ephemeral=True)
            return

        game_data = getattr(bot, 'active_tech_identify_games', {}).get(self.user_id)
        if not game_data:
            await interaction.response.send_message("game ended. start new one with /techidentify", ephemeral=True)
            return

        user_guess = sanitize_text(self.guess.value).lower().strip()
        game_data['attempts'] += 1

        if user_guess == self.correct_answer.lower():
            points = max(2, 6 - game_data['attempts'])
            balance = add_shared_points(self.user_id, points, STAR_POINTS_PATH)

            embed = discord.Embed(
                title="amazing!",
                description=f"you correctly identified **{self.correct_answer}**!\n\n{self.scenario}\n\nyou solved it in **{game_data['attempts']}** attempts and earned **{points} star points**!",
                color=discord.Color.green()
            )
            embed.set_footer(text=f"you now have {balance} star points")

            if hasattr(bot, 'active_tech_identify_games') and self.user_id in bot.active_tech_identify_games:
                del bot.active_tech_identify_games[self.user_id]
            await interaction.response.send_message(embed=embed)
        else:
            hints = []
            if game_data['attempts'] >= 2:
                hints.append(f"starts with: **{self.correct_answer[0].upper()}**")
            if game_data['attempts'] >= 3:
                hints.append(f"contains: **{self.correct_answer[:4].upper()}...**")

            hint_text = "\n".join(hints) if hints else "no hints yet. think about editing terms!"

            embed = discord.Embed(
                title="not quite right",
                description=f"**{user_guess}** isn't the technique i'm looking for.\n\n{hint_text}\n\nattempts: **{game_data['attempts']}**",
                color=discord.Color.orange()
            )

            await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="techidentify", description="identify editing techniques from scenarios! (owner only)")
async def techidentify_command(interaction: Interaction):
    """Identify editing techniques from scenarios. Owner only."""
    if not check_bot_owner_permission(interaction):
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return

    user_id = interaction.user.id

    bot.active_tech_identify_games = getattr(bot, 'active_tech_identify_games', {})
    if user_id in bot.active_tech_identify_games:
        await interaction.response.send_message("you already have an active identification game!", ephemeral=True)
        return

    scenario_data = random.choice(EDITING_SCENARIOS)

    bot.active_tech_identify_games[user_id] = {
        'attempts': 0,
        'correct_answer': scenario_data['technique'],
        'scenario': scenario_data['scenario']
    }

    embed = discord.Embed(
        title=" editing technique identification",
        description=f"read this scenario and identify the editing technique:\n\n**{scenario_data['scenario']}**\n\ntype your answer in the modal below!\n\nearn **2-6 star points** based on attempts!",
        color=discord.Color.dark_green()
    )
    embed.add_field(
        name="possible techniques",
        value="sync, velocity edit, masking, overlay, coloring, shakes, glitches, 4k upscale",
        inline=False
    )

    modal = TechIdentifyModal(user_id, scenario_data['technique'], scenario_data['scenario'])
    await interaction.response.send_modal(modal)


if __name__ == "__main__":
    if not DISCORD_TOKEN:
        print("FATAL ERROR: DISCORD_TOKEN is not set in config.json.")
    elif not OR_API_KEY:
        print("FATAL ERROR: OR_API_KEY is not set in config.json.")
    elif not BOT_OWNER_ID:
        print("FATAL ERROR: BOT_OWNER_ID is not set in config.json.")
    else:
        bot.run(DISCORD_TOKEN)
