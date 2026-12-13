"""Customizable support-ticket system for the Viluna Discord bot."""

from __future__ import annotations

import asyncio
import io
import json
import random
import re
import string
from datetime import datetime, timezone
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .availability import AVAILABILITY_FILE, SERVICES, get_availability, get_service_status

try:
    from ticket_utils import (
        DEFAULT_ACCENT_COLOR,
        DEFAULT_WELCOME_MESSAGE,
        TicketStore,
        build_ticket_panel_text,
        build_ticket_transcript_parts,
        build_transcript_filename,
        extract_component_custom_ids,
        format_hex_color,
        normalize_image_url,
        parse_hex_color,
        ticket_type_slug,
        truncate_discord_text,
    )
except ImportError:
    from ..ticket_utils import (
        DEFAULT_ACCENT_COLOR,
        DEFAULT_WELCOME_MESSAGE,
        TicketStore,
        build_ticket_panel_text,
        build_ticket_transcript_parts,
        build_transcript_filename,
        extract_component_custom_ids,
        format_hex_color,
        normalize_image_url,
        parse_hex_color,
        ticket_type_slug,
        truncate_discord_text,
    )


OWNER_ROLE_NAME = "owna !"
TICKET_CATEGORY_ID = 1505674059357356042
BOT_OWNER_ID = 849354637861191742
LEGACY_PREFIXES = ("carrd", "server", "bots", "gfx")

TICKET_CREATION_LOCK = asyncio.Lock()
store = TicketStore()

COMPONENTS_V2_AVAILABLE = all(
    hasattr(discord.ui, component_name)
    for component_name in ("ActionRow", "LayoutView", "Container", "TextDisplay", "Separator")
)
MEDIA_GALLERY_AVAILABLE = (
    COMPONENTS_V2_AVAILABLE
    and hasattr(discord.ui, "MediaGallery")
    and hasattr(discord, "MediaGalleryItem")
)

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

    _ActionRowBase = _UnavailableComponentsV2
    _LayoutViewBase = discord.ui.View
    _ContainerBase = _UnavailableComponentsV2
    _TextDisplayBase = _UnavailableComponentsV2
    _SeparatorBase = _UnavailableComponentsV2
    _MediaGalleryBase = None


def is_staff(member: discord.abc.User) -> bool:
    if member.id == BOT_OWNER_ID:
        return True
    if not isinstance(member, discord.Member):
        return False
    return member.guild_permissions.manage_channels or any(
        role.name == OWNER_ROLE_NAME for role in member.roles
    )


def ticket_owner_id(channel: discord.abc.GuildChannel, ticket: Optional[dict] = None) -> Optional[int]:
    """Read the ticket creator from the ticket store or legacy channel topic."""
    if ticket and ticket.get("user_id"):
        return int(ticket["user_id"])
    topic = getattr(channel, "topic", None)
    if not topic:
        return None
    match = re.match(r"viluna-ticket:(\d+):", topic)
    return int(match.group(1)) if match else None


def is_ticket_channel(channel: discord.abc.GuildChannel) -> bool:
    """Check whether a channel is a tracked or legacy Viluna ticket channel."""
    if not isinstance(channel, discord.TextChannel):
        return False
    if store.get_ticket_by_channel(channel.id) is not None:
        return True
    if channel.category_id == TICKET_CATEGORY_ID:
        return True
    if ticket_owner_id(channel) is not None:
        return True
    return any(
        re.fullmatch(rf"(?:closed-|on-hold-)?{re.escape(prefix)}-\d+", channel.name)
        for prefix in LEGACY_PREFIXES
    )


def _resolve_ticket_record(channel: discord.TextChannel, ticket_id: Optional[str] = None) -> Optional[dict]:
    if ticket_id:
        record = store.get_ticket(ticket_id)
        if record:
            return record
    record = store.get_ticket_by_channel(channel.id)
    if record:
        return record
    owner_id = ticket_owner_id(channel)
    if owner_id is not None:
        return {
            "ticket_id": f"LEGACY-{channel.id}",
            "user_id": owner_id,
            "ticket_type_id": None,
            "channel_id": channel.id,
            "title": channel.name,
            "description": None,
            "status": "hold" if channel.name.startswith("on-hold-") else ("closed" if channel.name.startswith("closed-") else "open"),
            "created_at": channel.created_at.isoformat() if channel.created_at else None,
        }
    return None


def _build_legacy_ticket_panel_embed(config: dict, ticket_types: list[dict]) -> discord.Embed:
    """Fallback embed builder when Components V2 is unavailable."""
    accent = parse_hex_color(config.get("accent_color") or config.get("color"))
    embed = discord.Embed(
        title=config.get("title") or "✦ viluna support",
        description=config.get("description") or "",
        color=accent if accent is not None else 0x330AAB,
    )
    if config.get("show_categories", True) and ticket_types:
        lines = []
        for tt in ticket_types[:25]:
            prefix = f"{tt['emoji']} " if tt.get("emoji") else "• "
            desc = f" — {tt['description']}" if tt.get("description") else ""
            lines.append(f"{prefix}**{tt['name']}**{desc}")
        if lines:
            embed.add_field(name="available ticket options", value="\n".join(lines)[:1024], inline=False)
    if config.get("image_url"):
        embed.set_image(url=config["image_url"])
    if config.get("footer"):
        embed.set_footer(text=config["footer"])
    return embed


def _effective_ticket_type_status(ticket_type: dict) -> str:
    """Resolve the active status ('available', 'waitlist', or 'closed') for a ticket option."""
    explicit = ticket_type.get("status")
    if explicit in ("waitlist", "closed"):
        return explicit
    service_key = ticket_type.get("service_key") or ticket_type_slug(ticket_type.get("name"))
    if service_key in SERVICES:
        return get_service_status(service_key)
    return explicit if explicit in ("available", "waitlist", "closed") else "available"


def _sync_availability_file(service_key: str, status: str) -> None:
    """Keep availability.json in sync when a built-in service's ticket status changes."""
    if service_key not in SERVICES or status not in ("available", "waitlist", "closed"):
        return
    try:
        statuses = get_availability()
        statuses[service_key] = status
        AVAILABILITY_FILE.write_text(json.dumps(statuses, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


class TicketTypeSelect(discord.ui.Select):
    """Dropdown for selecting a customizable ticket type."""

    def __init__(self, ticket_types: Optional[list[dict]] = None, placeholder: Optional[str] = None):
        if ticket_types is None:
            ticket_types = store.get_all_ticket_types()
        if placeholder is None:
            placeholder = store.get_panel_config().get("dropdown_placeholder") or "select a reason to open a ticket…"

        options = []
        for tt in ticket_types[:25]:
            option_kwargs = {
                "label": truncate_discord_text(tt.get("name"), 100, "ticket"),
                "value": str(tt["id"]),
            }
            if tt.get("description"):
                option_kwargs["description"] = truncate_discord_text(tt["description"], 100, "")
            if tt.get("emoji"):
                option_kwargs["emoji"] = tt["emoji"]
            try:
                options.append(discord.SelectOption(**option_kwargs))
            except Exception:
                option_kwargs.pop("emoji", None)
                options.append(discord.SelectOption(**option_kwargs))

        super().__init__(
            custom_id="viluna:ticket:reason",
            placeholder=truncate_discord_text(placeholder, 150, "select a reason to open a ticket…"),
            min_values=1,
            max_values=1,
            options=options if options else [discord.SelectOption(label="No ticket types configured", value="none")],
        )

    async def callback(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("tickets can only be opened in a server.", ephemeral=True)
            return

        if self.values[0] == "none":
            await interaction.response.send_message(
                "no ticket types are configured. please contact an administrator.",
                ephemeral=True,
            )
            return

        try:
            ticket_type_id = int(self.values[0])
        except ValueError:
            await interaction.response.send_message("invalid ticket option.", ephemeral=True)
            return

        ticket_type = store.get_ticket_type(ticket_type_id)
        if not ticket_type:
            await interaction.response.send_message(
                "that ticket option no longer exists. please ask staff to refresh the ticket panel.",
                ephemeral=True,
            )
            return

        service_key = ticket_type.get("service_key") or ticket_type_slug(ticket_type["name"])
        availability = _effective_ticket_type_status(ticket_type)
        if availability == "waitlist":
            await interaction.response.send_message(
                "this option is currently by waitlist! please use the `/waitlist` command to add yourself to the queue.",
                ephemeral=True,
            )
            return
        if availability == "closed":
            await interaction.response.send_message(
                "this option is currently not available! please use the `/waitlist` command to add yourself, "
                "and get the availability role to be notified when it opens back up.",
                ephemeral=True,
            )
            return

        await interaction.response.send_modal(TicketCreationModal(ticket_type_id, ticket_type["name"]))


class TicketTypeDropdown(discord.ui.View):
    """Fallback view containing the ticket type dropdown when Components V2 is unavailable."""

    def __init__(self, ticket_types: Optional[list[dict]] = None, placeholder: Optional[str] = None):
        super().__init__(timeout=None)
        self.add_item(TicketTypeSelect(ticket_types=ticket_types, placeholder=placeholder))


class TicketPanelView(_LayoutViewBase):
    """Main ticket panel rendered inside a Components V2 Container with customizable options."""

    def __init__(self, config: Optional[dict] = None, ticket_types: Optional[list[dict]] = None):
        super().__init__(timeout=None)
        if not COMPONENTS_V2_AVAILABLE:
            return
        if config is None:
            config = store.get_panel_config()
        if ticket_types is None:
            ticket_types = store.get_all_ticket_types()

        accent = parse_hex_color(config.get("accent_color") or config.get("color"))
        if accent is None:
            accent = 0x330AAB

        children = [
            _TextDisplayBase(build_ticket_panel_text(config, ticket_types)),
        ]

        image_url = config.get("image_url")
        if image_url and _MediaGalleryBase is not None:
            try:
                children.append(_MediaGalleryBase(discord.MediaGalleryItem(image_url)))
            except Exception as error:
                print(f"Skipping invalid ticket panel image URL: {error}")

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


async def refresh_live_ticket_panel(bot: commands.Bot) -> tuple[bool, str]:
    """Update the live posted ticket panel message in place if one exists."""
    config = store.get_panel_config()
    channel_id = config.get("channel_id")
    message_id = config.get("message_id")
    if not channel_id or not message_id:
        return False, "no live ticket panel message is recorded yet. run `/ticketpanel` to post one."

    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            channel = None
    if channel is None or not isinstance(channel, discord.abc.Messageable):
        return False, "the recorded ticket panel channel is unavailable. run `/ticketpanel` to post a new panel."

    try:
        message = await channel.fetch_message(message_id)
    except discord.NotFound:
        return False, "the recorded ticket panel message was deleted. run `/ticketpanel` to post a new one."
    except (discord.Forbidden, discord.HTTPException) as error:
        return False, f"couldn't fetch the ticket panel message ({error})."

    ticket_types = store.get_all_ticket_types()
    try:
        if COMPONENTS_V2_AVAILABLE:
            view = TicketPanelView(config=config, ticket_types=ticket_types)
            await message.edit(view=view)
            bot.add_view(view)
        else:
            view = TicketTypeDropdown(ticket_types=ticket_types, placeholder=config.get("dropdown_placeholder"))
            await message.edit(embed=_build_legacy_ticket_panel_embed(config, ticket_types), view=view)
            bot.add_view(view)
        return True, f"updated live ticket panel in <#{channel_id}>."
    except (discord.Forbidden, discord.HTTPException) as error:
        return False, f"couldn't edit the existing panel message ({error}). run `/ticketpanel` to repost it."


class TicketCreationModal(discord.ui.Modal):
    """Modal shown when a user selects a ticket option."""

    title_input = discord.ui.TextInput(
        label="ticket title",
        placeholder="brief summary of your order or question",
        required=True,
        max_length=100,
    )
    description = discord.ui.TextInput(
        label="description",
        placeholder="include any helpful details, links, or preferences",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1000,
    )

    def __init__(self, ticket_type_id: int, ticket_type_name: str):
        super().__init__(title=truncate_discord_text(f"create {ticket_type_name} ticket", 45, "create ticket"))
        self.ticket_type_id = ticket_type_id
        self.ticket_type_name = ticket_type_name

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with TICKET_CREATION_LOCK:
            await self._create_ticket(interaction)

    async def _create_ticket(self, interaction: discord.Interaction):
        guild = interaction.guild
        user = interaction.user
        if not guild or not isinstance(user, discord.Member):
            await interaction.followup.send("tickets can only be opened in a server.", ephemeral=True)
            return

        ticket_type = store.get_ticket_type(self.ticket_type_id)
        if not ticket_type:
            await interaction.followup.send("ticket type not found.", ephemeral=True)
            return

        category = guild.get_channel(TICKET_CATEGORY_ID)
        if not isinstance(category, discord.CategoryChannel):
            await interaction.followup.send(
                "i can't find the configured tickets category. please contact an administrator.",
                ephemeral=True,
            )
            return

        owner_role = discord.utils.get(guild.roles, name=OWNER_ROLE_NAME)
        if owner_role is None:
            await interaction.followup.send(
                "i can't find the configured owner role. please contact an administrator.",
                ephemeral=True,
            )
            return

        active_tickets = store.get_user_tickets(user.id, "open") + store.get_user_tickets(user.id, "hold")
        for ticket in active_tickets:
            existing = guild.get_channel(ticket.get("channel_id") or 0)
            if existing is not None:
                await interaction.followup.send(f"you already have an open ticket: {existing.mention}", ephemeral=True)
                return

        topic_prefix = f"viluna-ticket:{user.id}:"
        legacy_existing = next(
            (ch for ch in category.text_channels if (ch.topic or "").startswith(topic_prefix)),
            None,
        )
        if legacy_existing is not None:
            await interaction.followup.send(f"you already have an open ticket: {legacy_existing.mention}", ephemeral=True)
            return

        if len(category.channels) >= 45:
            await interaction.followup.send("the ticket category is currently full. please contact staff.", ephemeral=True)
            return

        slug = ticket_type_slug(ticket_type["name"])
        existing_numbers = []
        for channel in category.text_channels:
            match = re.fullmatch(rf"(?:closed-|on-hold-)?{re.escape(slug)}-(\d+)", channel.name)
            if match:
                existing_numbers.append(int(match.group(1)))
        ticket_number = max(existing_numbers, default=0) + 1
        channel_name = truncate_discord_text(f"{slug}-{ticket_number}", 100, "ticket")
        ticket_id = f"TICKET-{''.join(random.choices(string.ascii_uppercase + string.digits, k=6))}"

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            owner_role: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            ),
        }

        ping_role = None
        if ticket_type.get("ping_role_id"):
            ping_role = guild.get_role(ticket_type["ping_role_id"])
            if ping_role:
                overwrites[ping_role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                )

        try:
            ticket_channel = await guild.create_text_channel(
                name=channel_name,
                category=category,
                overwrites=overwrites,
                topic=f"{topic_prefix}{slug}",
                reason=f"Viluna {ticket_type['name']} ticket opened by {user}",
            )
        except discord.Forbidden:
            await interaction.followup.send("I need **Manage Channels** to create tickets.", ephemeral=True)
            return
        except discord.HTTPException:
            await interaction.followup.send("I couldn't create the ticket. Please try again shortly.", ephemeral=True)
            return

        safe_title = self.title_input.value.strip()
        safe_description = self.description.value.strip()
        store.create_ticket(
            ticket_id=ticket_id,
            user_id=user.id,
            ticket_type_id=self.ticket_type_id,
            channel_id=ticket_channel.id,
            title=safe_title,
            description=safe_description,
        )

        config = store.get_panel_config()
        accent = parse_hex_color(config.get("accent_color") or config.get("color")) or 0x330AAB
        welcome_text = (config.get("welcome_message") or DEFAULT_WELCOME_MESSAGE).strip()

        embed = discord.Embed(
            title=f"✦ {ticket_type['name']}",
            description=(
                f"created by: {user.mention}\n"
                f"**title:** {safe_title}\n"
                f"**details:** {safe_description}\n\n"
                f"{welcome_text}"
            )[:4096],
            color=accent,
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_footer(text=f"ticket id: {ticket_id}")

        mentions = [owner_role.mention]
        if ping_role and ping_role != owner_role:
            mentions.append(ping_role.mention)
        mentions.append(user.mention)

        await ticket_channel.send(
            content=" ".join(mentions),
            embed=embed,
            view=TicketManagementView(ticket_id),
        )
        await interaction.followup.send(f"your ticket has been created: {ticket_channel.mention}", ephemeral=True)


async def _find_ticket_control_message(channel: discord.TextChannel, bot_user_id: Optional[int]) -> Optional[discord.Message]:
    if not bot_user_id:
        return None
    async for message in channel.history(limit=30, oldest_first=True):
        if message.author.id != bot_user_id:
            continue
        custom_ids = extract_component_custom_ids(message.components)
        if "viluna:ticket:close" in custom_ids:
            return message
    return None


async def _sync_ticket_control_message(
    channel: discord.TextChannel,
    ticket_id: Optional[str],
    bot_user_id: Optional[int] = None,
    source_message: Optional[discord.Message] = None,
) -> None:
    view = TicketManagementView(ticket_id)
    if source_message is not None:
        try:
            await source_message.edit(view=view)
            return
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass
    control_message = await _find_ticket_control_message(channel, bot_user_id)
    if control_message is not None:
        try:
            await control_message.edit(view=view)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass


async def _pause_ticket(
    channel: discord.TextChannel,
    ticket: dict,
    actor: discord.abc.User,
    reason: Optional[str] = None,
    bot_user_id: Optional[int] = None,
    source_message: Optional[discord.Message] = None,
) -> None:
    owner = channel.guild.get_member(ticket["user_id"]) if ticket.get("user_id") else None
    if owner:
        await channel.set_permissions(owner, view_channel=True, send_messages=False, read_message_history=True)

    base_name = channel.name.removeprefix("closed-").removeprefix("on-hold-")
    target_name = truncate_discord_text(f"on-hold-{base_name}", 100, "on-hold-ticket")
    if channel.name != target_name:
        await channel.edit(name=target_name, reason=f"Ticket paused by {actor}")

    if ticket.get("ticket_id"):
        store.update_ticket_status(ticket["ticket_id"], "hold", actor.id)
    await _sync_ticket_control_message(channel, ticket.get("ticket_id"), bot_user_id=bot_user_id, source_message=source_message)

    description = f"this ticket was paused by {actor.mention}."
    if reason:
        description += f"\n\n**reason:** {reason}"
    await channel.send(
        embed=discord.Embed(
            title="ticket paused",
            description=description,
            color=0x330AAB,
            timestamp=datetime.now(timezone.utc),
        )
    )


async def _close_ticket(
    channel: discord.TextChannel,
    ticket: dict,
    actor: discord.abc.User,
    reason: Optional[str] = None,
    delete_channel: bool = False,
    bot_user_id: Optional[int] = None,
    source_message: Optional[discord.Message] = None,
) -> list[bytes]:
    ticket_type_name = None
    if ticket.get("ticket_type_id"):
        tt = store.get_ticket_type(ticket["ticket_type_id"])
        if tt:
            ticket_type_name = tt["name"]

    if delete_channel:
        transcript_parts = await build_ticket_transcript_parts(
            channel,
            ticket,
            ticket_type_name=ticket_type_name,
            exported_by=f"{actor} ({actor.id})",
            reason=reason,
        )
        await channel.delete(reason=f"Viluna ticket closed by {actor}: {(reason or 'no reason')[:400]}")
        if ticket.get("ticket_id"):
            store.delete_ticket(ticket["ticket_id"])
        return transcript_parts

    owner = channel.guild.get_member(ticket["user_id"]) if ticket.get("user_id") else None
    if owner:
        await channel.set_permissions(owner, view_channel=True, send_messages=False, read_message_history=True)

    base_name = channel.name.removeprefix("closed-").removeprefix("on-hold-")
    target_name = truncate_discord_text(f"closed-{base_name}", 100, "closed-ticket")
    if channel.name != target_name:
        await channel.edit(name=target_name, reason=f"Ticket closed by {actor}")

    if ticket.get("ticket_id"):
        store.update_ticket_status(ticket["ticket_id"], "closed", actor.id)
    await _sync_ticket_control_message(channel, ticket.get("ticket_id"), bot_user_id=bot_user_id, source_message=source_message)

    description = f"this ticket was closed by {actor.mention}."
    if reason:
        description += f"\n\n**reason:** {reason}"
    await channel.send(
        embed=discord.Embed(
            title="ticket closed",
            description=description,
            color=0x330AAB,
            timestamp=datetime.now(timezone.utc),
        )
    )
    return []


async def _reopen_ticket(
    channel: discord.TextChannel,
    ticket: dict,
    actor: discord.abc.User,
    bot_user_id: Optional[int] = None,
    source_message: Optional[discord.Message] = None,
) -> None:
    if ticket.get("ticket_id"):
        store.update_ticket_status(ticket["ticket_id"], "open")

    base_name = channel.name.removeprefix("closed-").removeprefix("on-hold-")
    target_name = truncate_discord_text(base_name, 100, "ticket")
    if channel.name != target_name:
        await channel.edit(name=target_name, reason=f"Ticket reopened by {actor}")

    owner = channel.guild.get_member(ticket["user_id"]) if ticket.get("user_id") else None
    if owner:
        await channel.set_permissions(
            owner,
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            attach_files=True,
            embed_links=True,
        )

    await _sync_ticket_control_message(channel, ticket.get("ticket_id"), bot_user_id=bot_user_id, source_message=source_message)
    await channel.send(
        embed=discord.Embed(
            title="ticket reopened",
            description=f"this ticket was reopened by {actor.mention}.",
            color=0x330AAB,
            timestamp=datetime.now(timezone.utc),
        )
    )


class TicketCloseConfirmationView(discord.ui.View):
    """Choices shown after pressing the Close Ticket button."""

    def __init__(self, ticket_id: Optional[str], source_message: Optional[discord.Message] = None):
        super().__init__(timeout=60)
        self.ticket_id = ticket_id
        self.source_message = source_message

    @discord.ui.button(label="close ticket", style=discord.ButtonStyle.secondary)
    async def close_keep_channel(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        ticket = _resolve_ticket_record(interaction.channel, self.ticket_id)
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
                bot_user_id=interaction.client.user.id if interaction.client.user else None,
                source_message=self.source_message,
            )
            await interaction.edit_original_response(content="ticket closed (channel locked).", view=None)
        except discord.Forbidden:
            await interaction.edit_original_response(content="i don't have permission to close this ticket.", view=None)

    @discord.ui.button(label="pause ticket", style=discord.ButtonStyle.secondary)
    async def pause_from_confirm(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        ticket = _resolve_ticket_record(interaction.channel, self.ticket_id)
        if not ticket:
            await interaction.response.edit_message(content="ticket not found.", view=None)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await _pause_ticket(
                interaction.channel,
                ticket,
                interaction.user,
                bot_user_id=interaction.client.user.id if interaction.client.user else None,
                source_message=self.source_message,
            )
            await interaction.edit_original_response(content="ticket paused.", view=None)
        except discord.Forbidden:
            await interaction.edit_original_response(content="i don't have permission to pause this ticket.", view=None)

    @discord.ui.button(label="delete + transcript", style=discord.ButtonStyle.danger)
    async def delete_with_transcript(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        ticket = _resolve_ticket_record(interaction.channel, self.ticket_id)
        if not ticket:
            await interaction.response.edit_message(content="ticket not found.", view=None)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            transcript_parts = await _close_ticket(
                interaction.channel,
                ticket,
                interaction.user,
                delete_channel=True,
                bot_user_id=interaction.client.user.id if interaction.client.user else None,
                source_message=self.source_message,
            )
            total_parts = len(transcript_parts)
            files = [
                discord.File(
                    io.BytesIO(part),
                    filename=build_transcript_filename(ticket.get("ticket_id", "ticket"), idx, total_parts),
                )
                for idx, part in enumerate(transcript_parts[:10], start=1)
            ]
            await interaction.followup.send("ticket deleted. transcript attached.", files=files, ephemeral=True)
        except (discord.Forbidden, discord.HTTPException) as error:
            await interaction.followup.send(f"i couldn't delete this ticket: {error}", ephemeral=True)

    @discord.ui.button(label="cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.edit_message(content="ticket action cancelled.", view=None)


class TicketManagementView(discord.ui.View):
    """Persistent ticket management buttons attached inside ticket channels."""

    def __init__(self, ticket_id: Optional[str] = None):
        super().__init__(timeout=None)
        self.ticket_id = ticket_id
        ticket = store.get_ticket(ticket_id) if ticket_id else None
        self._sync_button_state(ticket["status"] if ticket else "open")

    def _sync_button_state(self, status: str) -> None:
        is_closed = status == "closed"
        is_inactive = status in {"closed", "hold"}
        for child in self.children:
            custom_id = getattr(child, "custom_id", None)
            if custom_id == "viluna:ticket:close":
                child.disabled = is_closed
            elif custom_id == "viluna:ticket:pause":
                child.disabled = is_inactive
            elif custom_id == "viluna:ticket:reopen":
                child.disabled = not is_inactive

    async def _resolve_and_authorize(self, interaction: discord.Interaction, allow_owner: bool = False) -> Optional[dict]:
        if not isinstance(interaction.channel, discord.TextChannel) or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("this control can only be used in a server ticket.", ephemeral=True)
            return None
        ticket = _resolve_ticket_record(interaction.channel, self.ticket_id)
        if not ticket:
            await interaction.response.send_message("this isn't a Viluna ticket channel.", ephemeral=True)
            return None
        owner_id = ticket_owner_id(interaction.channel, ticket)
        if not is_staff(interaction.user) and not (allow_owner and interaction.user.id == owner_id):
            await interaction.response.send_message(
                "only Viluna staff can use this ticket control." if not allow_owner else "only the ticket owner or staff can close this ticket.",
                ephemeral=True,
            )
            return None
        return ticket

    @discord.ui.button(label="close ticket", style=discord.ButtonStyle.danger, custom_id="viluna:ticket:close")
    async def close_ticket(self, interaction: discord.Interaction, _: discord.ui.Button):
        ticket = await self._resolve_and_authorize(interaction, allow_owner=True)
        if not ticket:
            return
        await interaction.response.send_message(
            "choose what you want to do with this ticket:",
            view=TicketCloseConfirmationView(ticket.get("ticket_id"), interaction.message),
            ephemeral=True,
        )

    @discord.ui.button(label="pause ticket", style=discord.ButtonStyle.secondary, custom_id="viluna:ticket:pause")
    async def pause_ticket(self, interaction: discord.Interaction, _: discord.ui.Button):
        ticket = await self._resolve_and_authorize(interaction, allow_owner=False)
        if not ticket or not isinstance(interaction.channel, discord.TextChannel):
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await _pause_ticket(
                interaction.channel,
                ticket,
                interaction.user,
                bot_user_id=interaction.client.user.id if interaction.client.user else None,
                source_message=interaction.message,
            )
            await interaction.followup.send("ticket paused.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("i don't have permission to pause this ticket.", ephemeral=True)

    @discord.ui.button(label="reopen ticket", style=discord.ButtonStyle.secondary, custom_id="viluna:ticket:reopen")
    async def reopen_ticket(self, interaction: discord.Interaction, _: discord.ui.Button):
        ticket = await self._resolve_and_authorize(interaction, allow_owner=False)
        if not ticket or not isinstance(interaction.channel, discord.TextChannel):
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await _reopen_ticket(
                interaction.channel,
                ticket,
                interaction.user,
                bot_user_id=interaction.client.user.id if interaction.client.user else None,
                source_message=interaction.message,
            )
            await interaction.followup.send("ticket reopened.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("i don't have permission to modify this channel.", ephemeral=True)

    @discord.ui.button(label="export transcript", style=discord.ButtonStyle.secondary, custom_id="viluna:ticket:transcript")
    async def export_transcript(self, interaction: discord.Interaction, _: discord.ui.Button):
        ticket = await self._resolve_and_authorize(interaction, allow_owner=False)
        if not ticket or not isinstance(interaction.channel, discord.TextChannel):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ticket_type_name = None
        if ticket.get("ticket_type_id"):
            tt = store.get_ticket_type(ticket["ticket_type_id"])
            if tt:
                ticket_type_name = tt["name"]
        transcript_parts = await build_ticket_transcript_parts(
            interaction.channel,
            ticket,
            ticket_type_name=ticket_type_name,
            exported_by=f"{interaction.user} ({interaction.user.id})",
        )
        total_parts = len(transcript_parts)
        files = [
            discord.File(
                io.BytesIO(part),
                filename=build_transcript_filename(ticket.get("ticket_id", "ticket"), idx, total_parts),
            )
            for idx, part in enumerate(transcript_parts[:10], start=1)
        ]
        await interaction.followup.send(
            f"transcript exported for `{ticket.get('ticket_id', interaction.channel.name)}`.",
            files=files,
            ephemeral=True,
        )


def _build_ticket_panel_editor_embed(status_note: Optional[str] = None) -> discord.Embed:
    """Render an overview of the editable ticket panel settings."""
    config = store.get_panel_config()
    ticket_types = store.get_all_ticket_types()
    accent = parse_hex_color(config.get("accent_color") or config.get("color"))
    embed = discord.Embed(
        title="viluna ticket panel editor",
        description=status_note or "edit the ticket panel's text, color, image, footer, dropdown, or welcome message below. changes apply live.",
        color=accent if accent is not None else 0x330AAB,
    )
    embed.add_field(name="title", value=truncate_discord_text(config.get("title"), 256, "none"), inline=True)
    embed.add_field(name="accent color", value=f"`{format_hex_color(config.get('accent_color') or config.get('color'))}`", inline=True)
    embed.add_field(name="show options list", value="on" if config.get("show_categories", True) else "off", inline=True)
    embed.add_field(name="description", value=truncate_discord_text(config.get("description"), 512, "none"), inline=False)
    embed.add_field(name="footer", value=truncate_discord_text(config.get("footer"), 256, "none"), inline=True)
    embed.add_field(
        name="dropdown placeholder",
        value=truncate_discord_text(config.get("dropdown_placeholder"), 150, "select a reason to open a ticket…"),
        inline=True,
    )
    embed.add_field(name="ticket options", value=f"{len(ticket_types)} configured", inline=True)
    embed.add_field(name="banner image", value=config.get("image_url") or "none", inline=False)

    channel_id = config.get("channel_id")
    message_id = config.get("message_id")
    live_value = f"<#{channel_id}> (`{message_id}`)" if channel_id and message_id else "not posted yet — run `/ticketpanel`"
    embed.add_field(name="live panel message", value=live_value, inline=False)
    return embed


class TicketPanelContentModal(discord.ui.Modal, title="edit ticket panel"):
    """Modal to edit the ticket panel's title, description, color, image, and footer."""

    panel_title = discord.ui.TextInput(label="panel title", style=discord.TextStyle.short, required=True, max_length=256)
    panel_description = discord.ui.TextInput(
        label="panel description",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )
    accent_color = discord.ui.TextInput(
        label="accent color (hex, e.g. #330aab)",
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

    def __init__(self, editor_view: Optional["TicketPanelEditorView"] = None):
        super().__init__()
        self.editor_view = editor_view
        config = store.get_panel_config()
        self.panel_title.default = config.get("title") or ""
        self.panel_description.default = config.get("description") or ""
        self.accent_color.default = format_hex_color(config.get("accent_color") or config.get("color"))
        self.image_url.default = config.get("image_url") or ""
        self.footer.default = config.get("footer") or ""

    async def on_submit(self, interaction: discord.Interaction):
        parsed_color = parse_hex_color(self.accent_color.value)
        if parsed_color is None:
            await interaction.response.send_message(
                "accent color must be a 6-digit hex value like `#330aab`.",
                ephemeral=True,
            )
            return

        try:
            cleaned_image = normalize_image_url(self.image_url.value)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return

        await interaction.response.defer()
        store.save_panel_config(
            title=self.panel_title.value.strip(),
            description=self.panel_description.value.strip(),
            accent_color=f"#{parsed_color:06x}",
            image_url=cleaned_image,
            footer=self.footer.value.strip() or None,
        )
        refreshed, refresh_note = await refresh_live_ticket_panel(interaction.client)
        status_note = f"saved! {refresh_note}" if refreshed else f"saved ({refresh_note})"
        await interaction.edit_original_response(
            embed=_build_ticket_panel_editor_embed(status_note=status_note),
            view=self.editor_view or TicketPanelEditorView(),
        )


class TicketPanelDropdownModal(discord.ui.Modal, title="edit ticket dropdown"):
    """Modal to edit the ticket panel dropdown placeholder."""

    dropdown_placeholder = discord.ui.TextInput(
        label="dropdown placeholder text",
        style=discord.TextStyle.short,
        required=True,
        max_length=150,
    )

    def __init__(self, editor_view: Optional["TicketPanelEditorView"] = None):
        super().__init__()
        self.editor_view = editor_view
        config = store.get_panel_config()
        self.dropdown_placeholder.default = config.get("dropdown_placeholder") or "select a reason to open a ticket…"

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        store.save_panel_config(
            dropdown_placeholder=self.dropdown_placeholder.value.strip() or "select a reason to open a ticket…",
        )
        refreshed, refresh_note = await refresh_live_ticket_panel(interaction.client)
        status_note = f"dropdown updated! {refresh_note}" if refreshed else f"saved ({refresh_note})"
        await interaction.edit_original_response(
            embed=_build_ticket_panel_editor_embed(status_note=status_note),
            view=self.editor_view or TicketPanelEditorView(),
        )


class TicketWelcomeModal(discord.ui.Modal, title="edit ticket welcome message"):
    """Modal to edit the welcome message posted inside newly created tickets."""

    welcome_message = discord.ui.TextInput(
        label="welcome message",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2500,
    )

    def __init__(self, editor_view: Optional["TicketPanelEditorView"] = None):
        super().__init__()
        self.editor_view = editor_view
        config = store.get_panel_config()
        self.welcome_message.default = config.get("welcome_message") or DEFAULT_WELCOME_MESSAGE

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        store.save_panel_config(welcome_message=self.welcome_message.value.strip())
        await interaction.edit_original_response(
            embed=_build_ticket_panel_editor_embed(status_note="ticket welcome message updated!"),
            view=self.editor_view or TicketPanelEditorView(),
        )


class TicketPanelEditorView(discord.ui.View):
    """Interactive editor for the Viluna ticket panel."""

    def __init__(self):
        super().__init__(timeout=600)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_staff(interaction.user):
            await interaction.response.send_message(
                "only Viluna staff can edit the ticket panel.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="edit text & style", style=discord.ButtonStyle.primary)
    async def edit_content(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(TicketPanelContentModal(editor_view=self))

    @discord.ui.button(label="edit dropdown", style=discord.ButtonStyle.secondary)
    async def edit_dropdown(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(TicketPanelDropdownModal(editor_view=self))

    @discord.ui.button(label="edit welcome msg", style=discord.ButtonStyle.secondary)
    async def edit_welcome(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(TicketWelcomeModal(editor_view=self))

    @discord.ui.button(label="toggle options list", style=discord.ButtonStyle.secondary)
    async def toggle_options_list(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer()
        config = store.get_panel_config()
        new_value = not bool(config.get("show_categories", True))
        store.save_panel_config(show_categories=new_value)
        refreshed, refresh_note = await refresh_live_ticket_panel(interaction.client)
        state_label = "on" if new_value else "off"
        note = f"options list turned **{state_label}**. {refresh_note}" if refreshed else f"options list turned **{state_label}** ({refresh_note})"
        await interaction.edit_original_response(embed=_build_ticket_panel_editor_embed(status_note=note), view=self)

    @discord.ui.button(label="refresh live panel", style=discord.ButtonStyle.secondary)
    async def refresh_panel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer()
        refreshed, refresh_note = await refresh_live_ticket_panel(interaction.client)
        prefix = "refreshed!" if refreshed else "refresh skipped:"
        await interaction.edit_original_response(
            embed=_build_ticket_panel_editor_embed(status_note=f"{prefix} {refresh_note}"),
            view=self,
        )

    @discord.ui.button(label="reset defaults", style=discord.ButtonStyle.danger)
    async def reset_defaults(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer()
        store.reset_panel_config()
        refreshed, refresh_note = await refresh_live_ticket_panel(interaction.client)
        note = f"reset to defaults. {refresh_note}" if refreshed else f"reset to defaults ({refresh_note})"
        await interaction.edit_original_response(embed=_build_ticket_panel_editor_embed(status_note=note), view=self)


class TicketSystem(commands.Cog):
    """Customizable ticket panel, types, modals, buttons, and transcripts."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        if COMPONENTS_V2_AVAILABLE:
            bot.add_view(TicketPanelView())
        else:
            bot.add_view(TicketTypeDropdown())
        bot.add_view(TicketManagementView())

    @app_commands.command(name="ticketpanel", description="post the viluna support ticket panel.")
    @app_commands.describe(channel="the channel to post the panel in (defaults to this channel).")
    @app_commands.checks.has_permissions(administrator=True)
    async def ticketpanel(self, interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None):
        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message("choose a server text channel for the panel.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        config = store.get_panel_config()
        old_channel_id = config.get("channel_id")
        old_message_id = config.get("message_id")
        if old_channel_id and old_message_id:
            old_channel = self.bot.get_channel(old_channel_id)
            if old_channel is not None:
                try:
                    old_message = await old_channel.fetch_message(old_message_id)
                    await old_message.delete()
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    pass

        ticket_types = store.get_all_ticket_types()
        try:
            if COMPONENTS_V2_AVAILABLE:
                view = TicketPanelView(config=config, ticket_types=ticket_types)
                message = await target.send(view=view)
            else:
                view = TicketTypeDropdown(ticket_types=ticket_types, placeholder=config.get("dropdown_placeholder"))
                message = await target.send(
                    embed=_build_legacy_ticket_panel_embed(config, ticket_types),
                    view=view,
                )
        except discord.Forbidden:
            await interaction.followup.send(f"i can't send messages in {target.mention}.", ephemeral=True)
            return

        self.bot.add_view(view)
        store.save_panel_config(channel_id=target.id, message_id=message.id)
        await interaction.followup.send(f"ticket panel posted in {target.mention}.", ephemeral=True)

    @app_commands.command(name="editpanel", description="open the interactive viluna ticket panel editor.")
    @app_commands.checks.has_permissions(administrator=True)
    async def editpanel(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            embed=_build_ticket_panel_editor_embed(),
            view=TicketPanelEditorView(),
            ephemeral=True,
        )

    @app_commands.command(name="addtickettype", description="add a new customizable ticket option.")
    @app_commands.describe(
        name="name of the ticket option",
        description="short description shown in the panel and dropdown",
        emoji="optional emoji for the option",
        ping_role="optional role to ping when a ticket of this type opens",
        status="availability status for this option",
    )
    @app_commands.choices(
        status=[
            app_commands.Choice(name="available", value="available"),
            app_commands.Choice(name="waitlist (paused)", value="waitlist"),
            app_commands.Choice(name="closed (unavailable)", value="closed"),
        ]
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def addtickettype(
        self,
        interaction: discord.Interaction,
        name: str,
        description: Optional[str] = None,
        emoji: Optional[str] = None,
        ping_role: Optional[discord.Role] = None,
        status: Optional[app_commands.Choice[str]] = None,
    ):
        row_id = store.add_ticket_type(
            name=name,
            description=description,
            emoji=emoji,
            ping_role_id=ping_role.id if ping_role else None,
            status=status.value if status else "available",
        )
        if row_id is None:
            await interaction.response.send_message(
                f"could not add ticket option `{name}` (it may already exist or be blank).",
                ephemeral=True,
            )
            return
        refreshed, refresh_note = await refresh_live_ticket_panel(self.bot)
        suffix = f" ({refresh_note})" if refreshed else ""
        await interaction.response.send_message(f"added ticket option `{name}`!{suffix}", ephemeral=True)

    @app_commands.command(name="edittickettype", description="edit an existing ticket option.")
    @app_commands.describe(
        current_name="existing ticket option name to edit",
        new_name="new option name",
        description="new option description",
        emoji="new option emoji",
        ping_role="new role to ping when created",
        status="availability status (available, waitlist, or closed)",
        clear_description="remove the option description",
        clear_emoji="remove the option emoji",
        clear_ping_role="remove the ping role",
    )
    @app_commands.choices(
        status=[
            app_commands.Choice(name="available", value="available"),
            app_commands.Choice(name="waitlist (paused)", value="waitlist"),
            app_commands.Choice(name="closed (unavailable)", value="closed"),
        ]
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def edittickettype(
        self,
        interaction: discord.Interaction,
        current_name: str,
        new_name: Optional[str] = None,
        description: Optional[str] = None,
        emoji: Optional[str] = None,
        ping_role: Optional[discord.Role] = None,
        status: Optional[app_commands.Choice[str]] = None,
        clear_description: bool = False,
        clear_emoji: bool = False,
        clear_ping_role: bool = False,
    ):
        ticket_types = store.get_all_ticket_types()
        ticket_type = next((tt for tt in ticket_types if tt["name"].lower() == current_name.lower()), None)
        if not ticket_type:
            await interaction.response.send_message(f"ticket option `{current_name}` not found.", ephemeral=True)
            return

        updates: dict = {}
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
        if status is not None:
            updates["status"] = status.value

        if not updates:
            await interaction.response.send_message("no changes provided.", ephemeral=True)
            return

        if not store.update_ticket_type(ticket_type["id"], **updates):
            await interaction.response.send_message(
                "failed to update ticket option (check for duplicate name).",
                ephemeral=True,
            )
            return

        if status is not None:
            service_key = ticket_type.get("service_key") or ticket_type_slug(ticket_type["name"])
            _sync_availability_file(service_key, status.value)

        refreshed, refresh_note = await refresh_live_ticket_panel(self.bot)
        suffix = f" ({refresh_note})" if refreshed else ""
        await interaction.response.send_message(
            f"updated ticket option `{updates.get('name', ticket_type['name'])}`!{suffix}",
            ephemeral=True,
        )

    @app_commands.command(name="ticketstatus", description="set whether a dropdown ticket option is available, paused/waitlist, or closed.")
    @app_commands.describe(
        option="the ticket dropdown option to update",
        status="available, waitlist (paused), or closed (unavailable)",
    )
    @app_commands.choices(
        status=[
            app_commands.Choice(name="available", value="available"),
            app_commands.Choice(name="waitlist (paused)", value="waitlist"),
            app_commands.Choice(name="closed (unavailable)", value="closed"),
        ]
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def ticketstatus(
        self,
        interaction: discord.Interaction,
        option: str,
        status: app_commands.Choice[str],
    ):
        ticket_types = store.get_all_ticket_types()
        ticket_type = next(
            (tt for tt in ticket_types if tt["name"].lower() == option.strip().lower()),
            None,
        )
        if not ticket_type:
            await interaction.response.send_message(f"ticket option `{option}` not found.", ephemeral=True)
            return

        store.update_ticket_type(ticket_type["id"], status=status.value)
        service_key = ticket_type.get("service_key") or ticket_type_slug(ticket_type["name"])
        _sync_availability_file(service_key, status.value)
        refreshed, refresh_note = await refresh_live_ticket_panel(self.bot)
        suffix = f" ({refresh_note})" if refreshed else ""
        await interaction.response.send_message(
            f"`{ticket_type['name']}` is now **{status.value}**!{suffix}",
            ephemeral=True,
        )

    @ticketstatus.autocomplete("option")
    async def ticketstatus_option_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        query = current.lower().strip()
        return [
            app_commands.Choice(name=tt["name"], value=tt["name"])
            for tt in store.get_all_ticket_types()
            if not query or query in tt["name"].lower()
        ][:25]

    @app_commands.command(name="listtickettypes", description="list all configured ticket options.")
    @app_commands.checks.has_permissions(administrator=True)
    async def listtickettypes(self, interaction: discord.Interaction):
        ticket_types = store.get_all_ticket_types()
        if not ticket_types:
            await interaction.response.send_message("no ticket options configured.", ephemeral=True)
            return

        embed = discord.Embed(title="viluna ticket options", color=0x330AAB)
        for tt in ticket_types:
            ping_role_text = f"<@&{tt['ping_role_id']}>" if tt.get("ping_role_id") else "none"
            status_text = _effective_ticket_type_status(tt)
            value = (
                f"status: **{status_text}**\n"
                f"description: {tt.get('description') or 'none'}\n"
                f"emoji: {tt.get('emoji') or 'none'}\n"
                f"ping role: {ping_role_text}"
            )
            embed.add_field(
                name=f"{tt.get('emoji') or ''} {tt['name']}".strip(),
                value=value,
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="deletetickettype", description="delete a ticket option.")
    @app_commands.describe(name="name of the ticket option to delete")
    @app_commands.checks.has_permissions(administrator=True)
    async def deletetickettype(self, interaction: discord.Interaction, name: str):
        ticket_types = store.get_all_ticket_types()
        ticket_type = next((tt for tt in ticket_types if tt["name"].lower() == name.lower()), None)
        if not ticket_type:
            await interaction.response.send_message(f"ticket option `{name}` not found.", ephemeral=True)
            return

        store.delete_ticket_type(ticket_type["id"])
        refreshed, refresh_note = await refresh_live_ticket_panel(self.bot)
        suffix = f" ({refresh_note})" if refreshed else ""
        await interaction.response.send_message(f"deleted ticket option `{name}`!{suffix}", ephemeral=True)

    @app_commands.command(name="ticketclose", description="close the current ticket.")
    @app_commands.describe(
        reason="optional reason for closing",
        delete_channel="export transcript and delete the channel instead of locking it",
    )
    async def ticketclose(
        self,
        interaction: discord.Interaction,
        reason: Optional[str] = None,
        delete_channel: bool = False,
    ):
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel) or not is_ticket_channel(channel):
            await interaction.response.send_message("this command can only be used inside a Viluna ticket channel.", ephemeral=True)
            return
        ticket = _resolve_ticket_record(channel)
        if not ticket:
            await interaction.response.send_message("this isn't a tracked Viluna ticket channel.", ephemeral=True)
            return
        if not is_staff(interaction.user):
            await interaction.response.send_message("only Viluna staff can use this command.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            transcript_parts = await _close_ticket(
                channel,
                ticket,
                interaction.user,
                reason=reason,
                delete_channel=delete_channel,
                bot_user_id=self.bot.user.id if self.bot.user else None,
            )
            if delete_channel:
                total_parts = len(transcript_parts)
                files = [
                    discord.File(
                        io.BytesIO(part),
                        filename=build_transcript_filename(ticket.get("ticket_id", "ticket"), idx, total_parts),
                    )
                    for idx, part in enumerate(transcript_parts[:10], start=1)
                ]
                await interaction.followup.send("ticket closed and deleted. transcript attached.", files=files, ephemeral=True)
            else:
                await interaction.followup.send("ticket closed (channel locked).", ephemeral=True)
        except (discord.Forbidden, discord.HTTPException) as error:
            await interaction.followup.send(f"i couldn't close this ticket: {error}", ephemeral=True)

    @app_commands.command(name="ticketpause", description="pause (put on hold) the current ticket.")
    @app_commands.describe(reason="optional reason for pausing")
    async def ticketpause(self, interaction: discord.Interaction, reason: Optional[str] = None):
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel) or not is_ticket_channel(channel):
            await interaction.response.send_message("this command can only be used inside a Viluna ticket channel.", ephemeral=True)
            return
        ticket = _resolve_ticket_record(channel)
        if not ticket:
            await interaction.response.send_message("this isn't a tracked Viluna ticket channel.", ephemeral=True)
            return
        if not is_staff(interaction.user):
            await interaction.response.send_message("only Viluna staff can use this command.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await _pause_ticket(
                channel,
                ticket,
                interaction.user,
                reason=reason,
                bot_user_id=self.bot.user.id if self.bot.user else None,
            )
            await interaction.followup.send("ticket paused.", ephemeral=True)
        except (discord.Forbidden, discord.HTTPException) as error:
            await interaction.followup.send(f"i couldn't pause this ticket: {error}", ephemeral=True)

    @app_commands.command(name="ticketreopen", description="reopen a closed or paused ticket.")
    async def ticketreopen(self, interaction: discord.Interaction):
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel) or not is_ticket_channel(channel):
            await interaction.response.send_message("this command can only be used inside a Viluna ticket channel.", ephemeral=True)
            return
        ticket = _resolve_ticket_record(channel)
        if not ticket:
            await interaction.response.send_message("this isn't a tracked Viluna ticket channel.", ephemeral=True)
            return
        if not is_staff(interaction.user):
            await interaction.response.send_message("only Viluna staff can use this command.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await _reopen_ticket(
                channel,
                ticket,
                interaction.user,
                bot_user_id=self.bot.user.id if self.bot.user else None,
            )
            await interaction.followup.send("ticket reopened.", ephemeral=True)
        except (discord.Forbidden, discord.HTTPException) as error:
            await interaction.followup.send(f"i couldn't reopen this ticket: {error}", ephemeral=True)

    @app_commands.command(name="tickettranscript", description="export a transcript of the current ticket.")
    async def tickettranscript(self, interaction: discord.Interaction):
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel) or not is_ticket_channel(channel):
            await interaction.response.send_message("this command can only be used inside a Viluna ticket channel.", ephemeral=True)
            return
        ticket = _resolve_ticket_record(channel)
        if not ticket:
            await interaction.response.send_message("this isn't a tracked Viluna ticket channel.", ephemeral=True)
            return
        if not is_staff(interaction.user):
            await interaction.response.send_message("only Viluna staff can export transcripts.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        ticket_type_name = None
        if ticket.get("ticket_type_id"):
            tt = store.get_ticket_type(ticket["ticket_type_id"])
            if tt:
                ticket_type_name = tt["name"]
        transcript_parts = await build_ticket_transcript_parts(
            channel,
            ticket,
            ticket_type_name=ticket_type_name,
            exported_by=f"{interaction.user} ({interaction.user.id})",
        )
        total_parts = len(transcript_parts)
        files = [
            discord.File(
                io.BytesIO(part),
                filename=build_transcript_filename(ticket.get("ticket_id", "ticket"), idx, total_parts),
            )
            for idx, part in enumerate(transcript_parts[:10], start=1)
        ]
        await interaction.followup.send(
            f"transcript exported for `{ticket.get('ticket_id', channel.name)}`.",
            files=files,
            ephemeral=True,
        )

    @app_commands.command(name="mytickets", description="view your active tickets.")
    async def mytickets(self, interaction: discord.Interaction):
        tickets = store.get_user_tickets(interaction.user.id, "open") + store.get_user_tickets(interaction.user.id, "hold")
        if not tickets:
            await interaction.response.send_message("you have no active tickets.", ephemeral=True)
            return

        embed = discord.Embed(title="active tickets", color=0x330AAB)
        for ticket in tickets[:25]:
            tt = store.get_ticket_type(ticket["ticket_type_id"]) if ticket.get("ticket_type_id") else None
            type_name = tt["name"] if tt else "unknown"
            status_label = "paused" if ticket.get("status") == "hold" else ticket.get("status", "open")
            channel_mention = f"<#{ticket['channel_id']}>" if ticket.get("channel_id") else "channel not found"
            embed.add_field(
                name=f"{ticket['ticket_id']} — {type_name} ({status_label})",
                value=f"**title:** {ticket.get('title') or 'none'}\n**channel:** {channel_mention}",
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="ticketend",
        description="close, pause, or request closure of the current ticket.",
    )
    @app_commands.describe(
        action="what should happen to this ticket",
        reason="the reason for closing, pausing, or requesting closure",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="close with transcript", value="close"),
            app_commands.Choice(name="pause commission", value="pause"),
            app_commands.Choice(name="request to close", value="request"),
        ]
    )
    async def ticketend(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        reason: str,
    ):
        channel = interaction.channel
        member = interaction.user
        if not isinstance(channel, discord.TextChannel) or not is_ticket_channel(channel):
            await interaction.response.send_message(
                "this command can only be used inside a Viluna ticket channel.",
                ephemeral=True,
            )
            return
        ticket = _resolve_ticket_record(channel)
        owner_id = ticket_owner_id(channel, ticket)
        if not isinstance(member, discord.Member) or (
            member.id != BOT_OWNER_ID
            and member.id != owner_id
            and not is_staff(member)
        ):
            await interaction.response.send_message(
                "only the ticket owner or Viluna staff can use this command.",
                ephemeral=True,
            )
            return

        reason = reason.strip()
        if not reason:
            await interaction.response.send_message("please provide a reason.", ephemeral=True)
            return

        if action.value == "pause":
            await interaction.response.defer(ephemeral=True)
            if ticket:
                await _pause_ticket(
                    channel,
                    ticket,
                    member,
                    reason=reason,
                    bot_user_id=self.bot.user.id if self.bot.user else None,
                )
            else:
                await channel.send(
                    f"commision currently on pause.\n\nreason: {reason}",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            await interaction.followup.send("pause message sent in the ticket.", ephemeral=True)
            return

        if action.value == "request":
            owner_prefix = f"<@{owner_id}> " if owner_id else ""
            allowed_mentions = (
                discord.AllowedMentions(users=True, everyone=False, roles=False, replied_user=False)
                if owner_id
                else discord.AllowedMentions.none()
            )
            await channel.send(
                f"{owner_prefix}a request to close this ticket has been made.\n\n"
                f"reason: {reason}\n\nplease confirm when you are ready for it to be closed.",
                allowed_mentions=allowed_mentions,
            )
            await interaction.response.send_message("close request sent in the ticket.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            transcript_parts = await _close_ticket(
                channel,
                ticket or {"ticket_id": channel.name, "user_id": owner_id},
                member,
                reason=reason,
                delete_channel=True,
                bot_user_id=self.bot.user.id if self.bot.user else None,
            )
            total_parts = len(transcript_parts)
            files = [
                discord.File(
                    io.BytesIO(part),
                    filename=build_transcript_filename((ticket or {}).get("ticket_id", channel.name), idx, total_parts),
                )
                for idx, part in enumerate(transcript_parts[:10], start=1)
            ]
            await interaction.followup.send(
                "ticket transcript attached. deleting the ticket channel now.",
                files=files,
                ephemeral=True,
            )
        except (discord.Forbidden, discord.HTTPException, OSError) as error:
            await interaction.followup.send(
                f"i couldn't close this ticket: {error}. the channel was left open.",
                ephemeral=True,
            )

    @ticketpanel.error
    async def ticketpanel_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        message = (
            "you need administrator permission to post the ticket panel."
            if isinstance(error, app_commands.MissingPermissions)
            else "i couldn't post the ticket panel."
        )
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(TicketSystem(bot))
