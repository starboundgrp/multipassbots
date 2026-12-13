"""Persistent service waitlists for Viluna."""

import json
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from .availability import SERVICES


QUEUE_FILE = Path(__file__).with_name("waitlist_queue.json")
WAITLIST_CHANNEL_ID = 1498089512176324750
SERVICE_CHOICES = [app_commands.Choice(name=label, value=service) for service, label in SERVICES.items()]
EDIT_ACTIONS = [
    app_commands.Choice(name="move", value="move"),
    app_commands.Choice(name="remove", value="remove"),
]


def load_queues() -> dict[str, list[dict]]:
    try:
        saved = json.loads(QUEUE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        saved = {}
    return {service: saved.get(service, []) for service in SERVICES}


def save_queues(queues: dict[str, list[dict]]) -> None:
    QUEUE_FILE.write_text(json.dumps(queues, indent=2) + "\n", encoding="utf-8")


class Waitlist(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def notify_next_person(self, service: str, queue: list[dict]) -> None:
        if not queue:
            return
        next_user_id = queue[0]["user_id"]
        message = f"your turn is up for the {SERVICES[service]} waitlist. please make a ticket to continue."
        try:
            user = self.bot.get_user(next_user_id) or await self.bot.fetch_user(next_user_id)
            await user.send(message)
            return
        except (discord.Forbidden, discord.HTTPException):
            pass
        channel = self.bot.get_channel(WAITLIST_CHANNEL_ID)
        if isinstance(channel, discord.TextChannel):
            await channel.send(f"<@{next_user_id}> {message}")

    @app_commands.command(name="waitlist", description="join a service waitlist")
    @app_commands.describe(username="the name to use for your order", service="the service you want")
    @app_commands.choices(service=SERVICE_CHOICES)
    async def waitlist_command(
        self, interaction: discord.Interaction, username: str, service: app_commands.Choice[str],
    ):
        queues = load_queues()
        queue = queues[service.value]
        existing_position = next((index for index, entry in enumerate(queue, start=1) if entry["user_id"] == interaction.user.id), None)
        if existing_position:
            await interaction.response.send_message(
                f"you are already number {existing_position} in the waitlist queue.", ephemeral=True,
            )
            return

        queue.append({"user_id": interaction.user.id, "username": username})
        save_queues(queues)
        position = len(queue)
        await interaction.response.send_message(
            f"you have been added to the {service.name} waitlist at number {position}.", ephemeral=True,
        )

        channel = self.bot.get_channel(WAITLIST_CHANNEL_ID)
        if isinstance(channel, discord.TextChannel):
            await channel.send(f"{interaction.user.mention} joined the {service.name} waitlist at number {position}.")

    @app_commands.command(name="checkqueue", description="check your place in a waitlist queue")
    @app_commands.describe(service="the service queue to check")
    @app_commands.choices(service=SERVICE_CHOICES)
    async def checkqueue(self, interaction: discord.Interaction, service: app_commands.Choice[str]):
        queue = load_queues()[service.value]
        position = next((index for index, entry in enumerate(queue, start=1) if entry["user_id"] == interaction.user.id), None)
        if position is None:
            await interaction.response.send_message("you are not currently in this waitlist queue.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"you are currently number {position} in the waitlist queue. you will be notified when your turn is up.",
            ephemeral=True,
        )

    @app_commands.command(name="editqueue", description="move or remove someone from a waitlist queue")
    @app_commands.describe(service="the service queue to manage", member="the queue member to manage", action="move or remove", position="new position when moving a member")
    @app_commands.choices(service=SERVICE_CHOICES, action=EDIT_ACTIONS)
    @app_commands.checks.has_permissions(administrator=True)
    async def editqueue(
        self, interaction: discord.Interaction, service: app_commands.Choice[str], member: discord.Member,
        action: app_commands.Choice[str], position: app_commands.Range[int, 1, 999] | None = None,
    ):
        queues = load_queues()
        queue = queues[service.value]
        current_index = next((index for index, entry in enumerate(queue) if entry["user_id"] == member.id), None)
        if current_index is None:
            await interaction.response.send_message("that member is not in this waitlist queue.", ephemeral=True)
            return

        entry = queue.pop(current_index)
        if action.value == "remove":
            save_queues(queues)
            if current_index == 0:
                await self.notify_next_person(service.value, queue)
            await interaction.response.send_message(f"removed {member.mention} from the {service.name} waitlist queue.", ephemeral=True)
            return
        if position is None:
            await interaction.response.send_message("provide a new position when moving a queue member.", ephemeral=True)
            return

        new_index = min(position - 1, len(queue))
        queue.insert(new_index, entry)
        save_queues(queues)
        await interaction.response.send_message(
            f"moved {member.mention} to number {new_index + 1} in the {service.name} waitlist queue.", ephemeral=True,
        )

    @editqueue.error
    async def editqueue_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        message = "you need administrator permission to manage the queue." if isinstance(error, app_commands.MissingPermissions) else "i couldn't update the queue."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Waitlist(bot))
