import discord
from discord.ext import commands
from discord import app_commands

class revcheck(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="revcheck", description="check if a user has posted a review")
    async def revcheck_command(self, interaction: discord.Interaction, user: discord.Member):
        channel = self.bot.get_channel(1495485607248531576)
        
        if not channel:
            await interaction.response.send_message("could not find the reviews channel.", ephemeral=True)
            return

        has_posted = False
        async for message in channel.history(limit=100):
            if message.author.id == user.id:
                has_posted = True
                break

        if has_posted:
            await interaction.response.send_message(f"{user.mention} has posted in the channel!")
        else:
            await interaction.response.send_message(f"{user.mention} has not posted a review. send /reminder?")

async def setup(bot):
    await bot.add_cog(revcheck(bot))
