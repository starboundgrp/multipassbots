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
from typing import Optional
import json
import asyncio
import database
from bot_access import is_trusted_guild
from shared_star_points import add_points, add_points_for_users, get_points, load_points, sync_points
from app_help import maybe_prompt_app_help
from datetime import datetime, timedelta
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

def _truncate_discord_text(value, max_length, fallback="unknown"):
    """Keep dynamic ticket text within Discord component limits."""
    text = str(value or "").strip() or fallback
    return text if len(text) <= max_length else text[:max_length - 3].rstrip() + "..."

def _ticket_type_slug(name):
    """Create a safe text-channel prefix from a ticket type name."""
    slug = re.sub(r"[^a-z0-9-]+", "-", str(name or "ticket").lower())
    slug = re.sub(r"-+", "-", slug).strip("-")
    return slug or "ticket"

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
    def __init__(self):
        try:
            ticket_types = database.get_all_ticket_types()
        except Exception as e:
            print(f"Error loading ticket types for panel: {e}")
            ticket_types = []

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
            placeholder="select a ticket type",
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
    """View containing the ticket type dropdown."""
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketTypeSelect())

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

            safe_description = sanitize_text(self.description.value)
            description_text = f"𓇼 a ticket has been made!\ncreated by: {interaction.user.mention}\ndescription: {safe_description}\n\nplease wait patiently, someone will be able to help you out! ೀ ‧₊˚"
            embed = discord.Embed(
                description=description_text,
                color=discord.Color.dark_gray()
            )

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

async def _build_ticket_transcript_parts(channel, ticket):
    """Build upload-sized plain-text transcript parts for a ticket channel."""
    max_part_bytes = 7 * 1024 * 1024
    header = (
        "ticket transcript\n"
        f"ticket id: {ticket['ticket_id']}\n"
        f"channel: #{channel.name} ({channel.id})\n"
        f"ticket owner id: {ticket['user_id']}\n"
        f"created at: {ticket['created_at']}\n"
        "=" * 72 + "\n\n"
    )
    parts = []
    current_blocks = [header]
    current_size = len(header.encode("utf-8"))

    async for message in channel.history(limit=None, oldest_first=True):
        timestamp = message.created_at.strftime("%Y-%m-%d %H:%M:%S utc")
        block_lines = [f"[{timestamp}] {message.author} ({message.author.id})"]
        if message.content:
            block_lines.append(message.content)
        for attachment in message.attachments:
            block_lines.append(f"attachment: {attachment.filename} — {attachment.url}")
        for embed in message.embeds:
            if embed.title:
                block_lines.append(f"embed title: {embed.title}")
            if embed.description:
                block_lines.append(f"embed description: {embed.description}")
            for field in embed.fields:
                block_lines.append(f"embed field — {field.name}: {field.value}")
        block_lines.append("")
        block = "\n".join(block_lines) + "\n"
        block_size = len(block.encode("utf-8"))

        if current_blocks and current_size + block_size > max_part_bytes:
            parts.append("".join(current_blocks).encode("utf-8"))
            current_blocks = []
            current_size = 0

        current_blocks.append(block)
        current_size += block_size

    if current_blocks:
        parts.append("".join(current_blocks).encode("utf-8"))
    return parts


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
        if interaction.user.id != security_config.bot_owner_id:
            await interaction.response.send_message(
                "only the bot owner can manage this ticket.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="put on hold", style=discord.ButtonStyle.gray)
    async def put_on_hold(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = database.get_ticket(self.ticket_id)
        if not ticket:
            await interaction.response.edit_message(content="ticket not found.", view=None)
            return

        channel = interaction.channel
        try:
            ticket_owner = interaction.guild.get_member(ticket['user_id'])
            if ticket_owner:
                await channel.set_permissions(ticket_owner, read_messages=True, send_messages=False)

            base_name = channel.name.removeprefix("closed-").removeprefix("on-hold-")
            await channel.edit(name=f"on-hold-{base_name}")
            database.update_ticket_status(self.ticket_id, 'hold', interaction.user.id)

            if self.source_message is not None and self.source_view is not None:
                self.source_view._sync_button_state('hold')
                await self.source_message.edit(view=self.source_view)
            await channel.send(
                embed=discord.Embed(
                    title="ticket on hold",
                    description=f"this ticket was put on hold by {interaction.user.mention}.",
                    color=discord.Color.dark_gray(),
                    timestamp=interaction.created_at,
                )
            )
            await interaction.response.edit_message(content="ticket placed on hold.", view=None)
        except discord.Forbidden:
            await interaction.response.edit_message(
                content="i don't have permission to put this ticket on hold.",
                view=None,
            )

    @discord.ui.button(label="delete ticket", style=discord.ButtonStyle.danger)
    async def delete_ticket_channel(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = database.get_ticket(self.ticket_id)
        if not ticket:
            await interaction.response.edit_message(content="ticket not found.", view=None)
            return

        await interaction.response.defer(ephemeral=True)
        channel = interaction.channel
        transcript_channel = interaction.guild.get_channel(TICKET_TRANSCRIPT_CHANNEL_ID)
        if transcript_channel is None:
            try:
                transcript_channel = await interaction.client.fetch_channel(TICKET_TRANSCRIPT_CHANNEL_ID)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                transcript_channel = None

        if transcript_channel is None or not isinstance(transcript_channel, discord.abc.Messageable):
            await interaction.followup.send(
                "the transcript channel is unavailable, so the ticket was not deleted.",
                ephemeral=True,
            )
            return

        try:
            transcript_parts = await _build_ticket_transcript_parts(channel, ticket)
            log_message = (
                "ticket transcript\n"
                f"ticket id: `{self.ticket_id.lower()}`\n"
                f"ticket owner: <@{ticket['user_id']}>\n"
                f"deleted by: {interaction.user.mention}"
            )
            for index, transcript_part in enumerate(transcript_parts, start=1):
                filename = f"{self.ticket_id.lower()}-transcript-part-{index}.txt"
                await transcript_channel.send(
                    content=log_message if index == 1 else f"continued transcript for `{self.ticket_id.lower()}`",
                    file=discord.File(io.BytesIO(transcript_part), filename=filename),
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            await interaction.followup.send(
                "transcript saved. deleting the ticket channel.",
                ephemeral=True,
            )
            await channel.delete(reason=f"ticket deleted by bot owner {interaction.user} ({interaction.user.id})")
            database.delete_ticket(self.ticket_id)
        except (discord.Forbidden, discord.HTTPException) as error:
            logging.exception("could not save transcript or delete ticket: %s", error)
            await interaction.followup.send(
                "i couldn't save the transcript or delete the ticket. the ticket was left in place.",
                ephemeral=True,
            )

    @discord.ui.button(label="cancel", style=discord.ButtonStyle.gray)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="ticket close cancelled.", view=None)


class TicketReviewRequestView(discord.ui.View):
    """Let only the bot owner review a staff ticket request."""
    def __init__(self, ticket_id):
        super().__init__(timeout=86400)
        self.ticket_id = ticket_id

    @discord.ui.button(label="review ticket", style=discord.ButtonStyle.gray)
    async def review_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != security_config.bot_owner_id:
            await interaction.response.send_message(
                "only the bot owner can review this request.",
                ephemeral=True,
            )
            return

        ticket = database.get_ticket(self.ticket_id)
        if not ticket:
            await interaction.response.send_message("ticket not found.", ephemeral=True)
            return

        await interaction.response.send_message(
            "are you sure? choose what you want to do with this ticket.",
            view=TicketCloseConfirmationView(self.ticket_id),
            ephemeral=True,
        )


class TicketManagementView(discord.ui.View):
    """View with ticket management buttons."""
    def __init__(self, ticket_id):
        super().__init__(timeout=None)
        self.ticket_id = ticket_id
        ticket = database.get_ticket(ticket_id)
        self._sync_button_state(ticket['status'] if ticket else 'open')

    def _sync_button_state(self, status):
        is_inactive = status in {'closed', 'hold'}
        for child in self.children:
            if getattr(child, "custom_id", None) == "bot1_close_ticket":
                child.disabled = is_inactive
            elif getattr(child, "custom_id", None) == "bot1_reopen_ticket":
                child.disabled = not is_inactive

    @discord.ui.button(label="close ticket", style=discord.ButtonStyle.gray, custom_id="bot1_close_ticket")
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = database.get_ticket(self.ticket_id)
        if not ticket:
            await interaction.response.send_message("ticket not found.", ephemeral=True)
            return

        if interaction.user.id != security_config.bot_owner_id:
            await interaction.response.send_message(
                "only the bot owner can use the close button.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            "are you sure? choose what you want to do with this ticket.",
            view=TicketCloseConfirmationView(self.ticket_id, interaction.message, self),
            ephemeral=True,
        )

    @discord.ui.button(label="reopen ticket", style=discord.ButtonStyle.gray, custom_id="bot1_reopen_ticket")
    async def reopen_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = database.get_ticket(self.ticket_id)
        if not ticket:
            await interaction.response.send_message("ticket not found.", ephemeral=True)
            return

        has_permission = interaction.user.guild_permissions.manage_channels
        if not has_permission:
            await interaction.response.send_message("only staff can reopen tickets.", ephemeral=True)
            return

        database.update_ticket_status(self.ticket_id, 'open')

        channel = interaction.channel
        try:
            new_name = channel.name.removeprefix('closed-').removeprefix('on-hold-')
            await channel.edit(name=new_name)
            
            ticket_owner = interaction.guild.get_member(ticket['user_id'])
            if ticket_owner:
                await channel.set_permissions(ticket_owner, read_messages=True, send_messages=True)

            embed = discord.Embed(
                title="ticket reopened",
                description=f"this ticket was reopened by {interaction.user.mention}.",
                color=discord.Color.dark_gray(),
                timestamp=interaction.created_at
            )
            await interaction.response.send_message(embed=embed)

            self._sync_button_state('open')
            await interaction.message.edit(view=self)

        except discord.Forbidden:
            await interaction.response.send_message("i don't have permission to modify this channel.", ephemeral=True)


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
            control_message = None
            async for message in channel.history(
                limit=50,
                after=discord.Object(id=channel.id),
                oldest_first=True,
            ):
                if message.author.id != bot.user.id:
                    continue
                component_ids = {
                    getattr(component, "custom_id", None)
                    for row in message.components
                    for component in getattr(row, "children", [])
                }
                if "bot1_close_ticket" in component_ids:
                    control_message = message
                    break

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

@tasks.loop(seconds=10)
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
        bot.add_view(StaffApplicationView())
        bot.add_view(TicketTypeDropdown())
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

    if message.channel.id == 1382043846141022248:
        if len(message.content.split()) >= 5:
            role = message.guild.get_role(1455371906239823922)
            if role:
                await message.author.add_roles(role)
                await message.channel.send(f"{message.author.mention} thanks for the intro! enjoy the extra channels  ")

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
            "<#1511472399831400669> ✦ <#1534941159430946937>\n\n"
            "> want to contribute? apply in <#1516955703238197259> !\n\n"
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


@bot.tree.command(name="setup-tickets", description="Set up the ticket system panel")
async def setup_tickets(interaction: discord.Interaction, channel: discord.TextChannel):
    """Creates the ticket panel embed with dropdown."""
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    try:
        async for message in channel.history(limit=50):
            if message.author == bot.user and message.embeds:
                if message.embeds[0].title == "starbound support tickets":
                    try:
                        await message.delete()
                    except (discord.Forbidden, discord.NotFound):
                        pass
        
        embed = discord.Embed(
            title="starbound support tickets",
            description="any questions, comments, or concerns? feel free to create a ticket and select the category you would like.",
            color=discord.Color.dark_gray()
        )
        embed.set_image(url="https://cdn.discordapp.com/attachments/1261026210301870271/1456461559856365748/blinkiesCafe-Gv.gif?ex=69587307&is=69572187&hm=c9c4e493251091bd9dd7a8730e9d7ac7e13cb9e41abf0c69927cfb3e691cf72b&")

        view = TicketTypeDropdown()
        await channel.send(embed=embed, view=view)
        await interaction.followup.send(f"Ticket panel created in {channel.mention}!", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("I don't have permission to send or manage messages in that channel.", ephemeral=True)
    except Exception as e:
        print(f"Error setting up tickets panel: {e}")
        import traceback
        traceback.print_exc()
        await interaction.followup.send("An error occurred while creating the ticket panel.", ephemeral=True)

@bot.tree.command(name="add-ticket-type", description="Add a new ticket type")
async def add_ticket_type(
    interaction: discord.Interaction,
    name: str,
    description: Optional[str] = None,
    emoji: Optional[str] = None,
    ping_role: Optional[discord.Role] = None
):
    """Adds a new ticket type to the system."""
    if not has_bot_admin_access(interaction.user):
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    try:
        database.add_ticket_type(
            name=name,
            description=description,
            emoji=emoji,
            ping_role_id=ping_role.id if ping_role else None
        )
        await interaction.response.send_message(f"Ticket type '{name}' added successfully!", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"Failed to add ticket type: {e}", ephemeral=True)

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
        title=" Ticket Types",
        color=discord.Color.blue()
    )

    for tt in ticket_types:
        ping_role_text = f"<@&{tt['ping_role_id']}>" if tt['ping_role_id'] else 'None'

        value = f"Description: {tt['description'] or 'None'}\n"
        value += f"Emoji: {tt['emoji'] or 'None'}\n"
        value += f"Ping Role: {ping_role_text}"

        embed.add_field(
            name=f"{tt['emoji'] or ''} {tt['name']}",
            value=value,
            inline=False
        )

    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="delete-ticket-type", description="Delete a ticket type")
async def delete_ticket_type(interaction: discord.Interaction, name: str):
    """Deletes a ticket type by name."""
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
        await interaction.response.send_message(f"Ticket type '{name}' deleted successfully!", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"Failed to delete ticket type: {e}", ephemeral=True)

@bot.tree.command(name="close", description="Close the current ticket")
async def close_ticket(interaction: discord.Interaction):
    """Closes the current ticket channel."""
    channel_name = interaction.channel.name
    if not any(channel_name.startswith(_ticket_type_slug(tt['name'])) or channel_name.startswith(f"closed-{_ticket_type_slug(tt['name'])}") for tt in database.get_all_ticket_types()):
        await interaction.response.send_message("This command can only be used in ticket channels.", ephemeral=True)
        return

    ticket = None
    for t in database.get_all_tickets():
        if t['channel_id'] == interaction.channel.id:
            ticket = t
            break
    
    if not ticket:
        await interaction.response.send_message("Ticket not found in database.", ephemeral=True)
        return

    has_permission = (
        interaction.user.id == ticket['user_id'] or
        interaction.user.guild_permissions.manage_channels
    )

    if not has_permission:
        await interaction.response.send_message("You don't have permission to close this ticket.", ephemeral=True)
        return

    database.update_ticket_status(ticket['ticket_id'], 'closed', interaction.user.id)

    try:
        if not channel_name.startswith('closed-'):
            await interaction.channel.edit(name=f"closed-{channel_name}")
        
        ticket_owner = interaction.guild.get_member(ticket['user_id'])
        if ticket_owner:
            await interaction.channel.set_permissions(ticket_owner, read_messages=True, send_messages=False)

        embed = discord.Embed(
            title=" Ticket Closed",
            description=f"This ticket was closed by {interaction.user.mention}",
            color=discord.Color.red(),
            timestamp=interaction.created_at
        )
        await interaction.response.send_message(embed=embed)

    except discord.Forbidden:
        await interaction.response.send_message("I don't have permission to modify this channel.", ephemeral=True)

@bot.tree.command(name="my-tickets", description="View your open tickets")
async def my_tickets(interaction: discord.Interaction):
    """Shows the user's open tickets."""
    tickets = database.get_user_tickets(interaction.user.id, 'open')

    if not tickets:
        await interaction.response.send_message("You have no open tickets.", ephemeral=True)
        return

    embed = discord.Embed(
        title="open tickets",
        color=discord.Color.blue()
    )

    for ticket in tickets:
        ticket_type = None
        for tt in database.get_all_ticket_types():
            if tt['id'] == ticket['ticket_type_id']:
                ticket_type = tt
                break

        channel_mention = f"<#{ticket['channel_id']}>" if ticket['channel_id'] else "Channel not found"
        embed.add_field(
            name=f"{ticket['ticket_id']} - {ticket_type['name'] if ticket_type else 'Unknown'}",
            value=f"**Title:** {ticket['title']}\n**Channel:** {channel_mention}\n**Created:** {_discord_relative_timestamp(ticket['created_at'])}",
            inline=False
        )

    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="create-sticky", description="Create a sticky message for a channel")
async def create_sticky(interaction: discord.Interaction, channel: discord.TextChannel, interval: int, delete_delay: int = 0, message: Optional[str] = None, embed_title: Optional[str] = None, embed_description: Optional[str] = None, embed_color: str = "blue", post_now: bool = True):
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
            color_map = {"red": 0xff0000, "green": 0x00ff00, "blue": 0x0000ff, "yellow": 0xffff00, "purple": 0x800080, "orange": 0xffa500}
            embed_dict = {"title": embed_title, "description": embed_description, "color": color_map.get(embed_color.lower(), 0x0000ff)}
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
async def edit_sticky(interaction: discord.Interaction, channel: discord.TextChannel, interval: Optional[int] = None, delete_delay: Optional[int] = None, message: Optional[str] = None, embed_title: Optional[str] = None, embed_description: Optional[str] = None, embed_color: str = "blue", post_now: bool = True):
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
            color_map = {"red": 0xff0000, "green": 0x00ff00, "blue": 0x0000ff, "yellow": 0xffff00, "purple": 0x800080, "orange": 0xffa500}
            embed_dict = {"title": embed_title, "description": embed_description, "color": color_map.get(embed_color.lower(), 0x0000ff)}
            embed_json = json.dumps(embed_dict)
            embed_obj = discord.Embed.from_dict(embed_dict)
            print(f"[EDIT-STICKY] Embed updated")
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


COMPONENTS_V2_AVAILABLE = all(
    hasattr(discord.ui, component_name)
    for component_name in ("ActionRow", "LayoutView", "Container", "TextDisplay", "Separator")
)

if COMPONENTS_V2_AVAILABLE:
    _ActionRowBase = discord.ui.ActionRow
    _LayoutViewBase = discord.ui.LayoutView
    _ContainerBase = discord.ui.Container
    _TextDisplayBase = discord.ui.TextDisplay
    _SeparatorBase = discord.ui.Separator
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
    if os.path.exists(STAFF_CONFIG_PATH):
        try:
            with open(STAFF_CONFIG_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return dict(_DEFAULT_STAFF_CONFIG)

def save_staff_config(config: dict):
    with open(STAFF_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)


class StaffApplicationView(discord.ui.View):
    def __init__(self, submissions_channel_id: int = None):
        super().__init__(timeout=None)
        self.submissions_channel_id = submissions_channel_id
        self.add_item(discord.ui.Button(label="apply 2", style=discord.ButtonStyle.link, url="https://forms.gle/14cD7CvUroFnWSKm9"))

    @discord.ui.button(label="overview", style=discord.ButtonStyle.secondary, custom_id="staff_app_overview")
    async def overview_button(self, interaction: discord.Interaction, button: discord.ui.Button):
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
    async def apply_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel_id = self.submissions_channel_id
        if not channel_id:
            config = load_staff_config()
            channel_id = config.get("submissions_channel_id")
        
        if not channel_id:
            await interaction.response.send_message("The submissions channel is not set. An admin needs to run the `/post_apply_message` command first.", ephemeral=True)
            return
            
        await interaction.response.send_modal(StaffApplicationInitialModal(channel_id))


class StaffApplicationInitialModal(discord.ui.Modal, title="staff application: choose position"):
    position_choice = discord.ui.TextInput(
        label="which position are you applying for?",
        placeholder="moderator, resource creator, or other?",
        required=True,
        style=discord.TextStyle.short,
    )

    def __init__(self, submissions_channel_id: int):
        super().__init__()
        self.submissions_channel_id = submissions_channel_id

    async def on_submit(self, interaction: discord.Interaction):
        choice = sanitize_text(self.position_choice.value).lower().strip()

        if "moderator" in choice:
            view = discord.ui.View(timeout=300)
            button = discord.ui.Button(label="continue moderator application", style=discord.ButtonStyle.primary)

            async def moderator_callback(interaction: discord.Interaction):
                await interaction.response.send_modal(ModeratorApplicationModal(self.submissions_channel_id))

            button.callback = moderator_callback
            view.add_item(button)
            await interaction.response.send_message("great! please continue to the moderator application.", view=view, ephemeral=True)

        elif "resource creator" in choice or "other" in choice:
            view = discord.ui.View(timeout=300)
            button = discord.ui.Button(label="continue resource creator application", style=discord.ButtonStyle.primary)

            async def resource_creator_callback(interaction: discord.Interaction):
                await interaction.response.send_modal(ResourceCreatorApplicationModal(self.submissions_channel_id))

            button.callback = resource_creator_callback
            view.add_item(button)
            await interaction.response.send_message("great! please continue to the resource creator application.", view=view, ephemeral=True)

        else:
            await interaction.response.send_message(
                "please choose 'moderator', 'resource creator', or 'other'.",
                ephemeral=True
            )


class ModeratorApplicationModal(discord.ui.Modal):
    def __init__(self, submissions_channel_id: int):
        super().__init__(title="staff application: moderator")
        self.submissions_channel_id = submissions_channel_id
        config = load_staff_config()
        self._fields = []
        for q in config.get("moderator_questions", _DEFAULT_STAFF_CONFIG["moderator_questions"]):
            ti = discord.ui.TextInput(
                label=q["label"][:45],
                placeholder=q.get("placeholder", "") or discord.utils.MISSING,
                required=q.get("required", True),
                style=discord.TextStyle.paragraph if q.get("multiline") else discord.TextStyle.short,
                max_length=1000,
            )
            self.add_item(ti)
            self._fields.append(ti)

    async def on_submit(self, interaction: discord.Interaction):
        approval_channel = interaction.guild.get_channel(self.submissions_channel_id)
        if not approval_channel:
            await interaction.response.send_message("error: submissions channel not found. please contact an admin.", ephemeral=True)
            return

        embed = discord.Embed(title="new moderator application", color=discord.Color.blue())
        embed.add_field(name="applicant", value=interaction.user.mention, inline=False)
        for field in self._fields:
            if field.value:
                embed.add_field(name=field.label, value=sanitize_text(field.value), inline=False)
        embed.set_footer(text=f"user id: {interaction.user.id}")

        try:
            await approval_channel.send(embed=embed)
            await interaction.response.send_message("your moderator application has been submitted for review!", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("i don't have permission to send messages in the approval channel.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"an error occurred: {e}", ephemeral=True)


class ResourceCreatorApplicationModal(discord.ui.Modal):
    def __init__(self, submissions_channel_id: int):
        super().__init__(title="staff application: resource creator/other")
        self.submissions_channel_id = submissions_channel_id
        config = load_staff_config()
        self._fields = []
        for q in config.get("resource_questions", _DEFAULT_STAFF_CONFIG["resource_questions"]):
            ti = discord.ui.TextInput(
                label=q["label"][:45],
                placeholder=q.get("placeholder", "") or discord.utils.MISSING,
                required=q.get("required", True),
                style=discord.TextStyle.paragraph if q.get("multiline") else discord.TextStyle.short,
                max_length=1000,
            )
            self.add_item(ti)
            self._fields.append(ti)

    async def on_submit(self, interaction: discord.Interaction):
        approval_channel = interaction.guild.get_channel(self.submissions_channel_id)
        if not approval_channel:
            await interaction.response.send_message("error: submissions channel not found. please contact an admin.", ephemeral=True)
            return

        embed = discord.Embed(title="new resource creator/other application", color=discord.Color.purple())
        embed.add_field(name="applicant", value=interaction.user.mention, inline=False)
        for field in self._fields:
            if field.value:
                embed.add_field(name=field.label, value=sanitize_text(field.value), inline=False)
        embed.set_footer(text=f"user id: {interaction.user.id}")

        try:
            await approval_channel.send(embed=embed)
            await interaction.response.send_message("your resource creator/other application has been submitted for review!", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("i don't have permission to send messages in the approval channel.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"an error occurred: {e}", ephemeral=True)


class StaffEmbedEditorModal(discord.ui.Modal):
    title = "edit: staff application embed"
    embed_title = discord.ui.TextInput(
        label="embed title",
        style=discord.TextStyle.short,
        required=True,
        max_length=256,
    )
    embed_description = discord.ui.TextInput(
        label="embed description",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )

    def __init__(self):
        super().__init__()
        config = load_staff_config()
        self.embed_title.default = config.get("embed_title", "")
        self.embed_description.default = config.get("embed_description", "")

    async def on_submit(self, interaction: discord.Interaction):
        config = load_staff_config()
        config["embed_title"] = self.embed_title.value
        config["embed_description"] = self.embed_description.value
        save_staff_config(config)
        await interaction.response.send_message("embed updated. changes will apply next time you run `/post_apply_message`.", ephemeral=True)


class ModeratorQuestionsEditorModal(discord.ui.Modal):
    title = "edit: moderator questions"
    q1 = discord.ui.TextInput(label="question 1 label", style=discord.TextStyle.short, required=True, max_length=45)
    q2 = discord.ui.TextInput(label="question 2 label", style=discord.TextStyle.short, required=True, max_length=45)
    q3 = discord.ui.TextInput(label="question 3 label", style=discord.TextStyle.short, required=True, max_length=45)
    q4 = discord.ui.TextInput(label="question 4 label", style=discord.TextStyle.short, required=True, max_length=45)
    q5 = discord.ui.TextInput(label="question 5 label (optional)", style=discord.TextStyle.short, required=False, max_length=45)

    def __init__(self):
        super().__init__()
        config = load_staff_config()
        questions = config.get("moderator_questions", _DEFAULT_STAFF_CONFIG["moderator_questions"])
        fields = [self.q1, self.q2, self.q3, self.q4, self.q5]
        for i, f in enumerate(fields):
            if i < len(questions):
                f.default = questions[i]["label"]

    async def on_submit(self, interaction: discord.Interaction):
        config = load_staff_config()
        existing = config.get("moderator_questions", list(_DEFAULT_STAFF_CONFIG["moderator_questions"]))
        new_labels = [self.q1.value, self.q2.value, self.q3.value, self.q4.value, self.q5.value]
        for i, label in enumerate(new_labels):
            if label and i < len(existing):
                existing[i]["label"] = label
        config["moderator_questions"] = existing
        save_staff_config(config)
        await interaction.response.send_message("moderator questions updated.", ephemeral=True)


class ResourceQuestionsEditorModal(discord.ui.Modal, title="edit: resource creator questions"):
    q1 = discord.ui.TextInput(label="question 1 label", style=discord.TextStyle.short, required=True, max_length=45)
    q2 = discord.ui.TextInput(label="question 2 label", style=discord.TextStyle.short, required=True, max_length=45)
    q3 = discord.ui.TextInput(label="question 3 label", style=discord.TextStyle.short, required=True, max_length=45)
    q4 = discord.ui.TextInput(label="question 4 label", style=discord.TextStyle.short, required=True, max_length=45)
    q5 = discord.ui.TextInput(label="question 5 label (optional)", style=discord.TextStyle.short, required=False, max_length=45)

    def __init__(self):
        super().__init__()
        config = load_staff_config()
        questions = config.get("resource_questions", _DEFAULT_STAFF_CONFIG["resource_questions"])
        fields = [self.q1, self.q2, self.q3, self.q4, self.q5]
        for i, f in enumerate(fields):
            if i < len(questions):
                f.default = questions[i]["label"]

    async def on_submit(self, interaction: discord.Interaction):
        config = load_staff_config()
        existing = config.get("resource_questions", list(_DEFAULT_STAFF_CONFIG["resource_questions"]))
        new_labels = [self.q1.value, self.q2.value, self.q3.value, self.q4.value, self.q5.value]
        for i, label in enumerate(new_labels):
            if label and i < len(existing):
                existing[i]["label"] = label
        config["resource_questions"] = existing
        save_staff_config(config)
        await interaction.response.send_message("resource creator questions updated.", ephemeral=True)


@bot.tree.command(name="post_apply_message", description="posts the staff application message in a channel you choose.")
async def post_apply_message(interaction: discord.Interaction, channel: discord.TextChannel, submissions_channel: discord.TextChannel):
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the owner can use this command.", ephemeral=True)
        return

    config = load_staff_config()
    config["submissions_channel_id"] = submissions_channel.id
    save_staff_config(config)

    embed = discord.Embed(
        title=config.get("embed_title", _DEFAULT_STAFF_CONFIG["embed_title"]),
        description=config.get("embed_description", _DEFAULT_STAFF_CONFIG["embed_description"]),
        color=discord.Color.light_grey()
    )

    view = StaffApplicationView(submissions_channel.id)

    try:
        await channel.send(embed=embed, view=view)
        await interaction.response.send_message(
            f"application message posted in {channel.mention}. submissions will go to {submissions_channel.mention}.",
            ephemeral=True
        )
    except discord.Forbidden:
        await interaction.response.send_message("i don't have permission to send messages in that channel.", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"an error occurred: {e}", ephemeral=True)


@bot.tree.command(name="edit_staff_application", description="edit the staff application embed or modal questions.")
@app_commands.choices(section=[
    app_commands.Choice(name="embed (title + description)", value="embed"),
    app_commands.Choice(name="moderator questions", value="moderator"),
    app_commands.Choice(name="resource creator questions", value="resource"),
])
async def edit_staff_application(interaction: discord.Interaction, section: str):
    if not is_bot_owner(interaction.user):
        await interaction.response.send_message("only the owner can use this command.", ephemeral=True)
        return

    if section == "embed":
        await interaction.response.send_modal(StaffEmbedEditorModal())
    elif section == "moderator":
        await interaction.response.send_modal(ModeratorQuestionsEditorModal())
    elif section == "resource":
        await interaction.response.send_modal(ResourceQuestionsEditorModal())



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

class ComponentResponseModal(discord.ui.Modal):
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
@app_commands.check(bot_admin_app_check)
async def create_guide(interaction: discord.Interaction):
    """Opens modal to create or edit a server guide."""
    await interaction.response.send_modal(ServerGuideEmbedModal())

@bot.tree.command(name="add-guide-button", description="Add a button to a server guide")
@app_commands.check(bot_admin_app_check)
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
@app_commands.check(bot_admin_app_check)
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
@app_commands.check(bot_admin_app_check)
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
@app_commands.check(bot_admin_app_check)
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
@app_commands.check(bot_admin_app_check)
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
@app_commands.check(bot_admin_app_check)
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
@app_commands.check(bot_admin_app_check)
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
@app_commands.check(bot_admin_app_check)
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
