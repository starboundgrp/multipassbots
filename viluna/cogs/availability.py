"""Commission availability shared by the Viluna ticket panel."""

import json
import logging
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands


SERVICES = {
    "carrd-strawpage": "carrd / strawpage",
    "server-layouts-design": "server layouts / design",
    "custom-bots": "custom bots",
    "gfx": "gfx",
}
STATUSES = ("available", "waitlist", "closed")
AVAILABILITY_FILE = Path(__file__).with_name("availability.json")
AVAILABILITY_PANEL_FILE = Path(__file__).with_name("availability_panel.json")


def get_availability() -> dict[str, str]:
    """Return saved statuses, falling back safely to available."""
    try:
        saved = json.loads(AVAILABILITY_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        saved = {}
    return {
        service: saved.get(service) if saved.get(service) in STATUSES else "available"
        for service in SERVICES
    }


def get_service_status(service: str) -> str:
    return get_availability().get(service, "available")


def load_panel_location() -> dict:
    try:
        return json.loads(AVAILABILITY_PANEL_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_panel_location(channel_id: int, message_id: int) -> None:
    AVAILABILITY_PANEL_FILE.write_text(
        json.dumps({"channel_id": channel_id, "message_id": message_id}, indent=2) + "\n",
        encoding="utf-8",
    )


def availability_embed(statuses: dict[str, str]) -> discord.Embed:
    embed = discord.Embed(title="current availability", color=0x330AAB)
    for service, label in SERVICES.items():
        embed.add_field(name=label, value=statuses[service], inline=False)
    return embed


class AvailabilityCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="availability", description="set the availability of viluna services.")
    @app_commands.describe(
        carrd_strawpage="availability for carrd and strawpage orders.",
        server_layouts_design="availability for server layouts and design.",
        custom_bots="availability for custom bot orders.",
        gfx="availability for graphics orders.",
    )
    @app_commands.choices(
        carrd_strawpage=[app_commands.Choice(name=status, value=status) for status in STATUSES],
        server_layouts_design=[app_commands.Choice(name=status, value=status) for status in STATUSES],
        custom_bots=[app_commands.Choice(name=status, value=status) for status in STATUSES],
        gfx=[app_commands.Choice(name=status, value=status) for status in STATUSES],
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def availability(
        self,
        interaction: discord.Interaction,
        carrd_strawpage: app_commands.Choice[str],
        server_layouts_design: app_commands.Choice[str],
        custom_bots: app_commands.Choice[str],
        gfx: app_commands.Choice[str],
    ):
        await interaction.response.defer(ephemeral=True)
        statuses = {
            "carrd-strawpage": carrd_strawpage.value,
            "server-layouts-design": server_layouts_design.value,
            "custom-bots": custom_bots.value,
            "gfx": gfx.value,
        }
        try:
            AVAILABILITY_FILE.write_text(json.dumps(statuses, indent=2) + "\n", encoding="utf-8")
        except OSError:
            logging.exception("Could not save availability settings")
            await interaction.followup.send(
                "I couldn't save availability settings. Check the bot's file permissions.",
                ephemeral=True,
            )
            return
        embed = availability_embed(statuses)
        location = load_panel_location()
        try:
            panel_channel_id = int(location.get("channel_id", 0))
            panel_message_id = int(location.get("message_id", 0))
        except (TypeError, ValueError):
            panel_channel_id = panel_message_id = 0
        panel_channel = self.bot.get_channel(panel_channel_id) if panel_channel_id else None
        if panel_channel is None and panel_channel_id:
            try:
                panel_channel = await self.bot.fetch_channel(panel_channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException, ValueError):
                panel_channel = None
        if isinstance(panel_channel, discord.TextChannel) and panel_message_id:
            try:
                message = await panel_channel.fetch_message(panel_message_id)
                await message.edit(embed=embed)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
            else:
                await interaction.followup.send("availability updated.", ephemeral=True)
                return

        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.followup.send("choose a text channel to post availability.", ephemeral=True)
            return
        message = await interaction.channel.send(embed=embed)
        try:
            save_panel_location(interaction.channel.id, message.id)
        except OSError:
            logging.exception("Could not save availability panel location")
        await interaction.followup.send("availability posted.", ephemeral=True)

    @app_commands.command(name="poststatus", description="post the current availability in a channel.")
    @app_commands.describe(channel="the channel to post the availability embed in")
    @app_commands.checks.has_permissions(administrator=True)
    async def poststatus(self, interaction: discord.Interaction, channel: discord.TextChannel):
        await interaction.response.defer(ephemeral=True)
        try:
            message = await channel.send(embed=availability_embed(get_availability()))
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send("i can't post in that channel.", ephemeral=True)
            return
        try:
            save_panel_location(channel.id, message.id)
        except OSError:
            logging.exception("Could not save availability panel location")
        await interaction.followup.send(f"availability posted in {channel.mention}.", ephemeral=True)

    @availability.error
    async def availability_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        message = "You need administrator permission to change availability." if isinstance(error, app_commands.MissingPermissions) else "I couldn't update availability."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)

    @poststatus.error
    async def poststatus_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        message = "You need administrator permission to post availability." if isinstance(error, app_commands.MissingPermissions) else "I couldn't post availability."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(AvailabilityCog(bot))
