import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import error_logger
error_logger.setup()

import discord
from discord.ext import commands
from discord import app_commands, ui
import json
import random
import asyncio
import os
import requests
import time
from urllib.parse import quote
from collections import defaultdict
 

from utils import sanitize_text, load_json, save_json, validate_url, allowed_domains

class RateLimiter:
    def __init__(self, max_calls: int, period: float):
        self.max_calls = max_calls
        self.period = period
        self.users = defaultdict(list)

    def is_limited(self, user_id: int) -> bool:
        now = time.time()
        self.users[user_id] = [t for t in self.users[user_id] if now - t < self.period]
        if len(self.users[user_id]) >= self.max_calls:
            return True
        self.users[user_id].append(now)
        return False

req_limiter = RateLimiter(max_calls=3, period=60)
trivia_limiter = RateLimiter(max_calls=1, period=3)

def resolve_media_preview(url: str) -> str | None:
    """Return an image URL suitable for embed.set_image, or None.
    - If URL points to an image file, return it.
    - If URL is a YouTube link, return the video's thumbnail URL.
    - Otherwise return None (caller can add a link field instead).
    """
    if not url:
        return None
    url = str(url).strip()
    lower = url.lower()

    if lower.endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.tif', '.tiff', '.heic', '.heif')):
        return url

    try:
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if 'youtube.com' in host:
            qs = parse_qs(parsed.query)
            vid = qs.get('v', [None])[0]
            if vid:
                return f'https://i.ytimg.com/vi/{vid}/maxresdefault.jpg'
        if 'youtu.be' in host:
            vid = parsed.path.lstrip('/')
            if vid:
                return f'https://i.ytimg.com/vi/{vid}/maxresdefault.jpg'
    except Exception:
        pass

    if lower.endswith(('.mp4', '.mov', '.webm', '.mkv', '.avi', '.flv')):
        return url

    return None


def get_media_url_from_question(question: dict) -> str | None:
    """Return a media URL from a question dict checking multiple possible keys."""
    if not question or not isinstance(question, dict):
        return None
    for key in ('media_url', 'media', 'image', 'img', 'url'):
        val = question.get(key)
        if val:
            return val
    return None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
TRIVIA_PATH = os.path.join(BASE_DIR, "trivia_questions.json")
SCORES_PATH = os.path.join(BASE_DIR, "scores.json")
NAMES_PATH = os.path.join(BASE_DIR, "names.json")
STAR_POINTS_PATH = os.path.join(os.path.dirname(BASE_DIR), "star_points.json")
SHOP_EMBED_PATH = os.path.join(BASE_DIR, "shop_embed.json")
EARN_EMBED_PATH = os.path.join(BASE_DIR, "earn_embed.json")
CUSTOM_GAMES_PATH = os.path.join(BASE_DIR, "custom_games.json")
ORDER_CHANNEL_ID = 1404518101315489792
TRIVIA_DROP_CHANNEL_ID = 1191489762373156946
TRIVIA_DROP_CHANCE = 0.05
TRIVIA_DROP_COOLDOWN_SECONDS = 300

def load_config_with_retry(path, max_retries=5, retry_delay=0.1):
    """Load config with retry logic for file locks and partial writes (Syncthing compatibility)."""
    for attempt in range(max_retries):
        try:
            with open(path, "r") as f:
                return json.load(f)
        except (OSError, IOError, json.JSONDecodeError) as e:
            if attempt < max_retries - 1:
                wait_time = retry_delay * (2 ** attempt)
                print(f"File lock/parse error on config.json, retrying in {wait_time:.2f}s (attempt {attempt + 1}/{max_retries})...")
                time.sleep(wait_time)
            else:
                raise

try:
    config = load_config_with_retry(CONFIG_PATH)
    
    try:
        from secure_credentials_loader import get_secure_credentials
        creds = get_secure_credentials('bot4', ['discord_token'])
        TOKEN = creds.get('discord_token')
    except Exception:
        TOKEN = None

    if not TOKEN:
        TOKEN = config.get("DISCORD_TOKEN")
    REQUESTS_CHANNEL_ID = int(config.get("REQUESTS_CHANNEL_ID") or 0)
    LEADERBOARD_CHANNEL_ID = int(config.get("LEADERBOARD_CHANNEL_ID") or "1261026210301870271")
    COLLAB_CHANNEL_ID = int(config.get("COLLAB_CHANNEL_ID") or 0)
    SERVICE_EDITOR_CHANNEL_ID = int(config.get("SERVICE_EDITOR_CHANNEL_ID") or "1427458241754960053")
    STAFF_ROLE_ID = int(config.get("STAFF_ROLE_ID") or 0)
    
    google_api_keys = config.get("GOOGLE_API_KEYS", [])
    google_search_engine_ids = config.get("GOOGLE_SEARCH_ENGINE_IDS", [])
    
    if not google_api_keys:
        single_key = config.get("GOOGLE_API_KEY")
        if single_key:
            google_api_keys = [single_key]
    
    if not google_search_engine_ids:
        single_id = config.get("GOOGLE_SEARCH_ENGINE_ID")
        if single_id:
            google_search_engine_ids = [single_id]
    
    GOOGLE_API_KEYS = google_api_keys
    GOOGLE_SEARCH_ENGINE_IDS = google_search_engine_ids
    
except (FileNotFoundError, json.JSONDecodeError, TypeError, ValueError, KeyError) as e:
    print(f"ERROR: Could not load configuration from config.json. Make sure it exists and is correctly formatted. Details: {e}")
    TOKEN = None
    REQUESTS_CHANNEL_ID = None
    LEADERBOARD_CHANNEL_ID = None
    STAFF_ROLE_ID = None
    COLLAB_CHANNEL_ID = None
    SERVICE_EDITOR_CHANNEL_ID = None
    GOOGLE_API_KEYS = []
    GOOGLE_SEARCH_ENGINE_IDS = []
try:
    with open(TRIVIA_PATH, "r", encoding="utf-8") as f:
        TRIVIA_QUESTIONS = json.load(f)
except (FileNotFoundError, json.JSONDecodeError) as e:
    print(f"ERROR: Could not load trivia_questions.json. The trivia game will not work. Details: {e}")
    TRIVIA_QUESTIONS = []
except (OSError, IOError) as e:
    max_retries = 5
    retry_delay = 0.1
    for attempt in range(max_retries):
        try:
            with open(TRIVIA_PATH, "r", encoding="utf-8") as f:
                TRIVIA_QUESTIONS = json.load(f)
            break
        except (OSError, IOError) as retry_e:
            if attempt < max_retries - 1:
                wait_time = retry_delay * (2 ** attempt)
                print(f"File lock on trivia_questions.json, retrying in {wait_time:.2f}s...")
                time.sleep(wait_time)
            else:
                print(f"ERROR: Could not load trivia_questions.json after retries: {retry_e}")
                TRIVIA_QUESTIONS = []

 
intents = discord.Intents.default()
intents.guilds = True
intents.members = True
intents.message_content = True
 
class MyBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix=["!", "."], intents=intents)
        self.trivia_scores = {int(k): v for k, v in load_json(SCORES_PATH).items()}
        self.leaderboard_names = {int(k): v for k, v in load_json(NAMES_PATH).items()}
        self.active_trivia_players = set()
        self.user_question_pools = {}
        self.leaderboard_message_id = None
        self.star_points = {int(k): v for k, v in load_json(STAR_POINTS_PATH).items()}
        self.shop_embed_data = load_json(SHOP_EMBED_PATH)
        self.earn_embed_data = load_json(EARN_EMBED_PATH)
        self.active_number_games = {}
        self.active_rps_games = set()
        self.active_word_games = {}
        self.active_memory_games = {}
        self.active_20q_games = {}
        self.custom_games = {str(k): v for k, v in load_json(CUSTOM_GAMES_PATH).items()}
        self.active_custom_games = {}
        self.owner_id = 849354637861191742
        self.trivia_drop_cooldown = 0
        self.score_lock = asyncio.Lock()

    async def setup_hook(self):
        await self.tree.sync()
        print(f"Synced slash commands for {self.user}.")
        self.add_view(TriviaView())
        self.add_view(CollabView())
        self.add_view(ServiceEditorView())
        self.add_view(FreeServiceView())
        self.add_view(WorkAdView())
        self.add_view(WorkAdApprovalView(applicant_id=0, post_title="", description="", portfolio="", username="", extra=None))
        self.add_view(WorkAdInterestedView(applicant_id=0))
 
    async def on_ready(self):
        await self.change_presence(status=discord.Status.idle, activity=None)
        print(f'Logged in as {self.user} (ID: {self.user.id})')
        print('------')
 
    async def update_leaderboard(self):
        """Fetches, creates, or edits the leaderboard message in the designated channel."""
        if not LEADERBOARD_CHANNEL_ID:
            return

        channel = self.get_channel(LEADERBOARD_CHANNEL_ID)
        if not channel:
            print(f"ERROR: Leaderboard channel with ID {LEADERBOARD_CHANNEL_ID} not found.")
            return

        sorted_scores = sorted(self.trivia_scores.items(), key=lambda item: item[1], reverse=True)

        embed = discord.Embed(
            title="trivia leaderboard ∘˚˳",
            description="scores will update as you play",
            color=discord.Color.gold()
        )

        if not sorted_scores:
            embed.description = "play some games to get on the leaderboard!"
        else:
            leaderboard_text = ""
            for i, (user_id, score) in enumerate(sorted_scores[:20]):
                name = self.leaderboard_names.get(user_id)
                if not name:
                    try:
                        user = await self.fetch_user(user_id)
                        name = user.display_name
                    except discord.NotFound:
                        name = f"Unknown User (ID: {user_id})"
                leaderboard_text += f"**{i + 1}. {name}** —  {score} Stars\n"
            embed.description = leaderboard_text

        try:
            async for message in channel.history(limit=100):
                if message.author == self.user and message.embeds and message.embeds[0].title == embed.title:
                    await message.edit(embed=embed)
                    return
            await channel.send(embed=embed)
        except (discord.Forbidden, discord.HTTPException) as e:
            print(f"ERROR: Could not update leaderboard message: {e}")

bot = MyBot()
 
class RequestModal(ui.Modal, title='new request'):
    request_type = ui.TextInput(
        label='request type',
        placeholder='e.g., coloring, preset, audio, scenepack, overlay',
        style=discord.TextStyle.short,
        required=True
    )
 
    socials = ui.TextInput(
        label='socials',
        placeholder='e.g., @username on tiktok, instagram',
        style=discord.TextStyle.short,
        required=True
    )
    needs = ui.TextInput(
        label='describe your needs',
        placeholder='a summary of what you want in detail.',
        style=discord.TextStyle.paragraph,
        required=True
    )
    reference = ui.TextInput(
        label='reference picture',
        placeholder='https://example.com/image.png',
        style=discord.TextStyle.short,
        required=False
    )
 
    async def on_submit(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="new request",
            color=discord.Color.blue()
        )
        embed.add_field(name="name", value=interaction.user.display_name, inline=False)
        embed.add_field(name="request type", value=sanitize_text(self.request_type.value), inline=False)
        embed.add_field(name="socials", value=sanitize_text(self.socials.value), inline=False)
        embed.add_field(name="needs", value=sanitize_text(self.needs.value), inline=False)
        if sanitize_text(self.reference.value):
            embed.add_field(name="reference", value=sanitize_text(self.reference.value), inline=False)
 
        embed.set_footer(text=f"submitted by: {interaction.user.display_name}")
 
        await interaction.response.send_message(
            f"thanks for your submission, {interaction.user.mention}!",
            ephemeral=True
        )
 
        try:
            channel = self.bot.get_channel(REQUESTS_CHANNEL_ID)
            if channel:
                await channel.send(embed=embed)
            else:
                print(f"ERROR: Could not find the requests channel with ID {REQUESTS_CHANNEL_ID}.")
        except (discord.Forbidden, discord.HTTPException) as e:
            print(f"ERROR: Failed to send request to channel: {e}")
 
 
@bot.tree.command(name="req", description="submit a request.")
async def req_command(interaction: discord.Interaction):
    """Opens a modal for the user to submit a request."""
    if req_limiter.is_limited(interaction.user.id):
        return await interaction.response.send_message("you're going too fast! please wait.", ephemeral=True)
    modal = RequestModal()
    await interaction.response.send_modal(modal)
    modal.bot = bot

@bot.tree.command(name="newest", description="shows the latest request and pings relevant roles.")
@app_commands.checks.has_role(STAFF_ROLE_ID)
async def newest_command(interaction: discord.Interaction):
    """Shows the latest request from the requests channel."""
    try:
        channel = bot.get_channel(REQUESTS_CHANNEL_ID)
        if not channel:
            await interaction.response.send_message("could not find the requests channel. please check the `requests_channel_id`.", ephemeral=True)
            return
 
        last_message = await channel.history().get(embeds__len__gt=0)
 
        if not last_message:
            await interaction.response.send_message("no requests found in the channel.", ephemeral=True)
            return
 
        embed = last_message.embeds[0]
        request_type = ""
        for field in embed.fields:
            if field.name.lower() == "request type":
                request_type = field.value.lower()
                break
 
        ping_message = ""
        if 'audio' in request_type:
            ping_message = "<@&1261024757269139628>"
        elif 'preset' in request_type:
            ping_message = "<@&1310649490083942441>"
        elif 'scenepack' in request_type:
            ping_message = "<@&1261024904585674935>"
 
        await interaction.response.send_message(content=ping_message, embed=embed)
 
    except (discord.Forbidden, discord.HTTPException) as e:
        print(f"ERROR in /newest command: {e}")
        await interaction.response.send_message("an error occurred while fetching the latest request.", ephemeral=True)
 
@newest_command.error
async def newest_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    """Error handler for the /newest command."""
    if isinstance(error, app_commands.MissingRole):
        await interaction.response.send_message("you do not have the required role to use this command.", ephemeral=True)
    else:
        print(f"An unhandled error occurred in /newest command: {error}")
        await interaction.response.send_message(
            "an unexpected error occurred. please check the bot's console.", ephemeral=True
        )

async def search_videos(query: str, app: str) -> list:
    """Search for videos using Google Programmable Search."""
    videos = []
    search_query = f"{query} {app} tutorial"
    
    if not GOOGLE_API_KEYS or not GOOGLE_SEARCH_ENGINE_IDS:
        print("ERROR: google api keys or search engine ids not configured in config.json")
        return videos
    
    api_key = random.choice(GOOGLE_API_KEYS)
    search_engine_id = random.choice(GOOGLE_SEARCH_ENGINE_IDS)
    
    used_keys = set()
    max_retries = len(GOOGLE_API_KEYS)
    
    for attempt in range(max_retries):
        available_keys = [k for i, k in enumerate(GOOGLE_API_KEYS) if i not in used_keys]
        if not available_keys:
            break
        
        api_key = random.choice(available_keys)
        key_index = GOOGLE_API_KEYS.index(api_key)
        used_keys.add(key_index)
        
        if len(GOOGLE_SEARCH_ENGINE_IDS) == len(GOOGLE_API_KEYS):
            search_engine_id = GOOGLE_SEARCH_ENGINE_IDS[key_index]
        else:
            search_engine_id = random.choice(GOOGLE_SEARCH_ENGINE_IDS)
        
        try:
            url = "https://www.googleapis.com/customsearch/v1"
            
            headers = {
                "User-Agent": "Discord-Bot/1.0",
                "Referer": "https://discord.com"
            }
            
            params = {
                "q": search_query,
                "cx": search_engine_id,
                "key": api_key,
                "num": 6
            }
            
            response = requests.get(url, params=params, headers=headers, timeout=10)
            response.raise_for_status()
            
            result = response.json()
            
            if 'items' in result:
                for item in result['items']:
                    link = item.get('link', '')
                    title = item.get('title', 'Unknown')
                    
                    if 'youtube.com' in link or 'youtu.be' in link:
                        platform = 'YouTube'
                    elif 'tiktok.com' in link:
                        platform = 'TikTok'
                    else:
                        platform = 'Video'
                    
                    videos.append({
                        'title': title,
                        'url': link,
                        'platform': platform
                    })
            
            return videos
        
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 429:
                print(f"Rate limit hit on key {key_index}, trying next key...")
                await asyncio.sleep(1)
                continue
            elif e.response.status_code == 403:
                try:
                    error_data = e.response.json()
                    error_details = error_data.get('error', {})
                    error_message = error_details.get('message', str(e))
                    error_errors = error_details.get('errors', [])
                    reason = error_errors[0].get('reason', 'unknown') if error_errors else 'unknown'
                except ValueError:
                    error_message = str(e)
                    reason = "unknown"
                
                print(f"forbidden error on key {key_index} (masked) with engine {search_engine_id}.")
                print(f"   -> reason code: {reason}")
                print(f"   -> message: {error_message}")
                
                if reason == "accessNotConfigured":
                    print(f"   -> ACTION: Enable 'Custom Search API' in Google Cloud Console > Library.")
                    print(f"   -> CHECK: Ensure you enabled 'Custom Search API' and NOT just 'Site Restricted API'.")
                elif reason == "ipRefererBlocked":
                    print(f"   -> ACTION: Check 'Application restrictions' in Credentials. Add 'https://discord.com' to referrers or set to None.")
                continue
            else:
                print(f"Error searching with Google API: {e}")
                return videos
        except Exception as e:
            print(f"Error searching with Google API: {e}")
            return videos
    
    return videos

@bot.tree.command(name="how2", description="search for tutorials on tiktok and youtube")
@app_commands.describe(
    query="What do you want to learn? (e.g., 'cool transition effect')",
    app="Which app? (after effects, videostar, blurrr, capcut, or alight motion)"
)
async def how2_command(interaction: discord.Interaction, query: str, app: str):
    """Searches TikTok and YouTube for tutorials matching the query and app."""
    if req_limiter.is_limited(interaction.user.id):
        return await interaction.response.send_message("you're going too fast! please wait.", ephemeral=True)
    
    valid_apps = ['after effects', 'videostar', 'blurrr', 'capcut', 'alight motion']
    app_lower = app.lower().strip()
    
    if app_lower not in valid_apps:
        await interaction.response.send_message(
            f"invalid app! please choose from: {', '.join(valid_apps)}",
            ephemeral=True
        )
        return
    
    await interaction.response.defer()
    
    try:
        videos = await search_videos(query, app)
        
        if not videos:
            await interaction.followup.send(
                f"sorry, i couldn't find any tutorials for \"{query}\" using {app}. try a different search term!",
                ephemeral=True
            )
            return
        
        embed = discord.Embed(
            title=f"tutorial results: {query} in {app}",
            description=f"found {len(videos)} result(s)",
            color=discord.Color.blurple()
        )
        
        for i, video in enumerate(videos, 1):
            embed.add_field(
                name=f"{i}. {video['platform']} - {video['title'][:50]}...",
                value=f"[watch here]({video['url']})",
                inline=False
            )
        
        await interaction.followup.send(embed=embed)
    
    except Exception as e:
        print(f"Error in /how2 command: {e}")
        await interaction.followup.send(
            "an error occurred while searching for videos. please try again later.",
            ephemeral=True
        )

 

class CollabView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="Claim", style=discord.ButtonStyle.blurple, custom_id="claim_collab_spot")
    async def claim_button(self, interaction: discord.Interaction, button: ui.Button):
        """Callback for the 'Claim' button on a collab post."""
        await interaction.response.defer()

        embed = interaction.message.embeds[0]
        claimed_by_field_index = -1
        spots_field_index = -1

        for i, field in enumerate(embed.fields):
            if field.name == "spots":
                spots_field_index = i
            elif field.name == "claimed by":
                claimed_by_field_index = i

        if spots_field_index == -1:
            await interaction.followup.send("This collab post is malformed. Cannot claim a spot.", ephemeral=True)
            return

        spots_text = embed.fields[spots_field_index].value
        claimed_count, total_spots = map(int, spots_text.split('/'))

        claimed_users_mentions = []
        if claimed_by_field_index != -1:
            claimed_users_mentions = embed.fields[claimed_by_field_index].value.split('\n')

        if interaction.user.mention in claimed_users_mentions:
            await interaction.followup.send("you have already claimed a spot in this collab", ephemeral=True)
            return

        if claimed_count >= total_spots:
            await interaction.followup.send("all spots for this collab are full.", ephemeral=True)
            return

        claimed_users_mentions.append(interaction.user.mention)
        claimed_count += 1

        embed.set_field_at(spots_field_index, name="spots", value=f"{claimed_count}/{total_spots}", inline=True)

        if claimed_by_field_index != -1:
            embed.set_field_at(claimed_by_field_index, name="claimed by", value='\n'.join(claimed_users_mentions), inline=False)
        else:
            embed.add_field(name="claimed by", value='\n'.join(claimed_users_mentions), inline=False)

        if claimed_count >= total_spots:
            button.disabled = True
            button.label = "Full"
            button.style = discord.ButtonStyle.grey

        await interaction.message.edit(embed=embed, view=self)
        await interaction.followup.send(f"you have successfully claimed a spot in the collab with {embed.author.name}!", ephemeral=True)

        creator_id_str = embed.footer.text.split('|')[0].strip()
        try:
            creator_id = int(creator_id_str)
            creator = await bot.fetch_user(creator_id)
            if creator:
                await creator.send(
                    f"**{interaction.user.display_name}** has claimed a spot in your "
                    f"'{embed.fields[0].value}' collab! "
                    f"There are now {claimed_count}/{total_spots} spots filled."
                )
        except (ValueError, IndexError, discord.NotFound, discord.Forbidden):
            pass

class CollabModal(ui.Modal, title='new collab call'):
    collaborators_needed = ui.TextInput(label='how many people do you want to collab with?', placeholder='e.g., 2', required=True)
    tv_show_name = ui.TextInput(label='tv/show name', placeholder='e.g., stranger things', required=True)
    audio_choice = ui.TextInput(label='audio choice', placeholder='e.g., song name by artist, or a link', required=True)
    edit_style = ui.TextInput(label='edit style', placeholder='e.g., soft, velocity, effects-based', required=True)
    extra_notes = ui.TextInput(label='extra notes', placeholder='any other details, like deadlines or specific scenes.', style=discord.TextStyle.paragraph, required=False)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            num_collabs = int(sanitize_text(self.collaborators_needed.value))
            if num_collabs <= 0:
                raise ValueError
        except ValueError:
            await interaction.response.send_message("Please enter a valid positive number for collaborators.", ephemeral=True)
            return

        embed = discord.Embed(title="new collab call!", color=discord.Color.from_rgb(255, 255, 224))
        embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.avatar.url)
        embed.add_field(name="tv/show name", value=sanitize_text(self.tv_show_name.value), inline=True)
        embed.add_field(name="audio choice", value=sanitize_text(self.audio_choice.value), inline=True)
        embed.add_field(name="spots", value=f"0/{num_collabs}", inline=True)
        embed.add_field(name="edit style", value=sanitize_text(self.edit_style.value), inline=False)
        if sanitize_text(self.extra_notes.value):
            embed.add_field(name="extra notes", value=sanitize_text(self.extra_notes.value), inline=False)
        embed.set_footer(text=f"{interaction.user.id} | use the button below to claim a spot!")

        collab_channel = bot.get_channel(COLLAB_CHANNEL_ID)
        if not collab_channel:
            await interaction.response.send_message("Error: Collab channel not found. Please contact staff.", ephemeral=True)
            return

        await collab_channel.send(embed=embed, view=CollabView())
        await interaction.response.send_message("your collab has been posted", ephemeral=True)

@bot.tree.command(name="collab", description="post a request to collaborate with other editors")
async def collab_command(interaction: discord.Interaction):
    """Opens a modal for the user to submit a collab request."""
    if req_limiter.is_limited(interaction.user.id):
        return await interaction.response.send_message("you're going too fast! please wait.", ephemeral=True)
    await interaction.response.send_modal(CollabModal())


class ServiceEditorModal(ui.Modal, title='service editor request'):
    paid_or_free = ui.TextInput(label='paid or free request?', placeholder='e.g., paid', required=True)
    discord_user = ui.TextInput(label='discord user?', placeholder='e.g., yourusername#0000', required=True)
    description = ui.TextInput(label='detailed description on what you need:', style=discord.TextStyle.paragraph, placeholder='describe the service you are looking for in detail.', required=True)
    references = ui.TextInput(label='references:', placeholder='https://example.com/image.png or video link', required=False)
    comments = ui.TextInput(label='additional comments/accomodations:', style=discord.TextStyle.paragraph, placeholder='any other details, deadlines, or specific needs.', required=False)

    async def on_submit(self, interaction: discord.Interaction):
        embed = discord.Embed(title="new service request", color=discord.Color.from_rgb(173, 216, 230))
        embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.avatar.url)
        embed.add_field(name="requested by", value=f"{interaction.user.mention} (`@{interaction.user.name}`)", inline=False)
        embed.add_field(name="paid or free", value=sanitize_text(self.paid_or_free.value), inline=True)
        embed.add_field(name="discord user", value=sanitize_text(self.discord_user.value), inline=True)
        embed.add_field(name="description", value=sanitize_text(self.description.value), inline=False)
        if sanitize_text(self.references.value):
            embed.add_field(name="references", value=sanitize_text(self.references.value), inline=False)
        if sanitize_text(self.comments.value):
            embed.add_field(name="comments/accomodations", value=sanitize_text(self.comments.value), inline=False)
        embed.set_footer(text=f"submitted by @{interaction.user.name} ({interaction.user.id})")

        try:
            await interaction.response.send_message(embed=embed)
        except (discord.Forbidden, discord.HTTPException) as e:
            print(f"ERROR: Failed to send service request response: {e}")
            await interaction.response.send_message("an error occurred while submitting your request. please try again later.", ephemeral=True)

class FreeServiceModal(ui.Modal, title='free service editor'):
    discord_user = ui.TextInput(label='discord user', placeholder='e.g., yourusername#0000', required=True)
    description = ui.TextInput(label='description of service', style=discord.TextStyle.paragraph, placeholder='describe what you need', required=True)
    references = ui.TextInput(label='references', placeholder='https://example.com/image.png or video link', required=False)
    comments = ui.TextInput(label='additional comments', style=discord.TextStyle.paragraph, placeholder='any other details', required=False)

    async def on_submit(self, interaction: discord.Interaction):
        embed = discord.Embed(title="free service request", color=discord.Color.green())
        embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.avatar.url)
        embed.add_field(name="requested by", value=f"{interaction.user.mention} (`@{interaction.user.name}`)", inline=False)
        embed.add_field(name="discord user", value=sanitize_text(self.discord_user.value), inline=False)
        embed.add_field(name="description", value=sanitize_text(self.description.value), inline=False)
        if sanitize_text(self.references.value):
            embed.add_field(name="references", value=sanitize_text(self.references.value), inline=False)
        if sanitize_text(self.comments.value):
            embed.add_field(name="comments", value=sanitize_text(self.comments.value), inline=False)
        embed.set_footer(text=f"submitted by @{interaction.user.name} ({interaction.user.id})")
        await interaction.response.send_message(embed=embed)

@bot.tree.command(name="freeservice", description="request a free service editor.")
async def freeservice_command(interaction: discord.Interaction):
    await interaction.response.send_modal(FreeServiceModal())

class FreeServiceView(ui.View):
    def __init__(self, label="request"):
        super().__init__(timeout=None)
        btn = ui.Button(label=label, style=discord.ButtonStyle.blurple, custom_id="free_service_request_button")
        btn.callback = self.request_callback
        self.add_item(btn)

    async def request_callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(FreeServiceModal())

class FreeServiceEmbedModal(ui.Modal, title='customize embed'):
    embed_title = ui.TextInput(label='embed title', placeholder='leave blank for no title', required=False)
    embed_description = ui.TextInput(label='embed description', style=discord.TextStyle.paragraph, placeholder='leave blank for no description', required=False)
    embed_color = ui.TextInput(label='hex color', placeholder='e.g., #808080 (default: gray)', required=False)
    embed_image = ui.TextInput(label='image url', placeholder='https://example.com/image.png', required=False)
    button_label = ui.TextInput(label='button label', placeholder='default: request', required=False)

    async def on_submit(self, interaction: discord.Interaction):
        image_url = sanitize_text(self.embed_image.value)
        if image_url and not validate_url(image_url, allowed_domains):
            return await interaction.response.send_message("invalid or unapproved image url. please use approved hosts.", ephemeral=True)
            
        color = discord.Color.greyple()
        if sanitize_text(self.embed_color.value):
            hex_str = sanitize_text(self.embed_color.value).strip().lstrip('#')
            try:
                color = discord.Color(int(hex_str, 16))
            except ValueError:
                pass

        embed = discord.Embed(color=color)
        if sanitize_text(self.embed_title.value):
            embed.title = sanitize_text(self.embed_title.value)
        if sanitize_text(self.embed_description.value):
            embed.description = sanitize_text(self.embed_description.value)
        if sanitize_text(self.embed_image.value):
            embed.set_image(url=sanitize_text(self.embed_image.value))

        label = sanitize_text(self.button_label.value).strip() if sanitize_text(self.button_label.value) else "request"
        view = FreeServiceView(label=label)
        await interaction.channel.send(embed=embed, view=view)
        await interaction.response.send_message("free service menu posted", ephemeral=True)

@bot.tree.command(name="free_service_menu", description="posts the free service editor request menu.")
@app_commands.checks.has_permissions(manage_guild=True)
async def free_service_menu_command(interaction: discord.Interaction):
    await interaction.response.send_modal(FreeServiceEmbedModal())

@free_service_menu_command.error
async def free_service_menu_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message("you need 'manage server' permissions to use this command.", ephemeral=True)
    else:
        raise error

class ServiceEditorView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="request", style=discord.ButtonStyle.blurple, custom_id="service_editor_request_button")
    async def request_button(self, interaction: discord.Interaction, button: ui.Button):
        """Opens the service editor request modal."""
        await interaction.response.send_modal(ServiceEditorModal())

@bot.tree.command(name="service_menu", description="posts the service editor request menu.")
@app_commands.checks.has_permissions(manage_guild=True)
async def service_menu_command(interaction: discord.Interaction):
    """Admin command to post the service editor request message."""
    view = ServiceEditorView()
    await interaction.channel.send("need a service editor? press the button below to request!", view=view)
    await interaction.response.send_message("service menu posted", ephemeral=True)

@service_menu_command.error
async def service_menu_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message("you need 'manage server' permissions to use this command.", ephemeral=True)
    else:
        raise error

@bot.tree.command(name="leaderboard", description="shows the trivia leaderboard.")
async def leaderboard_command(interaction: discord.Interaction):
    """Displays the top 10 trivia scores."""
    if not bot.trivia_scores:
        await interaction.response.send_message("The leaderboard is empty! Play some trivia to get on it.", ephemeral=True)
        return

    sorted_scores = sorted(bot.trivia_scores.items(), key=lambda item: item[1], reverse=True)

    embed = discord.Embed(
        title=" Trivia Leaderboard ",
        description="Top 10 players with the most star points!",
        color=discord.Color.gold()
    )

    for i, (user_id, score) in enumerate(sorted_scores[:10]):
        try:
            name = bot.leaderboard_names.get(user_id)
            if not name:
                user = await bot.fetch_user(user_id)
                name = user.display_name

            embed.add_field(name=f"{i + 1}. {name}", value=f" {score} Stars", inline=False)
        except discord.NotFound:
            embed.add_field(name=f"{i + 1}. Unknown User (ID: {user_id})", value=f" {score} Stars", inline=False)

    embed.set_footer(text="This is a snapshot. For a live leaderboard, check the dedicated channel!")
    await interaction.response.send_message(embed=embed)
 
 
class TriviaQuestionView(ui.View):
    """A view that displays the buttons for a single trivia question."""
    def __init__(self, question_data: dict):
        super().__init__(timeout=180)
        self.question_data = question_data
        self.correct_answer = question_data["answer"]
        self.interaction = None
        self.result = None
 
        for key, value in question_data["options"].items():
            button = ui.Button(label=value.lower(), style=discord.ButtonStyle.secondary, custom_id=key)
            button.callback = self.button_callback
            self.add_item(button)
 
    async def button_callback(self, interaction: discord.Interaction):
        if trivia_limiter.is_limited(interaction.user.id):
            await interaction.response.send_message("you're answering too fast!", ephemeral=True)
            return
            
        self.interaction = interaction
        user_id = interaction.user.id
        chosen_answer = interaction.data["custom_id"]
 
        for item in self.children:
            item.disabled = True
 
        async with bot.score_lock:
            if chosen_answer == self.correct_answer:
                self.result = True
                bot.trivia_scores[user_id] = bot.trivia_scores.get(user_id, 0) + 1
                save_json(SCORES_PATH, bot.trivia_scores)
                response_message = f"correct! you earned a star point. you now have **{bot.trivia_scores[user_id]}** star(s)."
                if bot.trivia_scores[user_id] > 0 and bot.trivia_scores[user_id] % 5 == 0:
                    response_message += f"\n\ncongratulations! you've reached {bot.trivia_scores[user_id]} stars and earned a prize! a staff member will be with you shortly."
            else:
                self.result = False
                bot.trivia_scores[user_id] = max(0, bot.trivia_scores.get(user_id, 0) - 1)
                save_json(SCORES_PATH, bot.trivia_scores)
                correct_option_text = self.question_data["options"][self.correct_answer].lower()
                response_message = f"that's not right. correct answer: **{correct_option_text}**. you lost a star point and now have **{bot.trivia_scores[user_id]}** star(s)."
 
        next_view = NextOrQuitView()

        await interaction.response.edit_message(content=response_message, view=next_view)
        await bot.update_leaderboard()

        await next_view.wait()

        if next_view.next_question:
            self.result = 'next'
        else:
            self.result = 'quit'

        self.stop()
 
class NextOrQuitView(ui.View):
    """A view with a 'Next Question' and a 'Quit' button."""
    def __init__(self):
        super().__init__(timeout=60)
        self.next_question = False

    @ui.button(label="Next Question", style=discord.ButtonStyle.green, custom_id="next_question")
    async def next_button(self, interaction: discord.Interaction, button: ui.Button):
        self.next_question = True
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()

    @ui.button(label="Quit", style=discord.ButtonStyle.red, custom_id="quit_trivia")
    async def quit_button(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.edit_message(content="you have quit the trivia game. see you next time!", view=None)
        self.stop()

async def ask_question(interaction: discord.Interaction):
    """Selects a random question and presents it to the user."""
    user_id = interaction.user.id

    if not bot.user_question_pools.get(user_id):
        await interaction.response.edit_message(content="you've answered all the available questions! great job! play again to restart.", view=None)
        if user_id in bot.active_trivia_players:
            bot.active_trivia_players.remove(user_id)
        if user_id in bot.user_question_pools:
            del bot.user_question_pools[user_id]
        return

    question_data = bot.user_question_pools[user_id].pop(random.randrange(len(bot.user_question_pools[user_id])))

    question_text = f"**{question_data['difficulty'].lower()} question:**\n> {question_data['question']}"
    
    question_view = TriviaQuestionView(question_data)
    
    if interaction.response.is_done():
        await interaction.followup.send(question_text, view=question_view, ephemeral=True)
    else:
        await interaction.response.send_message(question_text, view=question_view, ephemeral=True)
 
    await question_view.wait()
 
    if question_view.result == 'next':
        await ask_question(question_view.interaction)
    else:
        if user_id in bot.active_trivia_players:
            bot.active_trivia_players.remove(user_id)
        if user_id in bot.user_question_pools:
            del bot.user_question_pools[user_id]
        if question_view.result is None and not interaction.response.is_done():
             await interaction.edit_original_response(content="you took too long to answer! the game has ended.", view=None)

class TriviaView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)
 
    @ui.button(label="Start Trivia", style=discord.ButtonStyle.green, custom_id="start_trivia_button")
    async def start_trivia(self, interaction: discord.Interaction, button: ui.Button):
        """Callback for the 'Start Trivia' button."""
        user_id = interaction.user.id
 
        if not TRIVIA_QUESTIONS:
            await interaction.response.send_message(
                "sorry, there are no trivia questions loaded right now.",
                ephemeral=True
            )
            return
 
        if user_id in bot.active_trivia_players:
            await interaction.response.send_message(
                "you already have a trivia question active! please answer it before starting a new one.",
                ephemeral=True
            )
            return
 
        bot.active_trivia_players.add(user_id)
        bot.user_question_pools[user_id] = TRIVIA_QUESTIONS.copy()
        await ask_question(interaction)
@bot.tree.command(name="editq", description="start a game of editors trivia!")
async def editq_command(interaction: discord.Interaction):
    """Starts the Editors Trivia game with an explanation."""

    intro_text = (
        "welcome to starbound's editors trivia! these questions are mostly focused on known terms in the fan editing community, "
        "but it can also have a few pop culture and tv questions too!\n\n"
        "- every time you answer a question correctly, you earn a star point.\n"
        "- for every question you get wrong, you lose a star, which can go in the negatives.\n"
        "- every 5 stars will get you a prize."
    )

    view = TriviaView()
    await interaction.response.send_message(
        intro_text,
        view=view
    )


class NumberGuessView(ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=180)
        self.user_id = user_id
        
    @ui.button(label="1-10", style=discord.ButtonStyle.primary, custom_id="guess_1_10")
    async def guess_1_10(self, interaction: discord.Interaction, button: ui.Button):
        await self.handle_guess(interaction, 1, 10)
        
    @ui.button(label="11-20", style=discord.ButtonStyle.primary, custom_id="guess_11_20")
    async def guess_11_20(self, interaction: discord.Interaction, button: ui.Button):
        await self.handle_guess(interaction, 11, 20)
        
    @ui.button(label="21-30", style=discord.ButtonStyle.primary, custom_id="guess_21_30")
    async def guess_21_30(self, interaction: discord.Interaction, button: ui.Button):
        await self.handle_guess(interaction, 21, 30)
        
    @ui.button(label="31-40", style=discord.ButtonStyle.primary, custom_id="guess_31_40")
    async def guess_31_40(self, interaction: discord.Interaction, button: ui.Button):
        await self.handle_guess(interaction, 31, 40)
        
    @ui.button(label="41-50", style=discord.ButtonStyle.primary, custom_id="guess_41_50")
    async def guess_41_50(self, interaction: discord.Interaction, button: ui.Button):
        await self.handle_guess(interaction, 41, 50)
        
    async def handle_guess(self, interaction: discord.Interaction, min_range: int, max_range: int):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("this isn't your game!", ephemeral=True)
            return
            
        game_data = bot.active_number_games.get(self.user_id)
        if not game_data:
            await interaction.response.send_message("your game has ended. start a new one with /guessnumber", ephemeral=True)
            return
            
        target_number = game_data['number']
        game_data['attempts'] += 1
        
        if min_range <= target_number <= max_range:
            if target_number == min_range or target_number == max_range:
                response = f"correct! the number was **{target_number}**! you guessed it in **{game_data['attempts']}** attempts!"
                bot.star_points[self.user_id] = bot.star_points.get(self.user_id, 0) + 2
                save_json(STAR_POINTS_PATH, bot.star_points)
                response += f"\n\nyou earned **2 star points**! you now have **{bot.star_points[self.user_id]}** points."
                del bot.active_number_games[self.user_id]
                await interaction.response.edit_message(content=response, view=None)
            else:
                if target_number - min_range <= max_range - target_number:
                    new_min = min_range
                    new_max = target_number - 1
                else:
                    new_min = target_number + 1
                    new_max = max_range
                    
                response = f"getting warmer! the number is between **{new_min}** and **{new_max}**!\n\nattempts: **{game_data['attempts']}**"
                await interaction.response.edit_message(content=response, view=self)
        else:
            response = f" cold! the number is not between **{min_range}** and **{max_range}**.\n\nattempts: **{game_data['attempts']}**"
            await interaction.response.edit_message(content=response, view=self)

@bot.tree.command(name="guessnumber", description="guess the mystery number and earn star points!")
async def guessnumber_command(interaction: discord.Interaction):
    """Start a number guessing game."""
    user_id = interaction.user.id
    
    if user_id in bot.active_number_games:
        await interaction.response.send_message("you already have a number guessing game active!", ephemeral=True)
        return
        
    target_number = random.randint(1, 50)
    bot.active_number_games[user_id] = {'number': target_number, 'attempts': 0}
    
    embed = discord.Embed(
            title="mystery number game",
            description="i'm thinking of a number between **1** and **50**!\n\nclick the range buttons to guess. you'll earn **2 star points** if you guess correctly!",
            color=discord.Color.purple()
        )
    
    view = NumberGuessView(user_id)
    await interaction.response.send_message(embed=embed, view=view)


WORD_LIST = [
    "fancam", "heated rivalry", "sitcom", "emowhofromwhoville", "after effects", "videostar", "alight motion", 
    "scenepack", "euphoria", "instagram", "magic bullet looks", "twixtor", "sapphire", "stranger things",
    "welcome to derry"
]

class WordScrambleModal(ui.Modal, title='word scramble guess'):
    def __init__(self, user_id: int, correct_word: str):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.correct_word = correct_word
        
    guess = ui.TextInput(
        label='your guess',
        placeholder='type your unscrambled word here...',
        style=discord.TextStyle.short,
        required=True,
        max_length=20
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("wrong game.", ephemeral=True)
            return
            
        game_data = bot.active_word_games.get(self.user_id)
        if not game_data:
            await interaction.response.send_message("your game has ended. start a new one with /wordscramble", ephemeral=True)
            return
            
        user_guess = sanitize_text(self.guess.value).lower().strip()
        game_data['attempts'] += 1
        
        if user_guess == self.correct_word:
            points = max(3, 6 - game_data['attempts'])
            bot.star_points[self.user_id] = bot.star_points.get(self.user_id, 0) + points
            save_json(STAR_POINTS_PATH, bot.star_points)
            
            embed = discord.Embed(
                title="word scramble solved!",
                description=f"congratulations! the word was **{self.correct_word}**!\n\nyou solved it in **{game_data['attempts']}** attempts and earned **{points} star points**!",
                color=discord.Color.green()
            )
            embed.set_footer(text=f"you now have {bot.star_points[self.user_id]} star points")
            
            del bot.active_word_games[self.user_id]
            await interaction.response.send_message(embed=embed)
        else:
            hints = []
            if game_data['attempts'] >= 2:
                hints.append(f"first letter: **{self.correct_word[0].upper()}**")
            if game_data['attempts'] >= 3:
                hints.append(f"last letter: **{self.correct_word[-1].upper()}**")
            if game_data['attempts'] >= 4:
                hints.append(f"word length: **{len(self.correct_word)}** letters")
                
            hint_text = "\n".join(hints) if hints else "no hints yet. keep trying!"
            
            embed = discord.Embed(
                title="incorrect",
                description=f"**{user_guess}** is not the correct word.\n\n{hint_text}\n\nattempts: **{game_data['attempts']}**",
                color=discord.Color.red()
            )
            
            await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="wordscramble", description="unscramble the word to earn star points!")
async def wordscramble_command(interaction: discord.Interaction):
    """Start a word scramble game."""
    user_id = interaction.user.id
    
    if user_id in bot.active_word_games:
        await interaction.response.send_message("you already have an active word scramble game!", ephemeral=True)
        return
        
    word = random.choice(WORD_LIST)
    scrambled = ''.join(random.sample(word, len(word)))
    
    while scrambled == word:
        scrambled = ''.join(random.sample(word, len(word)))
    
    bot.active_word_games[user_id] = {'word': word, 'scrambled': scrambled, 'attempts': 0}
    
    embed = discord.Embed(
        title="word scramble challenge",
        description=f"unscramble this word: **{scrambled.upper()}**\n\ntype your guess in the modal below!\n\nearn **3-6 star points** based on how many attempts it takes.",
        color=discord.Color.orange()
    )
    embed.add_field(name="hints", value="after 2 attempts: first letter\nafter 3 attempts: last letter\nafter 4 attempts: word length", inline=False)
    
    modal = WordScrambleModal(user_id, word)
    await interaction.response.send_message(embed=embed, view=None)
    await interaction.followup.send_modal(modal)


EDITING_TERMS = {
    "fancam": "short video focused on one person/character with effects and music",
    "velocity edit": "changing clip speed (slow→fast→slow) synced to music for drama",
    "beat drop": "when the bass hits hard - perfect moment for big transitions",
    "sync": "making movements like clips match the music beat perfectly",
    "masking": "isolating part of a clip (like just a face) to add effects around it",
    "overlay": "extra visual layers like sparkles, particles, or text on top of video",
    "coloring": "changing video colors/mood (bloom, hue, high contrast, etc.)",
    "shakes": "adding intentional screen movement to make edits more intense",
    "glitches": "digital distortion effects for dramatic or edgy transitions",
    "4k upscale": "making low-quality clips look sharper and clearer"
}

class EditQuizView(ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=120)
        self.user_id = user_id
        self.score = 0
        self.questions_asked = 0
        self.max_questions = 5
        self.current_term = None
        self.correct_answer = None
        
        bot.active_edit_quiz_games = getattr(bot, 'active_edit_quiz_games', {})
        bot.active_edit_quiz_games[user_id] = {
            'score': 0,
            'questions_asked': 0,
            'terms_used': []
        }
        
        self.next_question()
    
    def next_question(self):
        """Select next random term that hasn't been used"""
        available_terms = [term for term in EDITING_TERMS.keys() 
                          if term not in bot.active_edit_quiz_games[self.user_id]['terms_used']]
        
        if not available_terms:
            return False
        
        self.current_term = random.choice(available_terms)
        self.correct_answer = EDITING_TERMS[self.current_term]
        bot.active_edit_quiz_games[self.user_id]['terms_used'].append(self.current_term)
        return True
    
    def create_answer_buttons(self):
        """Create buttons for multiple choice answers"""
        self.clear_items()
        
        all_definitions = list(EDITING_TERMS.values())
        wrong_answers = [defn for defn in all_definitions if defn != self.correct_answer]
        random.shuffle(wrong_answers)
        
        selected_wrong = wrong_answers[:3]
        all_options = selected_wrong + [self.correct_answer]
        random.shuffle(all_options)
        
        for i, option in enumerate(all_options):
            is_correct = option == self.correct_answer
            button = ui.Button(
                label=f"option {i+1}", 
                style=discord.ButtonStyle.primary,
                custom_id=f"quiz_{i}_{'correct' if is_correct else 'wrong'}"
            )
            button.callback = self.create_button_callback(option, is_correct)
            self.add_item(button)
    
    def create_button_callback(self, option_text: str, is_correct: bool):
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != self.user_id:
                await interaction.response.send_message("this isn't your quiz!", ephemeral=True)
                return
            
            game_data = bot.active_edit_quiz_games.get(self.user_id)
            if not game_data:
                await interaction.response.send_message("quiz ended. start new one with /editquiz", ephemeral=True)
                return
            
            game_data['questions_asked'] += 1
            
            if is_correct:
                game_data['score'] += 1
                result_text = f"correct! **{self.current_term}** means: {option_text}"
                color = discord.Color.green()
            else:
                result_text = f"incorrect, **{self.current_term}** actually means: {self.correct_answer}"
                color = discord.Color.red()
            
            if game_data['questions_asked'] >= self.max_questions:
                points = game_data['score'] * 2
                bot.star_points[self.user_id] = bot.star_points.get(self.user_id, 0) + points
                save_json(STAR_POINTS_PATH, bot.star_points)
                
                embed = discord.Embed(
                    title="editing quiz complete",
                    description=f"{result_text}\n\nfinal score: **{game_data['score']}/{self.max_questions}**\n\nyou earned **{points} star points**!",
                    color=color
                )
                embed.set_footer(text=f"you now have {bot.star_points[self.user_id]} star points")
                
                del bot.active_edit_quiz_games[self.user_id]
                await interaction.response.edit_message(embed=embed, view=None)
            else:
                if self.next_question():
                    embed = discord.Embed(
                        title="editing terms quiz",
                        description=f"{result_text}\n\nnext question: what does **{self.current_term}** mean?",
                        color=color
                    )
                    embed.set_footer(text=f"score: {game_data['score']}/{game_data['questions_asked']} | question {game_data['questions_asked']+1}/{self.max_questions}")
                    
                    self.create_answer_buttons()
                    await interaction.response.edit_message(embed=embed, view=self)
                else:
                    await interaction.response.edit_message(content="quiz completed!", view=None)
        
        return button_callback

@bot.tree.command(name="editquiz", description="test your knowledge of editing terms!")
async def editquiz_command(interaction: discord.Interaction):
    """Start an editing terms quiz."""
    user_id = interaction.user.id


    
    bot.active_edit_quiz_games = getattr(bot, 'active_edit_quiz_games', {})
    if user_id in bot.active_edit_quiz_games:
        await interaction.response.send_message("you already have an active quiz!", ephemeral=True)
        return
    
    embed = discord.Embed(
        title="editing terms quiz",
        description="test your knowledge of video editing terms!\n\nyou'll get **5 multiple-choice questions** about editing terminology.\n\nearn **2 star points** for each correct answer!",
        color=discord.Color.purple()
    )
    
    view = EditQuizView(user_id)
    view.create_answer_buttons()
    
    await interaction.response.send_message(embed=embed, view=view)


EDITING_SCENARIOS = [
    {
        "scenario": "a character blinks exactly when the drum hits in the music",
        "technique": "sync",
        "description": "matching movements to music beats"
    },
    {
        "scenario": "the video suddenly speeds up then slows down dramatically during the chorus",
        "technique": "velocity edit", 
        "description": "changing clip speed for dramatic effect"
    },
    {
        "scenario": "only the character's face is visible while the background changes colors",
        "technique": "masking",
        "description": "isolating part of a clip"
    },
    {
        "scenario": "sparkles and light particles float across the whole video",
        "technique": "overlay",
        "description": "extra visual layers on top"
    },
    {
        "scenario": "the whole video has a warm orange tint like sunset",
        "technique": "coloring",
        "description": "changing video colors/mood"
    },
    {
        "scenario": "the screen shakes violently during an action scene",
        "technique": "shakes",
        "description": "adding screen movement for intensity"
    },
    {
        "scenario": "the video glitches and distorts like a damaged computer screen",
        "technique": "glitches",
        "description": "digital distortion effects"
    },
    {
        "scenario": "a blurry clip suddenly becomes crystal clear and sharp",
        "technique": "4k upscale",
        "description": "enhancing video quality"
    }
]

class TechIdentifyModal(ui.Modal, title='identify the technique'):
    def __init__(self, user_id: int, correct_answer: str, scenario: str):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.correct_answer = correct_answer
        self.scenario = scenario
        
    guess = ui.TextInput(
        label='what editing technique is this?',
        placeholder='type your answer (e.g., sync, masking, velocity edit)...',
        style=discord.TextStyle.short,
        required=True,
        max_length=30
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("this isn't your game!", ephemeral=True)
            return
            
        game_data = bot.active_tech_identify_games.get(self.user_id)
        if not game_data:
            await interaction.response.send_message("game ended. start new one with /techidentify", ephemeral=True)
            return
        
        user_guess = sanitize_text(self.guess.value).lower().strip()
        game_data['attempts'] += 1
        
        is_correct = False
        if user_guess == self.correct_answer:
            is_correct = True
        elif user_guess in self.correct_answer.split():
            is_correct = True
        
        if is_correct:
            points = max(2, 6 - game_data['attempts'])
            bot.star_points[self.user_id] = bot.star_points.get(self.user_id, 0) + points
            save_json(STAR_POINTS_PATH, bot.star_points)
            
            embed = discord.Embed(
                title="correct identification!",
                description=f"amazing! you correctly identified **{self.correct_answer}**!\n\n{self.scenario}\n\nyou solved it in **{game_data['attempts']}** attempts and earned **{points} star points**!",
                color=discord.Color.green()
            )
            embed.set_footer(text=f"you now have {bot.star_points[self.user_id]} star points")
            
            del bot.active_tech_identify_games[self.user_id]
            await interaction.response.send_message(embed=embed)
        else:
            hints = []
            if game_data['attempts'] >= 2:
                for scenario_data in EDITING_SCENARIOS:
                    if scenario_data['technique'] == self.correct_answer:
                        hints.append(f"hint: {scenario_data['description']}")
                        break
            
            hint_text = "\n".join(hints) if hints else "no hints yet. think about editing terms!"
            
            embed = discord.Embed(
                title="not quite right",
                description=f"**{user_guess}** isn't the technique i'm looking for.\n\n{hint_text}\n\nattempts: **{game_data['attempts']}**",
                color=discord.Color.orange()
            )
            
            await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="techidentify", description="identify editing techniques from scenarios!")
async def techidentify_command(interaction: discord.Interaction):
    """Start an editing technique identification game."""
    if interaction.user.id != bot.owner_id:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    
    user_id = interaction.user.id
    
    bot.active_tech_identify_games = getattr(bot, 'active_tech_identify_games', {})
    if user_id in bot.active_tech_identify_games:
        await interaction.response.send_message("you already have an active identification game!", ephemeral=True)
        return
    
    scenario_data = random.choice(EDITING_SCENARIOS)
    
    bot.active_tech_identify_games[user_id] = {
        'attempts': 0,
        'correct_answer': scenario_data['technique'],
        'scenario': scenario_data['scenario']
    }
    
    embed = discord.Embed(
        title=" editing technique identification",
        description=f"read this scenario and identify the editing technique:\n\n**{scenario_data['scenario']}**\n\ntype your answer in the modal below!\n\nearn **2-6 star points** based on attempts!",
        color=discord.Color.dark_green()
    )
    embed.add_field(name="possible techniques", value="sync, velocity edit, masking, overlay, coloring, shakes, glitches, 4k upscale", inline=False)
    
    modal = TechIdentifyModal(user_id, scenario_data['technique'], scenario_data['scenario'])
    await interaction.response.send_message(embed=embed, view=None)
    await interaction.followup.send_modal(modal)

@bot.tree.command(name="balance", description="check your star points balance (owner only).")
async def balance_command(interaction: discord.Interaction):
    if interaction.user.id != bot.owner_id:
        await interaction.response.send_message("only the bot owner can use this command.", ephemeral=True)
        return
    user_id = interaction.user.id
    balance = bot.star_points.get(user_id, 0)
    await interaction.response.send_message(f"you have **{balance}** star points.", ephemeral=True)

@bot.tree.command(name="addstar", description="add star points to a user (owner only).")
@app_commands.describe(user="The user to add points to", amount="Amount of points to add")
async def addstar_command(interaction: discord.Interaction, user: discord.Member, amount: int):
    if interaction.user.id != interaction.guild.owner_id:
        await interaction.response.send_message("only the server owner can use this command.", ephemeral=True)
        return
    if amount <= 0:
        await interaction.response.send_message("amount must be positive.", ephemeral=True)
        return
    async with bot.score_lock:
        bot.star_points[user.id] = bot.star_points.get(user.id, 0) + amount
        save_json(STAR_POINTS_PATH, bot.star_points)
        await interaction.response.send_message(f"added **{amount}** star points to {user.mention}. they now have **{bot.star_points[user.id]}** points.", ephemeral=True)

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
    if interaction.user.id != interaction.guild.owner_id:
        await interaction.response.send_message("only the server owner can use this command.", ephemeral=True)
        return
    if amount <= 0:
        await interaction.response.send_message("amount must be positive.", ephemeral=True)
        return
    async with bot.score_lock:
        current = bot.star_points.get(user.id, 0)
        if amount > current:
            await interaction.response.send_message(
                f"cannot remove more points than {user.mention} has ({current}).", ephemeral=True
            )
            return
        bot.star_points[user.id] = current - amount
        save_json(STAR_POINTS_PATH, bot.star_points)
        await interaction.response.send_message(f"removed **{amount}** star points from {user.mention}. they now have **{bot.star_points[user.id]}** points.", ephemeral=True)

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
    if interaction.user.id != interaction.guild.owner_id:
        await interaction.response.send_message("only the server owner can use this command.", ephemeral=True)
        return
    balance = bot.star_points.get(user.id, 0)
    await interaction.response.send_message(f"{user.mention} has **{balance}** star points.", ephemeral=True)

class ShopModal(ui.Modal, title='create shop embed'):
    shop_title = ui.TextInput(label='shop title', placeholder='e.g., star shop', required=True)
    shop_description = ui.TextInput(label='shop description', placeholder='welcome to the star shop!', style=discord.TextStyle.paragraph, required=True)
    items = ui.TextInput(label='shop items (one per line)', placeholder='item name | price | description', style=discord.TextStyle.paragraph, required=True)
    
    async def on_submit(self, interaction: discord.Interaction):
        bot.shop_embed_data = {'title': sanitize_text(self.shop_title.value), 'description': sanitize_text(self.shop_description.value), 'items': sanitize_text(self.items.value)}
        save_json(SHOP_EMBED_PATH, bot.shop_embed_data)
        await interaction.response.send_message("shop embed created successfully! use /showshop to display it.", ephemeral=True)

@bot.tree.command(name="shop", description="create the shop embed (owner only).")
async def shop_command(interaction: discord.Interaction):
    if interaction.user.id != interaction.guild.owner_id:
        await interaction.response.send_message("only the server owner can use this command.", ephemeral=True)
        return
    await interaction.response.send_modal(ShopModal())

@bot.tree.command(name="showshop", description="display the star shop.")
async def showshop_command(interaction: discord.Interaction):
    if not bot.shop_embed_data:
        await interaction.response.send_message("the shop hasn't been set up yet. ask the owner to use /shop first.", ephemeral=True)
        return
    embed = discord.Embed(title=bot.shop_embed_data.get('title', 'star shop'), description=bot.shop_embed_data.get('description', ''), color=discord.Color.gold())
    items_text = bot.shop_embed_data.get('items', '')
    for line in items_text.split('\n'):
        if '|' in line and line.strip():
            parts = [p.strip() for p in line.split('|')]
            if len(parts) >= 3:
                embed.add_field(name=f"{parts[0]} -  {parts[1]} points", value=parts[2], inline=False)
    await interaction.response.send_message(embed=embed)

class EarnModal(ui.Modal, title='edit earn star points'):
    earn_description = ui.TextInput(label='how to earn star points', placeholder='list ways to earn points...', style=discord.TextStyle.paragraph, required=True)
    
    async def on_submit(self, interaction: discord.Interaction):
        bot.earn_embed_data = {'description': sanitize_text(self.earn_description.value)}
        save_json(EARN_EMBED_PATH, bot.earn_embed_data)
        await interaction.response.send_message("earn embed updated successfully!", ephemeral=True)

@bot.tree.command(name="earnedit", description="create/edit how to earn star points (owner only).")
async def earnedit_command(interaction: discord.Interaction):
    if interaction.user.id != interaction.guild.owner_id:
        await interaction.response.send_message("only the server owner can use this command.", ephemeral=True)
        return
    await interaction.response.send_modal(EarnModal())

@bot.tree.command(name="earnq", description="show how to earn star points.")
async def earnq_command(interaction: discord.Interaction):
    if not bot.earn_embed_data:
        await interaction.response.send_message("the earn info hasn't been set up yet.", ephemeral=True)
        return
    embed = discord.Embed(title="﹒🪐﹒how to earn star points :: ﹑⋆", description=bot.earn_embed_data.get('description', ''), color=discord.Color.gold())
    await interaction.response.send_message(embed=embed)

@bot.command(name="displaystar")
async def displaystar_command(ctx):
    if ctx.author.id != ctx.guild.owner_id:
        return
    await ctx.message.delete()
    embeds = []
    if bot.earn_embed_data:
        earn_embed = discord.Embed(title="﹒🪐﹒how to earn star points :: ﹑⋆", description=bot.earn_embed_data.get('description', ''), color=discord.Color.gold())
        embeds.append(earn_embed)
    if bot.shop_embed_data:
        shop_embed = discord.Embed(title=bot.shop_embed_data.get('title', 'star shop'), description=bot.shop_embed_data.get('description', ''), color=discord.Color.gold())
        items_text = bot.shop_embed_data.get('items', '')
        for line in items_text.split('\n'):
            if '|' in line and line.strip():
                parts = [p.strip() for p in line.split('|')]
                if len(parts) >= 3:
                    shop_embed.add_field(name=f"{parts[0]} -  {parts[1]}", value=parts[2], inline=False)
        embeds.append(shop_embed)
    if embeds:
        await ctx.send(embeds=embeds)

class OrderModal(ui.Modal, title='place an order'):
    item_category = ui.TextInput(label='item category', placeholder='e.g., preset, coloring, overlay', style=discord.TextStyle.short, required=True)
    specific_item = ui.TextInput(label='specific item', placeholder='e.g., soft pink preset', style=discord.TextStyle.short, required=True)
    reduction_codes = ui.TextInput(label='reduction codes', placeholder='enter any discount codes', style=discord.TextStyle.short, required=False)
    
    async def on_submit(self, interaction: discord.Interaction):
        embed = discord.Embed(title="new order", color=discord.Color.green())
        embed.add_field(name="customer", value=interaction.user.mention, inline=False)
        embed.add_field(name="item category", value=sanitize_text(self.item_category.value), inline=True)
        embed.add_field(name="specific item", value=sanitize_text(self.specific_item.value), inline=True)
        if sanitize_text(self.reduction_codes.value):
            embed.add_field(name="reduction codes", value=sanitize_text(self.reduction_codes.value), inline=False)
        embed.set_footer(text=f"ordered by: {interaction.user.display_name}")
        
        channel = bot.get_channel(ORDER_CHANNEL_ID)
        if channel:
            await channel.send(embed=embed)
            await interaction.response.send_message("your order has been submitted!", ephemeral=True)
        else:
            await interaction.response.send_message("error: order channel not found.", ephemeral=True)

@bot.tree.command(name="order", description="place an order from the star shop.")
async def order_command(interaction: discord.Interaction):
    if req_limiter.is_limited(interaction.user.id):
        return await interaction.response.send_message("you're going too fast! please wait.", ephemeral=True)
    await interaction.response.send_modal(OrderModal())

class BuyModal(ui.Modal, title='complete your purchase'):
    def __init__(self, item_name: str, item_price: int):
        super().__init__()
        self.item_name = item_name
        self.item_price = item_price
        
    notes = ui.TextInput(label='reduction codes / notes', placeholder='enter any codes or specifics here', style=discord.TextStyle.paragraph, required=False)

    async def on_submit(self, interaction: discord.Interaction):
        user_id = interaction.user.id
        current = bot.star_points.get(user_id, 0)
        if current < self.item_price:
            await interaction.response.send_message("you don't have enough star points for this!", ephemeral=True)
            return
            
        async with bot.score_lock:
            bot.star_points[user_id] = bot.star_points.get(user_id, 0) - self.item_price
            save_json(STAR_POINTS_PATH, bot.star_points)
            
        embed = discord.Embed(title="new shop order", color=discord.Color.green())
        embed.add_field(name="customer", value=interaction.user.mention, inline=False)
        embed.add_field(name="item", value=self.item_name, inline=True)
        embed.add_field(name="price paid", value=f" {self.item_price}", inline=True)
        if sanitize_text(self.notes.value):
            embed.add_field(name="notes / codes", value=sanitize_text(self.notes.value), inline=False)
        embed.set_footer(text=f"ordered by: {interaction.user.display_name}")
        
        channel = bot.get_channel(ORDER_CHANNEL_ID)
        if channel:
            await channel.send(embed=embed)
            await interaction.response.send_message(f"your order for **{self.item_name}** has been submitted! {self.item_price} star points were deducted.", ephemeral=True)
        else:
            await interaction.response.send_message("error: order channel not found, but points were deducted. contact owner.", ephemeral=True)

class BuySelect(ui.Select):
    def __init__(self, options):
        super().__init__(placeholder='choose an item to buy...', min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        val = self.values[0]
        item_name, price_str = val.split('|')
        price = int(price_str)
        
        user_id = interaction.user.id
        current = bot.star_points.get(user_id, 0)
        
        if current < price:
            await interaction.response.send_message(f"you only have **{current}** star points, but **{item_name}** costs **{price}**.", ephemeral=True)
            return
            
        await interaction.response.send_modal(BuyModal(item_name, price))

class BuyView(ui.View):
    def __init__(self, options):
        super().__init__(timeout=60)
        self.add_item(BuySelect(options))

@bot.tree.command(name="buy", description="buy an item directly from the star shop using your points.")
async def buy_command(interaction: discord.Interaction):
    if req_limiter.is_limited(interaction.user.id):
        return await interaction.response.send_message("you're going too fast! please wait.", ephemeral=True)
        
    if not bot.shop_embed_data:
        await interaction.response.send_message("the shop hasn't been set up yet.", ephemeral=True)
        return
        
    items_text = bot.shop_embed_data.get('items', '')
    options = []
    for line in items_text.split('\n'):
        if '|' in line and line.strip():
            parts = [p.strip() for p in line.split('|')]
            if len(parts) >= 3:
                item_name = parts[0][:50]
                item_price_str = parts[1]
                try:
                    price = int(''.join(filter(str.isdigit, item_price_str)))
                except ValueError:
                    continue
                description = parts[2][:50]
                options.append(discord.SelectOption(label=f"{item_name} ({price})", value=f"{item_name}|{price}", description=description))
                
    if not options:
        await interaction.response.send_message("there are no items available in the shop right now.", ephemeral=True)
        return
        
    view = BuyView(options[:25])
    await interaction.response.send_message("select an item to purchase:", view=view, ephemeral=True)
 
class TriviaDropView(ui.View):
    def __init__(self, question_data: dict):
        super().__init__(timeout=60)
        self.question_data = question_data
        self.correct_answer = question_data["answer"]
        self.max_answers = 3
        self.answered_users = set()
        self.is_boosted = random.random() < 0.25

        for key, value in question_data["options"].items():
            button = ui.Button(
                label=value.lower(),
                style=discord.ButtonStyle.secondary,
                custom_id=f"trivia_drop_{key}"
            )
            button.callback = self.create_callback(key)
            self.add_item(button)

    def create_callback(self, chosen_key: str):
        async def callback(interaction: discord.Interaction):
            user_id = interaction.user.id

            if user_id in self.answered_users:
                await interaction.response.send_message(
                    "you already answered this one!", ephemeral=True
                )
                return

            if len(self.answered_users) >= self.max_answers:
                await interaction.response.send_message(
                    "all spots for this question have been taken!", ephemeral=True
                )
                return

            self.answered_users.add(user_id)
            base_points = 3 if self.is_boosted else 1

            if chosen_key == self.correct_answer:
                bot.star_points[user_id] = bot.star_points.get(user_id, 0) + base_points
                save_json(STAR_POINTS_PATH, bot.star_points)
                result = (
                    f"right, {interaction.user.mention}. "
                    f"+{base_points} star point{'s' if base_points > 1 else ''} "
                    f"(total: {bot.star_points[user_id]})"
                )
            else:
                result = (
                    f"wrong, {interaction.user.mention}."
                )

            if len(self.answered_users) >= self.max_answers:
                for item in self.children:
                    item.disabled = True
                await interaction.response.edit_message(view=self)
                await interaction.followup.send(result)
                self.stop()
            else:
                remaining = self.max_answers - len(self.answered_users)
                await interaction.response.send_message(result, ephemeral=False)

        return callback

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        try:
            self.message = getattr(self, "message", None)
            if self.message:
                await self.message.edit(
                    content="time's up! no more answers accepted.",
                    view=self,
                )
        except (discord.NotFound, discord.HTTPException):
            pass


class VideoPlayerView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.upvotes = set()
        self.downvotes = set()

    @ui.button(label="️ 0", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: ui.Button):
        user_id = interaction.user.id
        if user_id in self.upvotes:
            self.upvotes.remove(user_id)
        else:
            self.upvotes.add(user_id)
            self.downvotes.discard(user_id)

        button.label = f"️ {len(self.upvotes)}"
        self.children[1].label = f"️ {len(self.downvotes)}"
        await interaction.response.edit_message(view=self)

    @ui.button(label="️ 0", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: ui.Button):
        user_id = interaction.user.id
        if user_id in self.downvotes:
            self.downvotes.remove(user_id)
        else:
            self.downvotes.add(user_id)
            self.upvotes.discard(user_id)

        self.children[0].label = f"️ {len(self.upvotes)}"
        button.label = f"️ {len(self.downvotes)}"
        await interaction.response.edit_message(view=self)


@bot.event
async def on_message(message):
    if message.author.bot:
        await bot.process_commands(message)
        return

    if message.channel.id in [1489446432275693598, 1261026210301870271]:
        has_video = False
        video_url = ""
        video_file = None
        for att in message.attachments:
            if att.filename.lower().endswith(('.mp4', '.mov', '.webm')):
                has_video = True
                video_file = await att.to_file()
                break
        
        if not has_video:
            video_domains = ['youtube.com', 'youtu.be', 'tiktok.com', 'instagram.com/reel', 'twitter.com', 'x.com', '.mp4']
            for word in message.content.split():
                if any(domain in word.lower() for domain in video_domains):
                    has_video = True
                    video_url = word
                    break
                    
        if has_video:
            try:
                await message.delete()
            except discord.HTTPException:
                pass
                
            view = VideoPlayerView()
            content = f"submission by {message.author.display_name.lower()}"
            if video_url:
                content += f" [\u200b]({video_url})"
                await message.channel.send(content=content, view=view)
            elif video_file:
                await message.channel.send(content=content, file=video_file, view=view)

    if message.channel.id == TRIVIA_DROP_CHANNEL_ID:
        now = time.time()
        if now >= bot.trivia_drop_cooldown and TRIVIA_QUESTIONS:
            if random.random() < TRIVIA_DROP_CHANCE:
                bot.trivia_drop_cooldown = now + TRIVIA_DROP_COOLDOWN_SECONDS
                question_data = random.choice(TRIVIA_QUESTIONS)
                options_text = "\n".join(
                    f"**{k}.** {v.lower()}"
                    for k, v in question_data["options"].items()
                )
                content = (
                    f"pop quiz! {question_data['question'].lower()}\n\n"
                    f"{options_text}"
                )
                view = TriviaDropView(question_data)
                sent = await message.channel.send(content, view=view)
                view.message = sent

    await bot.process_commands(message)


WORK_AD_CHANNEL_ID = 1516222785452507136
WORK_AD_APPROVAL_CHANNEL_ID = 1516222785452507136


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

    async def on_submit(self, interaction: discord.Interaction):
        portfolio = sanitize_text(self.portfolio_link.value)
        if portfolio and not validate_url(portfolio, allowed_domains):
            return await interaction.response.send_message("invalid or unapproved portfolio url. please use approved hosts.", ephemeral=True)
            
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
    async def accept_button(self, interaction: discord.Interaction, button: discord.ui.Button):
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
            message = await channel.send(content=post_content, view=WorkAdInterestedView(applicant_id=self.applicant_id))
        except discord.Forbidden:
            await interaction.followup.send("i don't have permission to send messages in that channel.", ephemeral=True)
            return
        except Exception as e:
            await interaction.followup.send(f"something went wrong creating the post: {e}", ephemeral=True)
            return

        for child in self.children:
            child.disabled = True
        try:
            await interaction.message.edit(view=self)
        except Exception:
            pass

        await interaction.followup.send(f"accepted — post created: {message.jump_url}", ephemeral=True)

    @discord.ui.button(label="deny", style=discord.ButtonStyle.danger, custom_id="work_ad_deny")
    async def deny_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content="application denied.", view=self)


class WorkAdInterestedView(discord.ui.View):
    def __init__(self, applicant_id):
        super().__init__(timeout=None)
        self.applicant_id = applicant_id

    @discord.ui.button(label="i'm interested", style=discord.ButtonStyle.secondary, custom_id="work_ad_interested")
    async def interested_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            f"꒰ <@{self.applicant_id}> , {interaction.user.mention} would like to talk to you! ꒱"
        )


class WorkAdView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="apply here ", style=discord.ButtonStyle.secondary, custom_id="work_ad_apply_button")
    async def apply_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(WorkAdModal())


@bot.tree.command(name="post_work_ad_button", description="posts the work ad apply button in the designated channel.")
@app_commands.default_permissions(administrator=True)
async def post_work_ad_button(interaction: discord.Interaction):
    try:
        channel = await bot.fetch_channel(WORK_AD_CHANNEL_ID)
    except (discord.NotFound, discord.Forbidden):
        await interaction.response.send_message(f"couldn't find channel {WORK_AD_CHANNEL_ID}.", ephemeral=True)
        return

    view = WorkAdView()
    await channel.send(view=view)
    await interaction.response.send_message(f"apply button posted in {channel.mention}.", ephemeral=True)





class CreateGameModal(ui.Modal, title='create a custom game'):
    game_name = ui.TextInput(
        label='game name',
        placeholder='e.g., Guess the Movie',
        style=discord.TextStyle.short,
        required=True,
        max_length=50
    )
    
    description = ui.TextInput(
        label='game description',
        placeholder='brief description of how the game works',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=500
    )
    
    points_reward = ui.TextInput(
        label='points reward for correct answer',
        placeholder='e.g., 5',
        style=discord.TextStyle.short,
        required=True,
        max_length=3
    )
    
    link_to_stars = ui.TextInput(
        label='link to star points? (yes/no)',
        placeholder='yes or no',
        style=discord.TextStyle.short,
        required=True,
        max_length=3
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != bot.owner_id:
            await interaction.response.send_message("only the bot owner can create games!", ephemeral=True)
            return
        
        try:
            points = int(self.points_reward.value)
            if points < 0:
                await interaction.response.send_message("points must be a positive number!", ephemeral=True)
                return
        except ValueError:
            await interaction.response.send_message("points must be a valid number!", ephemeral=True)
            return
        
        link_stars = self.link_to_stars.value.lower() in ['yes', 'y', 'true']
        
        game_id = sanitize_text(self.game_name.value).lower().replace(' ', '_')
        
        if game_id in bot.custom_games:
            await interaction.response.send_message(f"a game with the name '{self.game_name.value}' already exists!", ephemeral=True)
            return
        
        game_data = {
            'name': sanitize_text(self.game_name.value),
            'description': sanitize_text(self.description.value),
            'points': points,
            'link_to_stars': link_stars,
            'questions': []
        }
        
        bot.custom_games[game_id] = game_data
        save_json(CUSTOM_GAMES_PATH, bot.custom_games)
        
        embed = discord.Embed(
            title="game created!",
            description=f"**{game_data['name']}** has been created.\n\npoints per correct answer: **{points}**\nlinked to star points: **{'yes' if link_stars else 'no'}**\n\nuse `/addquestion {game_id}` to add questions.",
            color=discord.Color.green()
        )
        
        await interaction.response.send_message(embed=embed, ephemeral=True)


class AddQuestionModal(ui.Modal, title='add a question'):
    def __init__(self, game_id: str):
        super().__init__()
        self.game_id = game_id
    
    question = ui.TextInput(
        label='question text',
        placeholder='ask a question',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=300
    )
    
    correct_answer = ui.TextInput(
        label='correct answer',
        placeholder='the correct answer',
        style=discord.TextStyle.short,
        required=True,
        max_length=100
    )
    
    wrong_answer_1 = ui.TextInput(
        label='wrong answer 1',
        placeholder='a wrong answer',
        style=discord.TextStyle.short,
        required=True,
        max_length=100
    )
    
    wrong_answer_2 = ui.TextInput(
        label='wrong answer 2',
        placeholder='another wrong answer',
        style=discord.TextStyle.short,
        required=True,
        max_length=100
    )
    
    wrong_answer_3 = ui.TextInput(
        label='wrong answer 3',
        placeholder='another wrong answer',
        style=discord.TextStyle.short,
        required=True,
        max_length=100
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != bot.owner_id:
            await interaction.response.send_message("only the bot owner can add questions!", ephemeral=True)
            return
        
        game_id = self.game_id
        
        if game_id not in bot.custom_games:
            await interaction.response.send_message(f"game '{game_id}' not found!", ephemeral=True)
            return
        
        question_data = {
            'question': sanitize_text(self.question.value),
            'correct': sanitize_text(self.correct_answer.value),
            'wrong': [
                sanitize_text(self.wrong_answer_1.value),
                sanitize_text(self.wrong_answer_2.value),
                sanitize_text(self.wrong_answer_3.value)
            ]
        }
        
        bot.custom_games[game_id]['questions'].append(question_data)
        save_json(CUSTOM_GAMES_PATH, bot.custom_games)
        
        embed = discord.Embed(
            title="question added!",
            description=f"question has been added to **{bot.custom_games[game_id]['name']}**.\ntotal questions: **{len(bot.custom_games[game_id]['questions'])}**",
            color=discord.Color.green()
        )
        
        await interaction.response.send_message(embed=embed, ephemeral=True)


class AddMediaQuestionModal(ui.Modal, title='add a media question'):
    def __init__(self, game_id: str):
        super().__init__()
        self.game_id = game_id
    
    question = ui.TextInput(
        label='question text',
        placeholder='ask a question',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=300
    )
    
    media_url = ui.TextInput(
        label='image/video url',
        placeholder='https://example.com/image.png or https://youtube.com/watch?v=...',
        style=discord.TextStyle.short,
        required=True,
        max_length=200
    )
    
    correct_answer = ui.TextInput(
        label='correct answer',
        placeholder='the correct answer',
        style=discord.TextStyle.short,
        required=True,
        max_length=100
    )
    
    wrong_answers = ui.TextInput(
        label='wrong answers (separate with | pipe)',
        placeholder='wrong answer 1 | wrong answer 2 | wrong answer 3',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=300
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        media_url = sanitize_text(self.media_url.value)
        if media_url and not validate_url(media_url, allowed_domains):
            return await interaction.response.send_message("invalid or unapproved media url. please use approved hosts.", ephemeral=True)
            
        if interaction.user.id != bot.owner_id:
            await interaction.response.send_message("only the bot owner can add questions!", ephemeral=True)
            return
        
        game_id = self.game_id
        
        if game_id not in bot.custom_games:
            await interaction.response.send_message(f"game '{game_id}' not found!", ephemeral=True)
            return
        
        wrong_list = [sanitize_text(w.strip()) for w in self.wrong_answers.value.split('|')]
        
        if len(wrong_list) < 3:
            await interaction.response.send_message("please provide 3 wrong answers separated by | (pipe).", ephemeral=True)
            return
        
        question_data = {
            'question': sanitize_text(self.question.value),
            'media_url': sanitize_text(self.media_url.value),
            'correct': sanitize_text(self.correct_answer.value),
            'wrong': wrong_list[:3]
        }
        
        bot.custom_games[game_id]['questions'].append(question_data)
        save_json(CUSTOM_GAMES_PATH, bot.custom_games)
        
        embed = discord.Embed(
            title="media question added!",
            description=f"media question has been added to **{bot.custom_games[game_id]['name']}**.\ntotal questions: **{len(bot.custom_games[game_id]['questions'])}**",
            color=discord.Color.green()
        )
        
        await interaction.response.send_message(embed=embed, ephemeral=True)


class AddOtherQuestionModal(ui.Modal, title='add another question type'):
    def __init__(self, game_id: str):
        super().__init__()
        self.game_id = game_id

    question = ui.TextInput(
        label='question text',
        placeholder='ask a question',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=400
    )

    qtype = ui.TextInput(
        label='question type',
        placeholder='e.g., short_response, fill_blank, matching, true_false, essay, typing',
        style=discord.TextStyle.short,
        required=True,
        max_length=50
    )

    correct_answer = ui.TextInput(
        label='correct answer (optional)',
        placeholder='the correct answer (if applicable)',
        style=discord.TextStyle.short,
        required=False,
        max_length=200
    )

    media_url = ui.TextInput(
        label='media url (optional)',
        placeholder='https://example.com/image.png or https://youtube.com/watch?v=...',
        style=discord.TextStyle.short,
        required=False,
        max_length=200
    )

    extra = ui.TextInput(
        label='extra (wrong answers or metadata)',
        placeholder='wrong1 | wrong2 | wrong3  OR other metadata',
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=500
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != bot.owner_id:
            await interaction.response.send_message("only the bot owner can add questions!", ephemeral=True)
            return

        game_id = self.game_id
        if game_id not in bot.custom_games:
            await interaction.response.send_message(f"game '{game_id}' not found!", ephemeral=True)
            return

        media_url = sanitize_text(self.media_url.value)
        if media_url and not validate_url(media_url, allowed_domains):
            return await interaction.response.send_message("invalid or unapproved media url. please use approved hosts.", ephemeral=True)

        qtype = sanitize_text(self.qtype.value).lower()
        wrong_list = [w.strip() for w in self.extra.value.split('|')] if sanitize_text(self.extra.value) else []

        question_data = {
            'question': sanitize_text(self.question.value),
            'type': qtype,
            'correct': sanitize_text(self.correct_answer.value) if sanitize_text(self.correct_answer.value) else None,
            'wrong': wrong_list,
        }
        if media_url:
            question_data['media_url'] = media_url

        bot.custom_games[game_id]['questions'].append(question_data)
        save_json(CUSTOM_GAMES_PATH, bot.custom_games)

        embed = discord.Embed(
            title="question added!",
            description=f"{qtype} question has been added to **{bot.custom_games[game_id]['name']}**.\ntotal questions: **{len(bot.custom_games[game_id]['questions'])}**",
            color=discord.Color.green()
        )

        await interaction.response.send_message(embed=embed, ephemeral=True)


class ShortResponseModal(ui.Modal, title='submit your answer'):
    def __init__(self, user_id: int, game_id: str, question_index: int, channel_id: int, message_id: int):
        super().__init__()
        self.user_id = user_id
        self.game_id = game_id
        self.question_index = question_index
        self.channel_id = channel_id
        self.message_id = message_id

    answer = ui.TextInput(
        label='your answer',
        placeholder='type your short response here',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=400
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("this isn't your game!", ephemeral=True)
            return

        game = bot.custom_games.get(self.game_id)
        if not game or self.question_index >= len(game['questions']):
            await interaction.response.send_message("the question could not be found or the game ended.", ephemeral=True)
            return

        question = game['questions'][self.question_index]

        user_resp = sanitize_text(self.answer.value).lower()
        correct_answer = question.get('correct')

        channel = bot.get_channel(self.channel_id)
        orig_message = None
        try:
            if channel:
                orig_message = await channel.fetch_message(self.message_id)
        except Exception:
            orig_message = None

        game_session = bot.active_custom_games.get(self.user_id)
        if not game_session:
            await interaction.response.send_message("your game session has ended.", ephemeral=True)
            return

        if correct_answer:
            is_correct = sanitize_text(correct_answer).lower() == user_resp
        else:
            is_correct = None  # unknown; requires manual review

        if is_correct is True:
            game_session['correct'] += 1
            points = game.get('points', 0)
            if game.get('link_to_stars'):
                bot.star_points[self.user_id] = bot.star_points.get(self.user_id, 0) + points
                save_json(STAR_POINTS_PATH, bot.star_points)

            embed = discord.Embed(
                title="correct! ",
                description=f"you earned **{points} points**!\n\nquestion {self.question_index + 1} of {len(game['questions'])}",
                color=discord.Color.green()
            )
            if game.get('link_to_stars'):
                embed.set_footer(text=f"star points: {bot.star_points[self.user_id]}")

        elif is_correct is False:
            game_session['incorrect'] += 1
            embed = discord.Embed(
                title="incorrect ",
                description=f"the correct answer was: **{correct_answer}**\n\nquestion {self.question_index + 1} of {len(game['questions'])}",
                color=discord.Color.red()
            )

        else:
            submissions = game_session.setdefault('submissions', [])
            submissions.append({
                'question_index': self.question_index,
                'answer': self.answer.value,
                'timestamp': int(time.time())
            })
            embed = discord.Embed(
                title="answer received",
                description="your response has been recorded and will be reviewed by staff. no automatic points awarded.",
                color=discord.Color.dark_blue()
            )

        next_index = self.question_index + 1

        if orig_message:
            try:
                if next_index < len(game['questions']):
                    next_q = game['questions'][next_index]
                    q_media = get_media_url_from_question(question)
                    if q_media:
                        preview = resolve_media_preview(q_media)
                        if preview:
                            try:
                                embed.set_image(url=preview)
                            except Exception:
                                embed.add_field(name="media", value=f"[view media]({q_media})", inline=False)
                        else:
                            embed.add_field(name="media", value=f"[view media]({q_media})", inline=False)

                    q_timeout = next_q.get('timeout', 60)
                    timeout_val = None if (q_timeout is None or (isinstance(q_timeout, (int, float)) and q_timeout <= 0)) else q_timeout

                    continue_view = CustomGameContinueView(self.user_id, self.game_id, next_index, game_session, game, timeout_val)
                    await orig_message.edit(embed=embed, view=continue_view)
                else:
                    correct = game_session.get('correct', 0)
                    total = len(game['questions'])
                    percentage = (correct / total * 100) if total > 0 else 0
                    final_embed = discord.Embed(
                        title=f"{game['name']} - Game Complete!",
                        description=f"**{correct}/{total}** correct ({percentage:.1f}%)",
                        color=discord.Color.gold()
                    )
                    if game.get('link_to_stars'):
                        total_earned = correct * game.get('points', 0)
                        final_embed.add_field(name="points earned", value=f"**{total_earned}**", inline=False)
                        final_embed.set_footer(text=f"total star points: {bot.star_points.get(self.user_id, 0)}")
                    if self.user_id in bot.active_custom_games:
                        del bot.active_custom_games[self.user_id]
                    await orig_message.edit(embed=final_embed, view=None)
            except Exception:
                await interaction.response.send_message(embed=embed)
        else:
            await interaction.response.send_message(embed=embed)



class CustomGameQuestionView(ui.View):
    def __init__(self, user_id: int, game_id: str, question_index: int, question_timeout: int = None):
        self.user_id = user_id
        self.game_id = game_id
        self.question_index = question_index
        self.game_data = bot.custom_games.get(game_id)

        if not self.game_data or question_index >= len(self.game_data['questions']):
            super().__init__(timeout=None)
            return

        current_question = self.game_data['questions'][question_index]

        if question_timeout is None:
            q_timeout = current_question.get('timeout', 60)
        else:
            q_timeout = question_timeout
        timeout_val = None if (q_timeout is None or (isinstance(q_timeout, (int, float)) and q_timeout <= 0)) else q_timeout

        super().__init__(timeout=timeout_val)

        correct = current_question['correct']
        wrong = current_question['wrong']

        q_type = current_question.get('type', '').lower().replace('\\', '')

        if q_type in ('short_response', 'short-response', 'short', 'text', 'fill_blank', 'matching', 'true_false', 'true or false', 'essay', 'typing'):
            answer_btn = ui.Button(label="answer", style=discord.ButtonStyle.blurple, custom_id=f"custom_q_answer_{game_id}_{question_index}")
            async def answer_btn_cb(interaction: discord.Interaction):
                if interaction.user.id != self.user_id:
                    await interaction.response.send_message("this isn't your game!", ephemeral=True)
                    return

                modal = ShortResponseModal(self.user_id, self.game_id, self.question_index, interaction.channel.id, interaction.message.id)
                await interaction.response.send_modal(modal)

            answer_btn.callback = answer_btn_cb
            self.add_item(answer_btn)
            return

        correct_ans = correct if correct is not None else "unknown"
        answers = [correct_ans] + [w for w in wrong if w is not None]
        random.shuffle(answers)

        for answer in answers:
            is_correct = answer == correct_ans
            ans_str = str(answer)
            button = ui.Button(
                label=ans_str[:80],
                style=discord.ButtonStyle.gray,
                custom_id=f"custom_q_{game_id}_{question_index}_{ans_str[:20]}"
            )
            button.callback = self.create_answer_callback(is_correct, answer)
            self.add_item(button)
    
    def create_answer_callback(self, is_correct: bool, answer_text: str):
        async def callback(interaction: discord.Interaction):
            if interaction.user.id != self.user_id:
                await interaction.response.send_message("this isn't your game!", ephemeral=True)
                return
            
            game_session = bot.active_custom_games.get(self.user_id)
            if not game_session:
                await interaction.response.send_message("your game session has ended.", ephemeral=True)
                return
            
            current_question = self.game_data['questions'][self.question_index]
            if is_correct:
                game_session['correct'] += 1
                points = self.game_data['points']
                
                if self.game_data['link_to_stars']:
                    bot.star_points[self.user_id] = bot.star_points.get(self.user_id, 0) + points
                    save_json(STAR_POINTS_PATH, bot.star_points)
                
                embed = discord.Embed(
                    title="correct! ",
                    description=f"you earned **{points} points**!\n\nquestion {self.question_index + 1} of {len(self.game_data['questions'])}",
                    color=discord.Color.green()
                )
                
                if self.game_data['link_to_stars']:
                    embed.set_footer(text=f"star points: {bot.star_points[self.user_id]}")
                
            else:
                game_session['incorrect'] += 1
                embed = discord.Embed(
                    title="incorrect ",
                    description=f"the correct answer was: **{current_question['correct']}**\n\nquestion {self.question_index + 1} of {len(self.game_data['questions'])}",
                    color=discord.Color.red()
                )
            
            next_index = self.question_index + 1

            if next_index < len(self.game_data['questions']):
                next_question = self.game_data['questions'][next_index]

                current_media_url = get_media_url_from_question(current_question)
                if current_media_url:
                    preview = resolve_media_preview(current_media_url)
                    if preview:
                        try:
                            embed.set_image(url=preview)
                        except Exception:
                            embed.add_field(name="media", value=f"[view media]({current_media_url})", inline=False)
                    else:
                        embed.add_field(name="media", value=f"[view media]({current_media_url})", inline=False)

                next_media_url = get_media_url_from_question(next_question)
                if next_media_url:
                    preview_next = resolve_media_preview(next_media_url)
                    if preview_next:
                        try:
                            embed.set_image(url=preview_next)
                        except Exception:
                            embed.add_field(name="next media", value=f"[view media]({next_media_url})", inline=False)
                    else:
                        embed.add_field(name="next media", value=f"[view media]({next_media_url})", inline=False)

                q_timeout = next_question.get('timeout', 60)
                timeout_val = None if (q_timeout is None or (isinstance(q_timeout, (int, float)) and q_timeout <= 0)) else q_timeout

                continue_view = CustomGameContinueView(self.user_id, self.game_id, next_index, game_session, self.game_data, timeout_val)
                await interaction.response.edit_message(embed=embed, view=continue_view)
            else:
                correct = game_session['correct']
                total = len(self.game_data['questions'])
                percentage = (correct / total * 100) if total > 0 else 0
                
                final_embed = discord.Embed(
                    title=f"{self.game_data['name']} - Game Complete!",
                    description=f"**{correct}/{total}** correct ({percentage:.1f}%)",
                    color=discord.Color.gold()
                )
                
                if self.game_data['link_to_stars']:
                    total_earned = correct * self.game_data['points']
                    final_embed.add_field(name="points earned", value=f"**{total_earned}**", inline=False)
                    final_embed.set_footer(text=f"total star points: {bot.star_points[self.user_id]}")
                
                del bot.active_custom_games[self.user_id]
                await interaction.response.edit_message(embed=final_embed, view=None)
        
        return callback


class CustomGameContinueView(ui.View):
    def __init__(self, user_id: int, game_id: str, next_index: int, game_session: dict, game_data: dict, question_timeout: int = None):
        self.user_id = user_id
        self.game_id = game_id
        self.next_index = next_index
        self.game_session = game_session
        self.game_data = game_data
        self.question_timeout = question_timeout

        super().__init__(timeout=self.question_timeout)

    @ui.button(label="Continue", style=discord.ButtonStyle.green, custom_id="custom_continue")
    async def continue_button(self, interaction: discord.Interaction, button: ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("this isn't your game!", ephemeral=True)
            return

        next_q = self.game_data['questions'][self.next_index]
        embed = discord.Embed(
            title=self.game_data['name'],
            description=self.game_data['description'],
            color=discord.Color.purple()
        )
        embed.add_field(name=f"question {self.next_index + 1} of {len(self.game_data['questions'])}", value=f"**{next_q['question']}**", inline=False)

        media_url = get_media_url_from_question(next_q)
        if media_url:
            preview = resolve_media_preview(media_url)
            if preview:
                try:
                    embed.set_image(url=preview)
                    print(f"DEBUG: set embed image for continue from {preview}")
                except Exception as e:
                    print(f"WARNING: Failed to set continue embed image: {e}")
                    embed.add_field(name="media", value=f"[view media]({media_url})", inline=False)
            else:
                embed.add_field(name="media", value=f"[view media]({media_url})", inline=False)

        next_view = CustomGameQuestionView(self.user_id, self.game_id, self.next_index, self.question_timeout)
        await interaction.response.edit_message(embed=embed, view=next_view)

    @ui.button(label="End Game", style=discord.ButtonStyle.red, custom_id="custom_end_game")
    async def end_button(self, interaction: discord.Interaction, button: ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("this isn't your game!", ephemeral=True)
            return

        correct = self.game_session.get('correct', 0)
        total = len(self.game_data['questions'])
        percentage = (correct / total * 100) if total > 0 else 0

        final_embed = discord.Embed(
            title=f"{self.game_data['name']} - Game Complete!",
            description=f"**{correct}/{total}** correct ({percentage:.1f}%)",
            color=discord.Color.gold()
        )

        if self.game_data.get('link_to_stars'):
            total_earned = correct * self.game_data['points']
            final_embed.add_field(name="points earned", value=f"**{total_earned}**", inline=False)
            final_embed.set_footer(text=f"total star points: {bot.star_points.get(self.user_id, 0)}")

        if self.user_id in bot.active_custom_games:
            del bot.active_custom_games[self.user_id]

        await interaction.response.edit_message(embed=final_embed, view=None)


@bot.tree.command(name="makegame", description="create a custom game (owner only).")
async def makegame_command(interaction: discord.Interaction):
    """Opens a modal to create a custom game."""
    if interaction.user.id != bot.owner_id:
        await interaction.response.send_message("only the bot owner can create games!", ephemeral=True)
        return
    
    modal = CreateGameModal()
    await interaction.response.send_modal(modal)


@bot.tree.command(name="addquestion", description="add a question to a custom game (owner only).")
async def addquestion_command(interaction: discord.Interaction, game_id: str):
    """Opens a modal to add a question to a game."""
    if interaction.user.id != bot.owner_id:
        await interaction.response.send_message("only the bot owner can add questions!", ephemeral=True)
        return
    
    game_id_lower = game_id.lower().replace(' ', '_')
    
    if game_id_lower not in bot.custom_games:
        await interaction.response.send_message(f"game '{game_id}' not found. use `/listgames` to see available games.", ephemeral=True)
        return
    
    modal = AddQuestionModal(game_id_lower)
    await interaction.response.send_modal(modal)


@bot.tree.command(name="addmediaquestion", description="add an image/video question to a custom game (owner only).")
async def addmediaquestion_command(interaction: discord.Interaction, game_id: str):
    """Opens a modal to add a media question to a game."""
    if interaction.user.id != bot.owner_id:
        await interaction.response.send_message("only the bot owner can add questions!", ephemeral=True)
        return
    
    game_id_lower = game_id.lower().replace(' ', '_')
    
    if game_id_lower not in bot.custom_games:
        await interaction.response.send_message(f"game '{game_id}' not found. use `/listgames` to see available games.", ephemeral=True)
        return
    
    modal = AddMediaQuestionModal(game_id_lower)
    await interaction.response.send_modal(modal)


@bot.tree.command(name="addquest2", description="add other types of questions to a custom game (owner only).")
async def addquest2_command(interaction: discord.Interaction, game_id: str):
    """Opens a modal to add non-multiple-choice question types to a game."""
    if interaction.user.id != bot.owner_id:
        await interaction.response.send_message("only the bot owner can add questions!", ephemeral=True)
        return

    game_id_lower = game_id.lower().replace(' ', '_')
    if game_id_lower not in bot.custom_games:
        await interaction.response.send_message(f"game '{game_id}' not found. use `/listgames` to see available games.", ephemeral=True)
        return

    modal = AddOtherQuestionModal(game_id_lower)
    await interaction.response.send_modal(modal)


@bot.tree.command(name="listgames", description="list all available custom games.")
async def listgames_command(interaction: discord.Interaction):
    """Shows all available custom games."""
    if not bot.custom_games:
        await interaction.response.send_message("no custom games available yet.", ephemeral=True)
        return
    
    embed = discord.Embed(
        title="custom games",
        color=discord.Color.purple()
    )
    
    for game_id, game_data in bot.custom_games.items():
        embed.add_field(
            name=game_data['name'],
            value=f"**{len(game_data['questions'])}** questions | **{game_data['points']}** points | stars: {'yes' if game_data.get('link_to_stars') else 'no'}\n`/playgame {game_id}`",
            inline=False
        )
    
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="playgame", description="play a custom game.")
async def playgame_command(interaction: discord.Interaction, game_id: str):
    """Start playing a custom game."""
    game_id_lower = game_id.lower().replace(' ', '_')
    
    if game_id_lower not in bot.custom_games:
        await interaction.response.send_message(f"game '{game_id}' not found. use `/listgames` to see available games.", ephemeral=True)
        return
    
    game_data = bot.custom_games[game_id_lower]
    
    if not game_data['questions']:
        await interaction.response.send_message(f"**{game_data['name']}** has no questions yet!", ephemeral=True)
        return
    
    user_id = interaction.user.id
    
    if user_id in bot.active_custom_games:
        await interaction.response.send_message("you already have a game active! finish it first.", ephemeral=True)
        return
    
    bot.active_custom_games[user_id] = {'correct': 0, 'incorrect': 0}
    
    embed = discord.Embed(
        title=game_data['name'],
        description=game_data['description'],
        color=discord.Color.purple()
    )
    
    current_question = game_data['questions'][0]
    embed.add_field(
        name="question 1 of " + str(len(game_data['questions'])),
        value=f"**{current_question['question']}**",
        inline=False
    )
    
    media_url = get_media_url_from_question(current_question)
    if media_url:
        preview = resolve_media_preview(media_url)
        if preview:
            try:
                embed.set_image(url=preview)
                print(f"DEBUG: set embed image for playgame from {preview}")
            except Exception as e:
                print(f"WARNING: Failed to set embed image: {e}")
                embed.add_field(name="media", value=f"[view media]({media_url})", inline=False)
        else:
            embed.add_field(name="media", value=f"[view media]({media_url})", inline=False)

    q_timeout = current_question.get('timeout', 60)
    timeout_val = None if (q_timeout is None or (isinstance(q_timeout, (int, float)) and q_timeout <= 0)) else q_timeout

    view = CustomGameQuestionView(user_id, game_id_lower, 0, timeout_val)
    await interaction.response.send_message(embed=embed, view=view)


@bot.tree.command(name="deletegame", description="delete a custom game (owner only).")
async def deletegame_command(interaction: discord.Interaction, game_id: str):
    """Delete a custom game."""
    if interaction.user.id != bot.owner_id:
        await interaction.response.send_message("only the bot owner can delete games!", ephemeral=True)
        return
    
    game_id_lower = game_id.lower().replace(' ', '_')
    
    if game_id_lower not in bot.custom_games:
        await interaction.response.send_message(f"game '{game_id}' not found.", ephemeral=True)
        return
    
    game_name = bot.custom_games[game_id_lower]['name']
    del bot.custom_games[game_id_lower]
    save_json(CUSTOM_GAMES_PATH, bot.custom_games)
    
    await interaction.response.send_message(f"**{game_name}** has been deleted.", ephemeral=True)


class AddTriviaModal(ui.Modal, title='add trivia question'):
    question = ui.TextInput(
        label='question',
        placeholder='ask a question...',
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=300
    )
    difficulty = ui.TextInput(
        label='difficulty',
        placeholder='Easy, Medium, or Hard',
        style=discord.TextStyle.short,
        required=True,
        max_length=10
    )
    option_a = ui.TextInput(label='option A (correct answer)', style=discord.TextStyle.short, required=True, max_length=100)
    option_b = ui.TextInput(label='option B', style=discord.TextStyle.short, required=True, max_length=100)
    option_c = ui.TextInput(label='option C', style=discord.TextStyle.short, required=True, max_length=100)

    async def on_submit(self, interaction: discord.Interaction):
        difficulty = sanitize_text(self.difficulty.value).strip().capitalize()
        if difficulty not in ('Easy', 'Medium', 'Hard'):
            await interaction.response.send_message("difficulty must be Easy, Medium, or Hard.", ephemeral=True)
            return

        new_q = {
            "difficulty": difficulty,
            "question": sanitize_text(self.question.value),
            "options": {
                "a": sanitize_text(self.option_a.value),
                "b": sanitize_text(self.option_b.value),
                "c": sanitize_text(self.option_c.value),
            },
            "answer": "a"
        }

        TRIVIA_QUESTIONS.append(new_q)
        with open(TRIVIA_PATH, "w", encoding="utf-8") as f:
            json.dump(TRIVIA_QUESTIONS, f, indent=4, ensure_ascii=False)

        await interaction.response.send_message(
            f"question added! total questions: **{len(TRIVIA_QUESTIONS)}**\n> {new_q['question']}",
            ephemeral=True
        )


@bot.tree.command(name="addtrivia", description="add a question to the trivia drop pool (owner only).")
async def addtrivia_command(interaction: discord.Interaction):
    if interaction.user.id != bot.owner_id:
        await interaction.response.send_message("only the bot owner can add trivia questions.", ephemeral=True)
        return
    await interaction.response.send_modal(AddTriviaModal())


@bot.command(name="questtype")
async def questtype_command(ctx):
    if ctx.author.id != bot.owner_id:
        return
    embed = discord.Embed(
        title="available question types",
        description="these types can be used in addquest2:\n- short_response\n- fill_blank\n- matching\n- true_false\n- essay\n- typing",
        color=discord.Color.blue()
    )
    await ctx.send(embed=embed)


@bot.command(name="endgame")
async def endgame_command(ctx):
    if ctx.author.id != bot.owner_id:
        return
    bot.active_custom_games.pop(ctx.author.id, None)
    bot.active_trivia_players.discard(ctx.author.id)
    bot.active_number_games.pop(ctx.author.id, None)
    bot.active_rps_games.discard(ctx.author.id)
    bot.active_word_games.pop(ctx.author.id, None)
    bot.active_memory_games.pop(ctx.author.id, None)
    bot.active_20q_games.pop(ctx.author.id, None)
    await ctx.send("your active game sessions have been ended. you can now start a new one.")


if __name__ == "__main__":
    if not all([TOKEN, REQUESTS_CHANNEL_ID, STAFF_ROLE_ID, LEADERBOARD_CHANNEL_ID, COLLAB_CHANNEL_ID, SERVICE_EDITOR_CHANNEL_ID]):
        print("error: bot could not start. one or more required values are missing from config.json or are invalid.")
    else:
        bot.run(TOKEN)
