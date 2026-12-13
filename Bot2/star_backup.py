import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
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
import hashlib
import logging
import ipaddress
import re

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
    
    # Basic URL format validation
    if not re.match(r'^https?://', url, re.IGNORECASE):
        return False
    
    try:
        parsed = urlparse(url)
        
        # Check for valid scheme
        if parsed.scheme.lower() not in ['http', 'https']:
            return False
        
        # Check for hostname
        if not parsed.hostname:
            return False
        
        # Resolve hostname to IP to check for private networks
        try:
            import socket
            ip = socket.gethostbyname(parsed.hostname)
            ip_obj = ipaddress.ip_address(ip)
            
            # Block private, loopback, and multicast addresses unless explicitly allowed
            if not allow_localhost:
                if (ip_obj.is_private or ip_obj.is_loopback or 
                    ip_obj.is_multicast or ip_obj.is_reserved):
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

def check_moderator_permission(interaction):
    """Check if user has moderator permissions"""
    user_roles = {role.id for role in getattr(interaction.user, 'roles', [])}
    return (security_config.has_permission(interaction.user.id, user_roles, 'manage_tickets') or
            interaction.user.id == interaction.guild.owner_id or
            any(role.id == PRESET_MODERATOR_ROLE_ID for role in getattr(interaction.user, 'roles', [])))

SUGGESTION_CHANNEL_ID = int(os.getenv("SUGGESTION_CHANNEL_ID", 0))
PRESET_APPROVAL_CHANNEL_ID = int(os.getenv("PRESET_APPROVAL_CHANNEL_ID", 0))
PRESET_MODERATOR_ROLE_ID = int(os.getenv("PRESET_MODERATOR_ROLE_ID", 0))
SHINE_CHANNEL_ID = int(os.getenv("SHINE_CHANNEL_ID", 0))
HELP_CHANNEL_ID = int(os.getenv("HELP_CHANNEL_ID", 0))
OPINIONS_CHANNEL_ID = int(os.getenv("OPINIONS_CHANNEL_ID", 0))
RESOURCE_REQUEST_CHANNEL_ID = int(os.getenv("RESOURCE_REQUEST_CHANNEL_ID", 0))
STAFF_APPLY_CHANNEL_ID = int(os.getenv("STAFF_APPLY_CHANNEL_ID", 0))
SUPERNOVA_INFO_CHANNEL_ID = int(os.getenv("SUPERNOVA_INFO_CHANNEL_ID", 0))
SUPERNOVA_APPROVAL_CHANNEL_ID = int(os.getenv("SUPERNOVA_APPROVAL_CHANNEL_ID", 0))
OPINIONS_ROLE_ID = int(os.getenv("OPINIONS_ROLE_ID", 0))
WORK_AD_THREAD_ID = int(os.getenv("WORK_AD_THREAD_ID", 0))
WORK_AD_CHANNEL_ID = int(os.getenv("WORK_AD_CHANNEL_ID", 0))
WORK_AD_APPROVAL_CHANNEL_ID = int(os.getenv("WORK_AD_APPROVAL_CHANNEL_ID", 0))
HELP_EDIT_ROLE_ID = int(os.getenv("HELP_EDIT_ROLE_ID", 0))
TRIVIA_GAMES_CHANNEL_ID = int(os.getenv("TRIVIA_GAMES_CHANNEL_ID", 0))
CATEGORY_CAPCUT_CHANNEL_ID = int(os.getenv("CATEGORY_CAPCUT_CHANNEL_ID", 0))
CATEGORY_ALIGHT_MOTION_CHANNEL_ID = int(os.getenv("CATEGORY_ALIGHT_MOTION_CHANNEL_ID", 0))
CATEGORY_VIDEOSTAR_CHANNEL_ID = int(os.getenv("CATEGORY_VIDEOSTAR_CHANNEL_ID", 0))
CATEGORY_AFTER_EFFECTS_CHANNEL_ID = int(os.getenv("CATEGORY_AFTER_EFFECTS_CHANNEL_ID", 0))
CATEGORY_BLURRR_CHANNEL_ID = int(os.getenv("CATEGORY_BLURRR_CHANNEL_ID", 0))
AUDIO_SFX_CHANNEL_ID = int(os.getenv("AUDIO_SFX_CHANNEL_ID", 0))
AUDIO_AESTHETIC_CHANNEL_ID = int(os.getenv("AUDIO_AESTHETIC_CHANNEL_ID", 0))
AUDIO_MASHUP_CHANNEL_ID = int(os.getenv("AUDIO_MASHUP_CHANNEL_ID", 0))
AUDIO_VELOCITY_CHANNEL_ID = int(os.getenv("AUDIO_VELOCITY_CHANNEL_ID", 0))
AUDIO_SOFT_CHANNEL_ID = int(os.getenv("AUDIO_SOFT_CHANNEL_ID", 0))
AUDIO_HOT_CHANNEL_ID = int(os.getenv("AUDIO_HOT_CHANNEL_ID", 0))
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
SUPERNOVA_PRIORITY_CHANNEL_ID = int(os.getenv("SUPERNOVA_PRIORITY_CHANNEL_ID", 0))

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
STAR_POINTS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "star_points.json")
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

def load_star_points():
    return load_json(STAR_POINTS_PATH)

def save_star_points(data: dict):
    str_data = {str(k): v for k, v in data.items()}
    save_json(STAR_POINTS_PATH, str_data)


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

    async def setup_hook(self):
        self.session = aiohttp.ClientSession()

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
    if not validate_url(url):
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
    
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        async with session.get(url) as resp:
            if resp.status == 200:
                # Check content length to prevent huge downloads
                content_length = resp.headers.get('content-length')
                if content_length and int(content_length) > 100 * 1024 * 1024:  # 100MB limit
                    raise ValueError("File too large")
                
                with open(abs_dest, 'wb') as f:
                    f.write(await resp.read())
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
        if picture_url and not validate_url(picture_url):
            await interaction.response.send_message(
                "Invalid picture URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
                ephemeral=True
            )
            return
            
        if preset_url and not validate_url(preset_url):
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
        embed.add_field(name="preset url", value=f"[click to download]({preset_url})", inline=False)
        
        if star_points_value is not None:
            embed.add_field(name="star points reward", value=f"**{star_points_value}** points", inline=False)

        if picture_url and picture_url.startswith("http"):
             embed.set_image(url=picture_url)
        else:
            embed.add_field(name="picture url (invalid)", value=picture_url, inline=False)

        embed.set_footer(text=f"submitted by: {interaction.user.name} | id: {interaction.user.id}")

        view = PresetApprovalView()
        await approval_channel.send(embed=embed, view=view)

        await interaction.response.send_message(
            "your preset has been submitted for review",
            ephemeral=True
        )


class PresetDownloadView(discord.ui.View):
    def __init__(self, preset_url: str, preset_id: str, star_points_reward: Optional[int] = None):
        super().__init__(timeout=None)
        self.preset_url = preset_url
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
                url = self.preset_url
                if not url.startswith('http'):
                    url = 'https://' + url
                dl_button = discord.ui.Button(label="download preset", url=url, style=discord.ButtonStyle.link)
                self.add_item(dl_button)
    
    async def claim_stars_callback(self, interaction: discord.Interaction):
        user_id = interaction.user.id
        
        if user_id in self.downloaded_users:
            await interaction.response.send_message(
                f"you already claimed **{self.star_points_reward}** star points for this preset!",
                ephemeral=True
            )
            return
        
        star_data = load_star_points()
        star_data[user_id] = star_data.get(user_id, 0) + self.star_points_reward
        save_star_points(star_data)
        
        self.downloaded_users.add(user_id)
        
        new_view = discord.ui.View()
        if self.preset_url:
            url = self.preset_url
            if not url.startswith('http'):
                url = 'https://' + url
            dl_button = discord.ui.Button(label="download preset", url=url, style=discord.ButtonStyle.link)
            new_view.add_item(dl_button)
        
        await interaction.response.send_message(
            f"awesome! you claimed **{self.star_points_reward}** star points! you now have **{star_data[user_id]}** total.\n\nclick the download button below to get your preset:",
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
            "preset_url": next((field.value for field in original_embed.fields if (field.name or "").lower() == "preset url"), None),
            "picture_url": original_embed.image.url if original_embed.image else None,
            "submitter_id": submitter_id,
            "approved_by": interaction.user.id,
            "message_id": None,
            "channel_id": None,
            "star_points_reward": star_points_value
        }
        if preset_data["preset_url"] and '](https://' in preset_data["preset_url"]:
             preset_data["preset_url"] = preset_data["preset_url"].split('](https://')[1][:-1]

        CATEGORY_CHANNELS = {
            "capcut": CATEGORY_CAPCUT_CHANNEL_ID,
            "alight motion": CATEGORY_ALIGHT_MOTION_CHANNEL_ID,
            "videostar": CATEGORY_VIDEOSTAR_CHANNEL_ID,
            "after effects": CATEGORY_AFTER_EFFECTS_CHANNEL_ID,
            "blurrr": CATEGORY_BLURRR_CHANNEL_ID
        }
        cat_str = preset_data["category"] or ""
        cat_lower = cat_str.lower().strip()
        target_channel_id = None
        for key, val in CATEGORY_CHANNELS.items():
            if key in cat_lower:
                target_channel_id = val
                break
        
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
                
                if preset_data['picture_url']:
                    public_embed.set_image(url=preset_data['picture_url'])
                
                public_embed.set_footer(text=f"preset id: {preset_id}")
                
                view = PresetDownloadView(preset_data['preset_url'], preset_id, preset_data.get('star_points_reward'))

                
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
        embed.set_image(url=preset['picture_url'])
    
    if preset.get('preset_url'):
        url = preset['preset_url']
        if not url.startswith('http'):
            url = 'https://' + url
        embed.add_field(name="download", value=f"[click here]({url})", inline=False)
        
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
        if thumbnail_url and not validate_url(thumbnail_url):
            await interaction.response.send_message(
                "Invalid thumbnail URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
                ephemeral=True
            )
            return
            
        if file_url and not validate_url(file_url):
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
        embed.add_field(name="download link", value=file_url, inline=False)

        if thumbnail_url and thumbnail_url.startswith("http"):
            embed.set_image(url=thumbnail_url)
        else:
            embed.add_field(name="thumbnail url (invalid)", value=thumbnail_url, inline=False)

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
        raw_url = file_link.split("](")[1][:-1] if "](" in file_link else file_link

        scenepack_data = {
            "id": scenepack_code,
            "subject": subject,
            "creator": creator,
            "description": desc,
            "category": cat_label,
            "url": raw_url,
            "picture": original_embed.image.url if original_embed.image else None,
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


@bot.tree.command(name="postscenepack", description="post a saved scenepack to any channel or thread by id (owner only).")
@app_commands.describe(scenepack_id="the scenepack code (e.g. TV-EUPHORIA-A1B2)", channel_id="the channel or thread id to post it in")
async def postscenepack(interaction: Interaction, scenepack_id: str, channel_id: str):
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
    
    if picture:
        scenepack_embed.set_image(url=picture)
    
    scenepack_embed.set_footer(text=f"code: {code}")

    dl_view = discord.ui.View()
    if raw_url:
        dl_view.add_item(discord.ui.Button(label="download link", url=raw_url, style=discord.ButtonStyle.link))

    try:
        target = interaction.client.get_channel(int(channel_id))
        if target is None:
            target = await interaction.client.fetch_channel(int(channel_id))
    except Exception as e:
        await interaction.followup.send(f"could not find channel/thread with id `{channel_id}`: {e}", ephemeral=True)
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
        if self.audio_url.value and not validate_url(self.audio_url.value):
            await interaction.response.send_message(
                "Invalid audio URL provided. Please use a valid HTTP/HTTPS URL from a public domain.",
                ephemeral=True
            )
            return
            
        if self.thumbnail_url.value and not validate_url(self.thumbnail_url.value):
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
        embed.add_field(name="audio url", value=f"[click to download]({self.audio_url.value})", inline=False)
        
        if self.thumbnail_url.value and self.thumbnail_url.value.startswith("http"):
             embed.set_image(url=self.thumbnail_url.value)
        elif self.thumbnail_url.value:
            embed.add_field(name="picture url (invalid)", value=self.thumbnail_url.value, inline=False)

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
        target_id = get_audio_category_channel_id(cat_val)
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
        
        raw_url = audio_link.split('](')[1][:-1] if '](' in audio_link else audio_link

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
        if original_embed.image:
            release_embed.set_image(url=original_embed.image.url)
        release_embed.set_footer(text=f"audio id: {audio_id}")
        
        dl_view = discord.ui.View()
        dl_view.add_item(discord.ui.Button(label="download link", url=raw_url, style=discord.ButtonStyle.link))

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
            "picture": original_embed.image.url if original_embed.image else None,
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

    audios = load_json(AUDIOS_FILE)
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

    if not is_direct_audio_url(user_preview):
        await interaction.followup.send("Please provide a direct audio URL (mp3/wav/ogg) for preview. Google Drive links are accepted and will be converted; Mega links are not supported for direct preview.", ephemeral=True)
        return

    download_url = audio.get("url", "") if audio else ""
    dl_view = discord.ui.View()
    if download_url:
        dl_view.add_item(discord.ui.Button(label="download link", url=download_url, style=discord.ButtonStyle.link))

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


@bot.tree.command(name="postaudio", description="Post a direct audio preview in the current channel (owner only).")
@app_commands.describe(audio_id="audio record id or message id", preview_url="direct url to the audio file for preview")
async def postaudio(interaction: Interaction, audio_id: str, preview_url: str):
    if not check_bot_owner_permission(interaction):
        audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "postaudio")
        await interaction.response.send_message("you don't have permission to use this command.", ephemeral=True)
        return

    audio_id = audio_id.strip()
    preview_url = preview_url.strip()
    if len(preview_url) > 2048:
        await interaction.response.send_message("Preview URL is too long.", ephemeral=True)
        return

    try:
        await interaction.response.defer(ephemeral=True)
    except Exception:
        pass

    audios = load_json(AUDIOS_FILE)
    audio = next((a for a in audios if a.get("id") == audio_id), None)
    current_channel = interaction.channel if is_messageable(interaction.channel) else None

    if current_channel is None:
        await interaction.followup.send("Current channel is not messageable.", ephemeral=True)
        return

    download_url = ""
    if audio:
        download_url = audio.get("url", "")

    if 'drive.google.com' in preview_url:
        preview_url = convert_drive_url(preview_url)

    if not is_direct_audio_url(preview_url):
        await interaction.followup.send("Please provide a direct audio URL (mp3/wav/ogg) for preview.", ephemeral=True)
        return

    dl_view = discord.ui.View()
    if download_url:
        dl_view.add_item(discord.ui.Button(label="download link", url=download_url, style=discord.ButtonStyle.link))

    if not isinstance(current_channel, discord.abc.Messageable):
        await interaction.followup.send("Current channel is not messageable.", ephemeral=True)
        return
    try:
        posted = await current_channel.send(content=preview_url, view=dl_view)
    except Exception as e:
        await interaction.followup.send(f"Failed to post audio preview in this channel: {e}", ephemeral=True)
        return

    if audio:
        audio["preview_url"] = preview_url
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
    if not validate_url(new_url):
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
            preset["preset_url"] = new_url
            
            channel_id = preset.get("channel_id")
            message_id = preset.get("message_id")
            
            if channel_id and message_id:
                try:
                    channel = get_messageable_channel_from_guild(interaction, channel_id)
                    if channel is not None:
                        msg = await channel.fetch_message(message_id)
                        if msg is not None:
                            view = PresetDownloadView(new_url, preset_id, preset.get('star_points_reward'))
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
    target_channel_id = None
    for key, val in CATEGORY_CHANNELS.items():
        if key in cat_lower:
            target_channel_id = val
            break
            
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
    
    if target_preset.get("picture_url"):
        public_embed.set_image(url=target_preset["picture_url"])
    
    public_embed.set_footer(text=f"preset id: {preset_id}")
    
    view = PresetDownloadView(target_preset.get("preset_url"), preset_id, target_preset.get('star_points_reward'))
    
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
        label="Reference Photo URL",
        required=True,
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
        
        if self.reference_photo.value.startswith("http") and self.reference_photo.value.endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
             embed.set_image(url=self.reference_photo.value)
        else:
            embed.add_field(name="Reference Photo (Invalid URL or not an image)", value=self.reference_photo.value, inline=False)

        embed.set_footer(text=f"Submitted by: {interaction.user.name} | ID: {interaction.user.id}")

        await request_channel.send(embed=embed)

        await interaction.response.send_message(
            "Thanks for your resource request! It has been posted in the channel.",
            ephemeral=True
        )

@bot.tree.command(name="postresourcereq", description="Posts the persistent resource request message.")
@app_commands.default_permissions(administrator=True)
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
    except discord.Forbidden:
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
        embed.add_field(name="portfolio link", value=sanitize_text(self.portfolio_link.value), inline=False)
        if self.extra_comments.value:
            embed.add_field(name="extra comments", value=sanitize_text(self.extra_comments.value), inline=False)
        embed.set_footer(text=f"submitted by: {interaction.user.name} | user id: {interaction.user.id}")

        view = WorkAdApprovalView(
            applicant_id=interaction.user.id,
            post_title=sanitize_text(self.post_title.value),
            description=sanitize_text(self.description.value),
            portfolio=sanitize_text(self.portfolio_link.value),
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

        header = f"**<@{self.applicant_id}>'s service**"
        content_lines = [header, self.description, f"\nportfolio: {self.portfolio}"]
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
    star_data = load_star_points()
    balance = star_data.get(interaction.user.id, 0)
    await interaction.response.send_message(
        f"you have **{balance}** star points. earn more through trivia and games in <#{TRIVIA_GAMES_CHANNEL_ID}>!",
        ephemeral=True
    )


@bot.tree.command(name="addstars", description="add star points to a user (owner only).")
@app_commands.describe(user="The user to add points to", amount="Amount of points to add")
async def addstars(interaction: Interaction, user: discord.Member, amount: int):
    """Add star points to a user. Owner only."""
    if not check_bot_owner_permission(interaction):
        audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "addstars")
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    if amount <= 0:
        await interaction.response.send_message("amount must be positive.", ephemeral=True)
        return
    star_data = load_star_points()
    star_data[user.id] = star_data.get(user.id, 0) + amount
    save_star_points(star_data)
    await interaction.response.send_message(
        f"added **{amount}** star points to {user.mention}. they now have **{star_data[user.id]}** points.",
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
    star_data = load_star_points()
    current = star_data.get(user.id, 0)
    if amount > current:
        await interaction.response.send_message(
            f"cannot remove more points than {user.mention} has ({current}).", ephemeral=True
        )
        return
    star_data[user.id] = current - amount
    save_star_points(star_data)
    await interaction.response.send_message(
        f"removed **{amount}** star points from {user.mention}. they now have **{star_data[user.id]}** points.",
        ephemeral=True
    )


if __name__ == "__main__":
    if not DISCORD_TOKEN:
        print("FATAL ERROR: DISCORD_TOKEN is not set in config.json.")
    elif not OR_API_KEY:
        print("FATAL ERROR: OR_API_KEY is not set in config.json.")
    elif not BOT_OWNER_ID:
        print("FATAL ERROR: BOT_OWNER_ID is not set in config.json.")
    else:
        bot.run(DISCORD_TOKEN)
