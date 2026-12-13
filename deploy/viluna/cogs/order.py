import discord
from discord.ext import commands
from discord import app_commands

class OrderModal(discord.ui.Modal, title="place an order"):
    handles = discord.ui.TextInput(
        label="what's your social media handles?",
        placeholder="instagram and discord works",
        style=discord.TextStyle.short,
        required=True
    )
    
    service = discord.ui.TextInput(
        label="which free service would you like?",
        placeholder="( portfolio for reference logo template )",
        style=discord.TextStyle.short,
        required=True
    )
    
    explanation = discord.ui.TextInput(
        label="explain what you want to see",
        style=discord.TextStyle.paragraph,
        required=True
    )
    
    references = discord.ui.TextInput(
        label="link reference photos here if needed",
        placeholder="(mega or google drive link)",
        style=discord.TextStyle.short,
        required=False
    )

    async def on_submit(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="new order received!",
            color=0xd1a1ff
        )
        
        embed.set_author(name=f"order from {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        
        embed.add_field(name="social media handles", value=self.handles.value, inline=False)
        embed.add_field(name="requested service", value=self.service.value, inline=False)
        embed.add_field(name="explanation", value=self.explanation.value, inline=False)
        
        if self.references.value:
            embed.add_field(name="reference links", value=self.references.value, inline=False)
        
        await interaction.response.send_message("your order has been logged successfully!", embed=embed)

class OrderCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="order", description="place a new order for a free service")
    async def order_command(self, interaction: discord.Interaction):
        await interaction.response.send_modal(OrderModal())

async def setup(bot):
    await bot.add_cog(OrderCog(bot))
