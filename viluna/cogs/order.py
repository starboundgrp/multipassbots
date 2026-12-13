import discord
from discord.ext import commands
from discord import app_commands

FAVORS = {
    "001": "posting my server/shop ads in your server",
    "002": "posting my server/shop ads on other social media",
    "003": "inviting 1 person to my server/shop",
    "004": "work as a staff member in my main server",
    "005": "following the shop's tiktok page",
    "006": "answering a feedback survey",
    "007": "writing a review in <#1495485607248531576>",
    "008": "using shop credits in replacement for favors (TBD)",
}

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
        style=discord.TextStyle.paragraph, # This makes the box larger so they can write a detailed explanation
        required=True
    )
    
    references = discord.ui.TextInput(
        label="link reference photos here if needed",
        placeholder="(mega or google drive link)",
        style=discord.TextStyle.short,
        required=False
    )

    favors_code = discord.ui.TextInput(
        label="favors code",
        placeholder="e.g. 001 x2, 005, 007 x3",
        style=discord.TextStyle.short,
        required=True
    )

    async def on_submit(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="new order received!",
            color=0xd1a1ff # Matching the pastel purple color scheme!
        )
        
        embed.set_author(name=f"order from {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        
        embed.add_field(name="social media handles", value=self.handles.value, inline=False)
        embed.add_field(name="requested service", value=self.service.value, inline=False)
        embed.add_field(name="explanation", value=self.explanation.value, inline=False)
        
        if self.references.value:
            embed.add_field(name="reference links", value=self.references.value, inline=False)

        favor_lines = []
        for entry in self.favors_code.value.split(","):
            entry = entry.strip()
            if not entry:
                continue
            if "x" in entry.lower():
                parts = entry.lower().split("x", 1)
                code = parts[0].strip().upper().zfill(3)
                qty = parts[1].strip()
                qty_display = f"x{qty}"
            else:
                code = entry.strip().upper().zfill(3)
                qty_display = None
            label = FAVORS.get(code, f"unknown code ({code})")
            line = f"`{code}`" + (f" {qty_display}" if qty_display else "") + f" — {label}"
            favor_lines.append(line)
        favor_value = "\n".join(favor_lines) if favor_lines else "none provided"
        embed.add_field(name="favor(s)", value=favor_value, inline=False)

        await interaction.response.send_message("your order has been logged successfully!", embed=embed)

class OrderCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="order", description="place a new order for a free service")
    async def order_command(self, interaction: discord.Interaction):
        await interaction.response.send_modal(OrderModal())

    @app_commands.command(name="finished", description="mark an order as finished")
    async def finished_command(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            "thank you for a successful completion of an order! please react to the message if its okay to close this ticket! (you can always open up another or ask in <#1495485980311027814> for anything), and enjoy ur day/afternoon/night/ etc !!"
        )

async def setup(bot):
    await bot.add_cog(OrderCog(bot))
