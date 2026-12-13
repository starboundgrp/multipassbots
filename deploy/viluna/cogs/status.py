import discord
from discord.ext import commands

class StatusModal(discord.ui.Modal, title="fill out status sheet"):
    logos = discord.ui.TextInput(
        label="static/animated logos",
        placeholder="︎ | ᰔ | ︎",
        max_length=100,
        required=True
    )
    
    web_design = discord.ui.TextInput(
        label="websites / custom carrds",
        placeholder="︎ | ᰔ | ︎",
        max_length=100,
        required=True
    )
    
    servers = discord.ui.TextInput(
        label="server design",
        placeholder="︎ | ᰔ | ︎",
        max_length=100,
        required=True
    )
    
    wallpapers = discord.ui.TextInput(
        label="3d wallpapers",
        placeholder="︎ | ᰔ | ︎",
        max_length=100,
        required=True
    )
    
    video = discord.ui.TextInput(
        label="short form video editing",
        placeholder="︎ | ᰔ | ︎",
        max_length=100,
        required=True
    )

    async def on_submit(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="my current commission status",
            color=0x000000
        )
        embed.add_field(name="static / animated logos", value=self.logos.value, inline=False)
        embed.add_field(name="websites & custom carrds", value=self.web_design.value, inline=False)
        embed.add_field(name="server design", value=self.servers.value, inline=False)
        embed.add_field(name="3d wallpapers", value=self.wallpapers.value, inline=False)
        embed.add_field(name="short form video editing", value=self.video.value, inline=False)
        
        embed.set_footer(text="key: ︎ available to all | ᰔ unavailable to all | ︎ 50/50 (ask creator first)")
        
        channel = interaction.client.get_channel(1416556933690953839)
        if channel:
            await channel.send(embed=embed)
            await interaction.response.edit_message(content="status published to the channel!", view=None)
        else:
            await interaction.response.edit_message(content="couldn't find the target channel (check the id)!", view=None)

class StatusButtonView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None) 

    @discord.ui.button(label="fill out status sheet")
    async def open_modal_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != 849354637861191742:
            return await interaction.response.send_message("only the creator can use this sheet!", ephemeral=True)
            
        await interaction.response.send_modal(StatusModal())

class StatusCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
            
        if message.content.lower().strip() == ".status":
            if message.author.id != 849354637861191742:
                return
                
            view = StatusButtonView()
            await message.channel.send("click below to open the status form:", view=view)

async def setup(bot):
    await bot.add_cog(StatusCog(bot))
