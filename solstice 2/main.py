import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import error_logger
error_logger.setup()

import discord
from discord import app_commands, Interaction
from discord.ext import commands, tasks
import random
import string
import os
import aiohttp
from urllib.parse import urlparse, unquote
import json
import time
from aiohttp import web
from dashboard import Dashboard
from dotenv import load_dotenv
from utils import sanitize_text, load_json, save_json

load_dotenv() # Load variables from .env file

script_dir = os.path.dirname(os.path.abspath(__file__))

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
BOT_OWNER_ID = os.getenv("BOT_OWNER_ID")

if not BOT_OWNER_ID:
    try:
        from utils import load_json
        config = load_json(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"))
        BOT_OWNER_ID = config.get("BOT_OWNER_ID")
    except Exception:
        pass

SUGGESTION_CHANNEL_ID = int(os.getenv("SUGGESTION_CHANNEL_ID", 0))
PRESET_APPROVAL_CHANNEL_ID = int(os.getenv("PRESET_APPROVAL_CHANNEL_ID", 0))
PRESET_MODERATOR_ROLE_ID = int(os.getenv("PRESET_MODERATOR_ROLE_ID", 0))
SHINE_CHANNEL_ID = int(os.getenv("SHINE_CHANNEL_ID", 0))
HELP_CHANNEL_ID = int(os.getenv("HELP_CHANNEL_ID", 0))
OPINIONS_CHANNEL_ID = int(os.getenv("OPINIONS_CHANNEL_ID", 0))
RESOURCE_REQUEST_CHANNEL_ID = int(os.getenv("RESOURCE_REQUEST_CHANNEL_ID", 0))
STAFF_APPLY_CHANNEL_ID = int(os.getenv("STAFF_APPLY_CHANNEL_ID", 0))
SUPERNOVA_INFO_CHANNEL_ID = int(os.getenv("SUPERNOVA_INFO_CHANNEL_ID", 0))
SUPERNOVA_APPROVAL_CHANNEL_ID = int(os.getenv("SUPERNOVA_APPROVAL_CHANNEL_ID", 0))
OPINIONS_ROLE_ID = int(os.getenv("OPINIONS_ROLE_ID", 0))
WORK_AD_THREAD_ID = int(os.getenv("WORK_AD_THREAD_ID", 0))
WORK_AD_CHANNEL_ID = int(os.getenv("WORK_AD_CHANNEL_ID", 0))
WORK_AD_APPROVAL_CHANNEL_ID = int(os.getenv("WORK_AD_APPROVAL_CHANNEL_ID", 0))

MASTERLIST_FILE = os.path.join(script_dir, "masterlist.json")
CUSTOM_COMMANDS_FILE = os.path.join(script_dir, "commands.json") # New: Path to custom commands file
EDITJAR_FILE = os.path.join(script_dir, "editjar.json")
SCENEPACKS_FILE = os.path.join(script_dir, "scenepacks.json")
AUDIOS_FILE = os.path.join(script_dir, "audios.json")
CONFIG_FILE = os.path.join(script_dir, "config.json")
STAR_POINTS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "star_points.json")  # Shared with Bot4
EMOJIS = ["", "", "", "", "", "", "️", ""]

def load_config():
    """Loads channel configuration from config.json."""
    return load_json(CONFIG_FILE)

def save_config(data: dict):
    """Saves channel configuration to config.json."""
    save_json(CONFIG_FILE, data)

def get_channel_id(channel_name: str):
    """Get a channel ID from the config by name."""
    config = load_config()
    return config.get(channel_name, 0)

def set_channel_id(channel_name: str, channel_id: int):
    """Set a channel ID in the config."""
    config = load_config()
    config[channel_name] = channel_id
    save_config(config)

def load_star_points():
    """Loads star points from the shared JSON file with retry logic."""
    return load_json(STAR_POINTS_PATH)

def save_star_points(data: dict):
    """Saves star points to the shared JSON file atomically with retry logic."""
    str_data = {str(k): v for k, v in data.items()}
    save_json(STAR_POINTS_PATH, str_data)

intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True
intents.members = True

class MyBot(commands.Bot):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.config = {
            "BOT_OWNER_ID": BOT_OWNER_ID,
            "DASHBOARD_CLIENT_ID": os.getenv("DASHBOARD_CLIENT_ID"),
            "DASHBOARD_CLIENT_SECRET": os.getenv("DASHBOARD_CLIENT_SECRET"),
            "DASHBOARD_REDIRECT_URI": os.getenv("DASHBOARD_REDIRECT_URI"),
            "DASHBOARD_SECRET_KEY": os.getenv("DASHBOARD_SECRET_KEY"),
        }
        self.session = None
        self.web_server = None
        self.custom_commands = self.load_custom_commands() # New: Load custom commands
        self.sticky_messages = {} # To store the last sticky message ID per channel

    async def setup_hook(self):
        self.session = aiohttp.ClientSession()
        
        try:
            dashboard = Dashboard(self)
            runner = web.AppRunner(dashboard.app)
            await runner.setup()
            self.web_server = web.TCPSite(runner, '0.0.0.0', 8192) # Use your new port here
            await self.web_server.start()
            print("Started web server for dashboard on port 8192.")
        except Exception as e:
            print(f"Warning: Failed to start dashboard web server: {e}")
            print("Bot will continue running, but dashboard may not be available.")

        try:
            synced = await self.tree.sync()
            print(f"Slash commands synced during startup: {len(synced)}")
        except Exception as e:
            print(f"Failed to sync slash commands during startup: {e}")

    def load_custom_commands(self):
        """Loads custom commands from the JSON file with retry logic."""
        return load_json(CUSTOM_COMMANDS_FILE)

    def save_custom_commands(self):
        """Saves custom commands to the JSON file with retry logic."""
        save_json(CUSTOM_COMMANDS_FILE, self.custom_commands)

bot = MyBot(command_prefix="!", intents=intents)


def load_masterlist():
    """Loads the masterlist from the JSON file with retry logic."""
    data = load_json(MASTERLIST_FILE)
    if not data:
        return []
    return data if isinstance(data, list) else []
def url_has_video_extension(url):
    parsed = urlparse(url)
    path = unquote(parsed.path)
    ext = os.path.splitext(path)[1].lower()
    return ext in ['.mp4', '.mov']

def stylize_response(text):
    emoji_tail = " ".join(random.sample(EMOJIS, k=random.randint(1, 2)))
    return text.lower().strip() + " " + emoji_tail


async def download_file_from_url(url, dest_path):
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            if resp.status == 200:
                with open(dest_path, 'wb') as f:
                    f.write(await resp.read())
            else:
                raise Exception(f"Failed to download file: {resp.status}")


class PresetRequestModal(discord.ui.Modal, title="submit a preset"):
    def __init__(self, approval_channel: discord.TextChannel):
        super().__init__()
        self.approval_channel = approval_channel

    preset_title = discord.ui.TextInput(
        label="title of preset",
        placeholder="e.g. mid hours blurrr cc",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )

    social_media = discord.ui.TextInput(
        label="creator's socials & description",
        placeholder="@your_handle - brief info about the preset",
        required=True,
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    category = discord.ui.TextInput(
        label="category",
        placeholder="capcut, alight motion, videostar, after effects, or blurrr",
        required=True,
        style=discord.TextStyle.short,
        max_length=50,
    )

    urls = discord.ui.TextInput(
        label="picture & preset links",
        placeholder="picture url on first line, preset url on second line (catbox, mega, google drive, etc)",
        required=True,
        style=discord.TextStyle.paragraph,
    )

    star_points = discord.ui.TextInput(
        label="star points for download (optional)",
        placeholder="leave blank for no points, or enter a number (e.g. 5)",
        required=False,
        style=discord.TextStyle.short,
        max_length=5,
    )

    async def on_submit(self, interaction: Interaction):
        approval_channel = self.approval_channel
        if not approval_channel:
            await interaction.response.send_message(
                "Error: Approval channel not provided.",
                ephemeral=True
            )
            return

        url_lines = self.urls.value.strip().split('\n')
        picture_url = url_lines[0].strip() if len(url_lines) > 0 else ""
        preset_url = url_lines[1].strip() if len(url_lines) > 1 else ""

        star_points_value = None
        if self.star_points.value and self.star_points.value.strip():
            try:
                star_points_value = int(self.star_points.value.strip())
                if star_points_value < 0:
                    star_points_value = None
            except ValueError:
                pass

        embed = discord.Embed(
            title="new preset submission",
            color=discord.Color.dark_grey()
        )
        embed.add_field(name="title of preset", value=sanitize_text(self.preset_title.value).lower(), inline=False)
        embed.add_field(name="creator / socials", value=sanitize_text(self.social_media.value).lower(), inline=False)
        embed.add_field(name="category", value=sanitize_text(self.category.value).lower(), inline=False)
        embed.add_field(name="preset url", value=f"[click to download]({preset_url})", inline=False)
        
        if star_points_value is not None:
            embed.add_field(name="star points reward", value=f"**{star_points_value}** points", inline=False)
        
        if picture_url.startswith("http"):
             embed.set_image(url=picture_url)
        else:
            embed.add_field(name="picture url (invalid)", value=picture_url, inline=False)

        embed.set_footer(text=f"submitted by: {interaction.user.name} | id: {interaction.user.id}")

        view = PresetApprovalView()
        await approval_channel.send(embed=embed, view=view)

        await interaction.response.send_message(
            "your preset has been submitted for review",
            ephemeral=True
        )


class PresetDownloadView(discord.ui.View):
    def __init__(self, preset_url: str, preset_id: str, star_points_reward: int = None):
        super().__init__(timeout=None)
        self.preset_url = preset_url
        self.preset_id = preset_id
        self.star_points_reward = star_points_reward
        self.downloaded_users = set()  # Track users who clicked the button
        
        if self.star_points_reward and self.star_points_reward > 0:
            star_button = discord.ui.Button(
                label=f"claim {self.star_points_reward} star points to download",
                style=discord.ButtonStyle.blurple,
                custom_id=f"claim_stars_{preset_id}".lower()
            )
            star_button.callback = self.claim_stars_callback
            self.add_item(star_button)
        else:
            if self.preset_url:
                url = self.preset_url
                if not url.startswith('http'):
                    url = 'https://' + url
                dl_button = discord.ui.Button(label="download preset", url=url, style=discord.ButtonStyle.link)
                self.add_item(dl_button)
    
    async def claim_stars_callback(self, interaction: discord.Interaction):
        """Handle star points claim and unlock download."""
        user_id = interaction.user.id
        
        if user_id in self.downloaded_users:
            await interaction.response.send_message(
                f"you already claimed **{self.star_points_reward}** star points for this preset!",
                ephemeral=True
            )
            return
        
        star_data = load_star_points()
        star_data[user_id] = star_data.get(user_id, 0) + self.star_points_reward
        save_star_points(star_data)
        
        self.downloaded_users.add(user_id)
        
        new_view = discord.ui.View()
        if self.preset_url:
            url = self.preset_url
            if not url.startswith('http'):
                url = 'https://' + url
            dl_button = discord.ui.Button(label="download preset", url=url, style=discord.ButtonStyle.link)
            new_view.add_item(dl_button)
        
        await interaction.response.send_message(
            f"awesome! you claimed **{self.star_points_reward}** star points! you now have **{star_data[user_id]}** total.\n\nclick the download button below to get your preset:",
            view=new_view,
            ephemeral=True
        )


class PresetApprovalView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def check_permissions(self, interaction: Interaction) -> bool:
        """Checks if the user has the moderator role."""
        if interaction.user.id == interaction.guild.owner_id:
            return True
            
        mod_role = interaction.guild.get_role(PRESET_MODERATOR_ROLE_ID)
        if mod_role is None:
            await interaction.response.send_message("Moderator role is not configured correctly.", ephemeral=True)
            return False
        if mod_role not in interaction.user.roles:
            await interaction.response.send_message("You don't have permission to do this.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success, custom_id="preset_approve")
    async def approve_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction):
            return

        original_embed = interaction.message.embeds[0]
        
        footer_text = original_embed.footer.text if original_embed.footer else ""
        try:
            if "ID: " in footer_text:
                submitter_id = int(footer_text.split("ID: ")[1])
            elif "id: " in footer_text:
                submitter_id = int(footer_text.split("id: ")[1])
            else:
                submitter_id = 0
        except (IndexError, ValueError):
            submitter_id = 0
        
        preset_id = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        
        star_points_value = None
        star_points_field = next((field for field in original_embed.fields if field.name.lower() == "star points reward"), None)
        if star_points_field:
            try:
                points_text = star_points_field.value.replace("**", "").replace(" points", "").strip()
                star_points_value = int(points_text)
            except (ValueError, IndexError):
                pass
        
        preset_data = {
            "preset_id": preset_id,
            "title": next((field.value for field in original_embed.fields if field.name.lower() == "title of preset"), "n/a"),
            "social_media": next((field.value for field in original_embed.fields if field.name.lower() == "creator / socials"), "n/a"),
            "category": next((field.value for field in original_embed.fields if field.name.lower() == "category"), None),
            "preset_url": next((field.value for field in original_embed.fields if field.name.lower() == "preset url"), None),
            "picture_url": original_embed.image.url if original_embed.image else None,
            "submitter_id": submitter_id,
            "approved_by": interaction.user.id,
            "message_id": None,
            "channel_id": None,
            "star_points_reward": star_points_value
        }
        if preset_data["preset_url"] and '](https://' in preset_data["preset_url"]:
             preset_data["preset_url"] = preset_data["preset_url"].split('](https://')[1][:-1]

        CATEGORY_CHANNELS = {
            "capcut": 1489670010606456883,
            "alight motion": 1489669977186373842,
            "videostar": 1489669860219945193,
            "after effects": 1489669926858784798,
            "blurrr": 1490030792355746005
        }
        cat_str = preset_data["category"] or ""
        cat_lower = cat_str.lower().strip()
        target_channel_id = None
        for key, val in CATEGORY_CHANNELS.items():
            if key in cat_lower:
                target_channel_id = val
                break
        
        warn_msg = ""
        if target_channel_id:
            target_channel = interaction.client.get_channel(target_channel_id)
            if target_channel:
                preset_title = preset_data.get('title', 'n/a')
                submitter_id = preset_data.get('submitter_id', '')
                creator = preset_data.get('social_media', 'n/a')

                description_text = (
                    f"⤷ submitted by: <@{submitter_id}>\n"
                    f"⤷ title of preset: {preset_title}\n"
                    f"⤷ creator’s social media: {creator}"
                ).lower()

                public_embed = discord.Embed(
                    title="「new preset released! 」",
                    description=description_text,
                    color=discord.Color.og_blurple()
                )
                
                if preset_data['picture_url']:
                    public_embed.set_image(url=preset_data['picture_url'])
                
                public_embed.set_footer(text=f"preset id: {preset_id}")
                
                view = PresetDownloadView(preset_data['preset_url'], preset_id, preset_data.get('star_points_reward'))

                
                try:
                    category_msg = await target_channel.send(embed=public_embed, view=view)
                    preset_data["message_id"] = category_msg.id
                    preset_data["channel_id"] = target_channel.id
                except Exception as e:
                    warn_msg = f"\n️ Error sending to category channel: {e}"
            else:
                warn_msg = "\n️ Could not find the mapped category channel (Bot might not have access)."
        else:
            if cat_str:
                warn_msg = f"\n️ Category '{cat_str}' did not match any of the automated channels."
            else:
                warn_msg = "\n️ This preset had no Category listed (Likely an old submission)."

        try:
            with open(MASTERLIST_FILE, 'r+') as f:
                masterlist = json.load(f)
                masterlist.append(preset_data)
                f.seek(0)
                json.dump(masterlist, f, indent=4)
        except (FileNotFoundError, json.JSONDecodeError):
            with open(MASTERLIST_FILE, 'w') as f:
                json.dump([preset_data], f, indent=4)

        new_embed = original_embed.copy()
        new_embed.title = " preset approved"
        new_embed.color = discord.Color.green()
        new_embed.add_field(name="approved by", value=interaction.user.mention, inline=False)
        new_embed.set_footer(text=f"preset id: {preset_id}")
        
        for item in self.children:
            item.disabled = True
        await interaction.message.edit(embed=new_embed, view=self)
        await interaction.response.send_message(f"Preset approved and added to the masterlist with ID `{preset_id}`.{warn_msg}", ephemeral=True)

    @discord.ui.button(label="Deny", style=discord.ButtonStyle.danger, custom_id="preset_deny")
    async def deny_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction):
            return

        original_embed = interaction.message.embeds[0]
        new_embed = original_embed.copy()
        new_embed.title = " preset denied"
        new_embed.color = discord.Color.red()
        new_embed.add_field(name="denied by", value=interaction.user.mention, inline=False)

        for item in self.children:
            item.disabled = True
        await interaction.message.edit(embed=new_embed, view=self)
        await interaction.response.send_message("Preset denied.", ephemeral=True)


def create_masterlist_embed(preset: dict, page_num: int, total_pages: int) -> discord.Embed:
    """Creates an embed for a single preset in the masterlist."""
    preset_title = preset.get('title', 'n/a')
    creator = preset.get('social_media', 'n/a')
    
    description = (
        f"⤷ title of preset: {preset_title}\n"
        f"⤷ creator’s social media: {creator}"
    ).lower()
    
    embed = discord.Embed(description=description, color=discord.Color.og_blurple())
    
    if preset.get('picture_url'):
        embed.set_image(url=preset['picture_url'])
    
    if preset.get('preset_url'):
        url = preset['preset_url']
        if not url.startswith('http'):
            url = 'https://' + url
        embed.add_field(name="download", value=f"[click here]({url})", inline=False)
        
    embed.set_footer(text=f"page {page_num}/{total_pages}")
    return embed


class MasterlistView(discord.ui.View):
    def __init__(self, presets: list):
        super().__init__(timeout=180.0)
        self.presets = presets
        self.current_page = 0
        self.total_pages = len(presets)
        
        self.prev_button.disabled = True
        if self.total_pages <= 1:
            self.next_button.disabled = True

    async def update_message(self, interaction: Interaction):
        embed = create_masterlist_embed(self.presets[self.current_page], self.current_page + 1, self.total_pages)
        self.prev_button.disabled = self.current_page == 0
        self.next_button.disabled = self.current_page >= self.total_pages - 1
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="️ Previous", style=discord.ButtonStyle.grey, custom_id="ml_prev")
    async def prev_button(self, interaction: Interaction, button: discord.ui.Button):
        self.current_page -= 1
        await self.update_message(interaction)

    @discord.ui.button(label="Next ️", style=discord.ButtonStyle.grey, custom_id="ml_next")
    async def next_button(self, interaction: Interaction, button: discord.ui.Button):
        self.current_page += 1
        await self.update_message(interaction)



@bot.event
async def on_ready():
    bot.add_view(PresetApprovalView())
    bot.add_view(ShineView())
    bot.add_view(ResourceRequestView())
    bot.add_view(StaffApplicationView())
    bot.add_view(SupernovaInfoView())
    bot.add_view(ScenepackApprovalView())
    bot.add_view(AudioApprovalView())
    bot.add_view(WorkAdView())
    bot.add_view(WorkAdApprovalView(applicant_id=0, post_title="", description="", portfolio="", username="", extra=None))
    bot.add_view(WorkAdInterestedView(applicant_id=0))

    print(f"{bot.user} is online.")
    try:
        synced = await bot.tree.sync()
        print(f"Slash commands synced: {len(synced)}")
    except Exception as e:
        print(f"Failed to sync slash commands: {e}")


class ShineView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.upvotes = 0
        self.downvotes = 0

    @discord.ui.button(label="upvote (0)", style=discord.ButtonStyle.success, custom_id="shine_upvote")
    async def upvote_button(self, interaction: Interaction, button: discord.ui.Button):
        self.upvotes += 1
        button.label = f"upvote ({self.upvotes})"
        await interaction.message.edit(view=self)
        await interaction.response.send_message("you upvoted this post!", ephemeral=True)

    @discord.ui.button(label="downvote (0)", style=discord.ButtonStyle.danger, custom_id="shine_downvote")
    async def downvote_button(self, interaction: Interaction, button: discord.ui.Button):
        self.downvotes += 1
        button.label = f"downvote ({self.downvotes})"
        await interaction.message.edit(view=self)
        await interaction.response.send_message("you downvoted this post.", ephemeral=True)

class ShineModal(discord.ui.Modal, title="submit to shine"):
    def __init__(self, video_url: str, channel: discord.TextChannel):
        super().__init__()
        self.video_url = video_url
        self.channel = channel

    social_media = discord.ui.TextInput(
        label="your social media handle",
        placeholder="@your_social_media",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )

    async def on_submit(self, interaction: Interaction):
        if not self.channel:
            await interaction.response.send_message(
                "oops, no channel was specified.",
                ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)

        safe_social = sanitize_text(self.social_media.value).lower()
        message_content = f"new shine submission from {safe_social}!\n{self.video_url}"

        try:
            await self.channel.send(message_content, view=ShineView())
            await interaction.followup.send("thanks! your submission is now posted.", ephemeral=True)
        except Exception as e:
            print(f"Failed to send shine submission: {e}")
            await interaction.followup.send("sorry, something went wrong while posting your submission.", ephemeral=True)


@bot.tree.command(name="shine", description="submit your edit to get featured! (owner only)")
@app_commands.describe(video="the video you want to submit (mp4 or mov)", channel="the channel to post to")
async def shine(interaction: Interaction, video: discord.Attachment, channel: discord.TextChannel):
    """opens a form for users to submit their social media and a video."""
    if interaction.user.id != BOT_OWNER_ID:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    if not video.content_type or not video.content_type.startswith("video/"):
        await interaction.response.send_message("that doesn't look like a video file. please attach a video!", ephemeral=True)
        return

    if not url_has_video_extension(video.url):
        await interaction.response.send_message("please use a .mp4 or .mov video file.", ephemeral=True)
        return

    modal = ShineModal(video_url=video.url, channel=channel)
    await interaction.response.send_modal(modal)


@bot.tree.command(name="suggest", description="Post an anonymous suggestion (owner only).")
@app_commands.describe(suggestion="Your suggestion (max 400 characters)", channel="the channel to post to")
async def suggest(interaction: Interaction, suggestion: str, channel: discord.TextChannel):
    if interaction.user.id != BOT_OWNER_ID:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    if len(suggestion) > 400:
        await interaction.response.send_message("Suggestion too long! Max 400 characters.", ephemeral=True)
        return
    embed = discord.Embed(
        title=" New Anonymous Suggestion",
        description=sanitize_text(suggestion),
        color=discord.Color.blurple()
    )
    embed.set_footer(text="Vote below! /")
    msg = await channel.send(embed=embed)
    await msg.add_reaction("")
    await msg.add_reaction("")
    await interaction.response.send_message("Your suggestion has been posted!", ephemeral=True)


@bot.tree.command(name="presetreq", description="Submit a preset to the masterlist (owner only).")
@app_commands.describe(channel="the channel to send approvals to")
async def presetreq(interaction: Interaction, channel: discord.TextChannel):
    """Shows a modal to submit a preset."""
    if interaction.user.id != BOT_OWNER_ID:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    modal = PresetRequestModal(approval_channel=channel)
    await interaction.response.send_modal(modal)



class ScenepackRequestModal(discord.ui.Modal, title="submit a scenepack"):
    def __init__(self, approval_channel: discord.TextChannel):
        super().__init__()
        self.approval_channel = approval_channel

    category = discord.ui.TextInput(
        label="category: (shows, movies, other)",
        placeholder="e.g. movies",
        required=True,
        style=discord.TextStyle.short,
        max_length=50,
    )

    scenepack_title = discord.ui.TextInput(
        label="title of scenepack",
        placeholder="e.g. jennifer's body (2009) 4k",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )

    social_media = discord.ui.TextInput(
        label="description and social media:",
        placeholder="@your_handle - scenes from the movie...",
        required=True,
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    thumbnail_url = discord.ui.TextInput(
        label="thumbnail: (any image url)",
        placeholder="catbox, imgur, etc",
        required=True,
        style=discord.TextStyle.short,
    )

    file_url = discord.ui.TextInput(
        label="file link: (mega, google drive, etc)",
        placeholder="https://mega.nz/...",
        required=True,
        style=discord.TextStyle.short,
    )

    async def on_submit(self, interaction: Interaction):
        approval_channel = interaction.guild.get_channel(get_channel_id("preset_approval_channel"))
        if not approval_channel:
            await interaction.response.send_message("error: scenepack approval channel not found.", ephemeral=True)
            return

        embed = discord.Embed(
            title="new scenepack submission",
            color=discord.Color.dark_grey()
        )
        embed.add_field(name="title of scenepack", value=sanitize_text(self.scenepack_title.value).lower(), inline=False)
        embed.add_field(name="creator / socials", value=sanitize_text(self.social_media.value).lower(), inline=False)
        embed.add_field(name="category", value=sanitize_text(self.category.value).lower(), inline=False)
        embed.add_field(name="scenepack url", value=f"[click to download]({self.file_url.value})", inline=False)
        
        if self.thumbnail_url.value.startswith("http"):
             embed.set_image(url=self.thumbnail_url.value)
        else:
            embed.add_field(name="picture url (invalid)", value=self.thumbnail_url.value, inline=False)

        embed.set_footer(text=f"submitted by: {interaction.user.name} | id: {interaction.user.id}")

        view = ScenepackApprovalView()
        await approval_channel.send(embed=embed, view=view)

        await interaction.response.send_message("your scenepack has been submitted for review", ephemeral=True)

class ScenepackApprovalView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def check_permissions(self, interaction: Interaction) -> bool:
        if interaction.user.id == interaction.guild.owner_id:
            return True
        mod_role = interaction.guild.get_role(PRESET_MODERATOR_ROLE_ID)
        if not mod_role or mod_role not in interaction.user.roles:
            await interaction.response.send_message("you don't have permission to do this.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="approve", style=discord.ButtonStyle.success, custom_id="scenepack_approve")
    async def approve_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction): return

        original_embed = interaction.message.embeds[0]
        
        footer_text = original_embed.footer.text if original_embed.footer else ""
        try:
            submitter_id = int(footer_text.split("id: ")[1]) if "id: " in footer_text else 0
        except (IndexError, ValueError):
            submitter_id = 0

        SCENEPACK_CHANNELS = {
            "shows": 1498789756983578896,
            "movies": 1498789686863466527,
            "other": 1498801242997002271
        }
        
        cat_val = next((f.value for f in original_embed.fields if f.name == "category"), "").lower().strip()
        target_id = None
        for key, val in SCENEPACK_CHANNELS.items():
            if key in cat_val:
                target_id = val
                break
        
        if not target_id:
            await interaction.response.send_message(f"category '{cat_val}' did not match any automated channels.", ephemeral=True)
            return

        target_channel = interaction.client.get_channel(target_id)
        if not target_channel:
            await interaction.response.send_message("could not find the category channel.", ephemeral=True)
            return

        scenepack_title = next((f.value for f in original_embed.fields if f.name == "title of scenepack"), "n/a")
        creator = next((f.value for f in original_embed.fields if f.name == "creator / socials"), "n/a")
        file_link = next((f.value for f in original_embed.fields if f.name == "scenepack url"), "")
        
        raw_url = file_link.split('](')[1][:-1] if '](' in file_link else file_link

        description_text = (
            f"⤷ submitted by: <@{submitter_id}>\n"
            f"⤷ title of scenepack: {scenepack_title}\n"
            f"⤷ creator’s social media: {creator}"
        ).lower()

        release_embed = discord.Embed(
            title="「new scenepack released」",
            description=description_text,
            color=discord.Color.og_blurple()
        )
        if original_embed.image:
            release_embed.set_image(url=original_embed.image.url)
        
        dl_view = discord.ui.View()
        dl_view.add_item(discord.ui.Button(label="download link", url=raw_url, style=discord.ButtonStyle.link))
        
        await target_channel.send(embed=release_embed, view=dl_view)

        scenepack_id = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        scenepack_data = {
            "id": scenepack_id,
            "title": scenepack_title,
            "creator": creator,
            "category": cat_val,
            "url": raw_url,
            "picture": original_embed.image.url if original_embed.image else None,
            "submitter": submitter_id,
            "type": "scenepack"
        }
        
        try:
            with open(SCENEPACKS_FILE, 'r+') as f:
                data = json.load(f)
                data.append(scenepack_data)
                f.seek(0)
                json.dump(data, f, indent=4)
        except (FileNotFoundError, json.JSONDecodeError):
            with open(SCENEPACKS_FILE, 'w') as f:
                json.dump([scenepack_data], f, indent=4)

        new_embed = original_embed.copy()
        new_embed.title = "scenepack approved"
        new_embed.color = discord.Color.green()
        new_embed.add_field(name="approved by", value=interaction.user.mention, inline=False)
        
        for item in self.children: item.disabled = True
        await interaction.message.edit(embed=new_embed, view=self)
        await interaction.response.send_message("scenepack approved and released.", ephemeral=True)

    @discord.ui.button(label="deny", style=discord.ButtonStyle.danger, custom_id="scenepack_deny")
    async def deny_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction): return
        
        original_embed = interaction.message.embeds[0]
        new_embed = original_embed.copy()
        new_embed.title = "scenepack denied"
        new_embed.color = discord.Color.red()
        new_embed.add_field(name="denied by", value=interaction.user.mention, inline=False)

        for item in self.children: item.disabled = True
        await interaction.message.edit(embed=new_embed, view=self)
        await interaction.response.send_message("scenepack denied.", ephemeral=True)

@bot.tree.command(name="scenepackreq", description="request a scenepack to be added (owner only).")
@app_commands.describe(channel="the channel to send approvals to")
async def scenepackreq(interaction: Interaction, channel: discord.TextChannel):
    """Shows a modal to submit a scenepack."""
    if interaction.user.id != BOT_OWNER_ID:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    await interaction.response.send_modal(ScenepackRequestModal(approval_channel=channel))



class AudioRequestModal(discord.ui.Modal, title="submit an audio"):
    def __init__(self, approval_channel: discord.TextChannel):
        super().__init__()
        self.approval_channel = approval_channel

    song_title = discord.ui.TextInput(
        label="song title:",
        placeholder="e.g. moonlight - kali uchis (slowed + reverb)",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )

    social_media = discord.ui.TextInput(
        label="socials and description:",
        placeholder="@your_handle - brief info about the audio",
        required=True,
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    category = discord.ui.TextInput(
        label="category: (soft, hot, velocity, etc)",
        placeholder="sound effects, aesthetic, mashup, velocity, soft, or hot",
        required=True,
        style=discord.TextStyle.short,
        max_length=50,
    )

    thumbnail_url = discord.ui.TextInput(
        label="thumbnail link (optional):",
        placeholder="catbox, imgur, etc",
        required=False,
        style=discord.TextStyle.short,
    )

    audio_url = discord.ui.TextInput(
        label="link to audio:",
        placeholder="mega, drive, catbox, etc",
        required=True,
        style=discord.TextStyle.short,
    )

    async def on_submit(self, interaction: Interaction):
        approval_channel = interaction.guild.get_channel(get_channel_id("preset_approval_channel"))
        if not approval_channel:
            await interaction.response.send_message("error: audio approval channel not found.", ephemeral=True)
            return

        embed = discord.Embed(
            title="new audio submission",
            color=discord.Color.dark_grey()
        )
        embed.add_field(name="song title", value=sanitize_text(self.song_title.value).lower(), inline=False)
        embed.add_field(name="creator / socials", value=sanitize_text(self.social_media.value).lower(), inline=False)
        embed.add_field(name="category", value=sanitize_text(self.category.value).lower(), inline=False)
        embed.add_field(name="audio url", value=f"[click to download]({self.audio_url.value})", inline=False)
        
        if self.thumbnail_url.value and self.thumbnail_url.value.startswith("http"):
             embed.set_image(url=self.thumbnail_url.value)
        elif self.thumbnail_url.value:
            embed.add_field(name="picture url (invalid)", value=self.thumbnail_url.value, inline=False)

        embed.set_footer(text=f"submitted by: {interaction.user.name} | id: {interaction.user.id}")

        view = AudioApprovalView()
        await approval_channel.send(embed=embed, view=view)

        await interaction.response.send_message("your audio has been submitted for review", ephemeral=True)

class AudioApprovalView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def check_permissions(self, interaction: Interaction) -> bool:
        if interaction.user.id == interaction.guild.owner_id:
            return True
        mod_role = interaction.guild.get_role(PRESET_MODERATOR_ROLE_ID)
        if not mod_role or mod_role not in interaction.user.roles:
            await interaction.response.send_message("you don't have permission to do this.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="approve", style=discord.ButtonStyle.success, custom_id="audio_approve")
    async def approve_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction): return

        original_embed = interaction.message.embeds[0]
        
        footer_text = original_embed.footer.text if original_embed.footer else ""
        try:
            submitter_id = int(footer_text.split("id: ")[1]) if "id: " in footer_text else 0
        except (IndexError, ValueError):
            submitter_id = 0

        AUDIO_CHANNELS = {
            "sound effects": 1500558993024876585,
            "aesthetic": 1500558934921183363,
            "mashup": 1500558665898524842,
            "velocity": 1500558568791736440,
            "soft": 1500558507748098159,
            "hot": 1500558462193500222
        }
        
        cat_val = next((f.value for f in original_embed.fields if f.name == "category"), "").lower().strip()
        target_id = None
        for key, val in AUDIO_CHANNELS.items():
            if key in cat_val:
                target_id = val
                break
        
        if not target_id:
            await interaction.response.send_message(f"category '{cat_val}' did not match any automated channels.", ephemeral=True)
            return

        target_channel = interaction.client.get_channel(target_id)
        if not target_channel:
            await interaction.response.send_message("could not find the category channel.", ephemeral=True)
            return

        song_title = next((f.value for f in original_embed.fields if f.name == "song title"), "n/a")
        creator = next((f.value for f in original_embed.fields if f.name == "creator / socials"), "n/a")
        audio_link = next((f.value for f in original_embed.fields if f.name == "audio url"), "")
        
        raw_url = audio_link.split('](')[1][:-1] if '](' in audio_link else audio_link

        description_text = (
            f"⤷ submitted by: <@{submitter_id}>\n"
            f"⤷ song title: {song_title}\n"
            f"⤷ creator’s social media: {creator}"
        ).lower()

        release_embed = discord.Embed(
            title="「new audio released」",
            description=description_text,
            color=discord.Color.og_blurple()
        )
        if original_embed.image:
            release_embed.set_image(url=original_embed.image.url)
        
        dl_view = discord.ui.View()
        dl_view.add_item(discord.ui.Button(label="download link", url=raw_url, style=discord.ButtonStyle.link))
        
        await target_channel.send(embed=release_embed, view=dl_view)

        audio_id = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        audio_data = {
            "id": audio_id,
            "title": song_title,
            "creator": creator,
            "category": cat_val,
            "url": raw_url,
            "picture": original_embed.image.url if original_embed.image else None,
            "submitter": submitter_id,
            "type": "audio"
        }
        
        try:
            with open(AUDIOS_FILE, 'r+') as f:
                data = json.load(f)
                data.append(audio_data)
                f.seek(0)
                json.dump(data, f, indent=4)
        except (FileNotFoundError, json.JSONDecodeError):
            with open(AUDIOS_FILE, 'w') as f:
                json.dump([audio_data], f, indent=4)

        new_embed = original_embed.copy()
        new_embed.title = "audio approved"
        new_embed.color = discord.Color.green()
        new_embed.add_field(name="approved by", value=interaction.user.mention, inline=False)
        
        for item in self.children: item.disabled = True
        await interaction.message.edit(embed=new_embed, view=self)
        await interaction.response.send_message("audio approved and released.", ephemeral=True)

    @discord.ui.button(label="deny", style=discord.ButtonStyle.danger, custom_id="audio_deny")
    async def deny_button(self, interaction: Interaction, button: discord.ui.Button):
        if not await self.check_permissions(interaction): return
        
        original_embed = interaction.message.embeds[0]
        new_embed = original_embed.copy()
        new_embed.title = "audio denied"
        new_embed.color = discord.Color.red()
        new_embed.add_field(name="denied by", value=interaction.user.mention, inline=False)

        for item in self.children: item.disabled = True
        await interaction.message.edit(embed=new_embed, view=self)
        await interaction.response.send_message("audio denied.", ephemeral=True)

@bot.tree.command(name="audioreq", description="request an audio to be added (owner only).")
@app_commands.describe(channel="the channel to send approvals to")
async def audioreq(interaction: Interaction, channel: discord.TextChannel):
    """shows a modal to submit an audio."""
    if interaction.user.id != BOT_OWNER_ID:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    await interaction.response.send_modal(AudioRequestModal(approval_channel=channel))


@bot.tree.command(name="search", description="search for a preset, scenepack, or audio by title.")
@app_commands.describe(query="what title are you looking for?", category="filter by type (optional)")
@app_commands.choices(category=[
    app_commands.Choice(name="all", value="all"),
    app_commands.Choice(name="presets", value="presets"),
    app_commands.Choice(name="scenepacks", value="scenepacks"),
    app_commands.Choice(name="audios", value="audios")
])
async def search(interaction: Interaction, query: str, category: str = "all"):
    """searches through all saved resources by title."""
    query = query.lower()
    results = []

    if category in ["all", "presets"]:
        presets = load_masterlist()
        for p in presets:
            if query in p.get("title", "").lower():
                results.append({"title": p.get("title"), "creator": p.get("social_media"), "url": p.get("preset_url"), "pic": p.get("picture_url"), "type": "preset"})

    if category in ["all", "scenepacks"]:
        try:
            with open(SCENEPACKS_FILE, 'r') as f:
                scps = json.load(f)
                for s in scps:
                    if query in s.get("title", "").lower():
                        results.append({"title": s.get("title"), "creator": s.get("creator"), "url": s.get("url"), "pic": s.get("picture"), "type": "scenepack"})
        except: pass

    if category in ["all", "audios"]:
        try:
            with open(AUDIOS_FILE, 'r') as f:
                auds = json.load(f)
                for a in auds:
                    if query in a.get("title", "").lower():
                        results.append({"title": a.get("title"), "creator": a.get("creator"), "url": a.get("url"), "pic": a.get("picture"), "type": "audio"})
        except: pass

    if not results:
        await interaction.response.send_message(f"no results found for '{query}'.", ephemeral=True)
        return

    await interaction.response.defer()
    
    for item in results[:5]:
        title_display = item['title'].lower()
        creator_display = item['creator'].lower()
        type_label = item['type'].lower()
        
        description = (
            f"⤷ title: {title_display}\n"
            f"⤷ creator: {creator_display}\n"
            f"⤷ type: {type_label}"
        )
        
        embed = discord.Embed(description=description, color=discord.Color.og_blurple())
        if item['pic']:
            embed.set_image(url=item['pic'])
        
        view = discord.ui.View()
        url = item['url']
        if url and not url.startswith('http'): url = 'https://' + url
        view.add_item(discord.ui.Button(label="download link", url=url, style=discord.ButtonStyle.link))
        
        await interaction.followup.send(embed=embed, view=view)

    if len(results) > 5:
        await interaction.followup.send(f"found {len(results)} total matches. showing the top 5.", ephemeral=True)


@bot.tree.command(name="masterlist", description="View the approved presets masterlist.")
async def masterlist(interaction: Interaction):
    presets = load_masterlist()

    if not presets:
        await interaction.response.send_message("The masterlist is currently empty.", ephemeral=True)
        return

    view = MasterlistView(presets)
    initial_embed = create_masterlist_embed(presets[0], 1, len(presets))
    await interaction.response.send_message(embed=initial_embed, view=view)

@bot.tree.command(name="editlink", description="Edit the download link for a specific preset.")
@app_commands.describe(preset_id="The unique ID of the preset", new_url="The new download URL")
async def editlink(interaction: Interaction, preset_id: str, new_url: str):
    if interaction.user.id != 849354637861191742:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    if interaction.user.id != 849354637861191742:
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return

    presets = load_masterlist()
    found = False
    
    for preset in presets:
        if preset.get("preset_id") == preset_id:
            found = True
            preset["preset_url"] = new_url
            
            channel_id = preset.get("channel_id")
            message_id = preset.get("message_id")
            
            if channel_id and message_id:
                try:
                    channel = interaction.guild.get_channel(channel_id)
                    if channel:
                        msg = await channel.fetch_message(message_id)
                        if msg:
                            view = PresetDownloadView(new_url, preset_id, preset.get('star_points_reward'))
                            await msg.edit(view=view)
                except Exception as e:
                    print(f"Error editing message for editlink: {e}")
            break

    if found:
        with open(MASTERLIST_FILE, 'w') as f:
            json.dump(presets, f, indent=4)
        await interaction.response.send_message(f"Successfully updated the download link for preset `{preset_id}`.", ephemeral=True)
    else:
        await interaction.response.send_message(f"Could not find a preset with the ID `{preset_id}`.", ephemeral=True)

@bot.tree.command(name="postpreset", description="Manually post a preset drop to its category channel by ID.")
@app_commands.describe(preset_id="The unique ID of the preset to post")
async def postpreset(interaction: Interaction, preset_id: str):
    if interaction.user.id != 849354637861191742:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return

    presets = load_masterlist()
    target_preset = next((p for p in presets if p.get("preset_id") == preset_id), None)
    
    if not target_preset:
        await interaction.response.send_message(f"Could not find a preset with the ID `{preset_id}`.", ephemeral=True)
        return

    CATEGORY_CHANNELS = {
        "capcut": 1489670010606456883,
        "alight motion": 1489669977186373842,
        "videostar": 1489669860219945193,
        "after effects": 1489669926858784798,
        "blurrr": 1490030792355746005
    }
    
    cat_str = target_preset.get("category", "")
    cat_lower = cat_str.lower().strip()
    target_channel_id = None
    for key, val in CATEGORY_CHANNELS.items():
        if key in cat_lower:
            target_channel_id = val
            break
            
    if not target_channel_id:
        await interaction.response.send_message(f"The category '{cat_str}' does not map to a known channel.", ephemeral=True)
        return

    target_channel = interaction.client.get_channel(target_channel_id)
    if not target_channel:
        await interaction.response.send_message(f"Could not find the target channel ({target_channel_id}). Please check bot permissions and channel existence.", ephemeral=True)
        return

    preset_title = target_preset.get('title', 'n/a')
    submitter_id = target_preset.get('submitter_id', '')
    creator = target_preset.get('social_media', 'n/a')

    description_text = (
        f"⤷ submitted by: <@{submitter_id}>\n"
        f"⤷ title of preset: {preset_title}\n"
        f"⤷ creator’s social media: {creator}"
    ).lower()

    public_embed = discord.Embed(
        title="「new preset released! 」",
        description=description_text,
        color=discord.Color.og_blurple()
    )
    
    if target_preset.get("picture_url"):
        public_embed.set_image(url=target_preset["picture_url"])
    
    public_embed.set_footer(text=f"preset id: {preset_id}")
    
    view = PresetDownloadView(target_preset.get("preset_url"), preset_id, target_preset.get('star_points_reward'))
    
    msg = await target_channel.send(embed=public_embed, view=view)
    
    target_preset["message_id"] = msg.id
    target_preset["channel_id"] = target_channel.id
    
    with open(MASTERLIST_FILE, 'w') as f:
        json.dump(presets, f, indent=4)
        
    await interaction.response.send_message(f"Successfully posted preset `{preset_id}` to {target_channel.mention}.", ephemeral=True)


class ResourceRequestView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="request here! ・*。", style=discord.ButtonStyle.primary, custom_id="resource_request_button")
    async def request_button(self, interaction: Interaction, button: discord.ui.Button):
        """When the button is clicked, show the modal to the user."""
        if interaction.channel_id != get_channel_id("resource_channel"):
            channel_mention = f"<#{get_channel_id('resource_channel')}>"
            await interaction.response.send_message(f"Please use the request button in the {channel_mention} channel.", ephemeral=True)
            return
        await interaction.response.send_modal(ResourceRequestModal())

class ResourceRequestModal(discord.ui.Modal, title="Request an Editing Resource"):
    editing_app = discord.ui.TextInput(
        label="What editing app do you use? (Optional)",
        placeholder="e.g., After Effects, Video Star, CapCut...",
        required=False,
        style=discord.TextStyle.short,
    )

    resource_needed = discord.ui.TextInput(
        label="What kind of editing resource you want?",
        placeholder="e.g., a specific coloring, transition, effect...",
        required=True,
        style=discord.TextStyle.paragraph,
        max_length=1024,
    )

    reference_photo = discord.ui.TextInput(
        label="Reference Photo URL",
        placeholder="https://imgur.com/your_image.png",
        required=True,
        style=discord.TextStyle.short,
    )

    async def on_submit(self, interaction: Interaction):
        request_channel = interaction.guild.get_channel(get_channel_id("resource_channel"))
        if not request_channel:
            await interaction.response.send_message(
                "Error: Resource request channel not found. Please contact an admin.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="New Resource Request",
            color=discord.Color.orange()
        )
        embed.set_author(name=f"Request from {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
        
        if self.editing_app.value:
            embed.add_field(name="Editing App", value=sanitize_text(self.editing_app.value), inline=False)
        
        embed.add_field(name="Resource Needed", value=sanitize_text(self.resource_needed.value), inline=False)
        
        if self.reference_photo.value.startswith("http") and self.reference_photo.value.endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
             embed.set_image(url=self.reference_photo.value)
        else:
            embed.add_field(name="Reference Photo (Invalid URL or not an image)", value=self.reference_photo.value, inline=False)

        embed.set_footer(text=f"Submitted by: {interaction.user.name} | ID: {interaction.user.id}")

        await request_channel.send(embed=embed)

        await interaction.response.send_message(
            "Thanks for your resource request! It has been posted in the channel.",
            ephemeral=True
        )

@bot.tree.command(name="postresourcereq", description="Posts the persistent resource request message.")
@app_commands.default_permissions(administrator=True)
async def post_resource_req(interaction: Interaction):
    if interaction.user.id != 849354637861191742:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    """Posts the embed and button for resource requests."""
    channel = bot.get_channel(get_channel_id("resource_channel"))
    if not channel:
        await interaction.response.send_message(f"Error: Channel with ID {get_channel_id('resource_channel')} not found.", ephemeral=True)
        return

    embed = discord.Embed(
        description=(
            "୨୧￤do you want a . . .\n"
            "- personal coloring\n"
            "- scenepack\n"
            "- topaz adding, or more?"
        ),
        color=discord.Color.from_rgb(255, 183, 197) # A nice pink color
    )

    bot.sticky_messages[channel.id] = {
        "embed": embed,
        "view": ResourceRequestView(),
        "last_message_id": None # Will be set on first post
    }

    sticky_message = await channel.send(embed=embed, view=bot.sticky_messages[channel.id]["view"])
    bot.sticky_messages[channel.id]["last_message_id"] = sticky_message.id

    await interaction.response.send_message(
        f"Sticky resource request message has been set up in {channel.mention}.", ephemeral=True
    )

@bot.tree.command(name="poststicky", description="Posts and pins the help message in the help channel.")
@app_commands.default_permissions(administrator=True)
async def post_sticky(interaction: Interaction):
    if interaction.user.id != 849354637861191742:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    """Posts and pins a sticky message in a specific channel."""
    channel = bot.get_channel(get_channel_id("help_channel"))
    if not channel:
        await interaction.response.send_message(f"Error: Channel with ID {get_channel_id('help_channel')} not found.", ephemeral=True)
        return

    sticky_message_content = (
        "‧₊˚ how 2 use this channel ˚₊‧\n\n"
        "**ping <@&1306374558474961027> or any\n"
        "editing role (ex: @/capcut) for faster help .ᐟ**\n"
        "—\n"
        "**ONLY PING ONE OF THE EDITING ROLES PER DAY (excluding edit tutor)**\n"
        "—\n"
        "**piracy convos are prohibited, including where to get\n"
        "\tsoftware or plugins.**"
    )

    try:
        message = await channel.send(sticky_message_content)
        await message.pin(reason="Channel help sticky.")
        await interaction.response.send_message(f"Sticky message posted and pinned in {channel.mention}.", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message("I don't have permissions to send messages or pin them in that channel.", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"An error occurred: {e}", ephemeral=True)

@bot.event
async def on_message(message):
    if message.author == bot.user:
        return

    if message.channel.id in bot.sticky_messages:
        sticky_info = bot.sticky_messages[message.channel.id]
        last_sticky_id = sticky_info.get("last_message_id")

        if last_sticky_id:
            try:
                old_message = await message.channel.fetch_message(last_sticky_id)
                await old_message.delete()
            except (discord.NotFound, discord.Forbidden):
                pass # Old message was already deleted or we don't have perms

        new_sticky_message = await message.channel.send(
            embed=sticky_info["embed"],
            view=sticky_info["view"]
        )
        bot.sticky_messages[message.channel.id]["last_message_id"] = new_sticky_message.id

    if message.content.startswith("!"):
        command_name = message.content[1:].split(" ")[0].lower()
        for cmd in bot.custom_commands:
            if cmd["name"].lower() == command_name and cmd["type"] == "normal":
                await message.channel.send(cmd["response"])
                return # Stop processing after a custom command is found

    content = message.content.lower()
    
    if content.startswith("!mlist"):
        try:
            with open(MASTERLIST_FILE, 'r') as f:
                presets = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            presets = []

        if not presets:
            await message.channel.send("The masterlist is currently empty.")
            return

        for idx, preset in enumerate(presets, start=1):
            preset_title = preset.get('title', 'n/a')
            creator = preset.get('social_media', 'n/a')
            picture_url = preset.get('picture_url')
            
            description = (
                f"⤷ title of preset: {preset_title}\n"
                f"⤷ creator’s social media: {creator}"
            ).lower()
            
            embed = discord.Embed(description=description, color=discord.Color.og_blurple())
            if picture_url:
                embed.set_image(url=picture_url)
            embed.set_footer(text=f"preset {idx} of {len(presets)}")

            view = discord.ui.View()
            button = discord.ui.Button(label="download here", url="https://gateway.starboundgrp.com/", style=discord.ButtonStyle.link)
            view.add_item(button)
            await message.channel.send(embed=embed, view=view)
        return # Stop processing

    elif content.startswith("!scps"):
        await message.channel.send(
            "**TIPS TO FIND SCENEPACKS:**\n\n"
            "1: go on instagram and search up “#(insert show/movie/character scenes)scenepack)”\n"
            "Ex: #reginageorgescenepack\n"
            "#meangirlsscenes\n"
            "#euphoriascenepack\n\n"
            "2: look up the show/movie/character scenepack on google/youtube + use a downloader (ask if needed)\n\n"
            "3: look at https://rentry.co/scp-masters for what you need, it’s probably there."
        )
        return # Stop processing
    elif content.startswith("!format"):
        await message.channel.send("Here are both mobile and pc export settings for tiktok/instagram\n\nhttps://youtube.com/playlist?list=PLdI38aNjLGgUBpyPA-IDd_g4QayC7PUvG&si=Fksbu9a0JZruz6OO")
        return # Stop processing
    elif content.startswith("!overlays"):
        await message.channel.send("Here’s a playlist of many overlays you can use\n\nhttps://youtube.com/playlist?list=PLdI38aNjLGgXxQaIIdYJVlYnHPGo-5_Re&si=1i7cz5qwovYyQMVk")
        return # Stop processing
    elif content.startswith("!transitions"):
        await message.channel.send("Transition tutorials for all apps\n\nhttps://youtube.com/playlist?list=PLdI38aNjLGgW2z4TZq8F5vBJFLxZgUCJ3&si=cs2IeH_2-kImpQ7N")
        return # Stop processing
    elif content.startswith("!velocity"):
        await message.channel.send("Velocity tutorials for all apps\n\nhttps://youtube.com/playlist?list=PLdI38aNjLGgVRyU1igttZBYD6YTBuGEeZ&si=m53zJSwfA-dfbnWc")
        return # Stop processing
    elif content.startswith("!videolink"):
        if not message.attachments:
            await message.channel.send("please attach a video file.")
            return

        attachment = message.attachments[0]
        if not url_has_video_extension(attachment.url):
            await message.channel.send("only mp4 and mov videos are supported.")
            return
        await message.channel.send(f"here's your video link:\n{attachment.url}")
        return # Stop processing

    await bot.process_commands(message)

@bot.tree.command(name="opinions", description="Get opinions on your video edit (owner only).")
@app_commands.describe(
    video="The video you want opinions on (mp4 or mov).",
    channel="the channel to create the thread in"
)
async def opinions(interaction: Interaction, video: discord.Attachment, channel: discord.TextChannel):
    """Creates a thread for a user's video to get opinions."""
    if interaction.user.id != BOT_OWNER_ID:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    if interaction.user.id != BOT_OWNER_ID:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return

    if not video.content_type or not video.content_type.startswith("video/"):
        await interaction.response.send_message("That doesn't look like a video file. Please attach a video!", ephemeral=True)
        return

    if not url_has_video_extension(video.url):
        await interaction.response.send_message("Please use a .mp4 or .mov video file.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)

    thread_name = f"Opinions on {interaction.user.display_name}'s Edit"
    try:
        thread = await interaction.channel.create_thread(
            name=thread_name,
            type=discord.ChannelType.public_thread
        )
    except discord.Forbidden:
        await interaction.followup.send("I don't have permission to create threads in this channel.", ephemeral=True)
        return
    except Exception as e:
        await interaction.followup.send(f"An error occurred while creating the thread: {e}", ephemeral=True)
        return

    message_content = (
        f"<@&{OPINIONS_ROLE_ID}> New opinion request from {interaction.user.mention} for their edit:\n"
        f"{video.url}"
    )

    await thread.send(message_content)
    if ping_me:
        await thread.send(f"Hey {interaction.user.mention}, your thread is ready!")

    await interaction.followup.send(f"Your thread has been created: {thread.mention}", ephemeral=True)


class StaffApplicationView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label="apply 2", style=discord.ButtonStyle.link, url="https://forms.gle/14cD7CvUroFnWSKm9"))

    @discord.ui.button(label="overview", style=discord.ButtonStyle.secondary, custom_id="staff_app_overview")
    async def overview_button(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "**RESOURCE STAFF**\n"
            "╰┈ **scenepack creator**\n"
            "making scenepacks for the server/scenepack account.\n\n"
            "╰┈ **resource/design contributer** \n"
            "being a verified creator for the starbound website (presets, colorings, banners, images, more)\n\n"
            "╰┈ **beta tester** \n"
            "responsible for creating, testing, and sharing early access ideas for any part of starbound.\n\n"
            "**SERVER STAFF**\n"
            "╰┈ **moderator** \n"
            "directing members to where to go & what they need, and working closely with the owner (isa) on server improvements and conflict.\n\n"
            "╰┈ **actives monitor** \n"
            "keeping the server active by pinging roles & asking questions/delivering info by a decent amount.",
            ephemeral=True
        )

    @discord.ui.button(label="apply", style=discord.ButtonStyle.primary, custom_id="staff_app_apply")
    async def apply_button(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(StaffApplicationInitialModal())

class StaffApplicationInitialModal(discord.ui.Modal, title="staff application: choose position"):
    position_choice = discord.ui.TextInput(
        label="which position are you applying for?",
        placeholder="moderator, resource creator, or other?",
        required=True,
        style=discord.TextStyle.short,
    )

    async def on_submit(self, interaction: Interaction):
        """Handles the submission of the initial position choice."""
        choice = sanitize_text(self.position_choice.value).lower().strip()

        if "moderator" in choice:
            view = discord.ui.View(timeout=300) # View times out after 5 minutes
            button = discord.ui.Button(label="continue moderator application", style=discord.ButtonStyle.primary)

            async def moderator_callback(interaction: Interaction):
                await interaction.response.send_modal(ModeratorApplicationModal())

            button.callback = moderator_callback
            view.add_item(button)
            await interaction.response.send_message("great! please continue to the moderator application.", view=view, ephemeral=True)

        elif "resource creator" in choice or "other" in choice: # Grouping "other" with resource creator for the second modal
            view = discord.ui.View(timeout=300) # View times out after 5 minutes
            button = discord.ui.Button(label="continue resource creator application", style=discord.ButtonStyle.primary)

            async def resource_creator_callback(interaction: Interaction):
                await interaction.response.send_modal(ResourceCreatorApplicationModal())

            button.callback = resource_creator_callback
            view.add_item(button)
            await interaction.response.send_message("great! please continue to the resource creator application.", view=view, ephemeral=True)

        else:
            await interaction.response.send_message(
                "please choose 'moderator', 'resource creator', or 'other'.",
                ephemeral=True
            )

class ModeratorApplicationModal(discord.ui.Modal, title="staff application: moderator"):
    discord_username = discord.ui.TextInput(
        label="discord username?",
        placeholder="your_username",
        required=True,
        style=discord.TextStyle.short,
    )
    activity_level = discord.ui.TextInput(
        label="how active are you on discord?",
        placeholder="e.g., daily, a few times a week",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    rule_break_scenario = discord.ui.TextInput(
        label="rule break/raid scenario: what do you do?",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    server_ideas = discord.ui.TextInput(
        label="what ideas do you have for the server?",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    additional_questions = discord.ui.TextInput(
        label="additional questions?",
        placeholder="any other questions or comments?",
        required=False,
        style=discord.TextStyle.paragraph,
    )

    async def on_submit(self, interaction: Interaction):
        approval_channel = interaction.guild.get_channel(PRESET_APPROVAL_CHANNEL_ID)
        if not approval_channel:
            await interaction.response.send_message(
                "error: application approval channel not found. please contact an admin.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="new moderator application",
            color=discord.Color.blue()
        )
        embed.add_field(name="applicant", value=interaction.user.mention, inline=False)
        embed.add_field(name="discord username", value=sanitize_text(self.discord_username.value), inline=False)
        embed.add_field(name="activity level", value=sanitize_text(self.activity_level.value), inline=False)
        embed.add_field(name="rule break scenario", value=sanitize_text(self.rule_break_scenario.value), inline=False)
        embed.add_field(name="server ideas", value=sanitize_text(self.server_ideas.value), inline=False)
        if self.additional_questions.value:
            embed.add_field(name="additional questions", value=sanitize_text(self.additional_questions.value), inline=False)
        
        embed.set_footer(text=f"user id: {interaction.user.id}")

        try:
            await approval_channel.send(embed=embed)
            await interaction.response.send_message(
                "your moderator application has been submitted for review!",
                ephemeral=True
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "i don't have permission to send messages in the approval channel.",
                ephemeral=True
            )
        except Exception as e:
            await interaction.response.send_message(f"an error occurred: {e}", ephemeral=True)

class ResourceCreatorApplicationModal(discord.ui.Modal, title="staff application: resource creator/other"):
    discord_username = discord.ui.TextInput(
        label="discord username?",
        placeholder="your_username",
        required=True,
        style=discord.TextStyle.short,
    )
    editing_apps = discord.ui.TextInput(
        label="what editing apps do you use?",
        placeholder="videostar, after effects, capcut, alight motion, blurrrr, funimate, other",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    resource_types = discord.ui.TextInput(
        label="what kind of resources would you provide?",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    contribution_frequency = discord.ui.TextInput(
        label="how often can you contribute?",
        placeholder="e.g., weekly, bi-weekly",
        required=True,
        style=discord.TextStyle.short,
    )
    additional_questions = discord.ui.TextInput(
        label="web design experience / additional questions?",
        placeholder="do you have web design experience? any other comments?",
        required=False,
        style=discord.TextStyle.paragraph,
    )

    async def on_submit(self, interaction: Interaction):
        approval_channel = interaction.guild.get_channel(get_channel_id("preset_approval_channel"))
        if not approval_channel:
            await interaction.response.send_message(
                "error: application approval channel not found. please contact an admin.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="new resource creator/other application",
            color=discord.Color.purple()
        )
        embed.add_field(name="applicant", value=interaction.user.mention, inline=False)
        embed.add_field(name="discord username", value=sanitize_text(self.discord_username.value), inline=False)
        embed.add_field(name="editing apps", value=sanitize_text(self.editing_apps.value), inline=False)
        embed.add_field(name="resource types", value=sanitize_text(self.resource_types.value), inline=False)
        embed.add_field(name="contribution frequency", value=sanitize_text(self.contribution_frequency.value), inline=False)
        if self.additional_questions.value:
            embed.add_field(name="web design/additional info", value=sanitize_text(self.additional_questions.value), inline=False)
        
        embed.set_footer(text=f"user id: {interaction.user.id}")

        try:
            await approval_channel.send(embed=embed)
            await interaction.response.send_message(
                "your resource creator/other application has been submitted for review!",
                ephemeral=True
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "i don't have permission to send messages in the approval channel.",
                ephemeral=True
            )
        except Exception as e:
            await interaction.response.send_message(f"an error occurred: {e}", ephemeral=True)

@bot.tree.command(name="post_apply_message", description="Posts the staff application message.")
@app_commands.default_permissions(administrator=True)
async def post_apply_message(interaction: Interaction):
    if interaction.user.id != 849354637861191742:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    """Posts the staff application embed to the designated channel."""
    channel = bot.get_channel(get_channel_id("staff_channel"))
    if not channel:
        await interaction.response.send_message(f"Error: Channel with ID {get_channel_id('staff_channel')} not found.", ephemeral=True)
        return

    embed = discord.Embed(
        title="join our staff team ‧₊˚",
        description=(
            "applications are always open and looked over on a frequent basis.\n\n"
            "for moderators, you will be put on a trial to determine your abilities to become apart of staff.\n\n"
            "**requirements for mod/activity monitor**\n"
            "- atleast level 3 on arcane\n"
            "- can be active atleast twice per week\n\n"
            "click on the “overview” button for available staff descriptions\n\n"
            "click on the “apply” button to start the application button through our bot\n\n"
            "click on “apply 2” to apply using our google form\n\n"
            "**(please ping @isabellaa.173 in the thread attached if you apply using the google form)**"
        ),
        color=discord.Color.light_grey()
    )

    view = StaffApplicationView()

    try:
        await channel.send(embed=embed, view=view)
        await interaction.response.send_message(f"Application message posted in {channel.mention}.", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message("I don't have permission to send messages in that channel.", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"An error occurred: {e}", ephemeral=True)



class SupernovaApplicationModal(discord.ui.Modal, title="Supernova Unit Application"):
    sample_of_edits = discord.ui.TextInput(
        label="Sample of edits:",
        placeholder="Please provide links to your edits.",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    social_media = discord.ui.TextInput(
        label="Social media:",
        placeholder="@your_username",
        required=True,
        style=discord.TextStyle.short,
    )
    facts_about_you = discord.ui.TextInput(
        label="Facts about you:",
        placeholder="Tell us a bit about yourself as an editor.",
        required=True,
        style=discord.TextStyle.paragraph,
    )
    rank_applying_for = discord.ui.TextInput(
        label="What rank you’re applying for (1, 2, or 3):",
        placeholder="e.g., 1",
        required=True,
        style=discord.TextStyle.short,
        max_length=5,
    )

    async def on_submit(self, interaction: Interaction):
        approval_channel = interaction.guild.get_channel(get_channel_id("supernova_approval_channel"))
        if not approval_channel:
            await interaction.response.send_message(
                f"Error: Application approval channel not found. Please contact an admin.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="New Supernova Unit Application",
            color=discord.Color.dark_grey()
        )
        embed.set_author(name=f"Applicant: {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
        embed.add_field(name="Social Media", value=sanitize_text(self.social_media.value), inline=False)
        embed.add_field(name="Rank Applying For", value=sanitize_text(self.rank_applying_for.value), inline=False)
        embed.add_field(name="Facts About Applicant", value=sanitize_text(self.facts_about_you.value), inline=False)
        embed.add_field(name="Sample of Edits", value=sanitize_text(self.sample_of_edits.value), inline=False)
        embed.set_footer(text=f"User ID: {interaction.user.id}")

        try:
            await approval_channel.send(embed=embed)
            await interaction.response.send_message(
                "Your Supernova application has been submitted for review! ",
                ephemeral=True
            )
        except discord.Forbidden:
            await interaction.response.send_message("I don't have permission to send messages in the approval channel.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"An error occurred: {e}", ephemeral=True)

class SupernovaInfoView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="apply", style=discord.ButtonStyle.secondary, custom_id="supernova_apply_button")
    async def apply_button(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SupernovaApplicationModal())

@bot.tree.command(name="post_supernova_info", description="Posts the supernova unit info embed.")
@app_commands.default_permissions(administrator=True)
async def post_supernova_info(interaction: Interaction):
    if interaction.user.id != 849354637861191742:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    """Posts the supernova unit info embed to the designated channel."""
    channel = bot.get_channel(get_channel_id("supernova_info_channel"))
    if not channel:
        await interaction.response.send_message(f"Error: Channel with ID {get_channel_id('supernova_info_channel')} not found.", ephemeral=True)
        return

    embed = discord.Embed(
        description=(
            "**want to get premium access without contributing to the starbound site or boosting?**\n\n"
            "⋆˚࿔ join the supernova unit 𝜗𝜚˚⋆\n\n"
            "rank levels:\n\n"
            "1 - most advanced editors\n"
            "2 - high following (1k+)\n"
            "3 - general rank\n\n\n"
            "perks of all rank levels\n\n"
            "- Custom rank role + 1 personal role\n"
            "- image perms in general chat\n"
            "- presets without gateway access\n\n\n"
            "rank 2 perks:\n\n"
            "- Everything in rank 3\n"
            "    - Private channel gallery to share edits\n\n"
            "Rank 1 perks:\n"
            "    - Everything in rank 2 + \n"
            "    - priority scenepack/resource requests in <#1444834307628732506>"
        ),
        color=discord.Color.dark_grey()
    )

    view = SupernovaInfoView()
    try:
        await channel.send(embed=embed, view=view)
        await interaction.response.send_message(f"Supernova info posted in {channel.mention}.", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message("I don't have permission to send messages in that channel.", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"An error occurred: {e}", ephemeral=True)


@bot.tree.command(name="editjar", description="Submit your edit to the edit jar!")
@app_commands.describe(
    video="The video you want to submit (mp4 or mov).",
    username="Your social media username (e.g., @username)."
)
async def editjar(interaction: Interaction, video: discord.Attachment, username: str):
    """Allows a user to submit a video and username to the edit jar."""
    if not video.content_type or not video.content_type.startswith("video/"):
        await interaction.response.send_message("That doesn't look like a video file. Please attach a video!", ephemeral=True)
        return

    if not url_has_video_extension(video.url):
        await interaction.response.send_message("Please use a .mp4 or .mov video file.", ephemeral=True)
        return

    try:
        with open(EDITJAR_FILE, 'r') as f:
            jar_entries = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        jar_entries = []

    new_entry = {
        "submitter_id": interaction.user.id,
        "submitter_name": interaction.user.display_name,
        "username": sanitize_text(username),
        "video_url": video.url
    }
    jar_entries.append(new_entry)

    with open(EDITJAR_FILE, 'w') as f:
        json.dump(jar_entries, f, indent=4)

    await interaction.response.send_message("Your edit has been successfully added to the jar! Good luck ", ephemeral=True)


@bot.tree.command(name="spin", description="Spin the edit jar to pick a random winner.")
async def spin(interaction: Interaction):
    """Picks a random entry from the edit jar. (Bot owner only)"""
    if str(interaction.user.id) != BOT_OWNER_ID:
        await interaction.response.send_message("Sorry, only the bot owner can spin the jar.", ephemeral=True)
        return

    try:
        with open(EDITJAR_FILE, 'r+') as f:
            jar_entries = json.load(f)
            if not jar_entries:
                await interaction.response.send_message("The edit jar is empty!", ephemeral=True)
                return

            winner = random.choice(jar_entries)
            jar_entries.remove(winner)
            f.seek(0)
            json.dump(jar_entries, f, indent=4)
            f.truncate()
            await interaction.response.send_message(f" Congrats to **{winner['username']}**! \n{winner['video_url']}")
    except (FileNotFoundError, json.JSONDecodeError):
        await interaction.response.send_message("The edit jar is empty!", ephemeral=True)


class WorkAdModal(discord.ui.Modal, title="work ad application"):
    discord_username = discord.ui.TextInput(
        label="discord username",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )
    post_title = discord.ui.TextInput(
        label="title for post",
        required=True,
        style=discord.TextStyle.short,
        max_length=100,
    )
    description = discord.ui.TextInput(
        label="description of services",
        required=True,
        style=discord.TextStyle.paragraph,
        max_length=1000,
    )
    portfolio_link = discord.ui.TextInput(
        label="portfolio link (must have 3+ reviews)",
        required=True,
        style=discord.TextStyle.short,
        max_length=500,
    )
    extra_comments = discord.ui.TextInput(
        label="extra comments",
        required=False,
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    async def on_submit(self, interaction: Interaction):
        await interaction.response.defer(ephemeral=True)

        try:
            approval_channel = await interaction.client.fetch_channel(WORK_AD_APPROVAL_CHANNEL_ID)
        except (discord.NotFound, discord.Forbidden):
            await interaction.followup.send(
                "something went wrong finding the review channel. ping a mod!",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="new work ad submission",
            color=discord.Color.light_grey()
        )
        embed.add_field(name="discord username", value=sanitize_text(self.discord_username.value), inline=False)
        embed.add_field(name="title for post", value=sanitize_text(self.post_title.value), inline=False)
        embed.add_field(name="description of services", value=sanitize_text(self.description.value), inline=False)
        embed.add_field(name="portfolio link", value=sanitize_text(self.portfolio_link.value), inline=False)
        if self.extra_comments.value:
            embed.add_field(name="extra comments", value=sanitize_text(self.extra_comments.value), inline=False)
        embed.set_footer(text=f"submitted by: {interaction.user.name} | user id: {interaction.user.id}")

        view = WorkAdApprovalView(
            applicant_id=interaction.user.id,
            post_title=sanitize_text(self.post_title.value),
            description=sanitize_text(self.description.value),
            portfolio=sanitize_text(self.portfolio_link.value),
            username=sanitize_text(self.discord_username.value),
            extra=sanitize_text(self.extra_comments.value) if self.extra_comments.value else None,
        )

        try:
            await approval_channel.send(embed=embed, view=view)
        except discord.Forbidden:
            await interaction.followup.send(
                "i don't have permission to send messages in the review channel.",
                ephemeral=True
            )
            return

        await interaction.followup.send(
            "your work ad has been sent! please wait until verification is complete to promote.",
            ephemeral=True
        )


class WorkAdApprovalView(discord.ui.View):
    def __init__(self, applicant_id, post_title, description, portfolio, username, extra):
        super().__init__(timeout=None)
        self.applicant_id = applicant_id
        self.post_title = post_title
        self.description = description
        self.portfolio = portfolio
        self.username = username
        self.extra = extra

    @discord.ui.button(label="accept", style=discord.ButtonStyle.success, custom_id="work_ad_accept")
    async def accept_button(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)

        try:
            channel = await interaction.client.fetch_channel(WORK_AD_CHANNEL_ID)
        except (discord.NotFound, discord.Forbidden):
            await interaction.followup.send("couldn't find the work ad channel.", ephemeral=True)
            return

        header = f"**<@{self.applicant_id}>'s service**"
        content_lines = [header, self.description, f"\nportfolio: {self.portfolio}"]
        if self.extra:
            content_lines.append(f"\n{self.extra}")
        post_content = "\n".join(content_lines)

        try:
            result = await channel.create_thread(
                name=self.post_title,
                content=post_content,
            )
        except discord.Forbidden:
            await interaction.followup.send("i don't have permission to create posts in that channel.", ephemeral=True)
            return
        except Exception as e:
            await interaction.followup.send(f"something went wrong creating the post: {e}", ephemeral=True)
            return

        interested_view = WorkAdInterestedView(applicant_id=self.applicant_id)
        try:
            await result.message.edit(view=interested_view)
        except Exception:
            pass

        for child in self.children:
            child.disabled = True
        try:
            await interaction.message.edit(view=self)
        except Exception:
            pass

        await interaction.followup.send(f"accepted — post created: {result.thread.mention}", ephemeral=True)

    @discord.ui.button(label="deny", style=discord.ButtonStyle.danger, custom_id="work_ad_deny")
    async def deny_button(self, interaction: Interaction, button: discord.ui.Button):
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content="application denied.", view=self)


class WorkAdInterestedView(discord.ui.View):
    def __init__(self, applicant_id):
        super().__init__(timeout=None)
        self.applicant_id = applicant_id

    @discord.ui.button(label="i'm interested", style=discord.ButtonStyle.secondary, custom_id="work_ad_interested")
    async def interested_button(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            f"꒰ <@{self.applicant_id}> , {interaction.user.mention} would like to talk to you! ꒱"
        )


class WorkAdView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="apply here ", style=discord.ButtonStyle.secondary, custom_id="work_ad_apply_button")
    async def apply_button(self, interaction: Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(WorkAdModal())


@bot.tree.command(name="post_work_ad_button", description="posts the work ad apply button in the designated thread.")
@app_commands.default_permissions(administrator=True)
async def post_work_ad_button(interaction: Interaction):
    if interaction.user.id != 849354637861191742:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    channel = bot.get_channel(WORK_AD_CHANNEL_ID)
    if not channel:
        await interaction.response.send_message(f"couldn't find channel {WORK_AD_CHANNEL_ID}.", ephemeral=True)
        return

    thread = channel.get_thread(WORK_AD_THREAD_ID)
    if not thread:
        try:
            thread = await bot.fetch_channel(WORK_AD_THREAD_ID)
        except Exception:
            thread = None

    if not thread:
        await interaction.response.send_message("couldn't find the target thread.", ephemeral=True)
        return

    view = WorkAdView()
    await thread.send(view=view)
    await interaction.response.send_message(f"apply button posted in {thread.mention}.", ephemeral=True)



@bot.tree.command(name="setchannel", description="Set up a channel for solstice features (owner only).")
@app_commands.describe(
    feature="the feature to set up (suggestion, shine, help, opinions, resource, staff, supernova_info, supernova_approval, work_ad, work_ad_approval, preset_approval)",
    channel="the channel to use for this feature"
)
@app_commands.choices(feature=[
    app_commands.Choice(name="suggestion", value="suggestion_channel"),
    app_commands.Choice(name="shine", value="shine_channel"),
    app_commands.Choice(name="help", value="help_channel"),
    app_commands.Choice(name="opinions", value="opinions_channel"),
    app_commands.Choice(name="resource requests", value="resource_channel"),
    app_commands.Choice(name="staff applications", value="staff_channel"),
    app_commands.Choice(name="supernova info", value="supernova_info_channel"),
    app_commands.Choice(name="supernova approvals", value="supernova_approval_channel"),
    app_commands.Choice(name="work ad", value="work_ad_channel"),
    app_commands.Choice(name="work ad approvals", value="work_ad_approval_channel"),
    app_commands.Choice(name="preset approvals", value="preset_approval_channel"),
])
async def setchannel_command(interaction: discord.Interaction, feature: str, channel: discord.TextChannel):
    if interaction.user.id != 849354637861191742:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    
    set_channel_id(feature, channel.id)
    await interaction.response.send_message(f" set **{feature}** to {channel.mention}", ephemeral=True)

@bot.tree.command(name="getchannels", description="View all configured channels (owner only).")
async def getchannels_command(interaction: discord.Interaction):
    if interaction.user.id != 849354637861191742:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    
    config = load_config()
    if not config:
        await interaction.response.send_message("no channels configured yet. use `/setchannel` to set them up.", ephemeral=True)
        return
    
    embed = discord.Embed(title="configured channels", color=discord.Color.blurple())
    for feature, channel_id in config.items():
        channel = interaction.guild.get_channel(channel_id)
        if channel:
            embed.add_field(name=feature, value=channel.mention, inline=False)
        else:
            embed.add_field(name=feature, value=f"channel not found (id: {channel_id})", inline=False)
    
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="balance", description="check your star points balance (owner only).")
async def balance_command(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if interaction.user.id != bot.owner_id:
        await interaction.followup.send("only the bot owner can use this command.", ephemeral=True)
        return
    user_id = interaction.user.id
    star_data = load_star_points()
    balance = star_data.get(user_id, 0)
    await interaction.followup.send(f"you have **{balance}** star points.", ephemeral=True)

@bot.tree.command(name="addstar", description="add star points to a user (owner only).")
@app_commands.describe(user="The user to add points to", amount="Amount of points to add")
async def addstar_command(interaction: discord.Interaction, user: discord.Member, amount: int):
    await interaction.response.defer(ephemeral=True)
    if interaction.user.id != interaction.guild.owner_id:
        await interaction.followup.send("only the server owner can use this command.", ephemeral=True)
        return
    if amount <= 0:
        await interaction.followup.send("amount must be positive.", ephemeral=True)
        return
    star_data = load_star_points()
    star_data[user.id] = star_data.get(user.id, 0) + amount
    save_star_points(star_data)
    await interaction.followup.send(f"added **{amount}** star points to {user.mention}. they now have **{star_data[user.id]}** points.", ephemeral=True)

@addstar_command.error
async def addstar_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    """error handler for the /addstar command."""
    if isinstance(error, app_commands.MissingAnyRole):
        await interaction.response.send_message("only the bot owner can use this command!", ephemeral=True)
    else:
        print(f"an unhandled error occurred in /addstar command: {error}")
        await interaction.response.send_message(
            "an unexpected error occurred. please check the bot's console.", ephemeral=True
        )

@bot.tree.command(name="removestar", description="remove star points from a user (owner only).")
@app_commands.describe(user="The user to remove points from", amount="Amount of points to remove")
async def removestar_command(interaction: discord.Interaction, user: discord.Member, amount: int):
    await interaction.response.defer(ephemeral=True)
    if interaction.user.id != interaction.guild.owner_id:
        await interaction.followup.send("only the server owner can use this command.", ephemeral=True)
        return
    if amount <= 0:
        await interaction.followup.send("amount must be positive.", ephemeral=True)
        return
    star_data = load_star_points()
    current = star_data.get(user.id, 0)
    if amount > current:
        await interaction.followup.send(
            f"cannot remove more points than {user.mention} has ({current}).", ephemeral=True
        )
        return
    star_data[user.id] = current - amount
    save_star_points(star_data)
    await interaction.followup.send(f"removed **{amount}** star points from {user.mention}. they now have **{star_data[user.id]}** points.", ephemeral=True)

@removestar_command.error
async def removestar_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    """error handler for the /removestar command."""
    if isinstance(error, app_commands.MissingAnyRole):
        await interaction.response.send_message("only the bot owner can use this command!", ephemeral=True)
    else:
        print(f"an unhandled error occurred in /removestar command: {error}")
        await interaction.response.send_message(
            "an unexpected error occurred. please check the bot's console.", ephemeral=True
        )

@bot.tree.command(name="viewbalance", description="view any user's star points balance (owner only).")
@app_commands.describe(user="The user to check balance for")
async def viewbalance_command(interaction: discord.Interaction, user: discord.Member):
    await interaction.response.defer(ephemeral=True)
    if interaction.user.id != interaction.guild.owner_id:
        await interaction.followup.send("only the server owner can use this command.", ephemeral=True)
        return
    star_data = load_star_points()
    balance = star_data.get(user.id, 0)
    await interaction.followup.send(f"{user.mention} has **{balance}** star points.", ephemeral=True)


if __name__ == "__main__":
    if not DISCORD_TOKEN:
        print("FATAL ERROR: DISCORD_TOKEN is not set in config.json.")
    elif not BOT_OWNER_ID:
        print("FATAL ERROR: BOT_OWNER_ID is not set in config.json.")
    else:
        bot.run(DISCORD_TOKEN)
