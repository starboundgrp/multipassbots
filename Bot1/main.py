import sys
import os

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import error_logger
error_logger.setup()

from dotenv import load_dotenv
if not os.path.exists('/run/secrets'):
    # The loader starts this file from the repository root, so relying on
    # python-dotenv's current working directory can load the wrong .env file.
    load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), '.env'))

from secure_credentials_loader import get_secure_credentials, setup_secure_logging

setup_secure_logging()

from security_config import (
    security_config, rate_limiter, audit_logger, 
    require_permission, check_rate_limit, SecurityAuditLogger
)

import discord
from discord import app_commands
from discord.ext import commands, tasks
from itertools import cycle
from collections import deque
from typing import Optional
import json
import asyncio
import database
from ticket_utils import (
    build_staff_panel_text,
    build_ticket_panel_text,
    build_ticket_transcript_parts,
    build_transcript_filename,
    extract_component_custom_ids,
    format_hex_color,
    normalize_image_url,
    normalize_staff_positions,
    parse_hex_color,
    parse_questions_lines,
    slugify_position_id,
    ticket_type_slug,
    truncate_discord_text,
)
from bot_access import is_trusted_guild
from shared_star_points import add_points, add_points_for_users, get_points, load_points, sync_points
from app_help import maybe_prompt_app_help
from datetime import datetime, timedelta, timezone
from typing import Optional
import logging
import re
import io

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler()
    ]
)

try:
    BOT_NAME = os.getenv('BOT_NAME', 'bot1')
    
    credentials = get_secure_credentials(BOT_NAME, [
        'discord_token',
        'database_url'
    ])
    
    TOKEN = credentials['discord_token']
    DATABASE_URL = credentials.get('database_url')
    
    logging.info(f"Successfully loaded credentials for {BOT_NAME}")
    
except Exception as e:
    logging.error(f"Failed to load credentials from secure loader: {e}")
    logging.info("Attempting to load TOKEN from DISCORD_TOKEN environment variable directly...")
    TOKEN = os.getenv("DISCORD_TOKEN")
    DATABASE_URL = os.getenv("DATABASE_URL")
    
    if not TOKEN:
        logging.error("DISCORD_TOKEN not found in environment")
        exit(1)

def get_env_var(name, as_type=str, is_list=False):
    """Helper function to get and validate environment variables with security checks."""
    value = os.getenv(name)
    if not value:
        audit_logger.log_security_event("MISSING_ENV_VAR", {"variable": name})
        raise ValueError(f"{name} not found. Make sure it is set in your .env file.")
    
    if any(char in value for char in ['`', '$', '\n', '\r', ';', '|', '&']):
        audit_logger.log_security_event("SUSPICIOUS_ENV_VAR", {"variable": name})
        raise ValueError(f"Invalid characters detected in {name}")
    
    try:
        if is_list:
            return {as_type(item.strip()) for item in value.split(',')}
        return as_type(value)
    except (ValueError, TypeError):
        audit_logger.log_security_event("INVALID_ENV_VAR_TYPE", {"variable": name, "expected_type": as_type.__name__})
        raise ValueError(f"{name} must be a valid {as_type.__name__}.")

def sanitize_text(text: str) -> str:
    """Escapes markdown and mentions from user input with enhanced security."""
    if not text:
        return ""
    
    text = discord.utils.escape_mentions(text)
    text = discord.utils.escape_markdown(text)
    
    dangerous_patterns = ['javascript:', 'data:', 'vbscript:', '<script', '</script']
    for pattern in dangerous_patterns:
        text = text.replace(pattern, f"[REMOVED:{pattern.upper()}]")
    
    return text.strip()

def check_permissions(interaction, required_permission: str) -> bool:
    """Enhanced permission checking with audit logging."""
    user_roles = {role.id for role in getattr(interaction.user, 'roles', [])}
    
    has_perm = security_config.has_permission(interaction.user.id, user_roles, required_permission)
    
    if not has_perm:
        audit_logger.log_permission_denied(
            interaction.user.id,
            str(interaction.user),
            required_permission
        )
    
    return has_perm


def is_bot_owner(user) -> bool:
    """Use Bot1's configured owner consistently for every command type."""
    return user.id == security_config.bot_owner_id


async def deny_non_owner(interaction: discord.Interaction, message: str) -> bool:
    """Reject a non-owner interaction and report whether it was rejected.

    Modal submissions never run a View's ``interaction_check``, so every
    owner-only modal must re-verify the caller in ``on_submit``. Call this
    first and return when it returns True.
    """
    if is_bot_owner(interaction.user):
        return False

    audit_logger.log_permission_denied(
        interaction.user.id,
        str(interaction.user),
        type(interaction).__name__,
    )
    await interaction.response.send_message(message, ephemeral=True)
    return True


def has_bot_admin_access(user) -> bool:
    """Allow the configured owner, server administrators, and Bot1 admins."""
    if is_bot_owner(user):
        return True
    if not is_trusted_guild(getattr(user, "guild", None), bot, (TICKET_CATEGORY_ID,)):
        return False
    if getattr(getattr(user, "guild_permissions", None), "administrator", False):
        return True
    admin_role_id = security_config.ROLE_MAPPINGS.get("ADMIN")
    return any(role.id == admin_role_id for role in getattr(user, "roles", []))


def bot_admin_app_check(interaction: discord.Interaction) -> bool:
    return has_bot_admin_access(interaction.user)


def bot_owner_app_check(interaction: discord.Interaction) -> bool:
    """Restrict a slash command to the configured owner only.

    Distinct from ``bot_admin_app_check``: server administrators and the ADMIN
    role do not pass this. Denials are audited by the tree error handler.
    """
    if is_bot_owner(interaction.user):
        return True

    audit_logger.log_permission_denied(
        interaction.user.id,
        str(interaction.user),
        interaction.command.name if interaction.command else "unknown",
    )
    return False

def _truncate_discord_text(value, max_length, fallback="unknown"):
    """Keep dynamic ticket text within Discord component limits."""
    return truncate_discord_text(value, max_length, fallback)

def _ticket_type_slug(name):
    """Create a safe text-channel prefix from a ticket type name."""
    return ticket_type_slug(name)

COMPONENTS_V2_AVAILABLE = all(
    hasattr(discord.ui, component_name)
    for component_name in ("ActionRow", "LayoutView", "Container", "TextDisplay", "Separator")
)
MEDIA_GALLERY_AVAILABLE = COMPONENTS_V2_AVAILABLE and hasattr(discord.ui, "MediaGallery") and hasattr(discord, "MediaGalleryItem")

if COMPONENTS_V2_AVAILABLE:
    _ActionRowBase = discord.ui.ActionRow
    _LayoutViewBase = discord.ui.LayoutView
    _ContainerBase = discord.ui.Container
    _TextDisplayBase = discord.ui.TextDisplay
    _SeparatorBase = discord.ui.Separator
    _MediaGalleryBase = discord.ui.MediaGallery if MEDIA_GALLERY_AVAILABLE else None
else:
    class _UnavailableComponentsV2:
        def __init__(self, *children, **kwargs):
            self.children = list(children)

        @staticmethod
        def button(**kwargs):
            def decorator(callback):
                return callback
            return decorator

    _ActionRowBase = _UnavailableComponentsV2
    _LayoutViewBase = _UnavailableComponentsV2
    _ContainerBase = _UnavailableComponentsV2
    _TextDisplayBase = _UnavailableComponentsV2
    _SeparatorBase = _UnavailableComponentsV2
    _MediaGalleryBase = None

def _discord_relative_timestamp(value):
    """Format database datetime values for Discord, even when SQLite returns strings."""
    if isinstance(value, datetime):
        dt = value
    else:
        raw_value = str(value or "")
        try:
            dt = datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
        except ValueError:
            try:
                dt = datetime.strptime(raw_value.split(".")[0], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                return "unknown"
    return f"<t:{int(dt.timestamp())}:R>"

WELCOME_CHANNEL_ID = get_env_var("WELCOME_CHANNEL_ID", as_type=int)
VERIFIED_ROLE_IDS = get_env_var("VERIFIED_ROLE_IDS", as_type=int, is_list=True)
BOUND_CHANNEL_ID = get_env_var("BOUND_CHANNEL_ID", as_type=int)
FORUM_CHANNEL_ID = get_env_var("FORUM_CHANNEL_ID", as_type=int)
PARTNERSHIP_CHANNEL_ID = get_env_var("PARTNERSHIP_CHANNEL_ID", as_type=int)
BOUND_CHANNEL_ALLOWED_COMMANDS = get_env_var("BOUND_CHANNEL_ALLOWED_COMMANDS", is_list=True)
DISCORD_GUILD_ID = int(os.getenv("DISCORD_GUILD_ID", os.getenv("GUILD_ID", "0")) or 0)
SUGGESTION_CHANNEL_ID = int(os.getenv("SUGGESTION_CHANNEL_ID", "1556015301655666768") or 0)
STAFF_APPLY_CHANNEL_ID = int(os.getenv("STAFF_APPLY_CHANNEL_ID", 0))
PRESET_APPROVAL_CHANNEL_ID = int(os.getenv("PRESET_APPROVAL_CHANNEL_ID", 0))
TICKET_CATEGORY_ID = 1519055708577075230
TICKET_TRANSCRIPT_CHANNEL_ID = 1312466978140585995
TICKET_ACCESS_ROLE_ID = 1542557904455077999
WELCOME_TEST_CHANNEL_ID = 1261026210301870271
BUMP_CHANNEL_ID = 1542309448570118245
DISBOARD_BOT_ID = 302050872383242240
BUMP_REMINDER_DELAY_SECONDS = 2 * 60 * 60
STAR_POINTS_PATH = os.getenv(
    "STAR_POINTS_PATH",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "star_points.json"),
)

FORUM_REPLY_MESSAGE = """hey, thanks for requesting a scenepack!

**here’s some tips for you to find what you need faster:**

- ping @scenepack ping for faster help
- ask a @scene creator to make one for you
- check out the websites below to search

https://scenepacks.com
https://scenesindex.vercel.app
https://scenepack.webflow.io/scenepacks

**PLEASE DO NOT ASK FOR FULL MOVIES OR SHOWS WITHIN THE SERVER.**"""


intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix=commands.when_mentioned_or('.', '?'), intents=intents)

bot_status = cycle(["stargazing", "dsc.gg/starbound", "do not add this bot"])
STICKY_MESSAGES = {}
STARMAIL_CASE_CACHE = {}
STARMAIL_ADMISSION_LOCK = asyncio.Lock()
TICKET_VIEWS_RESTORED = False
BUMP_REMINDER_TASKS = set()
SUGGESTION_VOTE_VIEW_REGISTERED = False
TICKET_CREATION_LOCK = asyncio.Lock()
MOOTS_CHANNEL_ID = 1472278967061844208
MOOTS_ROLE_ID = 1261026131327320094

PARTNER_CHANNEL_ID = 1404518101315489792

class PartnerForm(discord.ui.Modal, title='partner modal'):
    """A modal form for partnership applications."""
    discord_username = discord.ui.TextInput(
        label='discord username:',
        placeholder='e.g. your_username',
        required=True,
        min_length=2
    )
    role_in_server = discord.ui.TextInput(
        label='role in the server:',
        placeholder='e.g. member, moderator, owner...',
        required=True,
        min_length=2
    )
    server_ad = discord.ui.TextInput(
        label='paste your ad:',
        style=discord.TextStyle.paragraph,
        placeholder='your server advertisement here...',
        required=True,
        max_length=1024
    )
    server_link = discord.ui.TextInput(
        label='paste your server link (must be permanent)',
        placeholder='https://discord.gg/yourserver',
        required=True,
        min_length=10
    )

    async def on_submit(self, interaction: discord.Interaction):
        channel = bot.get_channel(PARTNER_CHANNEL_ID)

        embed = discord.Embed(
            title="partner modal",
            description="make sure you make a ticket and show a screenshot of posting our ad in the channel",
            color=discord.Color.dark_gray()
        )
        embed.add_field(name="submitted by", value=interaction.user.mention, inline=True)
        embed.add_field(name="discord username:", value=sanitize_text(self.discord_username.value), inline=True)
        embed.add_field(name="role in the server:", value=sanitize_text(self.role_in_server.value), inline=False)
        embed.add_field(name="paste your ad:", value=sanitize_text(self.server_ad.value), inline=False)
        embed.add_field(name="paste your server link (must be permanent)", value=sanitize_text(self.server_link.value), inline=False)
        embed.set_footer(text=f"user id: {interaction.user.id}")

        if channel:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            await interaction.response.send_message(
                "your partnership application has been submitted! please make a ticket and include a screenshot of you posting our ad in your channel.",
                ephemeral=True
            )
        else:
            print(f"error: could not find partner channel with id {PARTNER_CHANNEL_ID}.")
            await interaction.response.send_message(
                "could not find the partner channel. please contact an admin.",
                ephemeral=True
            )

class TicketTypeSelect(discord.ui.Select):
    """Dropdown for selecting ticket types."""
    def __init__(self, ticket_types=None, placeholder=None):
        if ticket_types is None:
            try:
                ticket_types = database.get_all_ticket_types()
            except Exception as e:
                print(f"Error loading ticket types for panel: {e}")
                ticket_types = []

        if placeholder is None:
            try:
                placeholder = database.get_ticket_panel_config().get("dropdown_placeholder")
            except Exception:
                placeholder = "select a ticket type"

        options = []
        for ticket_type in ticket_types[:25]:
            option_kwargs = {
                "label": _truncate_discord_text(ticket_type['name'], 100, "ticket"),
                "value": str(ticket_type['id']),
            }
            if ticket_type['description']:
                option_kwargs["description"] = _truncate_discord_text(ticket_type['description'], 100, "")
            if ticket_type['emoji']:
                option_kwargs["emoji"] = ticket_type['emoji']
            try:
                options.append(discord.SelectOption(**option_kwargs))
            except Exception as e:
                print(f"Skipping invalid ticket type option {ticket_type['id']}: {e}")

        super().__init__(
            custom_id="bot1_ticket_type_select",
            placeholder=_truncate_discord_text(placeholder, 150, "select a ticket type"),
            min_values=1,
            max_values=1,
            options=options if options else [discord.SelectOption(label="No ticket types configured", value="none")]
        )

    async def callback(self, interaction: discord.Interaction):
        try:
            if self.values[0] == "none":
                await interaction.response.send_message("No ticket types are configured. Please contact an admin.", ephemeral=True)
                return

            ticket_type_id = int(self.values[0])
            ticket_type = None
            for tt in database.get_all_ticket_types():
                if tt['id'] == ticket_type_id:
                    ticket_type = tt
                    break

            if not ticket_type:
                await interaction.response.send_message("Ticket type not found. Please ask staff to refresh the ticket panel.", ephemeral=True)
                return

            modal = TicketCreationModal(ticket_type_id, ticket_type['name'])
            await interaction.response.send_modal(modal)
        except Exception as e:
            print(f"Error opening ticket modal: {e}")
            import traceback
            traceback.print_exc()
            if not interaction.response.is_done():
                await interaction.response.send_message("An error occurred while opening the ticket form. Please contact staff.", ephemeral=True)


class TicketTypeDropdown(discord.ui.View):
    """Fallback view containing the ticket type dropdown when Components V2 is unavailable."""
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketTypeSelect())


class TicketPanelView(_LayoutViewBase):
    """Main ticket panel rendered inside a Components V2 Container with all options."""

    def __init__(self, config=None, ticket_types=None):
        super().__init__(timeout=None)
        if not COMPONENTS_V2_AVAILABLE:
            return
        if config is None:
            config = database.get_ticket_panel_config()
        if ticket_types is None:
            try:
                ticket_types = database.get_all_ticket_types()
            except Exception as e:
                print(f"Error loading ticket types for container: {e}")
                ticket_types = []

        accent = parse_hex_color(config.get("accent_color"))
        if accent is None:
            accent = 0x2b2d31

        children = [
            _TextDisplayBase(build_ticket_panel_text(config, ticket_types)),
        ]

        image_url = config.get("image_url")
        if image_url and _MediaGalleryBase is not None:
            try:
                children.append(_MediaGalleryBase(discord.MediaGalleryItem(image_url)))
            except Exception as e:
                print(f"Skipping invalid ticket panel image URL: {e}")

        children.append(_SeparatorBase())
        children.append(
            _ActionRowBase(
                TicketTypeSelect(
                    ticket_types=ticket_types,
                    placeholder=config.get("dropdown_placeholder"),
                )
            )
        )
        self.add_item(_ContainerBase(*children, accent_color=accent))


def _build_legacy_ticket_panel_embed(config, ticket_types):
    """Fallback embed builder if Components V2 is unavailable."""
    accent = parse_hex_color(config.get("accent_color"))
    embed = discord.Embed(
        title=config.get("title") or "starbound support tickets",
        description=config.get("description") or "",
        color=accent if accent is not None else discord.Color.dark_gray(),
    )
    if config.get("show_categories", True) and ticket_types:
        lines = []
        for tt in ticket_types[:25]:
            prefix = f"{tt['emoji']} " if tt['emoji'] else "• "
            desc = f" — {tt['description']}" if tt['description'] else ""
            lines.append(f"{prefix}**{tt['name']}**{desc}")
        if lines:
            embed.add_field(name="available ticket options", value="\n".join(lines)[:1024], inline=False)
    if config.get("image_url"):
        embed.set_image(url=config["image_url"])
    if config.get("footer"):
        embed.set_footer(text=config["footer"])
    return embed


async def refresh_live_ticket_panel():
    """Update the live posted ticket panel container in place if one exists."""
    config = database.get_ticket_panel_config()
    channel_id = config.get("channel_id")
    message_id = config.get("message_id")
    if not channel_id or not message_id:
        return False, "no live ticket panel message is recorded yet. run `/setup-tickets` to post one."

    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            channel = None
    if channel is None or not isinstance(channel, discord.abc.Messageable):
        return False, "the recorded ticket panel channel is unavailable. run `/setup-tickets` to post a new panel."

    try:
        message = await channel.fetch_message(message_id)
    except discord.NotFound:
        return False, "the recorded ticket panel message was deleted. run `/setup-tickets` to post a new one."
    except (discord.Forbidden, discord.HTTPException) as error:
        return False, f"couldn't fetch the ticket panel message ({error})."

    try:
        if COMPONENTS_V2_AVAILABLE:
            view = TicketPanelView(config=config)
            await message.edit(view=view)
            bot.add_view(view)
        else:
            ticket_types = database.get_all_ticket_types()
            view = TicketTypeDropdown()
            await message.edit(embed=_build_legacy_ticket_panel_embed(config, ticket_types), view=view)
            bot.add_view(view)
        return True, f"updated live ticket panel in <#{channel_id}>."
    except (discord.Forbidden, discord.HTTPException) as error:
        return False, f"couldn't edit the existing panel message ({error}). run `/setup-tickets` to repost it."

class TicketCreationModal(discord.ui.Modal):
    """Modal for creating a new ticket."""
    def __init__(self, ticket_type_id, ticket_type_name):
        super().__init__(title=_truncate_discord_text(f"Create {ticket_type_name} Ticket", 45, "Create Ticket"))
        self.ticket_type_id = ticket_type_id
        self.ticket_type_name = ticket_type_name

    title_input = discord.ui.TextInput(
        label='ticket title',
        required=True,
        max_length=100
    )

    description = discord.ui.TextInput(
        label='description',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1000
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        # Hold through channel creation and database insert so concurrent forms
        # cannot both pass the existing-ticket check.
        async with TICKET_CREATION_LOCK:
            await self._create_ticket(interaction)

    async def _create_ticket(self, interaction: discord.Interaction):
        ticket_types = database.get_all_ticket_types()
        ticket_type = next((tt for tt in ticket_types if tt['id'] == self.ticket_type_id), None)

        if not ticket_type:
            await interaction.followup.send("Ticket type not found.", ephemeral=True)
            return

        guild = interaction.guild
        if not guild:
            await interaction.followup.send("Tickets can only be created inside a server.", ephemeral=True)
            return

        bot_member = guild.me or guild.get_member(bot.user.id)
        if not bot_member:
            await interaction.followup.send("I couldn't verify my server permissions. Please try again.", ephemeral=True)
            return

        if not bot_member.guild_permissions.manage_channels:
            await interaction.followup.send("I need the Manage Channels permission to create tickets.", ephemeral=True)
            return

        ticket_category = guild.get_channel(TICKET_CATEGORY_ID)
        if not isinstance(ticket_category, discord.CategoryChannel):
            await interaction.followup.send(
                "The ticket category is unavailable. Please contact staff.",
                ephemeral=True,
            )
            return

        active_tickets = database.get_user_tickets(interaction.user.id, 'open') + database.get_user_tickets(interaction.user.id, 'hold')
        for ticket in active_tickets:
            existing = guild.get_channel(ticket['channel_id'])
            if existing is not None:
                await interaction.followup.send(
                    f"you already have an active ticket: {existing.mention}", ephemeral=True,
                )
                return
        if len(ticket_category.channels) >= 40:
            await interaction.followup.send(
                "the ticket category is full. please contact staff.", ephemeral=True,
            )
            return
        limit_message = database.reserve_ticket_creation(guild.id, interaction.user.id)
        if limit_message:
            await interaction.followup.send(limit_message, ephemeral=True)
            return
        
        ticket_slug = _ticket_type_slug(ticket_type['name'])
        existing_channels = [
            ch for ch in guild.text_channels
            if (
                ch.name.startswith(ticket_slug)
                or ch.name.startswith(f"closed-{ticket_slug}")
                or ch.name.startswith(f"on-hold-{ticket_slug}")
            )
        ]
        ticket_number = len(existing_channels) + 1
        
        import random
        import string
        ticket_id = f"TICKET-{''.join(random.choices(string.ascii_uppercase + string.digits, k=6))}"

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            interaction.user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
            bot_member: discord.PermissionOverwrite(read_messages=True, send_messages=True, manage_channels=True)
        }

        if ticket_type['ping_role_id']:
            ping_role = guild.get_role(ticket_type['ping_role_id'])
            if ping_role:
                overwrites[ping_role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

        ticket_access_role = guild.get_role(TICKET_ACCESS_ROLE_ID)
        if ticket_access_role:
            overwrites[ticket_access_role] = discord.PermissionOverwrite(
                read_messages=True,
                read_message_history=True,
                send_messages=True,
            )

        try:
            channel_name = _truncate_discord_text(f"{ticket_slug}-{ticket_number}", 100, "ticket")
            channel = await guild.create_text_channel(
                name=channel_name,
                overwrites=overwrites,
                category=ticket_category,
                reason=f"Ticket created by {interaction.user} ({interaction.user.id})"
            )

            created_ticket_row_id = database.create_ticket(
                ticket_id=ticket_id,
                user_id=interaction.user.id,
                ticket_type_id=self.ticket_type_id,
                channel_id=channel.id,
                title=sanitize_text(self.title_input.value),
                description=sanitize_text(self.description.value)
            )
            if created_ticket_row_id is None:
                try:
                    await channel.delete(reason="Ticket database insert failed")
                except discord.Forbidden:
                    pass
                await interaction.followup.send("I couldn't save your ticket. Please try again or contact staff.", ephemeral=True)
                return

            safe_title = sanitize_text(self.title_input.value)
            safe_description = sanitize_text(self.description.value)
            description_text = (
                f"𓇼 a ticket has been made!\n"
                f"created by: {interaction.user.mention}\n"
                f"category: **{ticket_type['name']}**\n"
                f"title: **{safe_title}**\n"
                f"description: {safe_description}\n\n"
                "please wait patiently, someone will be able to help you out! ೀ ‧₊˚"
            )
            embed = discord.Embed(
                description=description_text,
                color=discord.Color.dark_gray()
            )
            embed.set_footer(text=f"ticket id: {ticket_id}")

            ping_message = ""
            if ticket_type['ping_role_id']:
                ping_role = guild.get_role(ticket_type['ping_role_id'])
                if ping_role:
                    ping_message = f"{ping_role.mention} "

            await channel.send(f"{ping_message}{interaction.user.mention}", embed=embed)

            view = TicketManagementView(ticket_id)
            await channel.send(view=view)

            await interaction.followup.send(f"Ticket created! Check {channel.mention}", ephemeral=True)

        except discord.Forbidden:
            await interaction.followup.send("I don't have permission to create channels.", ephemeral=True)
        except discord.HTTPException as e:
            print(f"Discord API error creating ticket: {e}")
            await interaction.followup.send("Discord rejected the ticket channel request. Please ask staff to check ticket settings.", ephemeral=True)
        except Exception as e:
            print(f"Error creating ticket: {e}")
            import traceback
            traceback.print_exc()
            await interaction.followup.send("An error occurred while creating your ticket.", ephemeral=True)

async def _build_ticket_transcript_parts(channel, ticket, exported_by=None):
    """Build upload-sized plain-text transcript parts for a ticket channel."""
    ticket_type_name = None
    if ticket and ticket['ticket_type_id']:
        ticket_type = database.get_ticket_type(ticket['ticket_type_id'])
        if ticket_type:
            ticket_type_name = ticket_type['name']
    return await build_ticket_transcript_parts(
        channel,
        ticket,
        ticket_type_name=ticket_type_name,
        exported_by=exported_by,
    )


async def _resolve_ticket_transcript_channel(guild):
    """Locate the configured ticket transcript log channel."""
    transcript_channel = guild.get_channel(TICKET_TRANSCRIPT_CHANNEL_ID) if guild else None
    if transcript_channel is None:
        try:
            transcript_channel = await bot.fetch_channel(TICKET_TRANSCRIPT_CHANNEL_ID)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            transcript_channel = None
    if transcript_channel is None or not isinstance(transcript_channel, discord.abc.Messageable):
        return None
    return transcript_channel


async def _upload_transcript_to_channel(transcript_channel, ticket, transcript_parts, actor, action_label="exported"):
    """Send plain-text transcript parts to the transcript log channel."""
    ticket_id_lower = str(ticket['ticket_id']).lower()
    log_message = (
        "ticket transcript\n"
        f"ticket id: `{ticket_id_lower}`\n"
        f"ticket owner: <@{ticket['user_id']}>\n"
        f"{action_label} by: {actor.mention}"
    )
    total_parts = len(transcript_parts)
    for index, transcript_part in enumerate(transcript_parts, start=1):
        filename = build_transcript_filename(ticket['ticket_id'], index, total_parts)
        await transcript_channel.send(
            content=log_message if index == 1 else f"continued transcript for `{ticket_id_lower}`",
            file=discord.File(io.BytesIO(transcript_part), filename=filename),
            allowed_mentions=discord.AllowedMentions.none(),
        )


def _resolve_ticket_record(channel_id, ticket_id=None):
    """Look up a ticket by explicit ticket_id or fallback to channel_id."""
    if ticket_id:
        ticket = database.get_ticket(ticket_id)
        if ticket:
            return ticket
    return database.get_ticket_by_channel(channel_id)


async def _find_ticket_control_message(channel):
    """Locate the bot's TicketManagementView message in a ticket channel."""
    if bot.user is None:
        return None
    async for message in channel.history(
        limit=50,
        after=discord.Object(id=channel.id),
        oldest_first=True,
    ):
        if message.author.id != bot.user.id:
            continue
        component_ids = extract_component_custom_ids(message.components)
        if "bot1_close_ticket" in component_ids:
            return message
    return None


async def _sync_ticket_control_message(channel, ticket_id, source_message=None):
    """Refresh the ticket management buttons inside the ticket channel."""
    view = TicketManagementView(ticket_id)
    if source_message is not None:
        try:
            await source_message.edit(view=view)
            return
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass
    control_message = await _find_ticket_control_message(channel)
    if control_message is not None:
        try:
            await control_message.edit(view=view)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass


async def _pause_ticket(channel, ticket, actor, reason=None, source_message=None):
    """Pause (put on hold) a ticket and lock the ticket owner out of sending."""
    ticket_owner = channel.guild.get_member(ticket['user_id'])
    if ticket_owner:
        await channel.set_permissions(ticket_owner, read_messages=True, send_messages=False)

    base_name = channel.name.removeprefix("closed-").removeprefix("on-hold-")
    target_name = _truncate_discord_text(f"on-hold-{base_name}", 100, "on-hold-ticket")
    if channel.name != target_name:
        await channel.edit(name=target_name, reason=f"Ticket paused by {actor}")

    database.update_ticket_status(ticket['ticket_id'], 'hold', actor.id)
    await _sync_ticket_control_message(channel, ticket['ticket_id'], source_message=source_message)

    description = f"this ticket was paused by {actor.mention}."
    if reason:
        description += f"\n\n**reason:** {sanitize_text(reason)}"
    await channel.send(
        embed=discord.Embed(
            title="ticket paused",
            description=description,
            color=discord.Color.dark_gray(),
            timestamp=datetime.now(timezone.utc),
        )
    )


async def _close_ticket(channel, ticket, actor, reason=None, delete_channel=False, source_message=None):
    """Close a ticket (locking it) or export its transcript and delete the channel."""
    if delete_channel:
        transcript_channel = await _resolve_ticket_transcript_channel(channel.guild)
        if transcript_channel is None:
            raise RuntimeError("the transcript channel is unavailable, so the ticket was not deleted.")
        transcript_parts = await _build_ticket_transcript_parts(
            channel,
            ticket,
            exported_by=f"{actor} ({actor.id})",
        )
        await _upload_transcript_to_channel(
            transcript_channel,
            ticket,
            transcript_parts,
            actor,
            action_label="deleted",
        )
        await channel.delete(reason=f"ticket deleted by bot owner {actor} ({actor.id})")
        database.delete_ticket(ticket['ticket_id'])
        return "deleted"

    ticket_owner = channel.guild.get_member(ticket['user_id'])
    if ticket_owner:
        await channel.set_permissions(ticket_owner, read_messages=True, send_messages=False)

    base_name = channel.name.removeprefix("closed-").removeprefix("on-hold-")
    target_name = _truncate_discord_text(f"closed-{base_name}", 100, "closed-ticket")
    if channel.name != target_name:
        await channel.edit(name=target_name, reason=f"Ticket closed by {actor}")

    database.update_ticket_status(ticket['ticket_id'], 'closed', actor.id)
    await _sync_ticket_control_message(channel, ticket['ticket_id'], source_message=source_message)

    description = f"this ticket was closed by {actor.mention}."
    if reason:
        description += f"\n\n**reason:** {sanitize_text(reason)}"
    await channel.send(
        embed=discord.Embed(
            title="ticket closed",
            description=description,
            color=discord.Color.dark_gray(),
            timestamp=datetime.now(timezone.utc),
        )
    )
    return "closed"


async def _reopen_ticket(channel, ticket, actor, source_message=None):
    """Reopen a closed or paused ticket and restore the owner's write access."""
    database.update_ticket_status(ticket['ticket_id'], 'open')

    base_name = channel.name.removeprefix("closed-").removeprefix("on-hold-")
    target_name = _truncate_discord_text(base_name, 100, "ticket")
    if channel.name != target_name:
        await channel.edit(name=target_name, reason=f"Ticket reopened by {actor}")

    ticket_owner = channel.guild.get_member(ticket['user_id'])
    if ticket_owner:
        await channel.set_permissions(ticket_owner, read_messages=True, send_messages=True)

    await _sync_ticket_control_message(channel, ticket['ticket_id'], source_message=source_message)
    await channel.send(
        embed=discord.Embed(
            title="ticket reopened",
            description=f"this ticket was reopened by {actor.mention}.",
            color=discord.Color.dark_gray(),
            timestamp=datetime.now(timezone.utc),
        )
    )


async def _sync_ticket_access_role():
    """Give the ticket review role access to existing ticket channels."""
    for ticket in database.get_all_tickets():
        channel = bot.get_channel(ticket['channel_id'])
        if not isinstance(channel, discord.TextChannel):
            continue
        role = channel.guild.get_role(TICKET_ACCESS_ROLE_ID)
        if role is None:
            continue

        overwrite = channel.overwrites_for(role)
        if (
            overwrite.read_messages is True
            and overwrite.read_message_history is True
            and overwrite.send_messages is True
        ):
            continue

        overwrite.read_messages = True
        overwrite.read_message_history = True
        overwrite.send_messages = True
        try:
            await channel.set_permissions(
                role,
                overwrite=overwrite,
                reason="sync ticket review role access",
            )
        except (discord.Forbidden, discord.HTTPException):
            logging.exception("could not give the ticket review role access to channel %s", channel.id)


class TicketCloseConfirmationView(discord.ui.View):
    """Owner-only choices shown after pressing the ticket close button."""
    def __init__(self, ticket_id, source_message=None, source_view=None):
        super().__init__(timeout=60)
        self.ticket_id = ticket_id
        self.source_message = source_message
        self.source_view = source_view

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_bot_owner(interaction.user):
            await interaction.response.send_message(
                "only the bot owner can manage this ticket.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="close ticket", style=discord.ButtonStyle.gray)
    async def close_keep_channel(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = _resolve_ticket_record(interaction.channel.id, self.ticket_id)
        if not ticket:
            await interaction.response.edit_message(content="ticket not found.", view=None)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await _close_ticket(
                interaction.channel,
                ticket,
                interaction.user,
                delete_channel=False,
                source_message=self.source_message,
            )
            await interaction.edit_original_response(content="ticket closed.", view=None)
        except discord.Forbidden:
            await interaction.edit_original_response(
                content="i don't have permission to close this ticket.",
                view=None,
            )

    @discord.ui.button(label="pause ticket", style=discord.ButtonStyle.gray)
    async def put_on_hold(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = _resolve_ticket_record(interaction.channel.id, self.ticket_id)
        if not ticket:
            await interaction.response.edit_message(content="ticket not found.", view=None)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await _pause_ticket(
                interaction.channel,
                ticket,
                interaction.user,
                source_message=self.source_message,
            )
            await interaction.edit_original_response(content="ticket paused.", view=None)
        except discord.Forbidden:
            await interaction.edit_original_response(
                content="i don't have permission to pause this ticket.",
                view=None,
            )

    @discord.ui.button(label="delete + transcript", style=discord.ButtonStyle.danger)
    async def delete_ticket_channel(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = _resolve_ticket_record(interaction.channel.id, self.ticket_id)
        if not ticket:
            await interaction.response.edit_message(content="ticket not found.", view=None)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await _close_ticket(
                interaction.channel,
                ticket,
                interaction.user,
                delete_channel=True,
                source_message=self.source_message,
            )
            await interaction.followup.send(
                "transcript saved. deleting the ticket channel.",
                ephemeral=True,
            )
        except RuntimeError as error:
            await interaction.followup.send(str(error), ephemeral=True)
        except (discord.Forbidden, discord.HTTPException) as error:
            logging.exception("could not save transcript or delete ticket: %s", error)
            await interaction.followup.send(
                "i couldn't save the transcript or delete the ticket. the ticket was left in place.",
                ephemeral=True,
            )

    @discord.ui.button(label="cancel", style=discord.ButtonStyle.gray)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="ticket action cancelled.", view=None)


class TicketReviewRequestView(discord.ui.View):
    """Let only the bot owner review a staff ticket request."""
    def __init__(self, ticket_id):
        super().__init__(timeout=86400)
        self.ticket_id = ticket_id

    @discord.ui.button(label="review ticket", style=discord.ButtonStyle.gray)
    async def review_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_bot_owner(interaction.user):
            await interaction.response.send_message(
                "only the bot owner can review this request.",
                ephemeral=True,
            )
            return

        ticket = _resolve_ticket_record(interaction.channel.id, self.ticket_id)
        if not ticket:
            await interaction.response.send_message("ticket not found.", ephemeral=True)
            return

        await interaction.response.send_message(
            "are you sure? choose what you want to do with this ticket.",
            view=TicketCloseConfirmationView(ticket['ticket_id']),
            ephemeral=True,
        )


class TicketManagementView(discord.ui.View):
    """Owner-only ticket management buttons attached inside ticket channels."""
    def __init__(self, ticket_id=None):
        super().__init__(timeout=None)
        self.ticket_id = ticket_id
        ticket = database.get_ticket(ticket_id) if ticket_id else None
        self._sync_button_state(ticket['status'] if ticket else 'open')

    def _sync_button_state(self, status):
        is_closed = status == 'closed'
        is_inactive = status in {'closed', 'hold'}
        for child in self.children:
            custom_id = getattr(child, "custom_id", None)
            if custom_id == "bot1_close_ticket":
                child.disabled = is_closed
            elif custom_id == "bot1_pause_ticket":
                child.disabled = is_inactive
            elif custom_id == "bot1_reopen_ticket":
                child.disabled = not is_inactive

    async def _require_owner(self, interaction: discord.Interaction):
        if not is_bot_owner(interaction.user):
            await interaction.response.send_message(
                "only the bot owner can manage this ticket.",
                ephemeral=True,
            )
            return None
        ticket = _resolve_ticket_record(interaction.channel.id, self.ticket_id)
        if not ticket:
            await interaction.response.send_message("ticket not found.", ephemeral=True)
            return None
        return ticket

    @discord.ui.button(label="close ticket", style=discord.ButtonStyle.gray, custom_id="bot1_close_ticket")
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = await self._require_owner(interaction)
        if not ticket:
            return
        await interaction.response.send_message(
            "choose what you want to do with this ticket.",
            view=TicketCloseConfirmationView(ticket['ticket_id'], interaction.message, self),
            ephemeral=True,
        )

    @discord.ui.button(label="pause ticket", style=discord.ButtonStyle.gray, custom_id="bot1_pause_ticket")
    async def pause_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = await self._require_owner(interaction)
        if not ticket:
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await _pause_ticket(
                interaction.channel,
                ticket,
                interaction.user,
                source_message=interaction.message,
            )
            await interaction.followup.send("ticket paused.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("i don't have permission to pause this ticket.", ephemeral=True)

    @discord.ui.button(label="reopen ticket", style=discord.ButtonStyle.gray, custom_id="bot1_reopen_ticket")
    async def reopen_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = await self._require_owner(interaction)
        if not ticket:
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await _reopen_ticket(
                interaction.channel,
                ticket,
                interaction.user,
                source_message=interaction.message,
            )
            await interaction.followup.send("ticket reopened.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("i don't have permission to modify this channel.", ephemeral=True)

    @discord.ui.button(label="export transcript", style=discord.ButtonStyle.gray, custom_id="bot1_export_transcript")
    async def export_transcript(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = await self._require_owner(interaction)
        if not ticket:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        transcript_parts = await _build_ticket_transcript_parts(
            interaction.channel,
            ticket,
            exported_by=f"{interaction.user} ({interaction.user.id})",
        )
        total_parts = len(transcript_parts)
        files = [
            discord.File(io.BytesIO(part), filename=build_transcript_filename(ticket['ticket_id'], idx, total_parts))
            for idx, part in enumerate(transcript_parts[:10], start=1)
        ]
        log_note = ""
        transcript_channel = await _resolve_ticket_transcript_channel(interaction.guild)
        if transcript_channel is not None:
            try:
                await _upload_transcript_to_channel(transcript_channel, ticket, transcript_parts, interaction.user)
                log_note = f" also posted to <#{TICKET_TRANSCRIPT_CHANNEL_ID}>."
            except (discord.Forbidden, discord.HTTPException):
                log_note = " (couldn't post to the transcript log channel.)"
        await interaction.followup.send(
            f"transcript exported for `{ticket['ticket_id']}`.{log_note}",
            files=files,
            ephemeral=True,
        )


async def restore_existing_ticket_views():
    """Attach the current ticket controls to tickets created before startup."""
    global TICKET_VIEWS_RESTORED
    if TICKET_VIEWS_RESTORED:
        return

    restored = 0
    created = 0
    for ticket in database.get_all_tickets():
        channel_id = ticket['channel_id']
        if not channel_id:
            continue

        channel = bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await bot.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                continue

        if not isinstance(channel, discord.TextChannel):
            continue

        try:
            control_message = await _find_ticket_control_message(channel)
            view = TicketManagementView(ticket['ticket_id'])
            if control_message:
                await control_message.edit(view=view)
                restored += 1
            else:
                await channel.send("ticket controls", view=view)
                created += 1
        except (discord.Forbidden, discord.HTTPException):
            logging.exception("could not restore ticket controls in channel %s", channel_id)

    TICKET_VIEWS_RESTORED = True
    logging.info(
        "ticket controls ready for existing tickets: %s restored, %s created",
        restored,
        created,
    )


def _get_ticket_for_channel(channel_id):
    """Find the database ticket associated with a Discord channel."""
    return next(
        (ticket for ticket in database.get_all_tickets() if ticket['channel_id'] == channel_id),
        None,
    )


async def _send_ticket_review_request(ctx, action):
    """Notify the owner that a ticket reviewer requested an action."""
    if not any(role.id == TICKET_ACCESS_ROLE_ID for role in getattr(ctx.author, 'roles', [])):
        await ctx.send("you don't have permission to request a ticket review.")
        return

    ticket = _get_ticket_for_channel(ctx.channel.id)
    if not ticket:
        await ctx.send("this command can only be used inside a ticket channel.")
        return

    if action == "hold":
        request_text = f"{ctx.author.mention} is requesting to put this ticket on hold."
    else:
        request_text = f"{ctx.author.mention} is requesting to close."

    await ctx.send(
        f"<@{security_config.bot_owner_id}> {request_text}",
        view=TicketReviewRequestView(ticket['ticket_id']),
        allowed_mentions=discord.AllowedMentions(
            everyone=False,
            roles=False,
            users=[discord.Object(id=security_config.bot_owner_id)],
            replied_user=False,
        ),
    )


@bot.command(name="close")
async def request_ticket_close(ctx):
    """Request that the bot owner review and close a ticket."""
    await _send_ticket_review_request(ctx, "close")


@bot.command(name="hold")
async def request_ticket_hold(ctx):
    """Request that the bot owner review and place a ticket on hold."""
    await _send_ticket_review_request(ctx, "hold")

class PingAgainView(discord.ui.View):
    """View with ping again button for moots channel."""
    def __init__(self):
        super().__init__(timeout=None)
    
    @discord.ui.button(label="ping again", style=discord.ButtonStyle.gray)
    async def ping_again(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None or interaction.channel_id != MOOTS_CHANNEL_ID:
            await interaction.response.send_message("use this button in the moots channel.", ephemeral=True)
            return
        if not database.claim_moots_ping(
            interaction.guild.id, interaction.user.id, interaction.channel_id, repeat=True,
        ):
            await interaction.response.send_message(
                "please wait at least a minute between channel pings. you can ping again twice per day.",
                ephemeral=True
            )
            return
        
        embed = discord.Embed(
            description="﹐﹕<@&1261026131327320094> new moots wanted!\n\n ** make sure you reply with \"followed!\" & show proof to get extra perks! (proof optional)**\n\n**op, you may use the ping again button **up to twice a day** if responds are low**",
            color=discord.Color.dark_gray()
        )
        view = PingAgainView()
        msg = await interaction.channel.send(
            f"<@&{MOOTS_ROLE_ID}>", embed=embed, view=view,
            allowed_mentions=discord.AllowedMentions(
                everyone=False, users=False, roles=[discord.Object(id=MOOTS_ROLE_ID)], replied_user=False,
            ),
        )
        await interaction.response.send_message("Message sent!", ephemeral=True, delete_after=3)
        await asyncio.sleep(300)
        await msg.delete()

class CustomModal(discord.ui.Modal):
    """Dynamic modal class for custom forms."""
    def __init__(self, modal_config):
        super().__init__(title=modal_config['modal_title'])
        self.config = modal_config
        
        try:
            fields = json.loads(modal_config['fields_json'])
            for field in fields:
                text_input = discord.ui.TextInput(
                    label=field['label'],
                    placeholder=field.get('placeholder', ''),
                    required=field.get('required', True),
                    max_length=field.get('max_length', 1024),
                    style=discord.TextStyle.paragraph if field.get('multiline') else discord.TextStyle.short
                )
                self.add_item(text_input)
        except (json.JSONDecodeError, KeyError) as e:
            print(f"Error parsing modal fields: {e}")
    
    async def on_submit(self, interaction: discord.Interaction):
        channel = interaction.guild.get_channel(self.config['submission_channel_id'])
        if not channel:
            await interaction.response.send_message("Submission channel not found.", ephemeral=True)
            return
        
        embed = discord.Embed(
            title=self.config['submission_embed_title'] or "New Submission",
            color=discord.Color.blue(),
            timestamp=interaction.created_at
        )
        embed.add_field(name="Submitted by", value=interaction.user.mention, inline=True)
        
        for item in self.children:
            if isinstance(item, discord.ui.TextInput):
                raw_value = getattr(item, "value", None)
                field_value = sanitize_text(raw_value) if raw_value else "*No response*"
                embed.add_field(name=getattr(item, "label", "Unknown"), value=field_value, inline=False)
        
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        await interaction.response.send_message(
            self.config['confirmation_message'] or "Your submission has been received!",
            ephemeral=True
        )

class DynamicModals(commands.Cog):
    """Cog for managing dynamic modal commands."""
    def __init__(self, bot):
        self.bot = bot
        self._load_modals()
        self._load_modal_slash_triggers()
    
    def _load_modals(self):
        """Load modal commands from database."""
        modals = database.get_all_modals()
        for modal_config in modals:
            def make_modal_callback(config):
                async def modal_command(interaction: discord.Interaction):
                    modal = CustomModal(config)
                    await interaction.response.send_modal(modal)
                return modal_command
            
            callback = make_modal_callback(modal_config)
            command = discord.app_commands.Command(
                name=modal_config['command_name'],
                description=f"Open {modal_config['modal_title']} form",
                callback=callback
            )
            try:
                self.bot.tree.add_command(command)
            except discord.app_commands.CommandAlreadyRegistered:
                logging.warning("Skipping duplicate modal slash command /%s", modal_config['command_name'])
    
    def _load_modal_slash_triggers(self):
        """Load slash command triggers for modals."""
        triggers = database.get_all_modal_triggers()
        for trigger in triggers:
            if trigger['trigger_type'] == 'slash':
                def make_callback(modal_data):
                    async def callback(interaction: discord.Interaction):
                        modal = CustomModal(modal_data)
                        await interaction.response.send_modal(modal)
                    return callback
                
                command = discord.app_commands.Command(
                    name=trigger['trigger_name'],
                    description=f"Open {trigger['modal_title']}",
                    callback=make_callback(trigger)
                )
                try:
                    self.bot.tree.add_command(command)
                    print(f"Added modal slash trigger: /{trigger['trigger_name']}")
                except discord.app_commands.CommandAlreadyRegistered:
                    logging.warning("Skipping duplicate modal slash trigger /%s", trigger['trigger_name'])

def load_sticky_messages():
    """Loads sticky messages from the database and populates the runtime dictionary."""
    global STICKY_MESSAGES
    print("Loading sticky messages from database...")
    STICKY_MESSAGES.clear()
    try:
        db_stickies = database.get_all_sticky_messages()
        print(f"Found {len(db_stickies)} sticky messages in database")
        for sticky_data in db_stickies:
            channel_id = sticky_data['channel_id']
            print(f"  Loading sticky for channel {channel_id}")
            config = {
                "interval": sticky_data['message_interval'], 
                "count": sticky_data['message_count'] if 'message_count' in sticky_data.keys() else 0, 
                "last_message": None,
                "last_message_id": sticky_data['last_message_id'] if 'last_message_id' in sticky_data.keys() else None,
                "delete_delay": sticky_data['delete_delay'] if 'delete_delay' in sticky_data.keys() else 0
            }
            if sticky_data['message_text']:
                config['message'] = sticky_data['message_text']
                print(f"    Message: {sticky_data['message_text'][:50]}...")
            elif sticky_data['embed_json']:
                try:
                    embed_dict = json.loads(sticky_data['embed_json'])
                    config['embed'] = discord.Embed.from_dict(embed_dict)
                    print(f"    Embed loaded")
                except (json.JSONDecodeError, TypeError) as e:
                    print(f"Error loading embed for sticky in channel {channel_id}: {e}")
                    continue
            STICKY_MESSAGES[channel_id] = config
            print(f"  Loaded sticky message for channel: {channel_id} (count: {config['count']})")
        print(f"Total sticky messages loaded: {len(STICKY_MESSAGES)}")
    except Exception as e:
        print(f"Error loading sticky messages: {e}")

async def _resolve_sticky_message(channel_id, message_id):
    """Resolve a persisted sticky message ID into a message object after startup."""
    try:
        if not message_id:
            return None
        sticky_config = STICKY_MESSAGES.get(channel_id)
        if not sticky_config:
            return None

        channel = bot.get_channel(channel_id)
        if not channel:
            return None

        message = await channel.fetch_message(message_id)
        sticky_config["last_message"] = message
        return message
    except (discord.NotFound, discord.Forbidden, discord.HTTPException) as e:
        print(f"Unable to restore sticky message {message_id} for channel {channel_id}: {e}")
        return None

async def post_configured_sticky(channel, sticky_config, *, delete_previous=True):
    """Post a sticky message at the bottom and remember it as the active sticky."""
    new_sticky_message = None
    if "message" in sticky_config:
        new_sticky_message = await channel.send(sticky_config["message"])
    elif "embed" in sticky_config:
        new_sticky_message = await channel.send(embed=sticky_config["embed"])

    if not new_sticky_message:
        return None

    previous_message = sticky_config.get("last_message")
    if not previous_message and sticky_config.get("last_message_id"):
        previous_message = await _resolve_sticky_message(channel.id, sticky_config["last_message_id"])

    sticky_config["last_message"] = new_sticky_message
    sticky_config["last_message_id"] = new_sticky_message.id
    sticky_config["count"] = 0
    database.update_sticky_last_message_id(channel.id, new_sticky_message.id)
    database.update_sticky_message_count(channel.id, 0)

    if delete_previous and previous_message and previous_message.id != new_sticky_message.id:
        delay = int(sticky_config.get("delete_delay") or 0)
        print(f"[STICKY DEBUG] Deleting old sticky after {delay}s delay")

        async def delete_old(msg, d, sticky_channel_id):
            if d > 0:
                await asyncio.sleep(d)
            try:
                active_sticky_id = STICKY_MESSAGES.get(sticky_channel_id, {}).get("last_message_id")
                if active_sticky_id == msg.id:
                    print("[STICKY DEBUG] Skipped deleting active sticky message")
                    return
                await msg.delete()
                print("[STICKY DEBUG] Old sticky deleted")
            except (discord.errors.NotFound, discord.errors.Forbidden) as e:
                print(f"[STICKY DEBUG] Failed to delete old sticky: {e}")

        bot.loop.create_task(delete_old(previous_message, delay, channel.id))

    return new_sticky_message

def initialize_default_ticket_types():
    """Initialize default ticket types if none exist."""
    try:
        existing_types = database.get_all_ticket_types()
        if not existing_types:
            print("Initializing default ticket types...")
            database.add_ticket_type(
                name="general support",
                ping_role_id=1456453407572230224
            )
            database.add_ticket_type(
                name="server reporting",
                ping_role_id=1456453407572230224
            )
            database.add_ticket_type(
                name="partnerships",
                ping_role_id=1456453407572230224
            )
            database.add_ticket_type(
                name="suggestions",
                ping_role_id=1456453407572230224
            )
            print("Default ticket types initialized.")
    except Exception as e:
        print(f"Error initializing default ticket types: {e}")

class DynamicCommands(commands.Cog):
    """A cog for managing commands loaded from the database."""
    def __init__(self, bot):
        self.bot = bot
        self._load_commands()
        self._load_modal_triggers()

    def _load_commands(self):
        """Loads or reloads commands from the database."""
        print("Loading dynamic commands from database...")
        
        for cmd in list(self.bot.commands):
            if hasattr(cmd, '_dynamic'):
                self.bot.remove_command(getattr(cmd, "name", str(cmd)))
                print(f"Removed existing command: .{getattr(cmd, 'name', str(cmd))}")

        custom_commands = database.get_all_commands()
        print(f"Found {len(custom_commands)} commands in database")
        for cmd_data in custom_commands:
            try:
                dynamic_cmd = self._create_command(cmd_data)
                dynamic_cmd._dynamic = True
                self.bot.add_command(dynamic_cmd)
                print(f"Successfully added command: .{cmd_data['name']}")
            except Exception as e:
                print(f"Error adding command .{cmd_data['name']}: {e}")

    def _load_modal_triggers(self):
        """Loads modal triggers as prefix commands."""
        print("Loading modal triggers from database...")
        triggers = database.get_all_modal_triggers()
        for trigger in triggers:
            if trigger['trigger_type'] == 'prefix':
                def make_callback(modal_data):
                    async def callback(ctx):
                        modal = CustomModal(modal_data)
                        await ctx.send("Please check your DMs or use a slash command version.", ephemeral=True)
                    return callback
                
                cmd = commands.Command(make_callback(trigger), name=trigger['trigger_name'])
                cmd._dynamic = True
                self.bot.add_command(cmd)
                print(f"Added modal trigger: .{trigger['trigger_name']}")

    def _create_command(self, cmd_data):
        """Factory function to create a callback for a dynamic command."""
        name = cmd_data['name']
        response_text = cmd_data['response_text']
        response_json = cmd_data['response_json']
        description = cmd_data['description']
        
        async def command_callback(ctx):
            print(f"[COMMAND EXECUTED] .{name} triggered by {ctx.author} in #{ctx.channel}")
            try:
                if response_json:
                    embed_dict = json.loads(response_json)
                    embed = discord.Embed.from_dict(embed_dict)
                    await ctx.send(embed=embed)
                    print(f"[SUCCESS] Sent embed response for .{name}")
                elif response_text:
                    await ctx.send(response_text)
                    print(f"[SUCCESS] Sent text response for .{name}")
                else:
                    await ctx.send("No response configured for this command.")
                    print(f"[WARNING] No response configured for .{name}")
            except Exception as e:
                print(f"[ERROR] Error in command .{name}: {e}")
                import traceback
                traceback.print_exc()
                await ctx.send("Sorry, something went wrong running that command.")
        
        cmd = commands.Command(command_callback, name=name, help=description)
        print(f"[COMMAND CREATED] Command object created for .{name}")
        return cmd

@tasks.loop(minutes=10)
async def change_status():
    await bot.change_presence(status=discord.Status.idle, activity=discord.CustomActivity(name="dsc.gg/starbound . ݁˖"))


async def sync_application_commands():
    """Register slash commands once in every guild Bot1 belongs to.

    Keeping commands guild-scoped makes updates immediate.  The old startup
    flow also left a global copy behind, which made Discord display duplicate
    commands.  The configured guild ID is retained for backwards-compatible
    environment files, but it no longer restricts registration to one server.
    """
    global_commands = list(bot.tree.get_commands())
    guilds = list(bot.guilds)
    synced_guilds = []
    sync_errors = []

    for guild in guilds:
        try:
            # This copies the complete current command tree, including dynamic
            # database-backed commands, into the guild-local command scope.
            bot.tree.copy_global_to(guild=guild)
            synced = await bot.tree.sync(guild=guild)
            synced_guilds.append((guild, synced))
        except Exception as exc:
            sync_errors.append((guild, exc))
            logging.exception("could not sync slash commands to guild %s", guild.id)

    # Remove stale global registrations left by older versions. Restore the
    # local global collection afterward so reconnects and /reload still have
    # the source commands available for the next guild sync.
    try:
        bot.tree.clear_commands(guild=None)
        await bot.tree.sync()
    except Exception:
        logging.exception("could not clear stale global slash commands")
    finally:
        for command in global_commands:
            bot.tree.add_command(command, override=True)

    if synced_guilds:
        details = ", ".join(f"{guild.id}:{len(synced)}" for guild, synced in synced_guilds)
        print(f"Synced {len(global_commands)} slash commands to {len(synced_guilds)} guild(s): {details}")
        if sync_errors:
            print(f"Slash-command sync failed in {len(sync_errors)} guild(s); see logs for details.")
        # Preserve the old return contract used by !forcesync: return the
        # commands from the first successful guild.
        return synced_guilds[0][1]

    # If Discord has not populated bot.guilds yet, keep a global registration
    # as a recovery path so commands are not absent altogether.
    synced = await bot.tree.sync()
    print(f"No guilds were available for guild-scoped sync; synced {len(synced)} global slash commands.")
    return synced


@bot.event
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    """Give users an actionable response when a protected command is denied."""
    if isinstance(error, (app_commands.CheckFailure, app_commands.MissingPermissions, app_commands.MissingRole, app_commands.MissingAnyRole)):
        message = "You don't have permission to use this command."
    else:
        logging.error("Application command failed: %s", error)
        message = "I couldn't complete that command. Please try again or contact an admin."

    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        command_name = ctx.message.content.split()[0][1:]
        print(f"Command not found: .{command_name}")
        cog = bot.get_cog('DynamicCommands')
        if cog:
            print("Attempting to reload dynamic commands...")
            cog._load_commands()
    else:
        print(f"Command error: {error}")

@bot.event
async def on_ready():
    print("Bot is ready")
    if not change_status.is_running():
        change_status.start()
    try:
        database.setup_database()
        for guild in bot.guilds:
            database.seed_welcome_claims(
                guild.id,
                (
                    member.id
                    for member in guild.members
                    if any(role.id in VERIFIED_ROLE_IDS for role in member.roles)
                ),
            )
        load_sticky_messages()
        initialize_default_ticket_types()
        await _sync_ticket_access_role()
        await restore_existing_ticket_views()
        if bot.get_cog('DynamicCommands') is None:
            await bot.add_cog(DynamicCommands(bot))
        if bot.get_cog('DynamicModals') is None:
            await bot.add_cog(DynamicModals(bot))

        bot.add_view(ModMailManagementView())
        bot.add_view(TicketManagementView())
        if COMPONENTS_V2_AVAILABLE:
            bot.add_view(TicketPanelView())
            bot.add_view(StaffApplicationPanelView())
        else:
            bot.add_view(TicketTypeDropdown())
            bot.add_view(StaffApplicationView())
        if not globals().get("STAFF_PANEL_REFRESHED_ON_READY"):
            globals()["STAFF_PANEL_REFRESHED_ON_READY"] = True
            try:
                await refresh_live_staff_panel()
            except Exception:
                logging.exception("Failed to refresh live staff application panel on startup")
        global SUGGESTION_VOTE_VIEW_REGISTERED
        if not SUGGESTION_VOTE_VIEW_REGISTERED:
            bot.add_view(SuggestionVoteView())
            if COMPONENTS_V2_AVAILABLE:
                bot.add_view(SuggestionComponentsV2View())
                bot.add_view(ClaimOrderView())
            SUGGESTION_VOTE_VIEW_REGISTERED = True
    except Exception:
        logging.exception("Bot startup initialization failed; continuing with command sync")

    try:
        await sync_application_commands()
    except Exception:
        logging.exception("Slash-command sync failed")


def _get_bump_user(message):
    """Return the member who invoked the DISBOARD bump interaction."""
    interaction = getattr(message, "interaction_metadata", None)
    if interaction is None:
        interaction = getattr(message, "interaction", None)
    return getattr(interaction, "user", None)


def _is_successful_disboard_bump(message):
    """Only accept successful DISBOARD responses in the configured bump channel."""
    if message.channel.id != BUMP_CHANNEL_ID or message.author.id != DISBOARD_BOT_ID:
        return False

    response_text = " ".join(
        filter(
            None,
            [
                message.content,
                *(embed.title or "" for embed in message.embeds),
                *(embed.description or "" for embed in message.embeds),
            ],
        )
    ).lower()
    return "bump done" in response_text or "bump successful" in response_text


async def _send_bump_reminder(channel_id):
    await asyncio.sleep(BUMP_REMINDER_DELAY_SECONDS)
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            logging.warning("Could not access bump reminder channel %s", channel_id)
            return

    try:
        await channel.send(
            "its time to bump! <:HiStar:1338304134818037841>\n"
            "use /bump to reach more members to us!\n"
            "-# 3 star points for every bump you do!",
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except (discord.Forbidden, discord.HTTPException):
        logging.exception("Could not send bump reminder in channel %s", channel_id)

@bot.event
async def on_message(message):
    if message.author == bot.user:
        return

    # User replies arrive as DMs. Handle them before guild-only filters
    # access properties such as message.channel.category.
    if message.guild is None:
        if not message.author.bot:
            try:
                await _forward_starmail_dm(message)
            except Exception:
                logging.exception("Failed to forward a starmail DM")
                try:
                    await message.channel.send(
                        "I couldn't forward that reply to staff right now. Please try again shortly."
                    )
                except discord.HTTPException:
                    pass
        return

    if _is_successful_disboard_bump(message):
        bump_user = _get_bump_user(message)
        if bump_user is None:
            logging.warning("Could not determine who bumped from DISBOARD message %s", message.id)
            return

        bump_balance = add_points(bump_user.id, 3, STAR_POINTS_PATH)
        await message.channel.send(
            f"⤷ thanks for the bump {bump_user.mention} <:HiStar:1338304134818037841>\n"
            "i'll remind you again in 2 hours to use /bump !\n"
            f"-# +3 star points added (balance: {bump_balance})",
            allowed_mentions=discord.AllowedMentions(
                everyone=False,
                roles=False,
                users=[bump_user],
                replied_user=False,
            ),
        )
        reminder_task = asyncio.create_task(
            _send_bump_reminder(message.channel.id)
        )
        BUMP_REMINDER_TASKS.add(reminder_task)
        reminder_task.add_done_callback(BUMP_REMINDER_TASKS.discard)
        return

    if message.content == "!forcesync":
        user_roles = {role.id for role in getattr(message.author, 'roles', [])}
        if security_config.has_permission(message.author.id, user_roles, 'force_sync'):
            try:
                synced = await sync_application_commands()
                await message.channel.send(f"Successfully synced {len(synced)} commands to Bot1's servers!")
                audit_logger.log_admin_action(message.author.id, str(message.author), "force_sync", f"Synced {len(synced)} commands")
            except Exception as e:
                await message.channel.send(f"Failed to sync: {e}")
                audit_logger.log_security_event("SYNC_FAILURE", {"error": str(e), "user": str(message.author)})
        else:
            audit_logger.log_permission_denied(message.author.id, str(message.author), "force_sync")
        return

    if message.channel.id == 1499247670605123695:
        user_roles = {role.id for role in getattr(message.author, 'roles', [])}
        has_bypass = security_config.has_permission(message.author.id, user_roles, 'bypass_restrictions')
        
        if has_bypass:
            print(f"[BOT TRAP] {message.author.name} is exempt, allowing message")
            return

        notify_channel = bot.get_channel(1505595390651666662)

        try:
            timeout_duration = timedelta(days=1)
            await message.author.timeout(timeout_duration, reason="bot trap triggered")
            print(f"[BOT TRAP] Timed out {message.author.name} for 1 day")
            
            audit_logger.log_security_event("BOT_TRAP_TRIGGERED", {
                "user_id": message.author.id,
                "username": str(message.author),
                "message_content": message.content[:200]
            })

            if notify_channel:
                await notify_channel.send(
                    f"️ **bot trap triggered**\n"
                    f"{message.author.mention} (`{message.author.name}` | `{message.author.id}`) "
                    f"posted in <#{message.channel.id}> and has been timed out for 24 hours.\n"
                    f"**message:** {message.content[:500] if message.content else '*no text content*'}"
                )
        except discord.Forbidden:
            print(f"[BOT TRAP ERROR] Missing permissions to timeout {message.author.name}")
            audit_logger.log_security_event("BOT_TRAP_FAILED", {
                "user_id": message.author.id,
                "error": "Missing permissions"
            })
            if notify_channel:
                await notify_channel.send(
                    f"️ **bot trap triggered** — missing permissions\n"
                    f"{message.author.mention} (`{message.author.name}` | `{message.author.id}`) "
                    f"posted in <#{message.channel.id}> but i couldn't time them out."
                )
        except Exception as e:
            print(f"[BOT TRAP ERROR] Failed to timeout {message.author.name}: {e}")
            audit_logger.log_security_event("BOT_TRAP_ERROR", {
                "user_id": message.author.id,
                "error": str(e)
            })
        return

    if message.content.startswith('.'):
        print(f"Message with prefix detected: {message.content} from {message.author}")
        print(f"Available commands: {[cmd.name for cmd in bot.commands]}")

    if message.channel.id == BOUND_CHANNEL_ID:
        if not message.author.guild_permissions.administrator and message.content not in BOUND_CHANNEL_ALLOWED_COMMANDS:
            try:
                await message.delete()
                return
            except (discord.errors.Forbidden, discord.errors.NotFound):
                pass

    if message.channel.id == 1382043846141022248 and not message.author.bot:
        if len(message.content.split()) >= 5:
            role = message.guild.get_role(1455371906239823922)
            if role:
                try:
                    await message.author.add_roles(role)
                    await message.channel.send(f"{message.author.mention} thanks for the intro! enjoy the extra channels  ")
                except (discord.Forbidden, discord.HTTPException):
                    pass

        if len((message.content or "").strip()) > 20:
            char_role = message.guild.get_role(1382050141531410483)
            if char_role and char_role not in getattr(message.author, "roles", ()):
                try:
                    await message.author.add_roles(
                        char_role,
                        reason="Posted more than 20 characters in 1382043846141022248",
                    )
                except (discord.Forbidden, discord.HTTPException):
                    pass

    if message.channel.id == MOOTS_CHANNEL_ID:
        if not message.author.bot and database.claim_moots_ping(
            message.guild.id, message.author.id, message.channel.id,
        ):
            embed = discord.Embed(
                description="﹐﹕<@&1261026131327320094> new moots wanted!\n\n ** make sure you reply with \"followed!\" & show proof to get extra perks! (proof optional)**\n\n**op, you may use the ping again button **up to twice a day** if responds are low**",
                color=discord.Color.dark_gray()
            )
            view = PingAgainView()
            await message.channel.send(
                f"<@&{MOOTS_ROLE_ID}>", embed=embed, view=view,
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, users=False, roles=[discord.Object(id=MOOTS_ROLE_ID)], replied_user=False,
                ),
            )

    if isinstance(message.channel, discord.Thread) and message.channel.parent_id == FORUM_CHANNEL_ID:
        if message.id == message.channel.id:
            embed = discord.Embed(description=FORUM_REPLY_MESSAGE, color=discord.Color.light_grey())
            await message.channel.send(embed=embed)

    if message.channel.id in STICKY_MESSAGES:
        config = STICKY_MESSAGES[message.channel.id]
        recovered_sticky = False
        active_sticky = config.get("last_message")
        if not active_sticky and config.get("last_message_id"):
            active_sticky = await _resolve_sticky_message(message.channel.id, config["last_message_id"])

        if not active_sticky:
            print(f"[STICKY DEBUG] Active sticky missing in channel {message.channel.id}; reposting")
            try:
                new_sticky_message = await post_configured_sticky(message.channel, config, delete_previous=False)
                if new_sticky_message:
                    print(f"[STICKY DEBUG] Recovered sticky posted: {new_sticky_message.id}")
                    recovered_sticky = True
            except discord.Forbidden:
                print(f"No permission to recover sticky message in channel {message.channel.id}")
            except Exception as e:
                print(f"Error recovering sticky message: {e}")

        count = int(config.get("count") or 0) + 1
        config["count"] = count
        database.update_sticky_message_count(message.channel.id, count)
        interval = int(config.get("interval") or 0)
        print(f"[STICKY DEBUG] Channel {message.channel.id}: count={count}/{interval}")

        if not recovered_sticky and interval > 0 and count >= interval:
            print(f"[STICKY DEBUG] Posting sticky message in channel {message.channel.id}")
            try:
                new_sticky_message = await post_configured_sticky(message.channel, config)
                if new_sticky_message:
                    print(f"[STICKY DEBUG] New sticky posted: {new_sticky_message.id}")
                else:
                    print(f"[STICKY DEBUG] No sticky content configured for channel {message.channel.id}")
            except discord.Forbidden:
                print(f"No permission to post sticky message in channel {message.channel.id}")
            except Exception as e:
                print(f"Error posting sticky message: {e}")

    # Commission/Hiring filtering
    COMMISSION_CATEGORY_IDS = {1191489762373156944, 1397784517397188689}
    COMMISSION_CHANNEL_IDS = {1191489762373156946}
    COMMISSION_ALERT_CHANNEL = 1522244092686504086
    COMMISSION_KEYWORDS = {"freelancing", "looking for", "hiring"}
    
    if (message.channel.category and message.channel.category.id in COMMISSION_CATEGORY_IDS) or (message.channel.id in COMMISSION_CHANNEL_IDS):
        message_content_lower = message.content.lower()
        if any(keyword in message_content_lower for keyword in COMMISSION_KEYWORDS):
            try:
                # Delete the message
                await message.delete()
                
                # Send the response message
                response = f"⭑𓂃 　hi {message.author.mention} **this is not a commisions channel! please go to <#{COMMISSION_ALERT_CHANNEL}> to advertise.**\nif you werent offering commisions, ignore this message."
                await message.channel.send(response)
            except discord.Forbidden:
                print(f"[COMMISSION FILTER] Missing permissions to delete message in {message.channel.id}")
            except Exception as e:
                print(f"[COMMISSION FILTER] Error processing commission filter: {e}")
            return

    await maybe_prompt_app_help(message)
    await bot.process_commands(message)



class WelcomeLinksView(discord.ui.View):
    """Permanent lowercase links shown beneath the welcome embed."""
    def __init__(self, guild_id: int):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(
            label="intros",
            style=discord.ButtonStyle.link,
            url=f"https://discord.com/channels/{guild_id}/1382043846141022248",
        ))
        self.add_item(discord.ui.Button(
            label="starchives",
            style=discord.ButtonStyle.link,
            url="https://starchives.cc/",
        ))
        self.add_item(discord.ui.Button(
            label="edit help",
            style=discord.ButtonStyle.link,
            url=f"https://discord.com/channels/{guild_id}/1307558693339922452",
        ))


async def send_welcome_message(channel, member):
    """Send the shared welcome message for real welcomes and owner tests."""
    embed = discord.Embed(
        description=(
            "⤷ welcome to starbound grp!\n\n"
            "<#1511472399831400669> ✦ <#1578876808366137484>\n\n"
            "> want to contribute? apply in <#1579664849577967776> !\n\n"
            "your editor dreams await you here!"
        ),
        color=discord.Color.from_rgb(255, 244, 163),
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    await channel.send(
        content=member.mention,
        embed=embed,
        view=WelcomeLinksView(member.guild.id),
        allowed_mentions=discord.AllowedMentions(
            everyone=False,
            roles=False,
            users=[member],
            replied_user=False,
        ),
    )


@bot.event
async def on_member_update(before, after):
    added_roles = {role.id for role in after.roles} - {role.id for role in before.roles}
    if not any(role_id in VERIFIED_ROLE_IDS for role_id in added_roles):
        return

    channel = bot.get_channel(WELCOME_CHANNEL_ID)
    if channel is None:
        return

    # Role updates can fire more than once, and verification roles may be added
    # separately. Persist the claim so only one real welcome is sent per member.
    try:
        if not database.claim_welcome(after.guild.id, after.id):
            return
    except Exception:
        logging.exception("could not claim welcome for member %s", after.id)
        return

    try:
        await send_welcome_message(channel, after)
    except Exception:
        database.release_welcome_claim(after.guild.id, after.id)
        logging.exception("could not send welcome for member %s", after.id)


@bot.tree.command(name="test-welcome", description="Send a test welcome message")
async def test_welcome(interaction: discord.Interaction):
    if interaction.user.id != security_config.bot_owner_id:
        await interaction.response.send_message(
            "only the bot owner can use this command.",
            ephemeral=True,
        )
        return

    channel = bot.get_channel(WELCOME_TEST_CHANNEL_ID)
    if channel is None:
        try:
            channel = await bot.fetch_channel(WELCOME_TEST_CHANNEL_ID)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            await interaction.response.send_message(
                f"i couldn't access <#{WELCOME_TEST_CHANNEL_ID}>.",
                ephemeral=True,
            )
            return

    await send_welcome_message(channel, interaction.user)
    await interaction.response.send_message(
        f"test welcome sent to <#{WELCOME_TEST_CHANNEL_ID}>.",
        ephemeral=True,
    )

@bot.command()
async def test_dynamic(ctx):
    """Test command to verify dynamic system works"""
    if not has_bot_admin_access(ctx.author):
        return
    await ctx.send("Dynamic command system is working!")

@bot.command()
async def reload(ctx):
    """Reloads dynamic commands and sticky messages from the database."""
    if not is_bot_owner(ctx.author):
        await ctx.send("only the bot owner can use this command.", delete_after=5.0)
        return
    await ctx.send("Reloading configurations from database...", delete_after=5.0)
    try:
        cog = bot.get_cog('DynamicCommands')
        if cog:
            for cmd in cog.get_commands():
                bot.remove_command(cmd.name)
        
        modal_cog = bot.get_cog('DynamicModals')
        if modal_cog:
            await bot.remove_cog('DynamicModals')
        
        await bot.add_cog(DynamicCommands(bot))
        await bot.add_cog(DynamicModals(bot))
        await sync_application_commands()
        load_sticky_messages()
        await ctx.send("Reload complete!")
    except Exception as e:
        await ctx.send(f"An error occurred during reload: {e}")
        print(f"Error during reload: {e}")

@bot.tree.command(name="reload", description="Reload all configurations from database")
@require_permission('admin_commands')
async def reload_slash(interaction: discord.Interaction):
    """Reloads dynamic commands, modals, and sticky messages from the database."""
    
    await interaction.response.defer(ephemeral=True)
    try:
        cog = bot.get_cog('DynamicCommands')
        if cog:
            for cmd in cog.get_commands():
                bot.remove_command(cmd.name)
        
        modal_cog = bot.get_cog('DynamicModals')
        if modal_cog:
            await bot.remove_cog('DynamicModals')
        
        await bot.add_cog(DynamicCommands(bot))
        await bot.add_cog(DynamicModals(bot))
        await sync_application_commands()
        load_sticky_messages()
        
        stickies_count = len(database.get_all_sticky_messages())
        commands_count = len(database.get_all_commands())
        modals_count = len(database.get_all_modals())
        
        await interaction.followup.send(
            f"Reload complete!\n"
            f"Loaded: {stickies_count} stickies, {commands_count} commands, {modals_count} modals",
            ephemeral=True
        )
    except Exception as e:
        await interaction.followup.send(f"Error: {e}", ephemeral=True)
        print(f"Error during reload: {e}")


class TicketPanelContentModal(discord.ui.Modal, title="edit ticket panel container"):
    """Modal to edit the main ticket container's title, description, color, image, and footer."""
    panel_title = discord.ui.TextInput(
        label="panel title",
        style=discord.TextStyle.short,
        required=True,
        max_length=256,
    )
    panel_description = discord.ui.TextInput(
        label="panel description",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )
    accent_color = discord.ui.TextInput(
        label="container accent color (hex, e.g. #2b2d31)",
        style=discord.TextStyle.short,
        required=True,
        max_length=7,
    )
    image_url = discord.ui.TextInput(
        label="banner image url (blank to remove)",
        style=discord.TextStyle.short,
        required=False,
        max_length=1000,
    )
    footer = discord.ui.TextInput(
        label="footer note (blank to remove)",
        style=discord.TextStyle.short,
        required=False,
        max_length=300,
    )

    def __init__(self, editor_view=None):
        super().__init__()
        self.editor_view = editor_view
        config = database.get_ticket_panel_config()
        self.panel_title.default = config.get("title") or ""
        self.panel_description.default = config.get("description") or ""
        self.accent_color.default = format_hex_color(config.get("accent_color"))
        self.image_url.default = config.get("image_url") or ""
        self.footer.default = config.get("footer") or ""

    async def on_submit(self, interaction: discord.Interaction):
        if await deny_non_owner(interaction, "only the bot owner can edit the ticket panel container."):
            return

        parsed_color = parse_hex_color(self.accent_color.value)
        if parsed_color is None:
            await interaction.response.send_message(
                "accent color must be a 6-digit hex value like `#2b2d31`.",
                ephemeral=True,
            )
            return

        try:
            cleaned_image = normalize_image_url(self.image_url.value)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return

        await interaction.response.defer()
        database.save_ticket_panel_config(
            title=self.panel_title.value.strip(),
            description=self.panel_description.value.strip(),
            accent_color=f"#{parsed_color:06x}",
            image_url=cleaned_image,
            footer=self.footer.value.strip() or None,
        )
        refreshed, refresh_note = await refresh_live_ticket_panel()
        status_note = f"saved! {refresh_note}" if refreshed else f"saved to database ({refresh_note})"
        embed = _build_ticket_panel_editor_embed(status_note=status_note)
        view = self.editor_view or TicketPanelEditorView()
        await interaction.edit_original_response(embed=embed, view=view)


class TicketPanelDropdownModal(discord.ui.Modal, title="edit ticket dropdown"):
    """Modal to edit the ticket panel dropdown placeholder."""
    dropdown_placeholder = discord.ui.TextInput(
        label="dropdown placeholder text",
        style=discord.TextStyle.short,
        required=True,
        max_length=150,
    )

    def __init__(self, editor_view=None):
        super().__init__()
        self.editor_view = editor_view
        config = database.get_ticket_panel_config()
        self.dropdown_placeholder.default = config.get("dropdown_placeholder") or "select a ticket type"

    async def on_submit(self, interaction: discord.Interaction):
        if await deny_non_owner(interaction, "only the bot owner can edit the ticket panel container."):
            return

        await interaction.response.defer()
        database.save_ticket_panel_config(
            dropdown_placeholder=self.dropdown_placeholder.value.strip() or "select a ticket type",
        )
        refreshed, refresh_note = await refresh_live_ticket_panel()
        status_note = f"dropdown updated! {refresh_note}" if refreshed else f"saved to database ({refresh_note})"
        embed = _build_ticket_panel_editor_embed(status_note=status_note)
        view = self.editor_view or TicketPanelEditorView()
        await interaction.edit_original_response(embed=embed, view=view)


def _build_ticket_panel_editor_embed(status_note: Optional[str] = None) -> discord.Embed:
    """Render an overview of the editable ticket container settings."""
    config = database.get_ticket_panel_config()
    ticket_types = database.get_all_ticket_types()
    accent = parse_hex_color(config.get("accent_color"))
    embed = discord.Embed(
        title="ticket panel container editor",
        description=status_note or "edit the ticket container's text, accent color, image, footer, or dropdown below. changes apply live.",
        color=accent if accent is not None else discord.Color.dark_gray(),
    )
    embed.add_field(name="title", value=_truncate_discord_text(config.get("title"), 256, "none"), inline=True)
    embed.add_field(name="accent color", value=f"`{format_hex_color(config.get('accent_color'))}`", inline=True)
    embed.add_field(name="show options list", value="on" if config.get("show_categories", 1) else "off", inline=True)
    embed.add_field(name="description", value=_truncate_discord_text(config.get("description"), 512, "none"), inline=False)
    embed.add_field(name="footer", value=_truncate_discord_text(config.get("footer"), 256, "none"), inline=True)
    embed.add_field(name="dropdown placeholder", value=_truncate_discord_text(config.get("dropdown_placeholder"), 150, "select a ticket type"), inline=True)
    embed.add_field(name="ticket options", value=f"{len(ticket_types)} configured", inline=True)
    embed.add_field(name="banner image", value=config.get("image_url") or "none", inline=False)

    channel_id = config.get("channel_id")
    message_id = config.get("message_id")
    live_value = f"<#{channel_id}> (`{message_id}`)" if channel_id and message_id else "not posted yet — run `/setup-tickets`"
    embed.add_field(name="live panel message", value=live_value, inline=False)
    return embed


class TicketPanelEditorView(discord.ui.View):
    """Owner-only interactive editor for the ticket panel container."""
    def __init__(self):
        super().__init__(timeout=600)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_bot_owner(interaction.user):
            await interaction.response.send_message(
                "only the bot owner can edit the ticket panel container.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="edit text & style", style=discord.ButtonStyle.primary)
    async def edit_content(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TicketPanelContentModal(editor_view=self))

    @discord.ui.button(label="edit dropdown", style=discord.ButtonStyle.secondary)
    async def edit_dropdown(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TicketPanelDropdownModal(editor_view=self))

    @discord.ui.button(label="toggle options list", style=discord.ButtonStyle.secondary)
    async def toggle_options_list(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        config = database.get_ticket_panel_config()
        new_value = 0 if config.get("show_categories", 1) else 1
        database.save_ticket_panel_config(show_categories=new_value)
        refreshed, refresh_note = await refresh_live_ticket_panel()
        state_label = "on" if new_value else "off"
        note = f"options list turned **{state_label}**. {refresh_note}" if refreshed else f"options list turned **{state_label}** ({refresh_note})"
        await interaction.edit_original_response(embed=_build_ticket_panel_editor_embed(status_note=note), view=self)

    @discord.ui.button(label="refresh live panel", style=discord.ButtonStyle.secondary)
    async def refresh_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        refreshed, refresh_note = await refresh_live_ticket_panel()
        prefix = "refreshed!" if refreshed else "refresh skipped:"
        await interaction.edit_original_response(
            embed=_build_ticket_panel_editor_embed(status_note=f"{prefix} {refresh_note}"),
            view=self,
        )

    @discord.ui.button(label="reset defaults", style=discord.ButtonStyle.danger)
    async def reset_defaults(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        database.reset_ticket_panel_config()
        refreshed, refresh_note = await refresh_live_ticket_panel()
        note = f"reset to defaults. {refresh_note}" if refreshed else f"reset to defaults ({refresh_note})"
        await interaction.edit_original_response(embed=_build_ticket_panel_editor_embed(status_note=note), view=self)


@bot.tree.command(name="setup-tickets", description="Set up the ticket system panel container")
async def setup_tickets(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    """Posts the main ticket panel container with all options."""
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return

    target_channel = channel or interaction.channel
    if not isinstance(target_channel, discord.TextChannel):
        await interaction.response.send_message("Please select a text channel.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    try:
        config = database.get_ticket_panel_config()
        old_channel_id = config.get("channel_id")
        old_message_id = config.get("message_id")
        if old_channel_id and old_message_id:
            old_channel = bot.get_channel(old_channel_id)
            if old_channel is not None:
                try:
                    old_message = await old_channel.fetch_message(old_message_id)
                    await old_message.delete()
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    pass

        async for message in target_channel.history(limit=50):
            if message.author != bot.user:
                continue
            is_legacy_panel = bool(message.embeds and message.embeds[0].title == "starbound support tickets")
            has_ticket_select = "bot1_ticket_type_select" in extract_component_custom_ids(message.components)
            if is_legacy_panel or has_ticket_select:
                try:
                    await message.delete()
                except (discord.Forbidden, discord.NotFound):
                    pass

        if COMPONENTS_V2_AVAILABLE:
            view = TicketPanelView(config=config)
            sent_message = await target_channel.send(view=view)
        else:
            ticket_types = database.get_all_ticket_types()
            view = TicketTypeDropdown()
            sent_message = await target_channel.send(
                embed=_build_legacy_ticket_panel_embed(config, ticket_types),
                view=view,
            )

        bot.add_view(view)
        database.save_ticket_panel_config(channel_id=target_channel.id, message_id=sent_message.id)
        await interaction.followup.send(f"Ticket panel container created in {target_channel.mention}!", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("I don't have permission to send or manage messages in that channel.", ephemeral=True)
    except Exception as e:
        print(f"Error setting up tickets panel: {e}")
        import traceback
        traceback.print_exc()
        await interaction.followup.send("An error occurred while creating the ticket panel.", ephemeral=True)


@bot.tree.command(name="edit-ticket-panel", description="(owner only) edit the ticket panel container")
@app_commands.default_permissions(administrator=True)
async def edit_ticket_panel(interaction: discord.Interaction):
    """Open the interactive editor for the ticket panel container."""
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message(
            "only the bot owner can edit the ticket panel container.",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(
        embed=_build_ticket_panel_editor_embed(),
        view=TicketPanelEditorView(),
        ephemeral=True,
    )


@bot.tree.command(name="add-ticket-type", description="Add a new ticket type")
async def add_ticket_type(
    interaction: discord.Interaction,
    name: str,
    description: Optional[str] = None,
    emoji: Optional[str] = None,
    ping_role: Optional[discord.Role] = None
):
    """Adds a new ticket type to the system and refreshes the panel container."""
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    try:
        row_id = database.add_ticket_type(
            name=name,
            description=description,
            emoji=emoji,
            ping_role_id=ping_role.id if ping_role else None
        )
        if row_id is None:
            await interaction.response.send_message(f"Could not add ticket type '{name}' (it may already exist).", ephemeral=True)
            return
        refreshed, refresh_note = await refresh_live_ticket_panel()
        suffix = f" ({refresh_note})" if refreshed else ""
        await interaction.response.send_message(f"Ticket type '{name}' added successfully!{suffix}", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"Failed to add ticket type: {e}", ephemeral=True)


@bot.tree.command(name="edit-ticket-type", description="(owner only) edit an existing ticket option in the container")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    current_name="existing ticket option name to edit",
    new_name="new option name",
    description="new option description",
    emoji="new option emoji",
    ping_role="new role to ping when created",
    clear_description="remove the option description",
    clear_emoji="remove the option emoji",
    clear_ping_role="remove the ping role",
)
async def edit_ticket_type(
    interaction: discord.Interaction,
    current_name: str,
    new_name: Optional[str] = None,
    description: Optional[str] = None,
    emoji: Optional[str] = None,
    ping_role: Optional[discord.Role] = None,
    clear_description: bool = False,
    clear_emoji: bool = False,
    clear_ping_role: bool = False,
):
    """Edits an existing ticket option and updates the live ticket container."""
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the bot owner can edit ticket options.", ephemeral=True)
        return

    ticket_types = database.get_all_ticket_types()
    ticket_type = next((tt for tt in ticket_types if tt['name'].lower() == current_name.lower()), None)
    if not ticket_type:
        await interaction.response.send_message(f"Ticket type '{current_name}' not found.", ephemeral=True)
        return

    updates = {}
    if new_name is not None and new_name.strip():
        updates["name"] = new_name.strip()
    if clear_description:
        updates["description"] = None
    elif description is not None:
        updates["description"] = description.strip() or None
    if clear_emoji:
        updates["emoji"] = None
    elif emoji is not None:
        updates["emoji"] = emoji.strip() or None
    if clear_ping_role:
        updates["ping_role_id"] = None
    elif ping_role is not None:
        updates["ping_role_id"] = ping_role.id

    if not updates:
        await interaction.response.send_message("No changes provided.", ephemeral=True)
        return

    if not database.update_ticket_type(ticket_type['id'], **updates):
        await interaction.response.send_message("Failed to update ticket type (check for duplicate name).", ephemeral=True)
        return

    refreshed, refresh_note = await refresh_live_ticket_panel()
    suffix = f" ({refresh_note})" if refreshed else ""
    await interaction.response.send_message(
        f"Updated ticket type '{updates.get('name', ticket_type['name'])}'!{suffix}",
        ephemeral=True,
    )


@bot.tree.command(name="list-ticket-types", description="List all ticket types")
async def list_ticket_types(interaction: discord.Interaction):
    """Lists all configured ticket types."""
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    
    ticket_types = database.get_all_ticket_types()

    if not ticket_types:
        await interaction.response.send_message("No ticket types configured.", ephemeral=True)
        return

    embed = discord.Embed(
        title="Ticket Types",
        color=discord.Color.blue()
    )

    for tt in ticket_types:
        ping_role_text = f"<@&{tt['ping_role_id']}>" if tt['ping_role_id'] else 'None'

        value = f"Description: {tt['description'] or 'None'}\n"
        value += f"Emoji: {tt['emoji'] or 'None'}\n"
        value += f"Ping Role: {ping_role_text}"

        embed.add_field(
            name=f"{tt['emoji'] or ''} {tt['name']}".strip(),
            value=value,
            inline=False
        )

    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="delete-ticket-type", description="Delete a ticket type")
async def delete_ticket_type(interaction: discord.Interaction, name: str):
    """Deletes a ticket type by name and refreshes the panel container."""
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    
    try:
        ticket_types = database.get_all_ticket_types()
        ticket_type = next((tt for tt in ticket_types if tt['name'].lower() == name.lower()), None)
        
        if not ticket_type:
            await interaction.response.send_message(f"Ticket type '{name}' not found.", ephemeral=True)
            return
        
        database.delete_ticket_type(ticket_type['id'])
        refreshed, refresh_note = await refresh_live_ticket_panel()
        suffix = f" ({refresh_note})" if refreshed else ""
        await interaction.response.send_message(f"Ticket type '{name}' deleted successfully!{suffix}", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"Failed to delete ticket type: {e}", ephemeral=True)


async def _handle_owner_close_ticket(
    interaction: discord.Interaction,
    reason: Optional[str] = None,
    delete_channel: bool = False,
):
    """Shared owner-only close logic for /ticket-close and /close."""
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the bot owner can close tickets.", ephemeral=True)
        return

    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message("this command can only be used inside a ticket channel.", ephemeral=True)
        return

    ticket = database.get_ticket_by_channel(interaction.channel.id)
    if not ticket:
        await interaction.response.send_message("this command can only be used inside a ticket channel.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True, thinking=delete_channel)
    try:
        outcome = await _close_ticket(
            interaction.channel,
            ticket,
            interaction.user,
            reason=reason,
            delete_channel=delete_channel,
        )
        if outcome == "deleted":
            await interaction.followup.send("transcript exported and ticket channel deleted.", ephemeral=True)
        else:
            await interaction.followup.send(f"ticket `{ticket['ticket_id']}` closed.", ephemeral=True)
    except RuntimeError as error:
        await interaction.followup.send(str(error), ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("i don't have permission to modify or delete this channel.", ephemeral=True)
    except discord.HTTPException as error:
        logging.exception("failed to close ticket: %s", error)
        await interaction.followup.send("i couldn't complete closing that ticket. please try again.", ephemeral=True)


@bot.tree.command(name="ticket-close", description="(owner only) close the current ticket")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    reason="optional reason shown in the ticket",
    delete_channel="save a transcript and permanently delete the channel (default false)",
)
async def ticket_close(
    interaction: discord.Interaction,
    reason: Optional[str] = None,
    delete_channel: bool = False,
):
    """Owner-only slash command to close or delete a ticket."""
    await _handle_owner_close_ticket(interaction, reason=reason, delete_channel=delete_channel)


@bot.tree.command(name="close", description="(owner only) close the current ticket")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    reason="optional reason shown in the ticket",
    delete_channel="save a transcript and permanently delete the channel (default false)",
)
async def close_ticket(
    interaction: discord.Interaction,
    reason: Optional[str] = None,
    delete_channel: bool = False,
):
    """Owner-only alias to close the current ticket."""
    await _handle_owner_close_ticket(interaction, reason=reason, delete_channel=delete_channel)


@bot.tree.command(name="ticket-pause", description="(owner only) pause (put on hold) the current ticket")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(reason="optional reason for pausing this ticket")
async def ticket_pause(interaction: discord.Interaction, reason: Optional[str] = None):
    """Owner-only slash command to pause a ticket."""
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the bot owner can pause tickets.", ephemeral=True)
        return

    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message("this command can only be used inside a ticket channel.", ephemeral=True)
        return

    ticket = database.get_ticket_by_channel(interaction.channel.id)
    if not ticket:
        await interaction.response.send_message("this command can only be used inside a ticket channel.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    try:
        await _pause_ticket(interaction.channel, ticket, interaction.user, reason=reason)
        await interaction.followup.send(f"ticket `{ticket['ticket_id']}` paused.", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("i don't have permission to pause this ticket.", ephemeral=True)
    except discord.HTTPException as error:
        logging.exception("failed to pause ticket: %s", error)
        await interaction.followup.send("i couldn't pause this ticket right now.", ephemeral=True)


@bot.tree.command(name="ticket-reopen", description="(owner only) reopen a closed or paused ticket")
@app_commands.default_permissions(administrator=True)
async def ticket_reopen(interaction: discord.Interaction):
    """Owner-only slash command to reopen a closed or paused ticket."""
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the bot owner can reopen tickets.", ephemeral=True)
        return

    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message("this command can only be used inside a ticket channel.", ephemeral=True)
        return

    ticket = database.get_ticket_by_channel(interaction.channel.id)
    if not ticket:
        await interaction.response.send_message("this command can only be used inside a ticket channel.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    try:
        await _reopen_ticket(interaction.channel, ticket, interaction.user)
        await interaction.followup.send(f"ticket `{ticket['ticket_id']}` reopened.", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("i don't have permission to reopen this ticket.", ephemeral=True)
    except discord.HTTPException as error:
        logging.exception("failed to reopen ticket: %s", error)
        await interaction.followup.send("i couldn't reopen this ticket right now.", ephemeral=True)


@bot.tree.command(name="ticket-transcript", description="(owner only) export a transcript of a ticket")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    destination="where to send the exported transcript",
    channel="ticket channel to export (defaults to the current channel)",
)
@app_commands.choices(destination=[
    app_commands.Choice(name="download & transcript channel", value="both"),
    app_commands.Choice(name="private download only", value="download"),
    app_commands.Choice(name="transcript channel only", value="log_channel"),
])
async def ticket_transcript(
    interaction: discord.Interaction,
    destination: str = "both",
    channel: Optional[discord.TextChannel] = None,
):
    """Owner-only slash command to export a ticket transcript."""
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the bot owner can export ticket transcripts.", ephemeral=True)
        return

    target_channel = channel or interaction.channel
    if not isinstance(target_channel, discord.TextChannel):
        await interaction.response.send_message("please run this inside a ticket channel or pick one.", ephemeral=True)
        return

    ticket = database.get_ticket_by_channel(target_channel.id)
    if not ticket:
        await interaction.response.send_message("that channel is not a tracked ticket channel.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    transcript_parts = await _build_ticket_transcript_parts(
        target_channel,
        ticket,
        exported_by=f"{interaction.user} ({interaction.user.id})",
    )
    total_parts = len(transcript_parts)

    log_status = ""
    if destination in ("log_channel", "both"):
        transcript_channel = await _resolve_ticket_transcript_channel(interaction.guild)
        if transcript_channel is None:
            if destination == "log_channel":
                await interaction.followup.send(
                    "the configured transcript channel is unavailable.",
                    ephemeral=True,
                )
                return
            log_status = " (transcript log channel unavailable.)"
        else:
            try:
                await _upload_transcript_to_channel(
                    transcript_channel,
                    ticket,
                    transcript_parts,
                    interaction.user,
                )
                log_status = f" posted to <#{TICKET_TRANSCRIPT_CHANNEL_ID}>."
            except (discord.Forbidden, discord.HTTPException) as error:
                logging.exception("failed to upload transcript to log channel: %s", error)
                if destination == "log_channel":
                    await interaction.followup.send(
                        "i couldn't post the transcript to the transcript log channel.",
                        ephemeral=True,
                    )
                    return
                log_status = " (failed to post to transcript log channel.)"

    if destination == "log_channel":
        await interaction.followup.send(
            f"transcript for `{ticket['ticket_id']}` exported to <#{TICKET_TRANSCRIPT_CHANNEL_ID}>.",
            ephemeral=True,
        )
        return

    files = [
        discord.File(io.BytesIO(part), filename=build_transcript_filename(ticket['ticket_id'], idx, total_parts))
        for idx, part in enumerate(transcript_parts[:10], start=1)
    ]
    extra_note = ""
    if total_parts > 10:
        extra_note = f" (showing first 10 of {total_parts} parts here.)"
    await interaction.followup.send(
        f"exported transcript for `{ticket['ticket_id']}`.{log_status}{extra_note}",
        files=files,
        ephemeral=True,
    )


@bot.tree.command(name="my-tickets", description="View your active tickets")
async def my_tickets(interaction: discord.Interaction):
    """Shows the user's open and paused tickets."""
    tickets = database.get_user_tickets(interaction.user.id, 'open') + database.get_user_tickets(interaction.user.id, 'hold')

    if not tickets:
        await interaction.response.send_message("You have no active tickets.", ephemeral=True)
        return

    embed = discord.Embed(
        title="active tickets",
        color=discord.Color.dark_gray()
    )

    for ticket in tickets:
        ticket_type = None
        for tt in database.get_all_ticket_types():
            if tt['id'] == ticket['ticket_type_id']:
                ticket_type = tt
                break

        channel_mention = f"<#{ticket['channel_id']}>" if ticket['channel_id'] else "Channel not found"
        status_label = "paused" if ticket['status'] == 'hold' else ticket['status']
        embed.add_field(
            name=f"{ticket['ticket_id']} - {ticket_type['name'] if ticket_type else 'Unknown'} ({status_label})",
            value=f"**Title:** {ticket['title']}\n**Channel:** {channel_mention}\n**Created:** {_discord_relative_timestamp(ticket['created_at'])}",
            inline=False
        )

    await interaction.response.send_message(embed=embed, ephemeral=True)

def _resolve_sticky_embed_color(embed_color: Optional[str]) -> Optional[int]:
    """Resolve optional sticky embed color (named or hex), returning None for no color."""
    if not embed_color:
        return None
    cleaned = embed_color.strip().lower()
    if cleaned in ("none", "default", "clear"):
        return None
    color_map = {
        "red": 0xFF0000,
        "green": 0x00FF00,
        "blue": 0x0000FF,
        "yellow": 0xFFFF00,
        "purple": 0x800080,
        "orange": 0xFFA500,
        "dark_gray": 0x546E7A,
        "light_gray": 0x979C9F,
    }
    if cleaned in color_map:
        return color_map[cleaned]
    return parse_hex_color(cleaned)


def _build_sticky_embed_dict(
    title: Optional[str],
    description: Optional[str],
    embed_color: Optional[str] = None,
) -> dict:
    embed_dict: dict = {"title": title, "description": description}
    resolved_color = _resolve_sticky_embed_color(embed_color)
    if resolved_color is not None:
        embed_dict["color"] = resolved_color
    return embed_dict


@bot.tree.command(name="create-sticky", description="Create a sticky message for a channel")
async def create_sticky(interaction: discord.Interaction, channel: discord.TextChannel, interval: int, delete_delay: int = 0, message: Optional[str] = None, embed_title: Optional[str] = None, embed_description: Optional[str] = None, embed_color: Optional[str] = None, post_now: bool = True):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        print(f"[CREATE-STICKY] Creating sticky for channel {channel.id} ({channel.name})")
        print(f"[CREATE-STICKY] Interval: {interval}, Delay: {delete_delay}, Post Now: {post_now}")
        msg_str = str(message) if message is not None else 'None'
        print(f"[CREATE-STICKY] Message: {msg_str[:50]}")
        if interval <= 0:
            await interaction.followup.send("Interval must be at least 1 message.", ephemeral=True)
            return
        if delete_delay < 0:
            await interaction.followup.send("Delete delay cannot be negative.", ephemeral=True)
            return
        if not message and not (embed_title or embed_description):
            await interaction.followup.send("Provide either a text message or embed title/description.", ephemeral=True)
            return
        
        embed_json = None
        embed_obj = None
        if embed_title or embed_description:
            embed_dict = _build_sticky_embed_dict(embed_title, embed_description, embed_color)
            embed_json = json.dumps(embed_dict)
            embed_obj = discord.Embed.from_dict(embed_dict)
            print(f"[CREATE-STICKY] Embed created")
        
        database.add_sticky_message(channel.id, interval, message, embed_json, delete_delay)
        print(f"[CREATE-STICKY] Saved to database")
        
        load_sticky_messages()
        print(f"[CREATE-STICKY] Reloaded sticky messages")
        
        response_text = f"Sticky created for {channel.mention} (interval: {interval}, delete delay: {delete_delay}s)"

        if post_now:
            sticky_config = STICKY_MESSAGES.get(channel.id)
            new_sticky_message = await post_configured_sticky(channel, sticky_config) if sticky_config else None
            if new_sticky_message:
                response_text += " - Posted immediately!"

        await interaction.followup.send(response_text, ephemeral=True)
    except Exception as e:
        print(f"[CREATE-STICKY ERROR] {e}")
        import traceback
        traceback.print_exc()
        await interaction.followup.send(f"Error: {e}", ephemeral=True)

@bot.tree.command(name="edit-sticky", description="Edit an existing sticky message for a channel")
async def edit_sticky(interaction: discord.Interaction, channel: discord.TextChannel, interval: Optional[int] = None, delete_delay: Optional[int] = None, message: Optional[str] = None, embed_title: Optional[str] = None, embed_description: Optional[str] = None, embed_color: Optional[str] = None, post_now: bool = True):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        existing = database.get_sticky_by_channel(channel.id)
        if not existing:
            await interaction.followup.send(f"No sticky found for {channel.mention}. Use /create-sticky first.", ephemeral=True)
            return

        print(f"[EDIT-STICKY] Editing sticky for channel {channel.id} ({channel.name})")

        # Keep existing values if not provided
        new_interval = interval if interval is not None else existing['message_interval']
        new_delete_delay = delete_delay if delete_delay is not None else existing.get('delete_delay', 0)
        new_message = message if message is not None else existing.get('message_text')
        if new_interval <= 0:
            await interaction.followup.send("Interval must be at least 1 message.", ephemeral=True)
            return
        if new_delete_delay < 0:
            await interaction.followup.send("Delete delay cannot be negative.", ephemeral=True)
            return

        embed_json = existing.get('embed_json')
        embed_obj = None

        if embed_title or embed_description:
            embed_dict = _build_sticky_embed_dict(embed_title, embed_description, embed_color)
            embed_json = json.dumps(embed_dict)
            embed_obj = discord.Embed.from_dict(embed_dict)
            print(f"[EDIT-STICKY] Embed updated")
        elif embed_color is not None and embed_json:
            try:
                existing_embed = json.loads(embed_json)
                resolved_color = _resolve_sticky_embed_color(embed_color)
                if resolved_color is None:
                    existing_embed.pop("color", None)
                else:
                    existing_embed["color"] = resolved_color
                embed_json = json.dumps(existing_embed)
                embed_obj = discord.Embed.from_dict(existing_embed)
            except Exception:
                pass
        elif not embed_title and not embed_description and embed_json:
            # Keep existing embed if no new embed params provided
            try:
                embed_obj = discord.Embed.from_dict(json.loads(embed_json))
            except:
                pass

        database.add_sticky_message(channel.id, new_interval, new_message, embed_json, new_delete_delay)
        print(f"[EDIT-STICKY] Updated in database")

        load_sticky_messages()
        print(f"[EDIT-STICKY] Reloaded sticky messages")

        response_text = f"Sticky updated for {channel.mention}"
        if post_now:
            sticky_config = STICKY_MESSAGES.get(channel.id)
            new_sticky_message = await post_configured_sticky(channel, sticky_config) if sticky_config else None
            if new_sticky_message:
                response_text += " and reposted"

        await interaction.followup.send(response_text, ephemeral=True)
    except Exception as e:
        print(f"[EDIT-STICKY ERROR] {e}")
        import traceback
        traceback.print_exc()
        await interaction.followup.send(f"Error: {e}", ephemeral=True)

@bot.tree.command(name="delete-sticky", description="Delete a sticky message from a channel")
async def delete_sticky(interaction: discord.Interaction, channel: discord.TextChannel):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    try:
        existing = database.get_sticky_by_channel(channel.id)
        if not existing:
            await interaction.response.send_message(f"No sticky found for {channel.mention}.", ephemeral=True)
            return

        database.delete_sticky_message(existing['id'])

        # Delete the last message if it exists
        if existing.get('last_message_id'):
            try:
                channel_obj = bot.get_channel(channel.id)
                if channel_obj:
                    old_message = await channel_obj.fetch_message(existing['last_message_id'])
                    await old_message.delete()
            except:
                pass

        # Remove from runtime
        if channel.id in STICKY_MESSAGES:
            del STICKY_MESSAGES[channel.id]

        await interaction.response.send_message(f"Sticky deleted from {channel.mention}", ephemeral=True)
    except Exception as e:
        print(f"[DELETE-STICKY ERROR] {e}")
        import traceback
        traceback.print_exc()
        await interaction.response.send_message(f"Error: {e}", ephemeral=True)

@bot.tree.command(name="post-sticky", description="Manually post a sticky message for a channel without deletion")
async def post_sticky(interaction: discord.Interaction, channel: discord.TextChannel):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        sticky_config = STICKY_MESSAGES.get(channel.id)
        if not sticky_config:
            load_sticky_messages()
            sticky_config = STICKY_MESSAGES.get(channel.id)
        if not sticky_config:
            await interaction.followup.send(f"No sticky configured for {channel.mention}. Use /create-sticky first.", ephemeral=True)
            return

        print(f"[POST-STICKY] Manually posting sticky for channel {channel.id} ({channel.name})")

        new_sticky_message = await post_configured_sticky(channel, sticky_config, delete_previous=False)
        if new_sticky_message:
            await interaction.followup.send(f"Sticky posted to {channel.mention} without deleting any messages.", ephemeral=True)
        else:
            await interaction.followup.send("Failed to post sticky - no message or embed configured.", ephemeral=True)
    except Exception as e:
        print(f"[POST-STICKY ERROR] {e}")
        import traceback
        traceback.print_exc()
        await interaction.followup.send(f"Error: {e}", ephemeral=True)

@bot.tree.command(name="create-command", description="Create a custom bot command")
async def create_command(interaction: discord.Interaction, name: str, description: str, response_text: Optional[str] = None, embed_title: Optional[str] = None, embed_description: Optional[str] = None, embed_color: str = "blue"):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    try:
        name = name.strip().lower()
        description = description.strip()
        response_text = response_text.strip() if response_text else None
        embed_title = embed_title.strip() if embed_title else None
        embed_description = embed_description.strip() if embed_description else None

        if not response_text and not embed_title and not embed_description:
            await interaction.response.send_message(
                "Add response text or an embed title/description before creating this command.",
                ephemeral=True,
            )
            return

        response_json = None
        if embed_title or embed_description:
            color_map = {"red": 0xff0000, "green": 0x00ff00, "blue": 0x0000ff, "yellow": 0xffff00, "purple": 0x800080, "orange": 0xffa500}
            embed_dict = {"title": embed_title, "description": embed_description, "color": color_map.get(embed_color.lower(), 0x0000ff)}
            response_json = json.dumps(embed_dict)
        database.add_command(name, response_text, description, response_json)
        cog = bot.get_cog('DynamicCommands')
        if cog:
            cog._load_commands()
        response_kind = "embed" if response_json else "text"
        await interaction.response.send_message(f"Command .{name} created with a {response_kind} response!", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"Error: {e}", ephemeral=True)

@bot.tree.command(name="create-modal", description="Create a custom modal form")
async def create_modal(interaction: discord.Interaction, command_name: str, modal_title: str, submission_channel: discord.TextChannel, field1_label: str, field1_required: bool = True, field2_label: Optional[str] = None, field2_required: bool = True, field3_label: Optional[str] = None, field3_required: bool = True, embed_title: Optional[str] = None, confirmation_message: Optional[str] = None):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    try:
        fields = [{"label": field1_label, "required": field1_required, "multiline": False}]
        if field2_label:
            fields.append({"label": field2_label, "required": field2_required, "multiline": False})
        if field3_label:
            fields.append({"label": field3_label, "required": field3_required, "multiline": False})
        fields_json = json.dumps(fields)
        database.add_modal(command_name, modal_title, submission_channel.id, embed_title or f"New {modal_title} Submission", confirmation_message or "Your submission has been received!", fields_json)
        modal_cog = bot.get_cog('DynamicModals')
        if modal_cog:
            await bot.remove_cog('DynamicModals')
        await bot.add_cog(DynamicModals(bot))
        await sync_application_commands()
        await interaction.response.send_message(f"Modal /{command_name} created!", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"Error: {e}", ephemeral=True)

@bot.tree.command(name="send-embed", description="Send a custom embed to a channel")
async def send_embed(interaction: discord.Interaction, channel: discord.TextChannel, title: str, description: str, color: str = "blue", image_url: Optional[str] = None, thumbnail_url: Optional[str] = None, footer_text: Optional[str] = None):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    try:
        color_map = {"red": discord.Color.red(), "green": discord.Color.green(), "blue": discord.Color.blue(), "yellow": discord.Color.yellow(), "purple": discord.Color.purple(), "orange": discord.Color.orange(), "dark_gray": discord.Color.dark_gray(), "light_gray": discord.Color.light_grey()}
        embed = discord.Embed(title=title, description=description, color=color_map.get(color.lower(), discord.Color.blue()))
        if image_url:
            embed.set_image(url=image_url)
        if thumbnail_url:
            embed.set_thumbnail(url=thumbnail_url)
        if footer_text:
            embed.set_footer(text=footer_text)
        await channel.send(embed=embed)
        await interaction.response.send_message(f"Embed sent to {channel.mention}", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"Error: {e}", ephemeral=True)

@bot.tree.command(name="list-stickies", description="List all sticky messages")
async def list_stickies(interaction: discord.Interaction):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    stickies = database.get_all_sticky_messages()
    if not stickies:
        await interaction.response.send_message("No sticky messages configured.", ephemeral=True)
        return
    embed = discord.Embed(title=" Sticky Messages", color=discord.Color.blue())
    for sticky in stickies:
        channel = bot.get_channel(sticky['channel_id'])
        channel_name = channel.name if channel else "Unknown Channel"
        content_type = "Embed" if sticky['embed_json'] else "Text"
        delay = sticky['delete_delay'] if 'delete_delay' in sticky.keys() else 0
        embed.add_field(
            name=f"#{channel_name}", 
            value=f"Type: {content_type}\nInterval: {sticky['message_interval']} messages\nDelete Delay: {delay}s", 
            inline=True
        )
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="list-commands", description="List all custom commands")
async def list_commands(interaction: discord.Interaction):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    commands_list = database.get_all_commands()
    if not commands_list:
        await interaction.response.send_message("No custom commands configured.", ephemeral=True)
        return
    embed = discord.Embed(title="️ Custom Commands", color=discord.Color.blue())
    for cmd in commands_list:
        response_type = "Embed" if cmd['response_json'] else "Text"
        embed.add_field(name=f".{cmd['name']}", value=f"Description: {cmd['description']}\nType: {response_type}", inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="list-modals", description="List all custom modals")
async def list_modals(interaction: discord.Interaction):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    modals = database.get_all_modals()
    if not modals:
        await interaction.response.send_message("No custom modals configured.", ephemeral=True)
        return
    embed = discord.Embed(title=" Custom Modals", color=discord.Color.blue())
    for modal in modals:
        channel = bot.get_channel(modal['submission_channel_id'])
        channel_name = channel.name if channel else "Unknown Channel"
        embed.add_field(name=f"/{modal['command_name']}", value=f"Title: {modal['modal_title']}\nSubmissions: #{channel_name}", inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="test-moots", description="Test the moots ping feature")
async def test_moots(interaction: discord.Interaction):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    if interaction.channel.id != 1261026210301870271:
        await interaction.response.send_message("This command can only be used in the test channel.", ephemeral=True)
        return
    embed = discord.Embed(
        description="﹐﹕<@&1261026131327320094> new moots wanted!\n\n ** make sure you reply with \"followed!\" & show proof to get extra perks! (proof optional)**\n\n**op, you may use the ping again button **up to twice a day** if responds are low**",
        color=discord.Color.dark_gray()
    )
    view = PingAgainView()
    await interaction.response.send_message("<@&1261026131327320094>", embed=embed, view=view)

@bot.command()
async def findmoots(ctx):
    if not has_bot_admin_access(ctx.author):
        return
    embed = discord.Embed(
        description="﹐﹕<@&1261026131327320094> new moots wanted!\n\n ** make sure you reply with \"followed!\" & show proof to get extra perks! (proof optional)**\n\n**op, you may use the ping again button **up to twice a day** if responds are low**",
        color=discord.Color.dark_gray()
    )
    view = PingAgainView()
    await ctx.send("<@&1261026131327320094>", embed=embed, view=view)


@bot.tree.command(name="starpoints", description="check your shared star points balance")
async def starpoints(interaction: discord.Interaction):
    points = get_points(interaction.user.id, STAR_POINTS_PATH)
    await interaction.response.send_message(
        f"you have **{points}** shared star points.",
        ephemeral=True,
    )


@bot.tree.command(name="viewbalance", description="view a user's star points balance (bot owner only)")
@app_commands.describe(user="the user whose balance you want to check")
async def viewbalance(interaction: discord.Interaction, user: discord.Member):
    """Let only the configured Bot1 owner inspect another user's balance."""
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message(
            "only the bot owner can view someone else's star points.",
            ephemeral=True,
        )
        return

    points = get_points(user.id, STAR_POINTS_PATH)
    await interaction.response.send_message(
        f"{user.mention} has **{points}** shared star points.",
        ephemeral=True,
    )


@bot.tree.command(name="sync-star-points", description="synchronize the shared star-point database")
@app_commands.default_permissions(administrator=True)
async def sync_star_points(interaction: discord.Interaction):
    if interaction.guild is None or not has_bot_admin_access(interaction.user):
        await interaction.response.send_message(
            "only a server administrator can sync star points.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        result = await asyncio.to_thread(sync_points, STAR_POINTS_PATH)
        await interaction.followup.send(
            f"star points synchronized across Bots 1, 2, and 3. "
            f"tracked users: **{result['users']}** • total points: **{result['total']}**.",
            ephemeral=True,
        )
    except Exception as error:
        logging.exception("star-point synchronization failed")
        await interaction.followup.send(f"star-point sync failed: {error}", ephemeral=True)


@bot.tree.command(name="grant-role-stars", description="give every member of a role star points")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(role="the role whose members receive points", amount="points to give each member")
async def grant_role_stars(
    interaction: discord.Interaction,
    role: discord.Role,
    amount: app_commands.Range[int, 1, 1000000],
):
    if interaction.guild is None or not has_bot_admin_access(interaction.user):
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
        balances = add_points_for_users(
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


@bot.tree.command(name="add-modal-trigger", description="Add a command trigger to open a modal")
async def add_modal_trigger(interaction: discord.Interaction, trigger_name: str, trigger_type: str, modal_command: str):
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    
    if trigger_type not in ['prefix', 'slash']:
        await interaction.response.send_message("trigger_type must be 'prefix' or 'slash'", ephemeral=True)
        return
    
    try:
        modals = database.get_all_modals()
        modal = next((m for m in modals if m['command_name'] == modal_command), None)
        
        if not modal:
            await interaction.response.send_message(f"Modal '{modal_command}' not found", ephemeral=True)
            return
        
        database.add_modal_trigger(trigger_name, trigger_type, modal['id'])
        
        prefix_symbol = '.' if trigger_type == 'prefix' else '/'
        await interaction.response.send_message(f"Trigger {prefix_symbol}{trigger_name} added for modal '{modal_command}' (restart bot to load)", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"Error: {e}", ephemeral=True)

class StarMailCategorySelect(discord.ui.Select):
    """Dropdown for selecting modmail categories."""
    def __init__(self):
        options = [
            discord.SelectOption(label="server support", value="server_support"),
            discord.SelectOption(label="partners", value="partners"),
            discord.SelectOption(label="suggestions", value="suggestions"),
            discord.SelectOption(label="other", value="other")
        ]
        super().__init__(
            custom_id="bot1_starmail_category_select",
            placeholder="select a category...",
            min_values=1,
            max_values=1,
            options=options
        )
    
    async def callback(self, interaction: discord.Interaction):
        try:
            category = self.values[0]
            category_names = {
                "server_support": "server support",
                "partners": "partners",
                "suggestions": "suggestions",
                "other": "other"
            }
            modal = StarMailModal(category, category_names.get(category, "other"))
            await interaction.response.send_modal(modal)
        except Exception as e:
            print(f"Error opening starmail modal: {e}")
            import traceback
            traceback.print_exc()
            if not interaction.response.is_done():
                await interaction.response.send_message("An error occurred while opening starmail. Please contact staff.", ephemeral=True)

class StarMailCategoryView(discord.ui.View):
    """View containing the modmail category dropdown."""
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(StarMailCategorySelect())

class ModMailReplyModal(discord.ui.Modal):
    """Modal for admins to reply to modmail."""
    def __init__(self, case_id, user_id, category_name):
        super().__init__(title=f"Reply to {case_id}")
        self.case_id = case_id
        self.user_id = user_id
        self.category_name = category_name
    
    reply_message = discord.ui.TextInput(
        label="Reply Message",
        style=discord.TextStyle.paragraph,
        placeholder="Type your response...",
        required=True,
        max_length=2000
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        try:
            await interaction.response.defer(ephemeral=True)
            user = await bot.fetch_user(self.user_id)
            if user:
                embed = discord.Embed(
                    title=f"response to {self.category_name}",
                    description=sanitize_text(self.reply_message.value),
                    color=discord.Color.dark_gray(),
                    timestamp=interaction.created_at
                )
                embed.add_field(name="case id", value=self.case_id, inline=False)
                embed.set_footer(text=f"replied by: {interaction.user.name}")
                
                await user.send(embed=embed)
                await interaction.followup.send(
                    f" Reply sent to {user.mention} for {self.case_id}",
                    ephemeral=True
                )
            else:
                await interaction.followup.send(
                    "Could not find the user to send reply to.",
                    ephemeral=True
                )
        except discord.Forbidden:
            await interaction.followup.send(
                "I couldn't DM that user. They may have DMs disabled.",
                ephemeral=True
            )
        except Exception as e:
            print(f"Error sending modmail reply: {e}")
            await interaction.followup.send(
                f"Error sending reply: {e}",
                ephemeral=True
            )

def _parse_modmail_message(message):
    """Recover modmail details from the embed so buttons still work after restarts."""
    details = {
        "case_id": None,
        "user_id": None,
        "category_name": "starmail",
        "message_id": getattr(message, "id", None),
    }
    if not message or not message.embeds:
        return details

    embed = message.embeds[0]
    details["category_name"] = embed.title or "starmail"
    for field in embed.fields:
        if (field.name or "").lower() == "case id":
            details["case_id"] = field.value
            break

    footer_text = embed.footer.text if embed.footer else ""
    found_user_id = re.search(r"\((\d{15,25})\)", footer_text or "")
    if found_user_id:
        details["user_id"] = int(found_user_id.group(1))

    return details


async def _get_modmail_channel():
    """Resolve the configured staff channel, including after a restart."""
    try:
        channel_id = int(os.getenv("MODMAIL_CHANNEL_ID", "0"))
    except (TypeError, ValueError):
        return None
    if not channel_id:
        return None

    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None
    return channel if isinstance(channel, discord.abc.Messageable) else None


async def _claim_starmail_action(action, user_id):
    if STARMAIL_ADMISSION_LOCK.locked():
        return 'starmail is busy. please try again in a few seconds.'
    async with STARMAIL_ADMISSION_LOCK:
        try:
            return await asyncio.to_thread(database.reserve_starmail_action, action, user_id)
        except Exception:
            logging.exception('Could not reserve starmail admission')
            return 'starmail is temporarily unavailable. please try again shortly.'


async def _find_open_starmail_case(user_id):
    """Find the newest open case for a user from cache or recent staff history."""
    cached = STARMAIL_CASE_CACHE.get(user_id)
    if cached:
        return cached

    channel = await _get_modmail_channel()
    if channel is None or not hasattr(channel, "history"):
        return None

    try:
        async for candidate in channel.history(limit=200):
            context = _parse_modmail_message(candidate)
            if context["user_id"] != user_id or not context["case_id"]:
                continue

            footer_text = ""
            if candidate.embeds and candidate.embeds[0].footer:
                footer_text = str(candidate.embeds[0].footer.text or "")
            if footer_text.startswith("[CLOSED]"):
                continue

            result = {
                "case_id": context["case_id"],
                "user_id": user_id,
                "message_id": candidate.id,
            }
            STARMAIL_CASE_CACHE[user_id] = result
            return result
    except (discord.Forbidden, discord.HTTPException):
        logging.exception("Could not inspect modmail history")
    return None


async def _forward_starmail_dm(message):
    """Forward a user's DM reply into the staff modmail channel."""
    if await _claim_starmail_action('dm', message.author.id):
        return
    context = await _find_open_starmail_case(message.author.id)
    if context is None:
        await message.channel.send(
            "I couldn't find an open starmail case for you. Please submit a new `/starmail` message."
        )
        return

    modmail_channel = await _get_modmail_channel()
    if modmail_channel is None:
        await message.channel.send("The starmail channel is currently unavailable. Please try again later.")
        return

    reply_embed = discord.Embed(
        title=f"reply from {message.author}",
        description=(sanitize_text(message.content) or "(no text)")[:4096],
        color=discord.Color.blurple(),
        timestamp=message.created_at,
    )
    reply_embed.add_field(name="case id", value=context["case_id"], inline=True)
    reply_embed.set_footer(text=f"from: {message.author} ({message.author.id})")

    if message.attachments:
        attachment_lines = [
            f"{sanitize_text(attachment.filename) or 'attachment'}: {attachment.url}"
            for attachment in message.attachments[:10]
        ]
        reply_embed.add_field(
            name="attachments",
            value="\n".join(attachment_lines)[:1024],
            inline=False,
        )

    view = ModMailManagementView(
        context["case_id"],
        message.author.id,
        "starmail reply",
        None,
    )
    forwarded = await modmail_channel.send(
        embed=reply_embed,
        view=view,
        allowed_mentions=discord.AllowedMentions.none(),
    )
    view.message_id = forwarded.id
    try:
        await message.reply("⭐", mention_author=False)
    except discord.HTTPException:
        logging.exception("Failed to send starmail DM acknowledgment")

class ModMailManagementView(discord.ui.View):
    """View with modmail management buttons."""
    def __init__(self, case_id=None, user_id=None, category_name=None, message_id=None):
        super().__init__(timeout=None)
        self.case_id = case_id
        self.user_id = user_id
        self.category_name = category_name
        self.message_id = message_id

    def _get_context(self, interaction):
        parsed = _parse_modmail_message(interaction.message)
        return {
            "case_id": self.case_id or parsed["case_id"],
            "user_id": self.user_id or parsed["user_id"],
            "category_name": self.category_name or parsed["category_name"],
            "message_id": self.message_id or parsed["message_id"],
        }
    
    @discord.ui.button(label="reply", style=discord.ButtonStyle.gray, custom_id="modmail_reply")
    async def reply_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not has_bot_admin_access(interaction.user):
            await interaction.response.send_message(
                "You don't have permission to reply to modmail.",
                ephemeral=True
            )
            return
        
        context = self._get_context(interaction)
        if not context["case_id"] or not context["user_id"]:
            await interaction.response.send_message(
                "I couldn't find the user/case info for this starmail. Please handle it manually.",
                ephemeral=True
            )
            return

        modal = ModMailReplyModal(context["case_id"], context["user_id"], context["category_name"])
        await interaction.response.send_modal(modal)
    
    @discord.ui.button(label="close", style=discord.ButtonStyle.gray, custom_id="modmail_close")
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not has_bot_admin_access(interaction.user):
            await interaction.response.send_message(
                "You don't have permission to close modmail.",
                ephemeral=True
            )
            return
        
        try:
            channel = interaction.channel
            context = self._get_context(interaction)
            message = interaction.message
            if context["message_id"] and (not message or message.id != context["message_id"]):
                message = await channel.fetch_message(context["message_id"])
            
            embed = message.embeds[0] if message.embeds else None
            if embed:
                embed.set_footer(text=f"[CLOSED] Handled by {interaction.user.name}")
                await message.edit(embed=embed, view=None)

            if context["user_id"]:
                STARMAIL_CASE_CACHE.pop(context["user_id"], None)
            
            await interaction.response.send_message(
                f" {context['case_id'] or 'starmail'} closed",
                ephemeral=True
            )
        except Exception as e:
            print(f"Error closing modmail: {e}")
            await interaction.response.send_message(
                f"Error closing modmail: {e}",
                ephemeral=True
            )

class StarMailModal(discord.ui.Modal):
    """Modal for submitting modmail messages."""
    def __init__(self, category_value, category_name):
        super().__init__(title=_truncate_discord_text(f"Send a {category_name} Message", 45, "Send Starmail"))
        self.category_value = category_value
        self.category_name = category_name
    
    subject = discord.ui.TextInput(
        label="Subject",
        placeholder="What is this about?",
        required=True,
        max_length=100
    )
    
    message = discord.ui.TextInput(
        label="Message",
        style=discord.TextStyle.paragraph,
        placeholder="Your message here...",
        required=True,
        max_length=2000
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        denial = await _claim_starmail_action('submit', interaction.user.id)
        if denial:
            await interaction.followup.send(denial, ephemeral=True)
            return

        modmail_channel_id = os.getenv("MODMAIL_CHANNEL_ID")
        if not modmail_channel_id:
            await interaction.followup.send(
                "Modmail system is not configured. Please contact an admin.",
                ephemeral=True
            )
            return
        
        try:
            modmail_channel_id = int(modmail_channel_id)
        except ValueError:
            await interaction.followup.send(
                "Modmail channel is configured incorrectly. Please contact an admin.",
                ephemeral=True
            )
            return

        try:
            import random
            import string
            case_id = f"MAIL-{''.join(random.choices(string.digits, k=6))}"
            
            modmail_channel = bot.get_channel(modmail_channel_id)
            if not modmail_channel:
                try:
                    modmail_channel = await bot.fetch_channel(modmail_channel_id)
                except (discord.NotFound, discord.Forbidden):
                    modmail_channel = None

            if not modmail_channel or not isinstance(modmail_channel, discord.abc.Messageable):
                await interaction.followup.send(
                    "Could not find the modmail channel. Please contact an admin.",
                    ephemeral=True
                )
                return
            
            embed = discord.Embed(
                title=f"{self.category_name}",
                description=sanitize_text(self.message.value),
                color=discord.Color.dark_gray(),
                timestamp=interaction.created_at
            )
            embed.add_field(name="case id", value=case_id, inline=True)
            embed.add_field(name="subject", value=sanitize_text(self.subject.value), inline=False)
            embed.set_footer(text=f"from: {interaction.user.name} ({interaction.user.id})")
            
            view = ModMailManagementView(case_id, interaction.user.id, self.category_name, None)
            message = await modmail_channel.send(embed=embed, view=view)
            view.message_id = message.id
            STARMAIL_CASE_CACHE[interaction.user.id] = {
                "case_id": case_id,
                "user_id": interaction.user.id,
                "message_id": message.id,
            }
            
            await interaction.followup.send(
                f"your {self.category_name.lower()} message has been sent to the team! (case id: {case_id})",
                ephemeral=True
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "I don't have permission to send starmail to the staff channel.",
                ephemeral=True
            )
        except Exception as e:
            print(f"Error sending modmail: {e}")
            import traceback
            traceback.print_exc()
            await interaction.followup.send(
                "An error occurred while sending your message. Please try again later.",
                ephemeral=True
            )

class SuggestionVoteView(discord.ui.View):
    """Vote controls attached to anonymous suggestion embeds."""

    def __init__(self, upvotes=0, downvotes=0):
        super().__init__(timeout=None)
        self.upvotes = upvotes
        self.downvotes = downvotes
        self.votes = {}

    def _load_counts_from_message(self, message):
        """Recover displayed counts after a bot restart."""
        counts = {
            "bot1_suggestion_upvote": self.upvotes,
            "bot1_suggestion_downvote": self.downvotes,
        }
        for row in getattr(message, "components", []):
            for component in getattr(row, "children", []):
                custom_id = getattr(component, "custom_id", None)
                label = getattr(component, "label", "") or ""
                if custom_id in counts:
                    match = re.search(r"(?:\((\d+)\)|•\s*(\d+))", label)
                    if match:
                        counts[custom_id] = int(match.group(1) or match.group(2))
        self.upvotes = counts["bot1_suggestion_upvote"]
        self.downvotes = counts["bot1_suggestion_downvote"]

    def _update_button_labels(self):
        for child in self.children:
            if getattr(child, "custom_id", None) == "bot1_suggestion_upvote":
                child.label = f"• {self.upvotes}"
            elif getattr(child, "custom_id", None) == "bot1_suggestion_downvote":
                child.label = f"• {self.downvotes}"

    async def _vote(self, interaction: discord.Interaction, vote: str):
        message = interaction.message
        if message is None:
            await interaction.response.send_message("this suggestion is unavailable.", ephemeral=True)
            return

        self._load_counts_from_message(message)
        user_id = interaction.user.id
        previous_vote = self.votes.get(user_id)

        if previous_vote == vote:
            if vote == "upvote":
                self.upvotes = max(0, self.upvotes - 1)
            else:
                self.downvotes = max(0, self.downvotes - 1)
            del self.votes[user_id]
        else:
            if previous_vote == "upvote":
                self.upvotes = max(0, self.upvotes - 1)
            elif previous_vote == "downvote":
                self.downvotes = max(0, self.downvotes - 1)

            if vote == "upvote":
                self.upvotes += 1
            else:
                self.downvotes += 1
            self.votes[user_id] = vote

        self._update_button_labels()
        await interaction.response.edit_message(view=self)

    @discord.ui.button(
        label="• 0",
        style=discord.ButtonStyle.secondary,
        custom_id="bot1_suggestion_upvote",
        emoji="⬆️",
    )
    async def upvote(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._vote(interaction, "upvote")

    @discord.ui.button(
        label="• 0",
        style=discord.ButtonStyle.secondary,
        custom_id="bot1_suggestion_downvote",
        emoji="⬇️",
    )
    async def downvote(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._vote(interaction, "downvote")


CLAIM_CHANNEL_ID = 1573808001373048882
CLAIM_CONTENT = (
    "**HOW TO CLAIM YOUR PAYHIP PRODUCT**\n\n"
    "**make sure your messages for servers are on so you can use the system!**\n\n"
    "1: press the button below to make an order\n\n"
    "2: use one of the following commands and follow the prompts they send\n\n"
    "3: send a picture of your receipt/proof that you have bought the item on payhip\n\n"
    "**i will not start any orders or respond until i see a reciept.**\n\n"
    "**allow for up to a week to get your colorings done, more often than not it will be faster, "
    "but just in case. if it exceeds a month without anything, you are entitled to a full refund.**"
)
CLAIM_DM = (
    "hi !! here's what you need to do: 1: use one of the following commands and follow the prompts they send\n\n"
    "2: send a picture of your receipt/proof that you have bought the item on payhip\n\n"
    "**i will not start any orders or respond until i see a reciept.**"
)


class ClaimOrderActionRow(_ActionRowBase):
    @discord.ui.button(label="claim here", style=discord.ButtonStyle.secondary, custom_id="bot1_claim_order_v2")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await interaction.user.send(CLAIM_DM, allowed_mentions=discord.AllowedMentions.none())
        except discord.Forbidden:
            await interaction.followup.send("i couldn't send you a dm. please enable dms from server members and try again.", ephemeral=True)
        except discord.HTTPException:
            logging.exception("Failed to send claim instructions")
            await interaction.followup.send("i couldn't send your dm right now. please try again later.", ephemeral=True)
        else:
            await interaction.followup.send("check your dms!", ephemeral=True)


class ClaimOrderView(_LayoutViewBase):
    container = _ContainerBase(_TextDisplayBase(CLAIM_CONTENT), ClaimOrderActionRow())

    def __init__(self):
        super().__init__(timeout=None)


@bot.tree.command(name="post-claim", description="Post the order claim panel")
async def post_claim(interaction: discord.Interaction):
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the bot owner can post this panel.", ephemeral=True)
        return
    if not COMPONENTS_V2_AVAILABLE:
        await interaction.response.send_message("this panel requires discord.py 2.7 or newer.", ephemeral=True)
        return
    if not interaction.guild or not is_trusted_guild(interaction.guild, bot, (TICKET_CATEGORY_ID,)):
        await interaction.response.send_message("this command is unavailable in this server.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        channel = await bot.fetch_channel(CLAIM_CHANNEL_ID)
        if getattr(channel, "guild", None) != interaction.guild or not isinstance(channel, discord.abc.Messageable):
            raise ValueError("Claim channel is not in the invoking server")
        await channel.send(view=ClaimOrderView(), allowed_mentions=discord.AllowedMentions.none())
    except (discord.HTTPException, ValueError):
        logging.exception("Failed to post claim panel")
        await interaction.followup.send("i couldn't post the claim panel. please check the channel and my permissions.", ephemeral=True)
    else:
        await interaction.followup.send(f"claim panel posted in <#{CLAIM_CHANNEL_ID}>.", ephemeral=True)


class SuggestionVoteActionRow(_ActionRowBase):
    """Voting buttons used inside the Components V2 suggestion container."""

    @discord.ui.button(
        label="• 0",
        style=discord.ButtonStyle.secondary,
        custom_id="bot1_suggestion_v2_upvote",
        emoji="⬆️",
    )
    async def upvote(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = self.view
        if isinstance(view, SuggestionComponentsV2View):
            await view._vote(interaction, "upvote")

    @discord.ui.button(
        label="• 0",
        style=discord.ButtonStyle.secondary,
        custom_id="bot1_suggestion_v2_downvote",
        emoji="⬇️",
    )
    async def downvote(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = self.view
        if isinstance(view, SuggestionComponentsV2View):
            await view._vote(interaction, "downvote")


class SuggestionComponentsV2View(_LayoutViewBase):
    """The original suggestion layout rendered as a Components V2 container."""

    container = _ContainerBase(
        _TextDisplayBase(
            "## .✦ ݁˖ new suggestion !\n\n"
            "⤷\n\n"
            "✦ . 　⁺ 　 . ✦ . 　⁺ 　 . ✦"
        ),
        _SeparatorBase(),
        SuggestionVoteActionRow(),
    )

    def __init__(self, suggestion_text: str = "", upvotes=0, downvotes=0):
        super().__init__(timeout=None)
        self.upvotes = upvotes
        self.downvotes = downvotes
        self.votes = {}
        self.suggestion_text = sanitize_text(suggestion_text)
        self.text_display = next(
            child for child in self.container.children
            if isinstance(child, _TextDisplayBase)
        )
        self.action_row = next(
            child for child in self.container.children
            if isinstance(child, SuggestionVoteActionRow)
        )
        self._update_text()
        self._update_button_labels()

    def _update_text(self):
        self.text_display.content = (
            "## .✦ ݁˖ new suggestion !\n\n"
            f"⤷ {self.suggestion_text}\n\n"
            "✦ . 　⁺ 　 . ✦ . 　⁺ 　 . ✦"
        )

    def _load_counts_from_message(self, message):
        """Recover the displayed counts from nested Components V2 rows."""
        counts = {
            "bot1_suggestion_v2_upvote": self.upvotes,
            "bot1_suggestion_v2_downvote": self.downvotes,
        }

        def walk(components):
            for component in components:
                custom_id = getattr(component, "custom_id", None)
                label = getattr(component, "label", "") or ""
                if custom_id in counts:
                    match = re.search(r"(?:\((\d+)\)|•\s*(\d+))", label)
                    if match:
                        counts[custom_id] = int(match.group(1) or match.group(2))
                yield from walk(getattr(component, "children", []) or [])

        for component in walk(getattr(message, "components", []) or []):
            content = getattr(component, "content", None)
            if content and content.startswith("## .✦ ݁˖ new suggestion !"):
                self.text_display.content = content
        self.upvotes = counts["bot1_suggestion_v2_upvote"]
        self.downvotes = counts["bot1_suggestion_v2_downvote"]

    def _update_button_labels(self):
        self.action_row.upvote.label = f"• {self.upvotes}"
        self.action_row.downvote.label = f"• {self.downvotes}"

    async def _vote(self, interaction: discord.Interaction, vote: str):
        message = interaction.message
        if message is None:
            await interaction.response.send_message("this suggestion is unavailable.", ephemeral=True)
            return

        self._load_counts_from_message(message)
        user_id = interaction.user.id
        previous_vote = self.votes.get(user_id)

        if previous_vote == vote:
            if vote == "upvote":
                self.upvotes = max(0, self.upvotes - 1)
            else:
                self.downvotes = max(0, self.downvotes - 1)
            del self.votes[user_id]
        else:
            if previous_vote == "upvote":
                self.upvotes = max(0, self.upvotes - 1)
            elif previous_vote == "downvote":
                self.downvotes = max(0, self.downvotes - 1)

            if vote == "upvote":
                self.upvotes += 1
            else:
                self.downvotes += 1
            self.votes[user_id] = vote

        self._update_button_labels()
        await interaction.response.edit_message(view=self)


class AnonymousSuggestionModal(discord.ui.Modal, title="new suggestion"):
    suggestion = discord.ui.TextInput(
        label="suggestion",
        placeholder="share your suggestion anonymously...",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("suggestions can only be submitted in a server.", ephemeral=True)
            return

        channel = interaction.guild.get_channel(SUGGESTION_CHANNEL_ID)
        if channel is None or not isinstance(channel, discord.abc.Messageable):
            await interaction.response.send_message(
                "the suggestion channel is unavailable. please contact an admin.",
                ephemeral=True,
            )
            return

        suggestion_text = sanitize_text(self.suggestion.value)
        await interaction.response.defer(ephemeral=True)
        try:
            if COMPONENTS_V2_AVAILABLE:
                await channel.send(view=SuggestionComponentsV2View(suggestion_text))
            else:
                # discord.py 2.4 (the pinned deployment version) predates Components V2.
                # Keep the same visual layout in a normal embed until the runtime is upgraded.
                embed = discord.Embed(
                    description=(
                        "## .✦ ݁˖ new suggestion !\n\n"
                        f"⤷ {suggestion_text}\n\n"
                        "✦ . 　⁺ 　 . ✦ . 　⁺ 　 . ✦"
                    ),
                    color=discord.Color.dark_gray(),
                )
                await channel.send(embed=embed, view=SuggestionVoteView())
            await interaction.followup.send("your suggestion was submitted anonymously.", ephemeral=True)
        except discord.HTTPException:
            logging.exception("could not post anonymous suggestion")
            await interaction.followup.send("i couldn't post your suggestion right now.", ephemeral=True)


class FeedbackModal(discord.ui.Modal, title="server feedback"):
    """Modal for user feedback."""
    title_input = discord.ui.TextInput(
        label="discord username",
        placeholder="Your discord username",
        required=True,
        max_length=100
    )
    
    feedback = discord.ui.TextInput(
        label="suggestions, comments, or concerns",
        style=discord.TextStyle.paragraph,
        placeholder="your thoughts...",
        required=True,
        max_length=1000
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title=f"server feedback: {sanitize_text(self.title_input.value)}",
            description=sanitize_text(self.feedback.value),
            color=discord.Color.dark_gray(),
            timestamp=interaction.created_at
        )
        embed.set_footer(text=f"submitted by {interaction.user.name}")
        
        channel = interaction.guild.get_channel(1483933130909024447)
        if channel:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        await interaction.response.send_message("feedback has been noted", ephemeral=True)


STAFF_CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "staff_app_config.json")

_DEFAULT_STAFF_OVERVIEW_TEXT = (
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
    "keeping the server active by pinging roles & asking questions/delivering info by a decent amount."
)

_DEFAULT_STAFF_CONFIG = {
    "embed_title": "join our staff team ‧₊˚",
    "embed_description": (
        "applications are always open and looked over on a frequent basis.\n\n"
        "for moderators, you will be put on a trial to determine your abilities to become apart of staff.\n\n"
        "**requirements for mod/activity monitor**\n"
        "- atleast level 3 on arcane\n"
        "- can be active atleast twice per week\n\n"
        "click on the \"overview\" button for available staff descriptions\n\n"
        "click on the \"apply\" button to start the application through our bot\n\n"
        "click on \"apply 2\" to apply using our google form\n\n"
        "**(please ping @isabellaa.173 in the thread attached if you apply using the google form)**"
    ),
    "accent_color": "#2b2d31",
    "image_url": None,
    "footer": None,
    "overview_text": _DEFAULT_STAFF_OVERVIEW_TEXT,
    "google_form_url": "https://forms.gle/14cD7CvUroFnWSKm9",
    "submissions_channel_id": None,
    "panel_channel_id": None,
    "panel_message_id": None,
    "moderator_questions": [
        {"label": "discord username?", "placeholder": "your_username", "multiline": False, "required": True},
        {"label": "how active are you on discord?", "placeholder": "e.g., daily, a few times a week", "multiline": True, "required": True},
        {"label": "rule break/raid scenario: what do you do?", "placeholder": "", "multiline": True, "required": True},
        {"label": "what ideas do you have for the server?", "placeholder": "", "multiline": True, "required": True},
        {"label": "additional questions?", "placeholder": "any other questions or comments?", "multiline": True, "required": False},
    ],
    "resource_questions": [
        {"label": "discord username?", "placeholder": "your_username", "multiline": False, "required": True},
        {"label": "what editing apps do you use?", "placeholder": "videostar, after effects, capcut, alight motion, blurrrr, funimate, other", "multiline": True, "required": True},
        {"label": "what kind of resources would you provide?", "placeholder": "", "multiline": True, "required": True},
        {"label": "how often can you contribute?", "placeholder": "e.g., weekly, bi-weekly", "multiline": False, "required": True},
        {"label": "web design experience / additional questions?", "placeholder": "do you have web design experience? any other comments?", "multiline": True, "required": False},
    ],
}

def load_staff_config() -> dict:
    config = dict(_DEFAULT_STAFF_CONFIG)
    if os.path.exists(STAFF_CONFIG_PATH):
        try:
            with open(STAFF_CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                config.update(saved)
        except Exception:
            pass
    config["positions"] = normalize_staff_positions(
        config,
        _DEFAULT_STAFF_CONFIG["moderator_questions"],
        _DEFAULT_STAFF_CONFIG["resource_questions"],
    )
    return config


def save_staff_config(config: dict):
    config["positions"] = normalize_staff_positions(
        config,
        _DEFAULT_STAFF_CONFIG["moderator_questions"],
        _DEFAULT_STAFF_CONFIG["resource_questions"],
    )
    for pos in config["positions"]:
        if pos["id"] == "moderator":
            config["moderator_questions"] = [dict(q) for q in pos["questions"]]
        elif pos["id"] == "resource_creator":
            config["resource_questions"] = [dict(q) for q in pos["questions"]]
    with open(STAFF_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)


def _get_staff_position(config: dict, identifier: str) -> Optional[dict]:
    """Find a staff position by id or case-insensitive name."""
    target = str(identifier or "").strip().lower()
    for pos in config.get("positions", []):
        if pos["id"].lower() == target or pos["name"].lower() == target:
            return pos
    return None


_SEEN_STAFF_INTERACTION_IDS = deque(maxlen=200)


def _claim_staff_interaction(interaction: discord.Interaction) -> bool:
    """Return False if this interaction ID was already handled by this process."""
    interaction_id = getattr(interaction, "id", None)
    if interaction_id is None:
        return True
    if interaction_id in _SEEN_STAFF_INTERACTION_IDS:
        return False
    _SEEN_STAFF_INTERACTION_IDS.append(interaction_id)
    return True


async def _safe_send_interaction_message(interaction: discord.Interaction, *args, **kwargs):
    """Send an interaction response, falling back to followup if already acknowledged."""
    try:
        await interaction.response.send_message(*args, **kwargs)
    except discord.HTTPException as error:
        if error.code != 40060:
            raise
        logging.warning(
            "Interaction %s was already acknowledged before send_message; falling back to followup.send",
            interaction.id,
        )
        await interaction.followup.send(*args, **kwargs)


async def _handle_staff_overview(interaction: discord.Interaction):
    if not _claim_staff_interaction(interaction):
        return
    config = load_staff_config()
    overview_text = str(config.get("overview_text") or _DEFAULT_STAFF_OVERVIEW_TEXT).strip()
    await _safe_send_interaction_message(
        interaction,
        content=_truncate_discord_text(overview_text, 2000, _DEFAULT_STAFF_OVERVIEW_TEXT),
        ephemeral=True,
    )


async def _handle_staff_apply(interaction: discord.Interaction, submissions_channel_id: Optional[int] = None):
    if not _claim_staff_interaction(interaction):
        return
    config = load_staff_config()
    channel_id = submissions_channel_id or config.get("submissions_channel_id")

    if not channel_id:
        await _safe_send_interaction_message(
            interaction,
            content="The submissions channel is not set. An admin needs to run the `/post_apply_message` command first.",
            ephemeral=True,
        )
        return

    positions = config.get("positions", [])
    if not positions:
        await _safe_send_interaction_message(
            interaction,
            content="no staff positions are currently configured.",
            ephemeral=True,
        )
        return

    if len(positions) == 1:
        await interaction.response.send_modal(DynamicStaffApplicationModal(positions[0], channel_id))
        return

    await _safe_send_interaction_message(
        interaction,
        content="select which staff position you'd like to apply for:",
        view=StaffPositionSelectView(positions, channel_id),
        ephemeral=True,
    )


class StaffApplicationActionRow(_ActionRowBase):
    """Buttons rendered inside the staff application Components V2 Container."""

    def __init__(self, submissions_channel_id: Optional[int] = None, google_form_url: Optional[str] = None):
        super().__init__()
        self.submissions_channel_id = submissions_channel_id
        if google_form_url:
            self.add_item(discord.ui.Button(label="apply 2", style=discord.ButtonStyle.link, url=google_form_url))

    @discord.ui.button(label="overview", style=discord.ButtonStyle.secondary, custom_id="bot1_staff_app_overview_v2")
    async def overview_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _handle_staff_overview(interaction)

    @discord.ui.button(label="apply", style=discord.ButtonStyle.primary, custom_id="bot1_staff_app_apply_v2")
    async def apply_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _handle_staff_apply(interaction, self.submissions_channel_id)


class StaffApplicationPanelView(_LayoutViewBase):
    """Main staff application panel rendered inside a Components V2 Container."""

    def __init__(self, config: Optional[dict] = None, submissions_channel_id: Optional[int] = None):
        super().__init__(timeout=None)
        if not COMPONENTS_V2_AVAILABLE:
            return
        if config is None:
            config = load_staff_config()
        resolved_submissions_id = submissions_channel_id or config.get("submissions_channel_id")

        accent = parse_hex_color(config.get("accent_color"))
        if accent is None:
            accent = 0x2b2d31

        children = [
            _TextDisplayBase(build_staff_panel_text(config)),
        ]

        image_url = config.get("image_url")
        if image_url and _MediaGalleryBase is not None:
            try:
                children.append(_MediaGalleryBase(discord.MediaGalleryItem(image_url)))
            except Exception as e:
                print(f"Skipping invalid staff panel image URL: {e}")

        form_url = str(config.get("google_form_url") or "").strip() or None
        if form_url and not form_url.startswith(("https://", "http://")):
            form_url = None

        children.append(_SeparatorBase())
        children.append(
            StaffApplicationActionRow(
                submissions_channel_id=resolved_submissions_id,
                google_form_url=form_url,
            )
        )
        self.add_item(_ContainerBase(*children, accent_color=accent))


class StaffApplicationView(discord.ui.View):
    """Fallback view when Components V2 is unavailable."""

    def __init__(self, submissions_channel_id: Optional[int] = None, google_form_url: Optional[str] = None):
        super().__init__(timeout=None)
        self.submissions_channel_id = submissions_channel_id
        if google_form_url is None:
            google_form_url = load_staff_config().get("google_form_url")
        if google_form_url and str(google_form_url).startswith(("https://", "http://")):
            self.add_item(discord.ui.Button(label="apply 2", style=discord.ButtonStyle.link, url=google_form_url))

    @discord.ui.button(label="overview", style=discord.ButtonStyle.secondary, custom_id="staff_app_overview")
    async def overview_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _handle_staff_overview(interaction)

    @discord.ui.button(label="apply", style=discord.ButtonStyle.primary, custom_id="staff_app_apply")
    async def apply_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _handle_staff_apply(interaction, self.submissions_channel_id)


def _build_legacy_staff_panel_embed(config: dict) -> discord.Embed:
    """Fallback embed builder when Components V2 is unavailable."""
    accent = parse_hex_color(config.get("accent_color"))
    embed = discord.Embed(
        title=config.get("embed_title", _DEFAULT_STAFF_CONFIG["embed_title"]),
        description=config.get("embed_description", _DEFAULT_STAFF_CONFIG["embed_description"]),
        color=accent if accent is not None else discord.Color.light_grey(),
    )
    if config.get("image_url"):
        embed.set_image(url=config["image_url"])
    if config.get("footer"):
        embed.set_footer(text=config["footer"])
    return embed


async def refresh_live_staff_panel():
    """Update the live posted staff application container in place if one exists."""
    config = load_staff_config()
    channel_id = config.get("panel_channel_id")
    message_id = config.get("panel_message_id")
    if not channel_id or not message_id:
        return False, "no live staff application panel is recorded yet. run `/post_apply_message` to post one."

    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            channel = None
    if channel is None or not isinstance(channel, discord.abc.Messageable):
        return False, "the recorded staff application channel is unavailable. run `/post_apply_message` to repost."

    try:
        message = await channel.fetch_message(message_id)
    except discord.NotFound:
        return False, "the recorded staff application message was deleted. run `/post_apply_message` to post a new one."
    except (discord.Forbidden, discord.HTTPException) as error:
        return False, f"couldn't fetch the staff application message ({error})."

    try:
        if COMPONENTS_V2_AVAILABLE:
            view = StaffApplicationPanelView(config=config)
            await message.edit(view=view)
            bot.add_view(view)
        else:
            view = StaffApplicationView(config.get("submissions_channel_id"), config.get("google_form_url"))
            await message.edit(embed=_build_legacy_staff_panel_embed(config), view=view)
            bot.add_view(view)
        return True, f"updated live staff application container in <#{channel_id}>."
    except (discord.Forbidden, discord.HTTPException) as error:
        return False, f"couldn't edit the existing staff application message ({error}). run `/post_apply_message` to repost it."


class StaffPositionSelect(discord.ui.Select):
    """Applicant dropdown to choose which staff position to apply for."""

    def __init__(self, positions: list[dict], submissions_channel_id: int):
        self.submissions_channel_id = submissions_channel_id
        options = []
        for pos in positions[:25]:
            kwargs = {
                "label": _truncate_discord_text(pos["name"], 100, "position"),
                "value": pos["id"],
            }
            if pos.get("description"):
                kwargs["description"] = _truncate_discord_text(pos["description"], 100, "")
            if pos.get("emoji"):
                kwargs["emoji"] = pos["emoji"]
            try:
                options.append(discord.SelectOption(**kwargs))
            except Exception:
                kwargs.pop("emoji", None)
                options.append(discord.SelectOption(**kwargs))

        super().__init__(
            placeholder="select a staff position...",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        config = load_staff_config()
        position = _get_staff_position(config, self.values[0])
        if not position:
            await interaction.response.send_message(
                "that staff position is no longer available.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            DynamicStaffApplicationModal(position, self.submissions_channel_id)
        )


class StaffPositionSelectView(discord.ui.View):
    """Ephemeral view holding the staff position dropdown."""

    def __init__(self, positions: list[dict], submissions_channel_id: int):
        super().__init__(timeout=300)
        self.add_item(StaffPositionSelect(positions, submissions_channel_id))


async def _resolve_staff_submissions_channel(guild, channel_id: int):
    channel = guild.get_channel(channel_id) if guild else None
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            channel = None
    return channel if isinstance(channel, discord.abc.Messageable) else None


class DynamicStaffApplicationModal(discord.ui.Modal):
    """Application form rendered dynamically from any configured staff position."""

    def __init__(self, position: dict, submissions_channel_id: int):
        super().__init__(
            title=_truncate_discord_text(f"staff application: {position['name']}", 45, "staff application")
        )
        self.position = position
        self.submissions_channel_id = submissions_channel_id
        self._fields = []
        self._field_labels = []
        for q in (position.get("questions") or [])[:5]:
            label_text = _truncate_discord_text(q.get("label"), 45, "question")
            try:
                max_length = max(1, min(int(q.get("max_length", 1000) or 1000), 4000))
            except (TypeError, ValueError):
                max_length = 1000
            ti = discord.ui.TextInput(
                label=label_text,
                placeholder=q.get("placeholder", "") or discord.utils.MISSING,
                required=q.get("required", True),
                style=discord.TextStyle.paragraph if q.get("multiline", True) else discord.TextStyle.short,
                max_length=max_length,
            )
            self.add_item(ti)
            self._fields.append(ti)
            self._field_labels.append(label_text)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        approval_channel = await _resolve_staff_submissions_channel(interaction.guild, self.submissions_channel_id)
        if not approval_channel:
            await interaction.followup.send("error: submissions channel not found. please contact an admin.", ephemeral=True)
            return

        color_value = parse_hex_color(self.position.get("color"))
        embed = discord.Embed(
            title=_truncate_discord_text(f"new {self.position['name']} application", 256, "new staff application"),
            color=color_value if color_value is not None else discord.Color.blue(),
        )
        embed.add_field(name="applicant", value=interaction.user.mention, inline=False)
        for label_text, field in zip(self._field_labels, self._fields):
            if field.value:
                safe_value = sanitize_text(field.value)
                embed.add_field(
                    name=label_text,
                    value=_truncate_discord_text(safe_value, 1024, "No response"),
                    inline=False,
                )
        embed.set_footer(text=f"user id: {interaction.user.id}")

        try:
            await approval_channel.send(embed=embed)
            await interaction.followup.send(
                f"your **{self.position['name']}** application has been submitted for review!",
                ephemeral=True,
            )
        except discord.Forbidden:
            await interaction.followup.send("i don't have permission to send messages in the approval channel.", ephemeral=True)
        except Exception as e:
            await interaction.followup.send(f"an error occurred: {e}", ephemeral=True)


class StaffEmbedEditorModal(discord.ui.Modal):
    title = "edit: staff application container"
    embed_title = discord.ui.TextInput(
        label="container title",
        style=discord.TextStyle.short,
        required=True,
        max_length=256,
    )
    embed_description = discord.ui.TextInput(
        label="container description",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )
    accent_color = discord.ui.TextInput(
        label="container accent color (hex, e.g. #2b2d31)",
        style=discord.TextStyle.short,
        required=True,
        max_length=7,
    )
    image_url = discord.ui.TextInput(
        label="banner image url (blank to remove)",
        style=discord.TextStyle.short,
        required=False,
        max_length=1000,
    )
    footer = discord.ui.TextInput(
        label="footer note (blank to remove)",
        style=discord.TextStyle.short,
        required=False,
        max_length=300,
    )

    def __init__(self, editor_view=None):
        super().__init__()
        self.editor_view = editor_view
        config = load_staff_config()
        self.embed_title.default = config.get("embed_title", "")
        self.embed_description.default = config.get("embed_description", "")
        self.accent_color.default = format_hex_color(config.get("accent_color"))
        self.image_url.default = config.get("image_url") or ""
        self.footer.default = config.get("footer") or ""

    async def on_submit(self, interaction: discord.Interaction):
        if await deny_non_owner(interaction, "only the bot owner can edit the staff application container."):
            return

        parsed_color = parse_hex_color(self.accent_color.value)
        if parsed_color is None:
            await interaction.response.send_message(
                "accent color must be a 6-digit hex value like `#2b2d31`.",
                ephemeral=True,
            )
            return

        try:
            cleaned_image = normalize_image_url(self.image_url.value)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return

        await interaction.response.defer(thinking=self.editor_view is None, ephemeral=self.editor_view is None)
        config = load_staff_config()
        config["embed_title"] = self.embed_title.value.strip()
        config["embed_description"] = self.embed_description.value.strip()
        config["accent_color"] = f"#{parsed_color:06x}"
        config["image_url"] = cleaned_image
        config["footer"] = self.footer.value.strip() or None
        save_staff_config(config)

        refreshed, refresh_note = await refresh_live_staff_panel()
        status_note = f"saved! {refresh_note}" if refreshed else f"saved ({refresh_note})"
        if self.editor_view is not None:
            await interaction.edit_original_response(
                embed=_build_staff_panel_editor_embed(status_note=status_note),
                view=self.editor_view,
            )
        else:
            await interaction.followup.send(status_note, ephemeral=True)


class StaffOverviewAndFormModal(discord.ui.Modal, title="edit: overview text & form link"):
    overview_text = discord.ui.TextInput(
        label="overview button text",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )
    google_form_url = discord.ui.TextInput(
        label="apply 2 link url (blank to hide button)",
        style=discord.TextStyle.short,
        required=False,
        max_length=500,
    )

    def __init__(self, editor_view=None):
        super().__init__()
        self.editor_view = editor_view
        config = load_staff_config()
        self.overview_text.default = config.get("overview_text") or _DEFAULT_STAFF_OVERVIEW_TEXT
        self.google_form_url.default = config.get("google_form_url") or ""

    async def on_submit(self, interaction: discord.Interaction):
        if await deny_non_owner(interaction, "only the bot owner can edit the staff application container."):
            return

        try:
            cleaned_url = normalize_image_url(self.google_form_url.value)
        except ValueError:
            await interaction.response.send_message(
                "form url must start with `https://` or `http://` (or leave blank to hide `apply 2`).",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=self.editor_view is None, ephemeral=self.editor_view is None)
        config = load_staff_config()
        config["overview_text"] = self.overview_text.value.strip()
        config["google_form_url"] = cleaned_url
        save_staff_config(config)

        refreshed, refresh_note = await refresh_live_staff_panel()
        status_note = f"overview & form link updated! {refresh_note}" if refreshed else f"saved ({refresh_note})"
        if self.editor_view is not None:
            await interaction.edit_original_response(
                embed=_build_staff_panel_editor_embed(status_note=status_note),
                view=self.editor_view,
            )
        else:
            await interaction.followup.send(status_note, ephemeral=True)


class PositionQuestionsEditorModal(discord.ui.Modal):
    """Edit up to 5 question labels for any configured staff position."""
    q1 = discord.ui.TextInput(label="question 1 label", style=discord.TextStyle.short, required=True, max_length=45)
    q2 = discord.ui.TextInput(label="question 2 label (blank to remove)", style=discord.TextStyle.short, required=False, max_length=45)
    q3 = discord.ui.TextInput(label="question 3 label (blank to remove)", style=discord.TextStyle.short, required=False, max_length=45)
    q4 = discord.ui.TextInput(label="question 4 label (blank to remove)", style=discord.TextStyle.short, required=False, max_length=45)
    q5 = discord.ui.TextInput(label="question 5 label (blank to remove)", style=discord.TextStyle.short, required=False, max_length=45)

    def __init__(self, position_id: str, editor_view=None, manager_view=None):
        config = load_staff_config()
        position = _get_staff_position(config, position_id)
        pos_name = position["name"] if position else position_id
        super().__init__(title=_truncate_discord_text(f"edit questions: {pos_name}", 45, "edit questions"))
        self.position_id = position["id"] if position else position_id
        self.editor_view = editor_view
        self.manager_view = manager_view
        questions = (position or {}).get("questions", [])
        fields = [self.q1, self.q2, self.q3, self.q4, self.q5]
        for i, f in enumerate(fields):
            if i < len(questions):
                f.default = questions[i]["label"]

    async def on_submit(self, interaction: discord.Interaction):
        if await deny_non_owner(interaction, "only the bot owner can manage staff positions."):
            return

        config = load_staff_config()
        position = _get_staff_position(config, self.position_id)
        if not position:
            await interaction.response.send_message("staff position not found.", ephemeral=True)
            return

        existing = position.get("questions", [])
        new_labels = [self.q1.value, self.q2.value, self.q3.value, self.q4.value, self.q5.value]
        updated_questions = []
        for i, raw_label in enumerate(new_labels):
            label = str(raw_label or "").strip()
            if not label:
                continue
            if i < len(existing):
                q = dict(existing[i])
                q["label"] = _truncate_discord_text(label, 45, "question")
            else:
                q = {"label": _truncate_discord_text(label, 45, "question"), "placeholder": "", "multiline": True, "required": True}
            updated_questions.append(q)

        position["questions"] = updated_questions
        save_staff_config(config)
        note = f"updated questions for **{position['name']}** ({len(updated_questions)} question(s))."
        if self.manager_view is not None:
            await _safe_edit_interaction_message(
                interaction,
                embed=_build_staff_positions_manager_embed(status_note=note),
                view=StaffPositionsManagerView(editor_view=self.editor_view),
            )
        elif self.editor_view is not None:
            await _safe_edit_interaction_message(
                interaction,
                embed=_build_staff_panel_editor_embed(status_note=note),
                view=self.editor_view,
            )
        else:
            await _safe_send_interaction_message(interaction, note, ephemeral=True)


class AddStaffPositionModal(discord.ui.Modal, title="add staff position"):
    """Modal to create a new staff position with its own custom questions."""
    pos_name = discord.ui.TextInput(
        label="position name",
        placeholder="e.g. activity monitor, gfx artist",
        style=discord.TextStyle.short,
        required=True,
        max_length=100,
    )
    pos_description = discord.ui.TextInput(
        label="short description (shown in dropdown)",
        placeholder="e.g. keep chat active and host events",
        style=discord.TextStyle.short,
        required=False,
        max_length=100,
    )
    pos_questions = discord.ui.TextInput(
        label="questions (1 per line, max 5)",
        placeholder="discord username?\nhow active are you?\nwhy do you want this role?\nadditional notes? (optional)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1000,
    )
    pos_emoji = discord.ui.TextInput(
        label="emoji (optional)",
        placeholder="e.g. ⭐",
        style=discord.TextStyle.short,
        required=False,
        max_length=32,
    )
    pos_color = discord.ui.TextInput(
        label="submission embed hex color (optional)",
        placeholder="#5865f2",
        style=discord.TextStyle.short,
        required=False,
        max_length=7,
    )

    def __init__(self, editor_view=None, manager_view=None):
        super().__init__()
        self.editor_view = editor_view
        self.manager_view = manager_view

    async def on_submit(self, interaction: discord.Interaction):
        if await deny_non_owner(interaction, "only the bot owner can manage staff positions."):
            return

        name = self.pos_name.value.strip()
        if not name:
            await interaction.response.send_message("position name cannot be empty.", ephemeral=True)
            return

        try:
            questions = parse_questions_lines(self.pos_questions.value)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return

        color_str = "#5865f2"
        if self.pos_color.value.strip():
            parsed_color = parse_hex_color(self.pos_color.value)
            if parsed_color is None:
                await interaction.response.send_message("hex color must be 6 digits like `#5865f2`.", ephemeral=True)
                return
            color_str = f"#{parsed_color:06x}"

        config = load_staff_config()
        if _get_staff_position(config, name):
            await interaction.response.send_message(f"a position named `{name}` already exists.", ephemeral=True)
            return

        existing_ids = [p["id"] for p in config.get("positions", [])]
        new_pos = {
            "id": slugify_position_id(name, existing_ids),
            "name": _truncate_discord_text(name, 100, "position"),
            "description": _truncate_discord_text(self.pos_description.value, 100, "") if self.pos_description.value.strip() else "",
            "emoji": self.pos_emoji.value.strip() or None,
            "color": color_str,
            "questions": questions,
        }
        config["positions"].append(new_pos)
        save_staff_config(config)
        note = f"added position **{new_pos['name']}** with **{len(questions)}** question(s)."

        if self.manager_view is not None:
            await _safe_edit_interaction_message(
                interaction,
                embed=_build_staff_positions_manager_embed(status_note=note),
                view=StaffPositionsManagerView(editor_view=self.editor_view),
            )
        elif self.editor_view is not None:
            await _safe_edit_interaction_message(
                interaction,
                embed=_build_staff_panel_editor_embed(status_note=note),
                view=self.editor_view,
            )
        else:
            await _safe_send_interaction_message(interaction, note, ephemeral=True)


class EditStaffPositionDetailsModal(discord.ui.Modal):
    """Edit a staff position's name, description, emoji, and embed color."""
    pos_name = discord.ui.TextInput(label="position name", style=discord.TextStyle.short, required=True, max_length=100)
    pos_description = discord.ui.TextInput(label="short description (optional)", style=discord.TextStyle.short, required=False, max_length=100)
    pos_emoji = discord.ui.TextInput(label="emoji (blank to remove)", style=discord.TextStyle.short, required=False, max_length=32)
    pos_color = discord.ui.TextInput(label="submission embed hex color", style=discord.TextStyle.short, required=True, max_length=7)

    def __init__(self, position_id: str, editor_view=None, manager_view=None):
        config = load_staff_config()
        position = _get_staff_position(config, position_id)
        pos_name = position["name"] if position else position_id
        super().__init__(title=_truncate_discord_text(f"edit position: {pos_name}", 45, "edit position"))
        self.position_id = position["id"] if position else position_id
        self.editor_view = editor_view
        self.manager_view = manager_view
        if position:
            self.pos_name.default = position.get("name", "")
            self.pos_description.default = position.get("description", "")
            self.pos_emoji.default = position.get("emoji") or ""
            self.pos_color.default = format_hex_color(position.get("color"), "#5865f2")

    async def on_submit(self, interaction: discord.Interaction):
        if await deny_non_owner(interaction, "only the bot owner can manage staff positions."):
            return

        parsed_color = parse_hex_color(self.pos_color.value)
        if parsed_color is None:
            await interaction.response.send_message("hex color must be 6 digits like `#5865f2`.", ephemeral=True)
            return

        config = load_staff_config()
        position = _get_staff_position(config, self.position_id)
        if not position:
            await interaction.response.send_message("staff position not found.", ephemeral=True)
            return

        position["name"] = _truncate_discord_text(self.pos_name.value, 100, position["name"])
        position["description"] = _truncate_discord_text(self.pos_description.value, 100, "") if self.pos_description.value.strip() else ""
        position["emoji"] = self.pos_emoji.value.strip() or None
        position["color"] = f"#{parsed_color:06x}"
        save_staff_config(config)
        note = f"updated details for **{position['name']}**."

        if self.manager_view is not None:
            await _safe_edit_interaction_message(
                interaction,
                embed=_build_staff_positions_manager_embed(status_note=note),
                view=StaffPositionsManagerView(editor_view=self.editor_view),
            )
        else:
            await _safe_send_interaction_message(interaction, note, ephemeral=True)


def _build_staff_positions_manager_embed(status_note: Optional[str] = None) -> discord.Embed:
    """Render an overview of all configured staff positions and their questions."""
    config = load_staff_config()
    positions = config.get("positions", [])
    embed = discord.Embed(
        title="staff positions & questions manager",
        description=status_note or "add new staff positions or pick an existing position below to edit its details or questions.",
        color=discord.Color.dark_gray(),
    )
    for pos in positions[:25]:
        q_lines = "\n".join(
            f"{idx}. {q['label']}" + (" *(optional)*" if not q.get("required", True) else "")
            for idx, q in enumerate(pos.get("questions", []), start=1)
        ) or "no questions"
        prefix = f"{pos['emoji']} " if pos.get("emoji") else ""
        desc_line = f"*{pos['description']}*\n" if pos.get("description") else ""
        embed.add_field(
            name=f"{prefix}{pos['name']} (`{pos['id']}`)",
            value=_truncate_discord_text(f"{desc_line}{q_lines}", 1024, "none"),
            inline=False,
        )
    return embed


def _interaction_age_seconds(interaction: discord.Interaction) -> Optional[float]:
    """Return elapsed seconds since Discord created this interaction, if known."""
    created_at = getattr(interaction, "created_at", None)
    if created_at is None:
        return None
    return (discord.utils.utcnow() - created_at).total_seconds()


async def _safe_send_modal(
    interaction: discord.Interaction,
    modal: discord.ui.Modal,
    *,
    fallback_command: str = "/edit_staff_application",
):
    """Send a modal and log/explain 40060 or 10062 failures with interaction timing."""
    try:
        await interaction.response.send_modal(modal)
    except discord.HTTPException as error:
        age_seconds = _interaction_age_seconds(interaction)
        age_str = f"{age_seconds:.2f}" if age_seconds is not None else "unknown"
        logging.error(
            "send_modal(%s) failed for interaction %s (custom_id=%s, code=%s, age_s=%s, is_done=%s)",
            type(modal).__name__,
            getattr(interaction, "id", None),
            getattr(interaction, "custom_id", None),
            error.code,
            age_str,
            interaction.response.is_done(),
        )
        if error.code == 40060:
            try:
                await interaction.followup.send(
                    f"couldn't open `{modal.title}` because Discord said this button click was already acknowledged (`40060`). "
                    f"try running `{fallback_command}` directly (and make sure no older copy of the bot is still online).",
                    ephemeral=True,
                )
            except discord.HTTPException:
                pass
            return
        raise


async def _safe_edit_interaction_message(interaction: discord.Interaction, **kwargs):
    """Edit a component interaction's message, recovering via webhook if already acknowledged."""
    try:
        await interaction.response.edit_message(**kwargs)
    except discord.HTTPException as error:
        if error.code == 10062:
            age_seconds = _interaction_age_seconds(interaction)
            logging.error(
                "Interaction %s expired before edit_message (code 10062, age_s=%s)",
                getattr(interaction, "id", None),
                f"{age_seconds:.2f}" if age_seconds is not None else "unknown",
            )
            raise
        if error.code != 40060:
            raise
        logging.warning(
            "Interaction %s was already acknowledged before edit_message; falling back to edit_original_response",
            interaction.id,
        )
        await interaction.edit_original_response(**kwargs)


class StaffPositionManageSelect(discord.ui.Select):
    """Dropdown inside StaffPositionsManagerView to choose a position to edit/delete."""

    def __init__(self, positions: list[dict]):
        options = [
            discord.SelectOption(
                label=_truncate_discord_text(pos["name"], 100, "position"),
                value=pos["id"],
                description=_truncate_discord_text(f"{len(pos.get('questions', []))} question(s)", 100, ""),
            )
            for pos in positions[:25]
        ]
        super().__init__(
            placeholder="select a position to edit or remove...",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        if not _claim_staff_interaction(interaction):
            return
        view = self.view
        editor_view = getattr(view, "editor_view", None)
        pos_id = self.values[0]
        config = load_staff_config()
        position = _get_staff_position(config, pos_id)
        if not position:
            await interaction.response.send_message("position not found.", ephemeral=True)
            return
        await _safe_edit_interaction_message(
            interaction,
            embed=_build_staff_positions_manager_embed(status_note=f"managing **{position['name']}** (`{position['id']}`)"),
            view=StaffPositionActionView(position["id"], editor_view=editor_view),
        )


class StaffPositionActionView(discord.ui.View):
    """Per-position action buttons (edit questions, edit details, delete, back)."""

    def __init__(self, position_id: str, editor_view=None):
        super().__init__(timeout=600)
        self.position_id = position_id
        self.editor_view = editor_view

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_bot_owner(interaction.user):
            await interaction.response.send_message("only the bot owner can manage staff positions.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="edit questions", style=discord.ButtonStyle.primary)
    async def edit_questions(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _claim_staff_interaction(interaction):
            return
        await _safe_send_modal(
            interaction,
            PositionQuestionsEditorModal(self.position_id, editor_view=self.editor_view, manager_view=self),
            fallback_command="/edit_position_questions",
        )

    @discord.ui.button(label="edit details", style=discord.ButtonStyle.secondary)
    async def edit_details(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _claim_staff_interaction(interaction):
            return
        await _safe_send_modal(
            interaction,
            EditStaffPositionDetailsModal(self.position_id, editor_view=self.editor_view, manager_view=self),
            fallback_command="/edit_staff_application",
        )

    @discord.ui.button(label="delete position", style=discord.ButtonStyle.danger)
    async def delete_position(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _claim_staff_interaction(interaction):
            return
        config = load_staff_config()
        positions = config.get("positions", [])
        if len(positions) <= 1:
            await _safe_edit_interaction_message(
                interaction,
                embed=_build_staff_positions_manager_embed(status_note="cannot delete the last remaining staff position."),
                view=self,
            )
            return
        target = _get_staff_position(config, self.position_id)
        if not target:
            await _safe_edit_interaction_message(
                interaction,
                embed=_build_staff_positions_manager_embed(status_note="position was already removed."),
                view=StaffPositionsManagerView(editor_view=self.editor_view),
            )
            return
        config["positions"] = [p for p in positions if p["id"] != target["id"]]
        save_staff_config(config)
        await _safe_edit_interaction_message(
            interaction,
            embed=_build_staff_positions_manager_embed(status_note=f"deleted position **{target['name']}**."),
            view=StaffPositionsManagerView(editor_view=self.editor_view),
        )

    @discord.ui.button(label="back", style=discord.ButtonStyle.secondary)
    async def go_back(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _safe_edit_interaction_message(
            interaction,
            embed=_build_staff_positions_manager_embed(),
            view=StaffPositionsManagerView(editor_view=self.editor_view),
        )


class StaffPositionsManagerView(discord.ui.View):
    """Interactive owner view to add, inspect, edit, and remove staff positions."""

    def __init__(self, editor_view=None):
        super().__init__(timeout=600)
        self.editor_view = editor_view
        positions = load_staff_config().get("positions", [])
        if positions:
            self.add_item(StaffPositionManageSelect(positions))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_bot_owner(interaction.user):
            await interaction.response.send_message("only the bot owner can manage staff positions.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="add position", style=discord.ButtonStyle.success, row=1)
    async def add_position(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _claim_staff_interaction(interaction):
            return
        await _safe_send_modal(
            interaction,
            AddStaffPositionModal(editor_view=self.editor_view, manager_view=self),
            fallback_command="/add_staff_position",
        )

    @discord.ui.button(label="back to container editor", style=discord.ButtonStyle.secondary, row=1)
    async def back_to_editor(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _claim_staff_interaction(interaction):
            return
        await _safe_edit_interaction_message(
            interaction,
            embed=_build_staff_panel_editor_embed(),
            view=self.editor_view or StaffPanelEditorView(),
        )


def _build_staff_panel_editor_embed(status_note: Optional[str] = None) -> discord.Embed:
    """Render an overview of the editable staff application container settings."""
    config = load_staff_config()
    positions = config.get("positions", [])
    accent = parse_hex_color(config.get("accent_color"))
    embed = discord.Embed(
        title="staff application container editor",
        description=status_note or "edit the staff application container's text, accent color, image, footer, overview popup, form link, or positions below. changes apply live.",
        color=accent if accent is not None else discord.Color.dark_gray(),
    )
    embed.add_field(name="title", value=_truncate_discord_text(config.get("embed_title"), 256, "none"), inline=True)
    embed.add_field(name="accent color", value=f"`{format_hex_color(config.get('accent_color'))}`", inline=True)
    embed.add_field(name="apply 2 url", value=_truncate_discord_text(config.get("google_form_url"), 200, "hidden"), inline=True)
    embed.add_field(name="description", value=_truncate_discord_text(config.get("embed_description"), 512, "none"), inline=False)
    embed.add_field(name="footer", value=_truncate_discord_text(config.get("footer"), 256, "none"), inline=True)
    sub_id = config.get("submissions_channel_id")
    embed.add_field(name="submissions channel", value=f"<#{sub_id}>" if sub_id else "not set", inline=True)
    pos_names = ", ".join(pos["name"] for pos in positions) if positions else "none"
    embed.add_field(name=f"positions ({len(positions)})", value=_truncate_discord_text(pos_names, 256, "none"), inline=True)
    embed.add_field(name="banner image", value=config.get("image_url") or "none", inline=False)

    panel_ch = config.get("panel_channel_id")
    panel_msg = config.get("panel_message_id")
    live_value = f"<#{panel_ch}> (`{panel_msg}`)" if panel_ch and panel_msg else "not posted yet — run `/post_apply_message`"
    embed.add_field(name="live panel message", value=live_value, inline=False)
    return embed


class StaffPanelEditorView(discord.ui.View):
    """Owner-only interactive editor for the staff application container."""

    def __init__(self):
        super().__init__(timeout=600)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_bot_owner(interaction.user):
            await interaction.response.send_message(
                "only the bot owner can edit the staff application container.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="edit text & style", style=discord.ButtonStyle.primary, row=0)
    async def edit_container(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _claim_staff_interaction(interaction):
            return
        await _safe_send_modal(
            interaction,
            StaffEmbedEditorModal(editor_view=self),
            fallback_command="/edit_staff_application",
        )

    @discord.ui.button(label="edit overview & form", style=discord.ButtonStyle.secondary, row=0)
    async def edit_overview_and_form(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _claim_staff_interaction(interaction):
            return
        await _safe_send_modal(
            interaction,
            StaffOverviewAndFormModal(editor_view=self),
            fallback_command="/edit_staff_application",
        )

    @discord.ui.button(label="manage positions", style=discord.ButtonStyle.secondary, row=0)
    async def manage_positions(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not _claim_staff_interaction(interaction):
            return
        await _safe_edit_interaction_message(
            interaction,
            embed=_build_staff_positions_manager_embed(),
            view=StaffPositionsManagerView(editor_view=self),
        )

    @discord.ui.button(label="refresh live panel", style=discord.ButtonStyle.secondary, row=1)
    async def refresh_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        refreshed, refresh_note = await refresh_live_staff_panel()
        prefix = "refreshed!" if refreshed else "refresh skipped:"
        await interaction.edit_original_response(
            embed=_build_staff_panel_editor_embed(status_note=f"{prefix} {refresh_note}"),
            view=self,
        )

    @discord.ui.button(label="reset defaults", style=discord.ButtonStyle.danger, row=1)
    async def reset_defaults(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        current = load_staff_config()
        reset_cfg = dict(_DEFAULT_STAFF_CONFIG)
        reset_cfg["submissions_channel_id"] = current.get("submissions_channel_id")
        reset_cfg["panel_channel_id"] = current.get("panel_channel_id")
        reset_cfg["panel_message_id"] = current.get("panel_message_id")
        save_staff_config(reset_cfg)
        refreshed, refresh_note = await refresh_live_staff_panel()
        note = f"reset to defaults. {refresh_note}" if refreshed else f"reset to defaults ({refresh_note})"
        await interaction.edit_original_response(
            embed=_build_staff_panel_editor_embed(status_note=note),
            view=self,
        )


@bot.tree.command(name="post_apply_message", description="posts the staff application container in a channel you choose.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    channel="channel to post the staff application container in (defaults to this channel)",
    submissions_channel="channel where submitted applications are sent (optional if already set)",
)
async def post_apply_message(
    interaction: discord.Interaction,
    channel: Optional[discord.TextChannel] = None,
    submissions_channel: Optional[discord.TextChannel] = None,
):
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the owner can use this command.", ephemeral=True)
        return

    target_channel = channel or interaction.channel
    if not isinstance(target_channel, discord.TextChannel):
        await interaction.response.send_message("please select a text channel.", ephemeral=True)
        return

    config = load_staff_config()
    submissions_id = submissions_channel.id if submissions_channel else config.get("submissions_channel_id")
    if not submissions_id:
        await interaction.response.send_message(
            "please specify `submissions_channel` the first time you post the staff application panel.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    try:
        old_channel_id = config.get("panel_channel_id")
        old_message_id = config.get("panel_message_id")
        if old_channel_id and old_message_id:
            old_channel = bot.get_channel(old_channel_id)
            if old_channel is not None:
                try:
                    old_message = await old_channel.fetch_message(old_message_id)
                    await old_message.delete()
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    pass

        async for message in target_channel.history(limit=50):
            if message.author != bot.user:
                continue
            has_apply_btn = bool(
                {"staff_app_apply", "bot1_staff_app_apply_v2"} & extract_component_custom_ids(message.components)
            )
            is_legacy_embed = bool(message.embeds and message.embeds[0].title == config.get("embed_title"))
            if has_apply_btn or is_legacy_embed:
                try:
                    await message.delete()
                except (discord.Forbidden, discord.NotFound):
                    pass

        config["submissions_channel_id"] = submissions_id
        if COMPONENTS_V2_AVAILABLE:
            view = StaffApplicationPanelView(config=config, submissions_channel_id=submissions_id)
            sent_message = await target_channel.send(view=view)
        else:
            view = StaffApplicationView(submissions_id, config.get("google_form_url"))
            sent_message = await target_channel.send(
                embed=_build_legacy_staff_panel_embed(config),
                view=view,
            )

        bot.add_view(view)
        config["panel_channel_id"] = target_channel.id
        config["panel_message_id"] = sent_message.id
        save_staff_config(config)
        await interaction.followup.send(
            f"staff application container posted in {target_channel.mention}. submissions will go to <#{submissions_id}>.",
            ephemeral=True,
        )
    except discord.Forbidden:
        await interaction.followup.send("i don't have permission to send or manage messages in that channel.", ephemeral=True)
    except Exception as e:
        await interaction.followup.send(f"an error occurred: {e}", ephemeral=True)


@bot.tree.command(name="edit_staff_application", description="(owner only) edit the staff application container or questions.")
@app_commands.default_permissions(administrator=True)
@app_commands.choices(section=[
    app_commands.Choice(name="interactive editor", value="editor"),
    app_commands.Choice(name="manage positions & questions", value="positions"),
    app_commands.Choice(name="container (title, description, color, image, footer)", value="container"),
    app_commands.Choice(name="overview popup & form link", value="overview_form"),
    app_commands.Choice(name="moderator questions", value="moderator"),
    app_commands.Choice(name="resource creator questions", value="resource"),
])
async def edit_staff_application(interaction: discord.Interaction, section: Optional[str] = None):
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the owner can use this command.", ephemeral=True)
        return

    if not section or section == "editor":
        await _safe_send_interaction_message(
            interaction,
            embed=_build_staff_panel_editor_embed(),
            view=StaffPanelEditorView(),
            ephemeral=True,
        )
    elif section == "positions":
        await _safe_send_interaction_message(
            interaction,
            embed=_build_staff_positions_manager_embed(),
            view=StaffPositionsManagerView(),
            ephemeral=True,
        )
    elif section in ("container", "embed"):
        await interaction.response.send_modal(StaffEmbedEditorModal())
    elif section == "overview_form":
        await interaction.response.send_modal(StaffOverviewAndFormModal())
    elif section == "moderator":
        await interaction.response.send_modal(PositionQuestionsEditorModal("moderator"))
    elif section == "resource":
        await interaction.response.send_modal(PositionQuestionsEditorModal("resource_creator"))


async def _staff_position_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    positions = load_staff_config().get("positions", [])
    needle = current.lower()
    return [
        app_commands.Choice(name=pos["name"], value=pos["id"])
        for pos in positions
        if needle in pos["name"].lower() or needle in pos["id"].lower()
    ][:25]


@bot.tree.command(name="add_staff_position", description="(owner only) add a new staff position with its own questions.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    name="position name (leave all blank to open the interactive form)",
    question_1="first question label",
    question_2="second question label",
    question_3="third question label",
    question_4="fourth question label",
    question_5="fifth question label",
    description="short description shown in the position dropdown",
    emoji="optional emoji for the dropdown",
    color="optional hex color for submitted applications (e.g. #5865f2)",
)
async def add_staff_position(
    interaction: discord.Interaction,
    name: Optional[str] = None,
    question_1: Optional[str] = None,
    question_2: Optional[str] = None,
    question_3: Optional[str] = None,
    question_4: Optional[str] = None,
    question_5: Optional[str] = None,
    description: Optional[str] = None,
    emoji: Optional[str] = None,
    color: Optional[str] = None,
):
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the owner can use this command.", ephemeral=True)
        return

    if not name:
        await interaction.response.send_modal(AddStaffPositionModal())
        return

    raw_questions = [q.strip() for q in (question_1, question_2, question_3, question_4, question_5) if q and q.strip()]
    if not raw_questions:
        await interaction.response.send_message(
            "provide at least `question_1` or run `/add_staff_position` with no arguments to open the form.",
            ephemeral=True,
        )
        return

    try:
        questions = parse_questions_lines("\n".join(raw_questions))
    except ValueError as error:
        await interaction.response.send_message(str(error), ephemeral=True)
        return

    color_str = "#5865f2"
    if color:
        parsed_color = parse_hex_color(color)
        if parsed_color is None:
            await interaction.response.send_message("color must be a 6-digit hex value like `#5865f2`.", ephemeral=True)
            return
        color_str = f"#{parsed_color:06x}"

    config = load_staff_config()
    if _get_staff_position(config, name):
        await interaction.response.send_message(f"a position named `{name}` already exists.", ephemeral=True)
        return

    existing_ids = [p["id"] for p in config.get("positions", [])]
    new_pos = {
        "id": slugify_position_id(name, existing_ids),
        "name": _truncate_discord_text(name, 100, "position"),
        "description": _truncate_discord_text(description, 100, "") if description else "",
        "emoji": emoji.strip() if emoji else None,
        "color": color_str,
        "questions": questions,
    }
    config["positions"].append(new_pos)
    save_staff_config(config)
    await interaction.response.send_message(
        f"added staff position **{new_pos['name']}** with **{len(questions)}** question(s).",
        ephemeral=True,
    )


@bot.tree.command(name="edit_staff_position", description="(owner only) edit questions or details for a staff position.")
@app_commands.default_permissions(administrator=True)
@app_commands.autocomplete(position=_staff_position_autocomplete)
@app_commands.choices(mode=[
    app_commands.Choice(name="edit questions", value="questions"),
    app_commands.Choice(name="edit details (name, description, emoji, color)", value="details"),
])
async def edit_staff_position(
    interaction: discord.Interaction,
    position: str,
    mode: str = "questions",
):
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the owner can use this command.", ephemeral=True)
        return

    config = load_staff_config()
    target = _get_staff_position(config, position)
    if not target:
        await interaction.response.send_message(f"staff position `{position}` not found.", ephemeral=True)
        return

    if mode == "details":
        await interaction.response.send_modal(EditStaffPositionDetailsModal(target["id"]))
    else:
        await interaction.response.send_modal(PositionQuestionsEditorModal(target["id"]))


@bot.tree.command(name="list_staff_positions", description="(owner only) list all configured staff positions and their questions.")
@app_commands.default_permissions(administrator=True)
async def list_staff_positions(interaction: discord.Interaction):
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the owner can use this command.", ephemeral=True)
        return

    await interaction.response.send_message(
        embed=_build_staff_positions_manager_embed(),
        view=StaffPositionsManagerView(),
        ephemeral=True,
    )


@bot.tree.command(name="delete_staff_position", description="(owner only) remove a staff application position.")
@app_commands.default_permissions(administrator=True)
@app_commands.autocomplete(position=_staff_position_autocomplete)
async def delete_staff_position(interaction: discord.Interaction, position: str):
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the owner can use this command.", ephemeral=True)
        return

    config = load_staff_config()
    positions = config.get("positions", [])
    target = _get_staff_position(config, position)
    if not target:
        await interaction.response.send_message(f"staff position `{position}` not found.", ephemeral=True)
        return
    if len(positions) <= 1:
        await interaction.response.send_message("cannot delete the last remaining staff position.", ephemeral=True)
        return

    config["positions"] = [p for p in positions if p["id"] != target["id"]]
    save_staff_config(config)
    await interaction.response.send_message(
        f"deleted staff position **{target['name']}**.",
        ephemeral=True,
    )



@bot.tree.command(name="feedback", description="submit server feedback")
async def feedback(interaction: discord.Interaction):
    """Opens the feedback modal."""
    await interaction.response.send_modal(FeedbackModal())


@bot.tree.command(name="suggest", description="submit an anonymous suggestion")
async def suggest(interaction: discord.Interaction):
    """Open the anonymous suggestion form."""
    await interaction.response.send_modal(AnonymousSuggestionModal())


@bot.tree.command(name="partner", description="apply for a partnership")
async def partner(interaction: discord.Interaction):
    """Opens the partner modal."""
    await interaction.response.send_modal(PartnerForm())

@bot.tree.command(name="starmail", description="submit a modmail message to the team")
async def starmail(interaction: discord.Interaction):
    """Opens the starmail category selection."""
    try:
        embed = discord.Embed(
            title="star mail",
            description="select a category for your message:",
            color=discord.Color.dark_gray()
        )
        view = StarMailCategoryView()
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
    except Exception as e:
        print(f"Error opening starmail panel: {e}")
        import traceback
        traceback.print_exc()
        if not interaction.response.is_done():
            await interaction.response.send_message("An error occurred while opening starmail.", ephemeral=True)

@bot.tree.command(name="set-modmail-channel", description="Set the channel for modmail submissions")
async def set_modmail_channel(interaction: discord.Interaction, channel: discord.TextChannel):
    """Sets the modmail channel."""
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    if (
        not is_trusted_guild(interaction.guild, bot, (TICKET_CATEGORY_ID,))
        or channel.guild.id != interaction.guild.id
    ):
        await interaction.response.send_message(
            "the modmail destination must be in the trusted home server.", ephemeral=True,
        )
        return
    
    try:
        bot_member = interaction.guild.me if interaction.guild else None
        if bot_member:
            permissions = channel.permissions_for(bot_member)
            if not permissions.send_messages or not permissions.embed_links:
                await interaction.response.send_message(
                    "I need Send Messages and Embed Links permissions in that channel.",
                    ephemeral=True
                )
                return

        os.environ["MODMAIL_CHANNEL_ID"] = str(channel.id)
        await interaction.response.send_message(
            f" Modmail channel set to {channel.mention}. Make sure MODMAIL_CHANNEL_ID is also updated in your hosting environment before the next restart.",
            ephemeral=True
        )
    except Exception as e:
        await interaction.response.send_message(f"Error: {e}", ephemeral=True)


class ServerGuideEmbedModal(discord.ui.Modal, title='Design Server Guide Embed'):
    """Modal for creating or editing a server guide embed."""
    
    guide_name = discord.ui.TextInput(
        label='Guide Name (unique identifier)',
        placeholder='e.g., welcome-guide',
        required=True,
        max_length=50
    )
    
    embed_title = discord.ui.TextInput(
        label='Embed Title',
        placeholder='Server Guide',
        required=False,
        max_length=256
    )
    
    embed_description = discord.ui.TextInput(
        label='Embed Description',
        style=discord.TextStyle.paragraph,
        placeholder='Welcome to our server! Use the buttons below...',
        required=False,
        max_length=4000
    )
    
    embed_color = discord.ui.TextInput(
        label='Embed Color (hex code)',
        placeholder='#2b2d31',
        required=False,
        max_length=7,
        default='#2b2d31'
    )
    
    embed_footer = discord.ui.TextInput(
        label='Embed Footer',
        placeholder='Click buttons for more info',
        required=False,
        max_length=2048
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        if await deny_non_owner(interaction, "only the bot owner can manage server guides."):
            return

        guide_name = self.guide_name.value.strip()
        
        existing_guide = database.get_server_guide_by_name(guide_name)
        
        color = self.embed_color.value.strip() if self.embed_color.value else '#2b2d31'
        if not color.startswith('#'):
            color = f'#{color}'
        
        if existing_guide:
            database.update_server_guide(
                existing_guide['id'],
                embed_title=self.embed_title.value or None,
                embed_description=self.embed_description.value or None,
                embed_color=color,
                embed_footer=self.embed_footer.value or None
            )
            await interaction.response.send_message(
                f" Server guide **{guide_name}** has been updated!",
                ephemeral=True
            )
        else:
            guide_id = database.create_server_guide(
                name=guide_name,
                embed_title=self.embed_title.value or None,
                embed_description=self.embed_description.value or None,
                embed_color=color,
                embed_footer=self.embed_footer.value or None
            )
            if guide_id:
                await interaction.response.send_message(
                    f" Server guide **{guide_name}** created! Use `/add-guide-button` or `/add-guide-dropdown` to add components.",
                    ephemeral=True
                )
            else:
                await interaction.response.send_message(
                    " Failed to create server guide. Please try again.",
                    ephemeral=True
                )

class ComponentResponseModal(discord.ui.Modal, title='Configure Component Response'):
    """Modal for configuring what happens when a button/dropdown is clicked."""
    
    response_content = discord.ui.TextInput(
        label='Response Message (optional)',
        style=discord.TextStyle.paragraph,
        placeholder='Text to show when clicked...',
        required=False,
        max_length=2000
    )
    
    response_embed_title = discord.ui.TextInput(
        label='Response Embed Title (optional)',
        placeholder='Information',
        required=False,
        max_length=256
    )
    
    response_embed_description = discord.ui.TextInput(
        label='Response Embed Description (optional)',
        style=discord.TextStyle.paragraph,
        placeholder='Detailed information here...',
        required=False,
        max_length=4000
    )
    
    response_embed_color = discord.ui.TextInput(
        label='Response Embed Color (hex, optional)',
        placeholder='#2b2d31',
        required=False,
        max_length=7
    )
    
    def __init__(self, component_id):
        super().__init__()
        self.component_id = component_id
    
    async def on_submit(self, interaction: discord.Interaction):
        if await deny_non_owner(interaction, "only the bot owner can manage server guides."):
            return

        color = self.response_embed_color.value.strip() if self.response_embed_color.value else None
        if color and not color.startswith('#'):
            color = f'#{color}'
        
        existing_response = database.get_component_response(self.component_id)
        
        if existing_response:
            database.update_component_response(
                self.component_id,
                content=self.response_content.value or None,
                embed_title=self.response_embed_title.value or None,
                embed_description=self.response_embed_description.value or None,
                embed_color=color
            )
            await interaction.response.send_message(
                " Component response updated!",
                ephemeral=True
            )
        else:
            response_id = database.add_component_response(
                self.component_id,
                response_type='message',
                content=self.response_content.value or None,
                embed_title=self.response_embed_title.value or None,
                embed_description=self.response_embed_description.value or None,
                embed_color=color,
                is_ephemeral=True
            )
            if response_id:
                await interaction.response.send_message(
                    " Component response configured!",
                    ephemeral=True
                )
            else:
                await interaction.response.send_message(
                    " Failed to configure response. Please try again.",
                    ephemeral=True
                )

class ServerGuideView(discord.ui.View):
    """Dynamic view for server guide with buttons and dropdowns."""
    
    def __init__(self, guide_id):
        super().__init__(timeout=None)
        self.guide_id = guide_id
        
        components = database.get_guide_components(guide_id)
        
        buttons = [c for c in components if c['component_type'] == 'button']
        dropdown_options = [c for c in components if c['component_type'] == 'dropdown']
        
        for button in buttons[:25]:
            style_map = {
                'primary': discord.ButtonStyle.primary,
                'secondary': discord.ButtonStyle.secondary,
                'success': discord.ButtonStyle.success,
                'danger': discord.ButtonStyle.danger,
                'blurple': discord.ButtonStyle.primary,
                'gray': discord.ButtonStyle.secondary,
                'grey': discord.ButtonStyle.secondary,
                'green': discord.ButtonStyle.success,
                'red': discord.ButtonStyle.danger
            }
            style = style_map.get(button['style'], discord.ButtonStyle.secondary)
            
            btn = discord.ui.Button(
                label=button['label'],
                custom_id=button['custom_id'],
                style=style,
                emoji=button['emoji'] if button['emoji'] else None
            )
            btn.callback = self.button_callback
            self.add_item(btn)
        
        if dropdown_options:
            select_options = []
            for option in dropdown_options[:25]:
                select_options.append(
                    discord.SelectOption(
                        label=option['label'],
                        value=option['custom_id'],
                        emoji=option['emoji'] if option['emoji'] else None
                    )
                )
            
            select = discord.ui.Select(
                placeholder='Select an option...',
                options=select_options,
                custom_id=f'guide_dropdown_{guide_id}'
            )
            select.callback = self.dropdown_callback
            self.add_item(select)
    
    async def button_callback(self, interaction: discord.Interaction):
        """Handle button clicks."""
        custom_id = interaction.data['custom_id']
        component = database.get_component_by_custom_id(custom_id)
        
        if not component:
            await interaction.response.send_message(
                "Component not found.",
                ephemeral=True
            )
            return
        
        response = database.get_component_response(component['id'])
        
        if not response:
            await interaction.response.send_message(
                "No response configured for this button.",
                ephemeral=True
            )
            return
        
        content = response['content'] if response['content'] else None
        embed = None
        
        if response['embed_title'] or response['embed_description']:
            color = discord.Color.from_str(response['embed_color']) if response['embed_color'] else discord.Color.dark_gray()
            embed = discord.Embed(
                title=response['embed_title'],
                description=response['embed_description'],
                color=color
            )
        
        await interaction.response.send_message(
            content=content,
            embed=embed,
            ephemeral=bool(response['is_ephemeral'])
        )
    
    async def dropdown_callback(self, interaction: discord.Interaction):
        """Handle dropdown selections."""
        selected_value = interaction.data['values'][0]
        component = database.get_component_by_custom_id(selected_value)
        
        if not component:
            await interaction.response.send_message(
                "Component not found.",
                ephemeral=True
            )
            return
        
        response = database.get_component_response(component['id'])
        
        if not response:
            await interaction.response.send_message(
                "No response configured for this option.",
                ephemeral=True
            )
            return
        
        content = response['content'] if response['content'] else None
        embed = None
        
        if response['embed_title'] or response['embed_description']:
            color = discord.Color.from_str(response['embed_color']) if response['embed_color'] else discord.Color.dark_gray()
            embed = discord.Embed(
                title=response['embed_title'],
                description=response['embed_description'],
                color=color
            )
        
        await interaction.response.send_message(
            content=content,
            embed=embed,
            ephemeral=bool(response['is_ephemeral'])
        )

@bot.tree.command(name="create-guide", description="Create or edit a server guide embed")
@app_commands.check(bot_owner_app_check)
async def create_guide(interaction: discord.Interaction):
    """Opens modal to create or edit a server guide."""
    await interaction.response.send_modal(ServerGuideEmbedModal())

@bot.tree.command(name="add-guide-button", description="Add a button to a server guide")
@app_commands.check(bot_owner_app_check)
async def add_guide_button(
    interaction: discord.Interaction,
    guide_name: str,
    label: str,
    button_id: str,
    style: str = 'secondary',
    emoji: str = None
):
    """Add a button to a server guide."""
    guide = database.get_server_guide_by_name(guide_name)
    
    if not guide:
        await interaction.response.send_message(
            f" Server guide **{guide_name}** not found. Create it first with `/create-guide`.",
            ephemeral=True
        )
        return
    
    valid_styles = ['primary', 'secondary', 'success', 'danger', 'blurple', 'gray', 'grey', 'green', 'red']
    if style not in valid_styles:
        await interaction.response.send_message(
            f" Invalid style. Valid styles: {', '.join(valid_styles)}",
            ephemeral=True
        )
        return
    
    custom_id = f"guide_{guide['id']}_btn_{button_id}"
    
    component_id = database.add_guide_component(
        guide['id'],
        component_type='button',
        label=label,
        custom_id=custom_id,
        emoji=emoji,
        style=style
    )
    
    if component_id:
        await interaction.response.send_message(
            f" Button **{label}** added to **{guide_name}**! Now configure its response with `/configure-component {button_id}`",
            ephemeral=True
        )
    else:
        await interaction.response.send_message(
            " Failed to add button. The button ID might already exist.",
            ephemeral=True
        )

@bot.tree.command(name="add-guide-dropdown", description="Add a dropdown option to a server guide")
@app_commands.check(bot_owner_app_check)
async def add_guide_dropdown(
    interaction: discord.Interaction,
    guide_name: str,
    label: str,
    option_id: str,
    emoji: str = None
):
    """Add a dropdown option to a server guide."""
    guide = database.get_server_guide_by_name(guide_name)
    
    if not guide:
        await interaction.response.send_message(
            f" Server guide **{guide_name}** not found. Create it first with `/create-guide`.",
            ephemeral=True
        )
        return
    
    custom_id = f"guide_{guide['id']}_drop_{option_id}"
    
    component_id = database.add_guide_component(
        guide['id'],
        component_type='dropdown',
        label=label,
        custom_id=custom_id,
        emoji=emoji
    )
    
    if component_id:
        await interaction.response.send_message(
            f" Dropdown option **{label}** added to **{guide_name}**! Now configure its response with `/configure-component {option_id}`",
            ephemeral=True
        )
    else:
        await interaction.response.send_message(
            " Failed to add dropdown option. The option ID might already exist.",
            ephemeral=True
        )

@bot.tree.command(name="configure-component", description="Configure the response for a button or dropdown option")
@app_commands.check(bot_owner_app_check)
async def configure_component(
    interaction: discord.Interaction,
    guide_name: str,
    component_id: str
):
    """Configure what happens when a button is clicked or dropdown option is selected."""
    guide = database.get_server_guide_by_name(guide_name)
    
    if not guide:
        await interaction.response.send_message(
            f" Server guide **{guide_name}** not found.",
            ephemeral=True
        )
        return
    
    custom_id_btn = f"guide_{guide['id']}_btn_{component_id}"
    custom_id_drop = f"guide_{guide['id']}_drop_{component_id}"
    
    component = database.get_component_by_custom_id(custom_id_btn)
    if not component:
        component = database.get_component_by_custom_id(custom_id_drop)
    
    if not component:
        await interaction.response.send_message(
            f" Component **{component_id}** not found in guide **{guide_name}**.",
            ephemeral=True
        )
        return
    
    await interaction.response.send_modal(ComponentResponseModal(component['id']))

@bot.tree.command(name="post-guide", description="Post a server guide to a channel")
@app_commands.check(bot_owner_app_check)
async def post_guide(
    interaction: discord.Interaction,
    guide_name: str,
    channel: discord.TextChannel = None
):
    """Post a server guide with its buttons and dropdowns to a channel."""
    guide = database.get_server_guide_by_name(guide_name)
    
    if not guide:
        await interaction.response.send_message(
            f" Server guide **{guide_name}** not found.",
            ephemeral=True
        )
        return
    
    target_channel = channel or interaction.channel
    
    color = discord.Color.from_str(guide['embed_color']) if guide['embed_color'] else discord.Color.dark_gray()
    embed = discord.Embed(
        title=guide['embed_title'],
        description=guide['embed_description'],
        color=color
    )
    
    if guide['embed_footer']:
        embed.set_footer(text=guide['embed_footer'])
    
    if guide['embed_image_url']:
        embed.set_image(url=guide['embed_image_url'])
    
    if guide['embed_thumbnail_url']:
        embed.set_thumbnail(url=guide['embed_thumbnail_url'])
    
    view = ServerGuideView(guide['id'])
    
    try:
        await target_channel.send(embed=embed, view=view)
        await interaction.response.send_message(
            f" Server guide **{guide_name}** posted to {target_channel.mention}!",
            ephemeral=True
        )
    except discord.Forbidden:
        await interaction.response.send_message(
            f" I don't have permission to send messages in {target_channel.mention}.",
            ephemeral=True
        )
    except Exception as e:
        await interaction.response.send_message(
            f" Error posting guide: {e}",
            ephemeral=True
        )

@bot.tree.command(name="list-guides", description="List all server guides")
@app_commands.check(bot_owner_app_check)
async def list_guides(interaction: discord.Interaction):
    """List all server guides."""
    guides = database.get_all_server_guides()
    
    if not guides:
        await interaction.response.send_message(
            "No server guides found. Create one with `/create-guide`.",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title="Server Guides",
        color=discord.Color.dark_gray()
    )
    
    for guide in guides:
        components = database.get_guide_components(guide['id'])
        buttons = [c for c in components if c['component_type'] == 'button']
        dropdowns = [c for c in components if c['component_type'] == 'dropdown']
        
        value = f"Buttons: {len(buttons)}, Dropdown Options: {len(dropdowns)}"
        embed.add_field(
            name=guide['name'],
            value=value,
            inline=False
        )
    
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="delete-guide", description="Delete a server guide")
@app_commands.check(bot_owner_app_check)
async def delete_guide(interaction: discord.Interaction, guide_name: str):
    """Delete a server guide and all its components."""
    guide = database.get_server_guide_by_name(guide_name)
    
    if not guide:
        await interaction.response.send_message(
            f" Server guide **{guide_name}** not found.",
            ephemeral=True
        )
        return
    
    database.delete_server_guide(guide['id'])
    await interaction.response.send_message(
        f" Server guide **{guide_name}** deleted!",
        ephemeral=True
    )

@bot.tree.command(name="view-guide-components", description="View all components of a server guide")
@app_commands.check(bot_owner_app_check)
async def view_guide_components(interaction: discord.Interaction, guide_name: str):
    """View all buttons and dropdown options in a guide."""
    guide = database.get_server_guide_by_name(guide_name)
    
    if not guide:
        await interaction.response.send_message(
            f" Server guide **{guide_name}** not found.",
            ephemeral=True
        )
        return
    
    components = database.get_guide_components(guide['id'])
    
    if not components:
        await interaction.response.send_message(
            f"Server guide **{guide_name}** has no components yet.",
            ephemeral=True
        )
        return
    
    embed = discord.Embed(
        title=f"Components for {guide_name}",
        color=discord.Color.dark_gray()
    )
    
    buttons = [c for c in components if c['component_type'] == 'button']
    dropdowns = [c for c in components if c['component_type'] == 'dropdown']
    
    if buttons:
        button_list = []
        for btn in buttons:
            btn_id = btn['custom_id'].split('_btn_')[-1]
            response = database.get_component_response(btn['id'])
            has_response = '' if response else ''
            button_list.append(f"{has_response} **{btn['label']}** (ID: `{btn_id}`, Style: {btn['style']})")
        
        embed.add_field(
            name="Buttons",
            value='\n'.join(button_list),
            inline=False
        )
    
    if dropdowns:
        dropdown_list = []
        for drop in dropdowns:
            drop_id = drop['custom_id'].split('_drop_')[-1]
            response = database.get_component_response(drop['id'])
            has_response = '' if response else ''
            dropdown_list.append(f"{has_response} **{drop['label']}** (ID: `{drop_id}`)")
        
        embed.add_field(
            name="Dropdown Options",
            value='\n'.join(dropdown_list),
            inline=False
        )
    
    embed.set_footer(text=" = Response configured,  = No response")
    
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="remove-guide-component", description="Remove a button or dropdown option from a guide")
@app_commands.check(bot_owner_app_check)
async def remove_guide_component(
    interaction: discord.Interaction,
    guide_name: str,
    component_id: str
):
    """Remove a component from a server guide."""
    guide = database.get_server_guide_by_name(guide_name)
    
    if not guide:
        await interaction.response.send_message(
            f" Server guide **{guide_name}** not found.",
            ephemeral=True
        )
        return
    
    custom_id_btn = f"guide_{guide['id']}_btn_{component_id}"
    custom_id_drop = f"guide_{guide['id']}_drop_{component_id}"
    
    component = database.get_component_by_custom_id(custom_id_btn)
    if not component:
        component = database.get_component_by_custom_id(custom_id_drop)
    
    if not component:
        await interaction.response.send_message(
            f" Component **{component_id}** not found in guide **{guide_name}**.",
            ephemeral=True
        )
        return
    
    database.delete_guide_component(component['id'])
    await interaction.response.send_message(
        f" Component **{component_id}** removed from **{guide_name}**!",
        ephemeral=True
    )

if __name__ == "__main__":
    print("Starting Charisma Bot...")
    bot.run(TOKEN)
