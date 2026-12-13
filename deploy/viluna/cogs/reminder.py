import discord
from discord.ext import commands
from discord import app_commands

class reminder(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="reminder", description="remind a user to post a review")
    async def reminder_command(self, interaction: discord.Interaction, user: discord.Member):
        message = f"""　⸝⸝　hi there {user.mention} !　

 you have not posted a review for your order in <#1495485607248531576> .

⤷ ゛reviews help with how to improve my **free** commissions and to gain trust with other clients! ˎˊ˗

╰┈ failure to do so can lead to refusal of any future services. thank you! """
        await interaction.response.send_message(message)

async def setup(bot):
    await bot.add_cog(reminder(bot))
