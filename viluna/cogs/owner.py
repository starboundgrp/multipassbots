import discord
from discord.ext import commands
from discord import app_commands
import asyncio

def is_owner():
    def predicate(interaction: discord.Interaction) -> bool:
        return interaction.user.id == 849354637861191742
    return app_commands.check(predicate)

class OwnerCommands(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_tasks = {}

    @app_commands.command(name="waittime", description="Starts pinging you in this channel every other day.")
    @is_owner()
    async def waittime(self, interaction: discord.Interaction):
        channel_id = interaction.channel_id
        
        if channel_id in self.active_tasks:
            self.active_tasks[channel_id].cancel()
            del self.active_tasks[channel_id]
            await interaction.response.send_message("stopped the waittime ping in this channel.", ephemeral=True)
            return
            
        async def ping_loop():
            try:
                while True:
                    await asyncio.sleep(48 * 3600) # 48 hours
                    channel = self.bot.get_channel(channel_id)
                    if channel:
                        await channel.send(f"<@{interaction.user.id}> this is your waittime reminder!")
            except asyncio.CancelledError:
                pass
                
        self.active_tasks[channel_id] = self.bot.loop.create_task(ping_loop())
        await interaction.response.send_message("i will now ping you in this channel every other day!", ephemeral=True)

    @app_commands.command(name="announce", description="Announce a message to a specific channel.")
    @is_owner()
    async def announce(self, interaction: discord.Interaction, message: str):
        channel = self.bot.get_channel(1416566127643070495)
        if channel:
            formatted_message = f"𓂃　  {{ announcements incoming . . . }}\n⤷ {message}"
            await channel.send(formatted_message)
            await interaction.response.send_message("message sent to the announcement channel!", ephemeral=True)
        else:
            await interaction.response.send_message("could not find the announcement channel.", ephemeral=True)

    @waittime.error
    @announce.error
    async def owner_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.CheckFailure):
            await interaction.response.send_message("you do not have permission to use this command.", ephemeral=True)
        else:
            await interaction.response.send_message(f"an error occurred: {error}", ephemeral=True)

async def setup(bot: commands.Bot):
    await bot.add_cog(OwnerCommands(bot))
