import discord
from discord.ext import commands
import json
import os
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(dotenv_path=os.path.join(BASE_DIR, ".env"), override=True)

def load_config_file():
    try:
        with open(os.path.join(BASE_DIR, "config.json"), encoding="utf-8") as config_file:
            config = json.load(config_file)
            return config if isinstance(config, dict) else {}
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}


CONFIG = load_config_file()


def setting(name: str, *aliases: str):
    for key in (name, *aliases):
        value = os.getenv(key) or CONFIG.get(key)
        if value:
            return str(value).strip()
    return None

intents = discord.Intents.default()
intents.messages = True
intents.guilds = True
intents.message_content = True

bot = commands.Bot(command_prefix=["!", "."], intents=intents)
bot._viluna_cogs_loaded = False
OWNER_ID = 849354637861191742

message_counter = {}
first_sticky_sent = set()

@bot.check
async def owner_only_prefix(ctx):
    return ctx.author.id == OWNER_ID

async def owner_only_app(interaction: discord.Interaction) -> bool:
    if interaction.user.id == OWNER_ID:
        return True
    if not interaction.response.is_done():
        await interaction.response.send_message("These commands are restricted to the bot owner.", ephemeral=True)
    return False

bot.tree.interaction_check = owner_only_app

@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
    print(f"application command error: {type(error).__name__}: {error}")
    message = "Something went wrong while running that command. Check the bot log."
    if isinstance(error, discord.app_commands.MissingPermissions):
        message = "You do not have permission to use that command."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException as send_error:
        print(f"could not report application command error: {send_error}")

@bot.event
async def on_message(message):
    if message.author == bot.user:
        return
    
    if message.channel.id == 1498089512176324750:
        channel_id = message.channel.id
        if channel_id not in message_counter:
            message_counter[channel_id] = 0
        
        message_counter[channel_id] += 1
        
        if message_counter[channel_id] % 3 == 0:
            sticky_message = await message.channel.send("︵　　**use the slash command /waitlist to add yourself!**　　‿")
            
            if channel_id not in first_sticky_sent:
                first_sticky_sent.add(channel_id)
            else:
                await sticky_message.delete(delay=2)
    
    await bot.process_commands(message)

@bot.event
async def on_ready():
    print(f'logged in as {bot.user}')
    current_dir = os.path.dirname(os.path.abspath(__file__))
    cogs_dir = os.path.join(current_dir, 'cogs')
    
    if not bot._viluna_cogs_loaded:
        for filename in os.listdir(cogs_dir):
            if filename.endswith('.py') and filename != '__init__.py':
                try:
                    await bot.load_extension(f'cogs.{filename[:-3]}')
                    print(f'loaded cog: {filename[:-3]}')
                except Exception as e:
                    print(f'failed to load cog {filename[:-3]}: {e}')
        bot._viluna_cogs_loaded = True

    if not getattr(bot, "_viluna_commands_synced", False):
        try:
            guild_id = setting("DISCORD_GUILD_ID", "GUILD_ID")
            if guild_id:
                guild = discord.Object(id=int(guild_id))
                bot.tree.copy_global_to(guild=guild)
                synced = await bot.tree.sync(guild=guild)
                if bot.user is not None:
                    await bot.http.bulk_upsert_global_commands(bot.user.id, [])
                print(f"synced {len(synced)} command(s) to guild {guild_id}")
            else:
                synced = await bot.tree.sync()
                print(f"synced {len(synced)} global command(s); set DISCORD_GUILD_ID for immediate sync")
            for cmd in synced:
                print(f"  - {cmd.name} ({cmd.type})")
            bot._viluna_commands_synced = True
        except Exception as e:
            print(f"command sync failed: {type(e).__name__}: {e}")

@bot.command(name="book")
async def book(ctx):
    await ctx.send("𓏲 thank you for ordering at my comms shop ! use the /order command to get started ໒꒱")

@bot.command(name="ad")
async def ad(ctx):
    first_ad = """𓂃　  { viluna comms shop }  ──  ୭ৎ　

⤷ free gfx , custom bots , carrds , layouts . . .

゛୨　   **embrace your aesthetic** 　୧  ゛

　  **[discord shop](https://discord.com/invite/cUMCrBVdqG)**
　     **[website](https://viluna.crd.co/)**"""

    second_ad = """**second ad (post 4 perks above) :**


𓂃 　 starbound 2024 • editing help
　　₊ 　  　 scenepacks ﹒audios ﹒more
　₊˚⊹ᰔ    where ur editor dreams await .
╰┈ https://discord.gg/7djVnQevPp"""

    await ctx.send(first_ad)
    await ctx.send(second_ad)

@bot.command(name="refer")
async def refer(ctx):
    message = """︵　　**referring clients**　　‿

1⠀⊹ ⠀create an invite or use .ad to copy my ads

2⠀⊹ ⠀ss you sending the message to someone and place it in this chat

1 join for viluna = 3 extra revsions
1 join for viluna + starbound = 6 extra revisions

the more people , the more revisions!

**the revisions apply to both you and whoever joins (the person must actually join to receive the revisons**"""
    await ctx.send(message)

@bot.command(name="actchat")
async def actchat(ctx):
    message = """︵　　**active chatting in starbound**　　‿

1⠀⊹ ⠀join my server in <#1501270176317050910>

2⠀⊹ ⠀create a ticket or msg here to get active chatting role

every 5 messages is 2 revisions

note: **this revision plan may have your order done faster than some of the other options!**"""
    await ctx.send(message)

bot_token = None
try:
    import sys
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from secure_credentials_loader import get_secure_credentials
    creds = get_secure_credentials('viluna', ['discord_token'])
    bot_token = creds.get('discord_token')
except (ImportError, ValueError):
    pass

if not bot_token:
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
    load_dotenv(dotenv_path=env_path, override=True)
    bot_token = setting("DISCORD_BOT_TOKEN", "DISCORD_TOKEN", "TOKEN")

if not bot_token:
    raise ValueError("error: set DISCORD_BOT_TOKEN in the host variables or viluna/config.json")
bot.run(bot_token)
