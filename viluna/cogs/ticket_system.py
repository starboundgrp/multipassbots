"""Persistent support-ticket panel for the Viluna Discord bot."""

import json
import io
import re
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from .availability import get_service_status


PANEL_TITLE = "✦ viluna support"
PANEL_DESCRIPTION = "need a hand? choose the reason for your ticket below and someone will assist you soon. please include all relevant details in your first message."
EMBED_COLOR = 0x330AAB
OWNER_ROLE_NAME = "owna !"
TICKET_CATEGORY_ID = 1505674059357356042
BOT_OWNER_ID = 849354637861191742
TICKET_NAME_PREFIXES = {
    "carrd-strawpage": "carrd",
    "server-layouts-design": "server",
    "custom-bots": "bots",
    "gfx": "gfx",
}
PANEL_CONFIG_FILE = Path(__file__).with_name("ticket_panel.json")
TICKET_WELCOME_MESSAGE = """thanks for making an order!

use the /botorder command for custom bots
use the /carrdorder command for custom carrds
use the /order command for custom gfx and other services

**for the favor codes section, choose from this list and type in the corresponding numbers**

posting my server/shop ads in your server (001)
posting my server/shop ads on other social media (002, template listed in next section)
inviting 1 person to my server/shop (003)
work as a staff member in my main server (004)
following the shop's tiktok page (005)
answering a feedback survey (006)
writing a review in ⁠┊reviews (007)
paying with robux / decor / boosts / kofi (put "00?")
using shop credits in replacement for favor (tbd)"""


def load_panel_config() -> dict:
    defaults = {"title": PANEL_TITLE, "description": PANEL_DESCRIPTION, "color": EMBED_COLOR, "image_url": None}
    try:
        saved = json.loads(PANEL_CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        saved = {}
    return {key: saved.get(key, value) for key, value in defaults.items()} | {
        key: saved[key] for key in ("channel_id", "message_id") if key in saved
    }


def save_panel_config(config: dict) -> None:
    PANEL_CONFIG_FILE.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def panel_embed(config: dict) -> discord.Embed:
    embed = discord.Embed(title=config["title"], description=config["description"], color=config["color"])
    if config.get("image_url"):
        embed.set_image(url=config["image_url"])
    return embed


def parse_color(color: str) -> int | None:
    value = color.removeprefix("#")
    if len(value) != 6 or any(char not in "0123456789abcdefABCDEF" for char in value):
        return None
    return int(value, 16)


def format_embed_text(text: str) -> str:
    """Keep the line spacing entered in the panel editor."""
    return text.lower()


def ticket_owner_id(channel: discord.abc.GuildChannel) -> int | None:
    """Read the ticket creator from this cog's channel topic."""
    if not channel.topic:
        return None
    match = re.fullmatch(r"viluna-ticket:(\d+):[a-z-]+", channel.topic)
    return int(match.group(1)) if match else None


def is_staff(member: discord.Member) -> bool:
    return member.guild_permissions.manage_channels or any(
        role.name == OWNER_ROLE_NAME for role in member.roles
    )


def is_ticket_channel(channel: discord.abc.GuildChannel) -> bool:
    """Accept current and older ticket channels in the configured category."""
    if not isinstance(channel, discord.TextChannel):
        return False
    if channel.category_id == TICKET_CATEGORY_ID:
        return True
    if ticket_owner_id(channel) is not None:
        return True
    return any(
        re.fullmatch(rf"{re.escape(prefix)}-\d+", channel.name)
        for prefix in TICKET_NAME_PREFIXES.values()
    )


def _transcript_filename(channel: discord.TextChannel) -> str:
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "-", channel.name).strip("-")[:70]
    return f"{safe_name or 'ticket'}-transcript.txt"


async def build_ticket_transcript(
    channel: discord.TextChannel,
    closed_by: discord.Member,
    reason: str,
) -> bytes:
    """Create a readable plain-text transcript for a ticket channel."""
    lines = [
        "VILUNA TICKET TRANSCRIPT",
        f"channel: {channel.name} ({channel.id})",
        f"closed by: {closed_by} ({closed_by.id})",
        f"closed at: {datetime.now(timezone.utc).isoformat()}",
        f"reason: {reason}",
        "",
    ]

    async for message in channel.history(limit=None, oldest_first=True):
        timestamp = message.created_at.astimezone(timezone.utc).isoformat()
        content = message.clean_content.strip() or "[no text]"
        lines.append(f"[{timestamp}] {message.author} ({message.author.id}): {content}")
        for attachment in message.attachments:
            lines.append(f"  attachment: {attachment.filename} - {attachment.url}")
        for embed in message.embeds:
            if embed.title:
                lines.append(f"  embed title: {embed.title}")
            if embed.description:
                lines.append(f"  embed description: {embed.description}")

    transcript = "\n".join(lines).encode("utf-8", errors="replace")
    max_size = 8 * 1024 * 1024
    if len(transcript) > max_size:
        marker = b"\n\n[transcript truncated at 8 MiB]\n"
        transcript = transcript[: max_size - len(marker)] + marker
    return transcript


class CloseConfirmation(discord.ui.View):
    def __init__(self, ticket_channel: discord.TextChannel):
        super().__init__(timeout=60)
        self.ticket_channel = ticket_channel

    @discord.ui.button(label="Close ticket", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.edit_message(content="Closing this ticket…", view=None)
        await self.ticket_channel.delete(reason=f"Ticket closed by {interaction.user}")

    @discord.ui.button(label="Keep open", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.edit_message(content="Ticket left open.", view=None)


class TicketControls(discord.ui.View):
    """Persistent controls shown inside every ticket."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Close ticket", style=discord.ButtonStyle.danger,
                       custom_id="viluna:ticket:close")
    async def close_ticket(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not isinstance(interaction.channel, discord.TextChannel) or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("This control can only be used in a server ticket.", ephemeral=True)
            return

        owner_id = ticket_owner_id(interaction.channel)
        if owner_id is None:
            await interaction.response.send_message("This isn't a Viluna ticket channel.", ephemeral=True)
            return
        if interaction.user.id != owner_id and not is_staff(interaction.user):
            await interaction.response.send_message("Only the ticket owner or staff can close this ticket.", ephemeral=True)
            return

        await interaction.response.send_message(
            "Are you sure you want to close this ticket?", ephemeral=True,
            view=CloseConfirmation(interaction.channel),
        )


class TicketSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="carrd / strawpage", value="carrd-strawpage",
                                 description="order a carrd or strawpage."),
            discord.SelectOption(label="server layouts / design", value="server-layouts-design",
                                 description="order a discord server layout or design."),
            discord.SelectOption(label="custom bots", value="custom-bots",
                                 description="order a custom discord bot."),
            discord.SelectOption(label="gfx", value="gfx",
                                 description="order photo or video graphics."),
        ]
        super().__init__(placeholder="Select a reason to open a ticket…", options=options,
                         custom_id="viluna:ticket:reason")

    async def callback(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Tickets can only be opened in a server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)

        guild = interaction.guild
        user = interaction.user
        reason = self.values[0]
        availability = get_service_status(reason)
        if availability == "waitlist":
            await interaction.followup.send(
                "this option is currently by waitlist! please use the `/waitlist` command to add yourself to the queue.",
                ephemeral=True,
            )
            return
        if availability == "closed":
            await interaction.followup.send(
                "this option is currently not available! please use the `/waitlist` command to add yourself, "
                "and get the availability role to be notified when it opens back up.",
                ephemeral=True,
            )
            return
        category = guild.get_channel(TICKET_CATEGORY_ID)
        owner_role = discord.utils.get(guild.roles, name=OWNER_ROLE_NAME)

        if not isinstance(category, discord.CategoryChannel):
            await interaction.followup.send("i can't find the configured tickets category. please contact an administrator.", ephemeral=True)
            return
        if owner_role is None:
            await interaction.followup.send("i can't find the configured owner role. please contact an administrator.", ephemeral=True)
            return

        topic_prefix = f"viluna-ticket:{user.id}:"
        existing = next((channel for channel in category.text_channels if (channel.topic or "").startswith(topic_prefix)), None)
        if existing:
            await interaction.followup.send(f"You already have an open ticket: {existing.mention}", ephemeral=True)
            return

        name_prefix = TICKET_NAME_PREFIXES[reason]
        existing_numbers = []
        for channel in category.text_channels:
            match = re.fullmatch(rf"{re.escape(name_prefix)}-(\d+)", channel.name)
            if match:
                existing_numbers.append(int(match.group(1)))
        ticket_name = f"{name_prefix}-{max(existing_numbers, default=0) + 1}"

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                              attach_files=True, embed_links=True),
        }
        overwrites[owner_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)

        try:
            ticket_channel = await guild.create_text_channel(
                name=ticket_name, category=category, overwrites=overwrites,
                topic=f"{topic_prefix}{reason}", reason=f"Viluna {reason} ticket opened by {user}",
            )
        except discord.Forbidden:
            await interaction.followup.send("I need **Manage Channels** to create tickets.", ephemeral=True)
            return
        except discord.HTTPException:
            await interaction.followup.send("I couldn't create the ticket. Please try again shortly.", ephemeral=True)
            return

        label = next(option.label for option in self.options if option.value == reason)
        embed = discord.Embed(title=f"✦ {label}", color=EMBED_COLOR,
                              description=TICKET_WELCOME_MESSAGE)
        await ticket_channel.send(content=owner_role.mention, embed=embed, view=TicketControls())
        await interaction.followup.send(f"Your ticket has been created: {ticket_channel.mention}", ephemeral=True)


class TicketPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketSelect())


class EditPanelModal(discord.ui.Modal, title="edit ticket panel"):
    def __init__(self, cog: "TicketSystem"):
        super().__init__()
        self.cog = cog
        config = load_panel_config()
        self.panel_title = discord.ui.TextInput(label="panel title", default=config["title"], max_length=256)
        self.description = discord.ui.TextInput(
            label="panel description", default=config["description"],
            style=discord.TextStyle.paragraph, max_length=4000,
        )
        self.color = discord.ui.TextInput(label="hex color", default=f"#{config['color']:06x}", max_length=7)
        self.image_url = discord.ui.TextInput(
            label="image url (leave blank for no image)", default=config.get("image_url") or "",
            required=False, max_length=4000,
        )
        self.add_item(self.panel_title)
        self.add_item(self.description)
        self.add_item(self.color)
        self.add_item(self.image_url)

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.save_panel_edit(
            interaction, self.panel_title.value, self.description.value,
            self.color.value, self.image_url.value,
        )


class TicketSystem(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        bot.add_view(TicketPanel())
        bot.add_view(TicketControls())

    @app_commands.command(name="ticketpanel", description="post the viluna support ticket panel.")
    @app_commands.describe(channel="the channel to post the panel in (defaults to this channel).")
    @app_commands.checks.has_permissions(administrator=True)
    async def ticketpanel(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message("Choose a server text channel for the panel.", ephemeral=True)
            return
        config = load_panel_config()
        try:
            message = await target.send(embed=panel_embed(config), view=TicketPanel())
        except discord.Forbidden:
            await interaction.response.send_message(f"I can't send messages in {target.mention}.", ephemeral=True)
            return
        config.update(channel_id=target.id, message_id=message.id)
        save_panel_config(config)
        await interaction.response.send_message(f"ticket panel posted in {target.mention}.", ephemeral=True)

    @app_commands.command(name="editpanel", description="edit the viluna ticket panel.")
    @app_commands.checks.has_permissions(administrator=True)
    async def editpanel(self, interaction: discord.Interaction):
        await interaction.response.send_modal(EditPanelModal(self))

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
        if not isinstance(member, discord.Member) or (
            member.id != BOT_OWNER_ID
            and member.id != ticket_owner_id(channel)
            and not is_staff(member)
        ):
            await interaction.response.send_message(
                "only the ticket owner or Viluna staff can use this command.",
                ephemeral=True,
            )
            return

        reason = reason.strip()
        if not reason:
            await interaction.response.send_message(
                "please provide a reason.",
                ephemeral=True,
            )
            return

        if action.value == "pause":
            await channel.send(
                f"commision currently on pause.\n\nreason: {reason}",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            await interaction.response.send_message("pause message sent in the ticket.", ephemeral=True)
            return

        if action.value == "request":
            owner_id = ticket_owner_id(channel)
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
            transcript = await build_ticket_transcript(channel, member, reason)
            await interaction.followup.send(
                "ticket transcript attached. deleting the ticket channel now.",
                file=discord.File(io.BytesIO(transcript), filename=_transcript_filename(channel)),
                ephemeral=True,
            )
            await channel.delete(reason=f"Viluna ticket closed by {member}: {reason[:400]}")
        except (discord.Forbidden, discord.HTTPException, OSError) as error:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    f"I couldn't close this ticket: {error}",
                    ephemeral=True,
                )
            else:
                await interaction.followup.send(
                    f"I couldn't close this ticket: {error}. The channel was left open.",
                    ephemeral=True,
                )

    async def save_panel_edit(
        self, interaction: discord.Interaction, title: str, description: str, color: str, image_url: str,
    ):
        config = load_panel_config()
        parsed_color = parse_color(color)
        if parsed_color is None:
            await interaction.response.send_message("color must be a six-digit hex value, such as `#330aab`.", ephemeral=True)
            return
        if image_url and not image_url.startswith(("https://", "http://")):
            await interaction.response.send_message("image url must start with `https://` or `http://`.", ephemeral=True)
            return
        config["title"] = format_embed_text(title)
        config["description"] = format_embed_text(description)
        config["color"] = parsed_color
        config["image_url"] = image_url or None
        save_panel_config(config)

        channel = self.bot.get_channel(config.get("channel_id", 0))
        if isinstance(channel, discord.TextChannel):
            try:
                message = await channel.fetch_message(config["message_id"])
                await message.edit(embed=panel_embed(config), view=TicketPanel())
            except (discord.NotFound, discord.Forbidden, discord.HTTPException, KeyError):
                await interaction.response.send_message("panel settings saved. post a new panel with `/ticketpanel` to apply them.", ephemeral=True)
                return
            await interaction.response.send_message("ticket panel updated.", ephemeral=True)
            return
        await interaction.response.send_message("panel settings saved. post a new panel with `/ticketpanel` to apply them.", ephemeral=True)

    @ticketpanel.error
    async def ticketpanel_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        message = "You need administrator permission to post the ticket panel." if isinstance(error, app_commands.MissingPermissions) else "I couldn't post the ticket panel."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(TicketSystem(bot))
