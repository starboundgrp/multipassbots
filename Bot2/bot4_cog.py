"""
Bot4 Features Cog - Trivia, Requests, Collabs, Games
This module contains all features from Bot4 to be loaded by Bot2
"""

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
from typing import Optional

from utils import sanitize_text, load_json, save_json

# ============================================================================
# CONFIGURATION & SETUP
# ============================================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TRIVIA_PATH = os.path.join(BASE_DIR, "trivia_questions.json")
SCORES_PATH = os.path.join(BASE_DIR, "scores.json")
NAMES_PATH = os.path.join(BASE_DIR, "names.json")
STAR_POINTS_PATH = os.path.join(os.path.dirname(BASE_DIR), "star_points.json")
SHOP_EMBED_PATH = os.path.join(BASE_DIR, "shop_embed.json")
CUSTOM_GAMES_PATH = os.path.join(BASE_DIR, "custom_games.json")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
EARN_EMBED_PATH = os.path.join(BASE_DIR, "earn_embed.json")

# Load Bot4 config
def load_bot4_config():
    """Load Bot4-specific configuration from config.json"""
    try:
        with open(CONFIG_PATH, "r") as f:
            config = json.load(f)
        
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
        
        return {
            'REQUESTS_CHANNEL_ID': int(config.get("REQUESTS_CHANNEL_ID") or 0),
            'LEADERBOARD_CHANNEL_ID': int(config.get("LEADERBOARD_CHANNEL_ID") or 0),
            'COLLAB_CHANNEL_ID': int(config.get("COLLAB_CHANNEL_ID") or 0),
            'SERVICE_EDITOR_CHANNEL_ID': int(config.get("SERVICE_EDITOR_CHANNEL_ID") or 0),
            'ORDER_CHANNEL_ID': int(config.get("ORDER_CHANNEL_ID") or 0),
            'STAFF_ROLE_ID': int(config.get("STAFF_ROLE_ID") or 0),
            'GOOGLE_API_KEYS': google_api_keys,
            'GOOGLE_SEARCH_ENGINE_IDS': google_search_engine_ids
        }
    except Exception as e:
        print(f"Warning: Could not load Bot4 config.json: {e}")
        return {
            'REQUESTS_CHANNEL_ID': 0,
            'LEADERBOARD_CHANNEL_ID': 0,
            'COLLAB_CHANNEL_ID': 0,
            'SERVICE_EDITOR_CHANNEL_ID': 0,
            'ORDER_CHANNEL_ID': 0,
            'STAFF_ROLE_ID': 0,
            'GOOGLE_API_KEYS': [],
            'GOOGLE_SEARCH_ENGINE_IDS': []
        }

BOT4_CONFIG = load_bot4_config()

# ============================================================================
# RATE LIMITER
# ============================================================================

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

# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

async def search_videos(query: str, app: str) -> list:
    """Search for videos using Google Programmable Search."""
    videos = []
    search_query = f"{query} {app} tutorial"
    
    google_api_keys = BOT4_CONFIG.get('GOOGLE_API_KEYS', [])
    google_search_engine_ids = BOT4_CONFIG.get('GOOGLE_SEARCH_ENGINE_IDS', [])
    
    if not google_api_keys or not google_search_engine_ids:
        print("ERROR: google api keys or search engine ids not configured in config.json")
        return videos
    
    api_key = random.choice(google_api_keys)
    search_engine_id = random.choice(google_search_engine_ids)
    
    used_keys = set()
    max_retries = len(google_api_keys)
    
    for attempt in range(max_retries):
        available_keys = [k for i, k in enumerate(google_api_keys) if i not in used_keys]
        if not available_keys:
            break
        
        api_key = random.choice(available_keys)
        key_index = google_api_keys.index(api_key)
        used_keys.add(key_index)
        
        if len(google_search_engine_ids) == len(google_api_keys):
            search_engine_id = google_search_engine_ids[key_index]
        else:
            search_engine_id = random.choice(google_search_engine_ids)
        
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
                print(f"forbidden error on key {key_index} with engine {search_engine_id}.")
                continue
            else:
                print(f"Error searching with Google API: {e}")
                return videos
        except Exception as e:
            print(f"Error searching with Google API: {e}")
            return videos
    
    return videos

def resolve_media_preview(url: str) -> str | None:
    """Return an image URL suitable for embed.set_image, or None."""
    if not url:
        return None
    url = str(url).strip()
    lower = url.lower()

    if lower.endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp')):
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

    return None

# ============================================================================
# MODALS
# ============================================================================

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
            channel = interaction.client.get_channel(BOT4_CONFIG['REQUESTS_CHANNEL_ID'])
            if channel:
                await channel.send(embed=embed)
            else:
                print(f"ERROR: Could not find requests channel")
        except Exception as e:
            print(f"ERROR: Failed to send request: {e}")


class CollabModal(ui.Modal, title='new collab call'):
    collaborators_needed = ui.TextInput(
        label='how many people do you want to collab with?',
        placeholder='e.g., 2',
        required=True
    )
    
    tv_show_name = ui.TextInput(
        label='tv/show name',
        placeholder='e.g., stranger things',
        required=True
    )
    
    audio_choice = ui.TextInput(
        label='audio choice',
        placeholder='e.g., song name by artist, or a link',
        required=True
    )
    
    edit_style = ui.TextInput(
        label='edit style',
        placeholder='e.g., soft, velocity, effects-based',
        required=True
    )
    
    extra_notes = ui.TextInput(
        label='extra notes',
        placeholder='any other details, like deadlines or specific scenes.',
        style=discord.TextStyle.paragraph,
        required=False
    )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            num_collabs = int(sanitize_text(self.collaborators_needed.value))
            if num_collabs <= 0:
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "please enter a valid positive number for collaborators.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="new collab call!",
            color=discord.Color.from_rgb(255, 255, 224)
        )
        embed.set_author(
            name=interaction.user.display_name,
            icon_url=interaction.user.avatar.url if interaction.user.avatar else None
        )
        embed.add_field(name="tv/show name", value=sanitize_text(self.tv_show_name.value), inline=True)
        embed.add_field(name="audio choice", value=sanitize_text(self.audio_choice.value), inline=True)
        embed.add_field(name="spots", value=f"0/{num_collabs}", inline=True)
        embed.add_field(name="edit style", value=sanitize_text(self.edit_style.value), inline=False)
        if sanitize_text(self.extra_notes.value):
            embed.add_field(name="extra notes", value=sanitize_text(self.extra_notes.value), inline=False)
        embed.set_footer(text=f"{interaction.user.id} | use the button below to claim a spot!")

        collab_channel = interaction.client.get_channel(BOT4_CONFIG['COLLAB_CHANNEL_ID'])
        if not collab_channel:
            await interaction.response.send_message(
                "error: collab channel not found. please contact staff.",
                ephemeral=True
            )
            return

        await collab_channel.send(embed=embed, view=CollabView())
        await interaction.response.send_message("your collab has been posted", ephemeral=True)


# ============================================================================
# VIEWS
# ============================================================================

class CollabView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="claim", style=discord.ButtonStyle.blurple, custom_id="claim_collab_spot")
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
            await interaction.followup.send(
                "this collab post is malformed. cannot claim a spot.",
                ephemeral=True
            )
            return

        spots_text = embed.fields[spots_field_index].value
        claimed_count, total_spots = map(int, spots_text.split('/'))

        claimed_users_mentions = []
        if claimed_by_field_index != -1:
            claimed_users_mentions = embed.fields[claimed_by_field_index].value.split('\n')

        if interaction.user.mention in claimed_users_mentions:
            await interaction.followup.send(
                "you have already claimed a spot in this collab",
                ephemeral=True
            )
            return

        if claimed_count >= total_spots:
            await interaction.followup.send("all spots for this collab are full.", ephemeral=True)
            return

        claimed_users_mentions.append(interaction.user.mention)
        claimed_count += 1

        embed.set_field_at(
            spots_field_index,
            name="spots",
            value=f"{claimed_count}/{total_spots}",
            inline=True
        )

        if claimed_by_field_index != -1:
            embed.set_field_at(
                claimed_by_field_index,
                name="claimed by",
                value='\n'.join(claimed_users_mentions),
                inline=False
            )
        else:
            embed.add_field(name="claimed by", value='\n'.join(claimed_users_mentions), inline=False)

        if claimed_count >= total_spots:
            button.disabled = True
            button.label = "full"
            button.style = discord.ButtonStyle.grey

        await interaction.message.edit(embed=embed, view=self)
        await interaction.followup.send(
            f"you have successfully claimed a spot in the collab with {embed.author.name}!",
            ephemeral=True
        )

        # Notify creator
        creator_id_str = embed.footer.text.split('|')[0].strip()
        try:
            creator_id = int(creator_id_str)
            creator = await interaction.client.fetch_user(creator_id)
            if creator:
                await creator.send(
                    f"**{interaction.user.display_name}** has claimed a spot in your "
                    f"'{embed.fields[0].value}' collab! "
                    f"there are now {claimed_count}/{total_spots} spots filled."
                )
        except Exception:
            pass


# ============================================================================
# COG CLASS
# ============================================================================

class Bot4Cog(commands.Cog, name="Bot4Features"):
    """Bot4 features: Requests, Collabs, Tutorial Search, Trivia, Games"""
    
    def __init__(self, bot):
        self.bot = bot
        self.trivia_scores = {int(k): v for k, v in load_json(SCORES_PATH).items()}
        self.leaderboard_names = {int(k): v for k, v in load_json(NAMES_PATH).items()}
        self.shop_embed_data = load_json(SHOP_EMBED_PATH)
        self.earn_embed_data = load_json(EARN_EMBED_PATH) if os.path.exists(EARN_EMBED_PATH) else None
        self.active_trivia_players = set()
        self.user_question_pools = {}
        self.active_number_games = {}
        self.active_word_games = {}
        self.active_edit_quiz_games = {}
        self.score_lock = asyncio.Lock()
        
        # Load trivia questions
        try:
            with open(TRIVIA_PATH, "r") as f:
                self.trivia_questions = json.load(f)
        except Exception as e:
            print(f"Warning: Could not load trivia questions: {e}")
            self.trivia_questions = []
        
    async def cog_load(self):
        """Called when the cog is loaded"""
        print("Bot4Cog loaded: Requests, Collabs, Tutorial Search, Trivia, Games enabled")
        # Register persistent views
        self.bot.add_view(CollabView())

    @app_commands.command(name="req", description="submit a request.")
    async def req_command(self, interaction: discord.Interaction):
        """Opens a modal for the user to submit a request."""
        if req_limiter.is_limited(interaction.user.id):
            return await interaction.response.send_message(
                "you're going too fast! please wait.",
                ephemeral=True
            )
        modal = RequestModal()
        await interaction.response.send_modal(modal)

    @app_commands.command(name="collab", description="post a request to collaborate with other editors")
    async def collab_command(self, interaction: discord.Interaction):
        """Opens a modal for the user to submit a collab request."""
        if req_limiter.is_limited(interaction.user.id):
            return await interaction.response.send_message(
                "you're going too fast! please wait.",
                ephemeral=True
            )
        await interaction.response.send_modal(CollabModal())

    @app_commands.command(name="newest", description="shows the latest request and pings relevant roles")
    async def newest_command(self, interaction: discord.Interaction):
        """Shows the latest request from the requests channel (staff only)."""
        # Check if user has staff role
        if BOT4_CONFIG['STAFF_ROLE_ID']:
            if not any(role.id == BOT4_CONFIG['STAFF_ROLE_ID'] for role in getattr(interaction.user, 'roles', [])):
                await interaction.response.send_message(
                    "you do not have the required role to use this command.",
                    ephemeral=True
                )
                return
        
        try:
            channel = self.bot.get_channel(BOT4_CONFIG['REQUESTS_CHANNEL_ID'])
            if not channel:
                await interaction.response.send_message(
                    "could not find the requests channel.",
                    ephemeral=True
                )
                return
     
            # Get the last message with embeds
            last_message = None
            async for message in channel.history(limit=50):
                if message.embeds:
                    last_message = message
                    break
     
            if not last_message:
                await interaction.response.send_message("no requests found in the channel.", ephemeral=True)
                return
     
            embed = last_message.embeds[0]
            request_type = ""
            for field in embed.fields:
                if field.name.lower() == "request type":
                    request_type = field.value.lower()
                    break
     
            # Determine which role to ping based on request type
            ping_message = ""
            if 'audio' in request_type:
                ping_message = "<@&1261024757269139628>"
            elif 'preset' in request_type:
                ping_message = "<@&1310649490083942441>"
            elif 'scenepack' in request_type:
                ping_message = "<@&1261024904585674935>"
     
            await interaction.response.send_message(content=ping_message, embed=embed)
     
        except Exception as e:
            print(f"ERROR in /newest command: {e}")
            await interaction.response.send_message(
                "an error occurred while fetching the latest request.",
                ephemeral=True
            )

    @app_commands.command(name="how2", description="search for tutorials on tiktok and youtube")
    @app_commands.describe(
        query="What do you want to learn? (e.g., 'cool transition effect')",
        app="Which app? (after effects, videostar, blurrr, capcut, or alight motion)"
    )
    async def how2_command(self, interaction: discord.Interaction, query: str, app: str):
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

    # ============================================================================
    # TRIVIA SYSTEM
    # ============================================================================

    async def update_leaderboard(self):
        """Update the leaderboard channel with current scores"""
        if not BOT4_CONFIG['LEADERBOARD_CHANNEL_ID']:
            return
        
        try:
            channel = self.bot.get_channel(BOT4_CONFIG['LEADERBOARD_CHANNEL_ID'])
            if not channel:
                return
            
            sorted_scores = sorted(self.trivia_scores.items(), key=lambda item: item[1], reverse=True)
            
            embed = discord.Embed(
                title=" Trivia Leaderboard ",
                description="Top 10 players with the most star points!",
                color=discord.Color.gold()
            )
            
            for i, (user_id, score) in enumerate(sorted_scores[:10]):
                try:
                    name = self.leaderboard_names.get(user_id)
                    if not name:
                        user = await self.bot.fetch_user(user_id)
                        name = user.display_name
                        self.leaderboard_names[user_id] = name
                        save_json(NAMES_PATH, {str(k): v for k, v in self.leaderboard_names.items()})
                    
                    embed.add_field(name=f"{i + 1}. {name}", value=f" {score} Stars", inline=False)
                except discord.NotFound:
                    embed.add_field(name=f"{i + 1}. Unknown User (ID: {user_id})", value=f" {score} Stars", inline=False)
            
            # Clear previous leaderboard messages
            async for message in channel.history(limit=10):
                if message.author == self.bot.user:
                    await message.delete()
            
            await channel.send(embed=embed)
        except Exception as e:
            print(f"Error updating leaderboard: {e}")

    @app_commands.command(name="leaderboard", description="shows the trivia leaderboard.")
    async def leaderboard_command(self, interaction: discord.Interaction):
        """Displays the top 10 trivia scores."""
        if not self.trivia_scores:
            await interaction.response.send_message("The leaderboard is empty! Play some trivia to get on it.", ephemeral=True)
            return

        sorted_scores = sorted(self.trivia_scores.items(), key=lambda item: item[1], reverse=True)

        embed = discord.Embed(
            title=" Trivia Leaderboard ",
            description="Top 10 players with the most star points!",
            color=discord.Color.gold()
        )

        for i, (user_id, score) in enumerate(sorted_scores[:10]):
            try:
                name = self.leaderboard_names.get(user_id)
                if not name:
                    user = await self.bot.fetch_user(user_id)
                    name = user.display_name

                embed.add_field(name=f"{i + 1}. {name}", value=f" {score} Stars", inline=False)
            except discord.NotFound:
                embed.add_field(name=f"{i + 1}. Unknown User (ID: {user_id})", value=f" {score} Stars", inline=False)

        embed.set_footer(text="This is a snapshot. For a live leaderboard, check the dedicated channel!")
        await interaction.response.send_message(embed=embed)

    # Trivia View Classes
    class TriviaQuestionView(ui.View):
        """A view that displays the buttons for a single trivia question."""
        def __init__(self, cog, question_data: dict):
            super().__init__(timeout=180)
            self.cog = cog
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

            async with self.cog.score_lock:
                if chosen_answer == self.correct_answer:
                    self.result = True
                    self.cog.trivia_scores[user_id] = self.cog.trivia_scores.get(user_id, 0) + 1
                    save_json(SCORES_PATH, self.cog.trivia_scores)
                    response_message = f"correct! you earned a star point. you now have **{self.cog.trivia_scores[user_id]}** star(s)."
                    if self.cog.trivia_scores[user_id] > 0 and self.cog.trivia_scores[user_id] % 5 == 0:
                        response_message += f"\n\ncongratulations! you've reached {self.cog.trivia_scores[user_id]} stars and earned a prize! a staff member will be with you shortly."
                else:
                    self.result = False
                    self.cog.trivia_scores[user_id] = max(0, self.cog.trivia_scores.get(user_id, 0) - 1)
                    save_json(SCORES_PATH, self.cog.trivia_scores)
                    correct_option_text = self.question_data["options"][self.correct_answer].lower()
                    response_message = f"that's not right. correct answer: **{correct_option_text}**. you lost a star point and now have **{self.cog.trivia_scores[user_id]}** star(s)."

            next_view = self.cog.NextOrQuitView(self.cog)

            await interaction.response.edit_message(content=response_message, view=next_view)
            await self.cog.update_leaderboard()

            await next_view.wait()

            if next_view.next_question:
                self.result = 'next'
            else:
                self.result = 'quit'

            self.stop()

    class NextOrQuitView(ui.View):
        """A view with a 'Next Question' and a 'Quit' button."""
        def __init__(self, cog):
            super().__init__(timeout=60)
            self.cog = cog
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

    class TriviaView(ui.View):
        def __init__(self, cog):
            super().__init__(timeout=None)
            self.cog = cog

        @ui.button(label="Start Trivia", style=discord.ButtonStyle.green, custom_id="start_trivia_button")
        async def start_trivia(self, interaction: discord.Interaction, button: ui.Button):
            """Callback for the 'Start Trivia' button."""
            user_id = interaction.user.id

            if not self.cog.trivia_questions:
                await interaction.response.send_message(
                    "sorry, there are no trivia questions loaded right now.",
                    ephemeral=True
                )
                return

            if user_id in self.cog.active_trivia_players:
                await interaction.response.send_message(
                    "you already have a trivia question active! please answer it before starting a new one.",
                    ephemeral=True
                )
                return

            self.cog.active_trivia_players.add(user_id)
            self.cog.user_question_pools[user_id] = self.cog.trivia_questions.copy()
            await self.cog.ask_question(interaction)

    async def ask_question(self, interaction: discord.Interaction):
        """Selects a random question and presents it to the user."""
        user_id = interaction.user.id

        if not self.user_question_pools.get(user_id):
            await interaction.response.edit_message(content="you've answered all the available questions! great job! play again to restart.", view=None)
            if user_id in self.active_trivia_players:
                self.active_trivia_players.remove(user_id)
            if user_id in self.user_question_pools:
                del self.user_question_pools[user_id]
            return

        question_data = self.user_question_pools[user_id].pop(random.randrange(len(self.user_question_pools[user_id])))

        question_text = f"**{question_data['difficulty'].lower()} question:**\n> {question_data['question']}"
        
        question_view = self.TriviaQuestionView(self, question_data)
        
        if interaction.response.is_done():
            await interaction.followup.send(question_text, view=question_view, ephemeral=True)
        else:
            await interaction.response.send_message(question_text, view=question_view, ephemeral=True)

        await question_view.wait()

        if question_view.result == 'next':
            await self.ask_question(question_view.interaction)
        else:
            if user_id in self.active_trivia_players:
                self.active_trivia_players.remove(user_id)
            if user_id in self.user_question_pools:
                del self.user_question_pools[user_id]
            if question_view.result is None and not interaction.response.is_done():
                 await interaction.edit_original_response(content="you took too long to answer! the game has ended.", view=None)

    @app_commands.command(name="editq", description="start a game of editors trivia!")
    async def editq_command(self, interaction: discord.Interaction):
        """Starts the Editors Trivia game with an explanation."""

        intro_text = (
            "welcome to starbound's editors trivia! these questions are mostly focused on known terms in the fan editing community, "
            "but it can also have a few pop culture and tv questions too!\n\n"
            "- every time you answer a question correctly, you earn a star point.\n"
            "- for every question you get wrong, you lose a star, which can go in the negatives.\n"
            "- every 5 stars will get you a prize."
        )

        view = self.TriviaView(self)
        await interaction.response.send_message(
            intro_text,
            view=view
        )

    # ============================================================================
    # MINI GAMES
    # ============================================================================

    WORD_LIST = [
        "fancam", "heated rivalry", "sitcom", "emowhofromwhoville", "after effects", "videostar", "alight motion", 
        "scenepack", "euphoria", "instagram", "magic bullet looks", "twixtor", "sapphire", "stranger things",
        "welcome to derry"
    ]

    class WordScrambleModal(ui.Modal, title='word scramble guess'):
        def __init__(self, cog, user_id: int, correct_word: str):
            super().__init__(timeout=60)
            self.cog = cog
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
                
            game_data = self.cog.active_word_games.get(self.user_id)
            if not game_data:
                await interaction.response.send_message("your game has ended. start a new one with /wordscramble", ephemeral=True)
                return
                
            user_guess = sanitize_text(self.guess.value).lower().strip()
            game_data['attempts'] += 1
            
            # Load star points from shared file
            star_points = load_json(STAR_POINTS_PATH)
            
            if user_guess == self.correct_word:
                points = max(3, 6 - game_data['attempts'])
                star_points[str(self.user_id)] = star_points.get(str(self.user_id), 0) + points
                save_json(STAR_POINTS_PATH, star_points)
                
                embed = discord.Embed(
                    title="word scramble solved!",
                    description=f"congratulations! the word was **{self.correct_word}**!\n\nyou solved it in **{game_data['attempts']}** attempts and earned **{points} star points**!",
                    color=discord.Color.green()
                )
                embed.set_footer(text=f"you now have {star_points[str(self.user_id)]} star points")
                
                del self.cog.active_word_games[self.user_id]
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

    @app_commands.command(name="wordscramble", description="unscramble the word to earn star points!")
    async def wordscramble_command(self, interaction: discord.Interaction):
        """Start a word scramble game."""
        user_id = interaction.user.id
        
        if user_id in self.active_word_games:
            await interaction.response.send_message("you already have an active word scramble game!", ephemeral=True)
            return
            
        word = random.choice(self.WORD_LIST)
        scrambled = ''.join(random.sample(word, len(word)))
        
        while scrambled == word:
            scrambled = ''.join(random.sample(word, len(word)))
        
        self.active_word_games[user_id] = {'word': word, 'scrambled': scrambled, 'attempts': 0}
        
        embed = discord.Embed(
            title="word scramble challenge",
            description=f"unscramble this word: **{scrambled.upper()}**\n\ntype your guess in the modal below!\n\nearn **3-6 star points** based on how many attempts it takes.",
            color=discord.Color.orange()
        )
        embed.add_field(name="hints", value="after 2 attempts: first letter\nafter 3 attempts: last letter\nafter 4 attempts: word length", inline=False)
        
        modal = self.WordScrambleModal(self, user_id, word)
        await interaction.response.send_message(embed=embed, view=None)
        await interaction.followup.send_modal(modal)

    class NumberGuessView(ui.View):
        def __init__(self, cog, user_id: int):
            super().__init__(timeout=180)
            self.cog = cog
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
                
            game_data = self.cog.active_number_games.get(self.user_id)
            if not game_data:
                await interaction.response.send_message("your game has ended. start a new one with /guessnumber", ephemeral=True)
                return
                
            target_number = game_data['number']
            game_data['attempts'] += 1
            
            # Load star points from shared file
            star_points = load_json(STAR_POINTS_PATH)
            
            if min_range <= target_number <= max_range:
                points = max(1, 3 - game_data['attempts'])
                star_points[str(self.user_id)] = star_points.get(str(self.user_id), 0) + points
                save_json(STAR_POINTS_PATH, star_points)
                
                response = f"🎉 correct! the number was **{target_number}**!\n\nyou solved it in **{game_data['attempts']}** attempts and earned **{points} star points**!\nyou now have **{star_points[str(self.user_id)]}** star points."
                
                del self.cog.active_number_games[self.user_id]
                for item in self.children:
                    item.disabled = True
                await interaction.response.edit_message(content=response, view=self)
            else:
                if target_number < min_range:
                    response = f"🔥 hot! the number is lower than **{min_range}**.\n\nattempts: **{game_data['attempts']}**"
                else:
                    response = f"❄️ cold! the number is higher than **{max_range}**.\n\nattempts: **{game_data['attempts']}**"
                await interaction.response.edit_message(content=response, view=self)

    @app_commands.command(name="guessnumber", description="guess the mystery number and earn star points!")
    async def guessnumber_command(self, interaction: discord.Interaction):
        """Start a number guessing game."""
        user_id = interaction.user.id
        
        if user_id in self.active_number_games:
            await interaction.response.send_message("you already have a number guessing game active!", ephemeral=True)
            return
            
        target_number = random.randint(1, 50)
        self.active_number_games[user_id] = {'number': target_number, 'attempts': 0}
        
        embed = discord.Embed(
                title="mystery number game",
                description="i'm thinking of a number between **1** and **50**!\n\nclick the range buttons to guess. you'll earn **1-3 star points** if you guess correctly!",
                color=discord.Color.purple()
            )
        
        view = self.NumberGuessView(self, user_id)
        await interaction.response.send_message(embed=embed, view=view)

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
        def __init__(self, cog, user_id: int):
            super().__init__(timeout=120)
            self.cog = cog
            self.user_id = user_id
            self.score = 0
            self.questions_asked = 0
            self.max_questions = 5
            self.current_term = None
            self.correct_answer = None
            
            self.cog.active_edit_quiz_games[user_id] = {
                'score': 0,
                'questions_asked': 0,
                'terms_used': []
            }
            
            self.next_question()
        
        def next_question(self):
            """Select next random term that hasn't been used"""
            available_terms = [term for term in self.cog.EDITING_TERMS.keys() 
                              if term not in self.cog.active_edit_quiz_games[self.user_id]['terms_used']]
            
            if not available_terms:
                return False
            
            self.current_term = random.choice(available_terms)
            self.correct_answer = self.cog.EDITING_TERMS[self.current_term]
            self.cog.active_edit_quiz_games[self.user_id]['terms_used'].append(self.current_term)
            return True
        
        def create_answer_buttons(self):
            """Create buttons for multiple choice answers"""
            self.clear_items()
            
            all_definitions = list(self.cog.EDITING_TERMS.values())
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
                
                game_data = self.cog.active_edit_quiz_games.get(self.user_id)
                if not game_data:
                    await interaction.response.send_message("quiz ended. start new one with /editquiz", ephemeral=True)
                    return
                
                game_data['questions_asked'] += 1
                
                # Load star points from shared file
                star_points = load_json(STAR_POINTS_PATH)
                
                if is_correct:
                    game_data['score'] += 1
                    star_points[str(self.user_id)] = star_points.get(str(self.user_id), 0) + 1
                    save_json(STAR_POINTS_PATH, star_points)
                    response = f"✅ correct! the answer was: **{self.correct_answer}**\n\nscore: {game_data['score']}/{game_data['questions_asked']}\n+1 star point!"
                else:
                    response = f"❌ incorrect! the correct answer was: **{self.correct_answer}**\n\nscore: {game_data['score']}/{game_data['questions_asked']}"
                
                if game_data['questions_asked'] >= self.max_questions or not self.next_question():
                    # Quiz ended
                    final_score = game_data['score']
                    del self.cog.active_edit_quiz_games[self.user_id]
                    
                    if final_score >= 4:
                        bonus_points = 2
                        star_points[str(self.user_id)] = star_points.get(str(self.user_id), 0) + bonus_points
                        save_json(STAR_POINTS_PATH, star_points)
                        response += f"\n\n🎉 quiz complete! you got {final_score}/{self.max_questions} correct!\nbonus: +{bonus_points} star points for high score!"
                    else:
                        response += f"\n\nquiz complete! you got {final_score}/{self.max_questions} correct."
                    
                    for item in self.children:
                        item.disabled = True
                    await interaction.response.edit_message(content=response, view=self)
                    self.stop()
                else:
                    self.create_answer_buttons()
                    await interaction.response.edit_message(content=response, view=self)
            
            return button_callback

    @app_commands.command(name="editquiz", description="test your knowledge of editing terms!")
    async def editquiz_command(self, interaction: discord.Interaction):
        """Start an editing terms quiz."""
        user_id = interaction.user.id

        if user_id in self.active_edit_quiz_games:
            await interaction.response.send_message("you already have an active quiz!", ephemeral=True)
            return

        embed = discord.Embed(
            title="editing terms quiz",
            description="you'll get 5 questions about editing terminology. each correct answer earns 1 star point!\nget 4+ correct for a 2 point bonus!",
            color=discord.Color.blue()
        )

        view = self.EditQuizView(self, user_id)
        view.create_answer_buttons()
        
        await interaction.response.send_message(
            f"**question 1:** what does **{view.current_term}** mean?",
            embed=embed,
            view=view
        )

    # ============================================================================
    # STAR POINTS MANAGEMENT
    # ============================================================================

    @app_commands.command(name="balance", description="check your star points balance.")
    async def balance_command(self, interaction: discord.Interaction):
        user_id = interaction.user.id
        star_points = load_json(STAR_POINTS_PATH)
        balance = star_points.get(str(user_id), 0)
        await interaction.response.send_message(f"you have **{balance}** star points.", ephemeral=True)

    @app_commands.command(name="addstar", description="add star points to a user (server owner only).")
    @app_commands.describe(user="The user to add points to", amount="Amount of points to add")
    async def addstar_command(self, interaction: discord.Interaction, user: discord.Member, amount: int):
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("only the server owner can use this command.", ephemeral=True)
            return
        if amount <= 0:
            await interaction.response.send_message("amount must be positive.", ephemeral=True)
            return
        
        async with self.score_lock:
            star_points = load_json(STAR_POINTS_PATH)
            star_points[str(user.id)] = star_points.get(str(user.id), 0) + amount
            save_json(STAR_POINTS_PATH, star_points)
            await interaction.response.send_message(f"added **{amount}** star points to {user.mention}. they now have **{star_points[str(user.id)]}** points.", ephemeral=True)

    @app_commands.command(name="removestar", description="remove star points from a user (server owner only).")
    @app_commands.describe(user="The user to remove points from", amount="Amount of points to remove")
    async def removestar_command(self, interaction: discord.Interaction, user: discord.Member, amount: int):
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("only the server owner can use this command.", ephemeral=True)
            return
        if amount <= 0:
            await interaction.response.send_message("amount must be positive.", ephemeral=True)
            return
        
        async with self.score_lock:
            star_points = load_json(STAR_POINTS_PATH)
            current = star_points.get(str(user.id), 0)
            if amount > current:
                await interaction.response.send_message(
                    f"cannot remove more points than {user.mention} has ({current}).", ephemeral=True
                )
                return
            star_points[str(user.id)] = current - amount
            save_json(STAR_POINTS_PATH, star_points)
            await interaction.response.send_message(f"removed **{amount}** star points from {user.mention}. they now have **{star_points[str(user.id)]}** points.", ephemeral=True)

    @app_commands.command(name="viewbalance", description="view any user's star points balance (server owner only).")
    @app_commands.describe(user="The user to check balance for")
    async def viewbalance_command(self, interaction: discord.Interaction, user: discord.Member):
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("only the server owner can use this command.", ephemeral=True)
            return
        star_points = load_json(STAR_POINTS_PATH)
        balance = star_points.get(str(user.id), 0)
        await interaction.response.send_message(f"{user.mention} has **{balance}** star points.", ephemeral=True)

    # ============================================================================
    # SHOP SYSTEM
    # ============================================================================

    class ShopModal(ui.Modal, title='create shop embed'):
        def __init__(self, cog):
            super().__init__()
            self.cog = cog
            
        shop_title = ui.TextInput(label='shop title', placeholder='e.g., star shop', required=True)
        shop_description = ui.TextInput(label='shop description', placeholder='welcome to the star shop!', style=discord.TextStyle.paragraph, required=True)
        items = ui.TextInput(label='shop items (one per line)', placeholder='item name | price | description', style=discord.TextStyle.paragraph, required=True)
        
        async def on_submit(self, interaction: discord.Interaction):
            self.cog.shop_embed_data = {
                'title': sanitize_text(self.shop_title.value),
                'description': sanitize_text(self.shop_description.value),
                'items': sanitize_text(self.items.value)
            }
            save_json(SHOP_EMBED_PATH, self.cog.shop_embed_data)
            await interaction.response.send_message("shop embed created successfully! use /showshop to display it.", ephemeral=True)

    @app_commands.command(name="shop", description="create the shop embed (server owner only).")
    async def shop_command(self, interaction: discord.Interaction):
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("only the server owner can use this command.", ephemeral=True)
            return
        modal = self.ShopModal(self)
        await interaction.response.send_modal(modal)

    @app_commands.command(name="showshop", description="display the star shop.")
    async def showshop_command(self, interaction: discord.Interaction):
        if not self.shop_embed_data:
            await interaction.response.send_message("the shop hasn't been set up yet. ask the owner to use /shop first.", ephemeral=True)
            return
        embed = discord.Embed(
            title=self.shop_embed_data.get('title', 'star shop'),
            description=self.shop_embed_data.get('description', ''),
            color=discord.Color.gold()
        )
        items_text = self.shop_embed_data.get('items', '')
        for line in items_text.split('\n'):
            if '|' in line and line.strip():
                parts = [p.strip() for p in line.split('|')]
                if len(parts) >= 3:
                    embed.add_field(name=f"{parts[0]} -  {parts[1]} points", value=parts[2], inline=False)
        await interaction.response.send_message(embed=embed)

    class BuyModal(ui.Modal, title='complete your purchase'):
        def __init__(self, cog, item_name: str, item_price: int):
            super().__init__()
            self.cog = cog
            self.item_name = item_name
            self.item_price = item_price
            
        notes = ui.TextInput(label='reduction codes / notes', placeholder='enter any codes or specifics here', style=discord.TextStyle.paragraph, required=False)

        async def on_submit(self, interaction: discord.Interaction):
            user_id = interaction.user.id
            star_points = load_json(STAR_POINTS_PATH)
            current = star_points.get(str(user_id), 0)
            if current < self.item_price:
                await interaction.response.send_message("you don't have enough star points for this!", ephemeral=True)
                return
                
            async with self.cog.score_lock:
                star_points[str(user_id)] = current - self.item_price
                save_json(STAR_POINTS_PATH, star_points)
                
            embed = discord.Embed(title="new shop order", color=discord.Color.green())
            embed.add_field(name="customer", value=interaction.user.mention, inline=False)
            embed.add_field(name="item", value=self.item_name, inline=True)
            embed.add_field(name="price paid", value=f" {self.item_price}", inline=True)
            if sanitize_text(self.notes.value):
                embed.add_field(name="notes / codes", value=sanitize_text(self.notes.value), inline=False)
            embed.set_footer(text=f"ordered by: {interaction.user.display_name}")
            
            order_channel = self.bot.get_channel(BOT4_CONFIG['ORDER_CHANNEL_ID'])
            if order_channel:
                await order_channel.send(embed=embed)
                await interaction.response.send_message(f"your order for **{self.item_name}** has been submitted! {self.item_price} star points were deducted.", ephemeral=True)
            else:
                await interaction.response.send_message("error: order channel not found, but points were deducted. contact owner.", ephemeral=True)

    class BuySelect(ui.Select):
        def __init__(self, cog, options):
            super().__init__(placeholder='choose an item to buy...', min_values=1, max_values=1, options=options)
            self.cog = cog

        async def callback(self, interaction: discord.Interaction):
            val = self.values[0]
            item_name, price_str = val.split('|')
            price = int(price_str)
            
            user_id = interaction.user.id
            star_points = load_json(STAR_POINTS_PATH)
            current = star_points.get(str(user_id), 0)
            
            if current < price:
                await interaction.response.send_message(f"you only have **{current}** star points, but **{item_name}** costs **{price}**.", ephemeral=True)
                return
                
            await interaction.response.send_modal(self.cog.BuyModal(self.cog, item_name, price))

    class BuyView(ui.View):
        def __init__(self, cog, options):
            super().__init__(timeout=60)
            self.add_item(cog.BuySelect(cog, options))

    @app_commands.command(name="buy", description="buy an item directly from the star shop using your points.")
    async def buy_command(self, interaction: discord.Interaction):
        if req_limiter.is_limited(interaction.user.id):
            return await interaction.response.send_message("you're going too fast! please wait.", ephemeral=True)
        
        if not self.shop_embed_data:
            await interaction.response.send_message("the shop hasn't been set up yet.", ephemeral=True)
            return
        
        items_text = self.shop_embed_data.get('items', '')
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
                    options.append(discord.SelectOption(label=item_name, description=f"{price} points - {description}", value=f"{item_name}|{price}"))
        
        if not options:
            await interaction.response.send_message("no valid items found in the shop.", ephemeral=True)
            return
        
        view = self.BuyView(self, options)
        await interaction.response.send_message("select an item to purchase:", view=view)

    # ============================================================================
    # EARN SYSTEM
    # ============================================================================

    class EarnModal(ui.Modal, title='edit earn star points'):
        def __init__(self, cog):
            super().__init__()
            self.cog = cog
            
        earn_description = ui.TextInput(label='how to earn star points', placeholder='list ways to earn points...', style=discord.TextStyle.paragraph, required=True)
        
        async def on_submit(self, interaction: discord.Interaction):
            self.cog.earn_embed_data = {'description': sanitize_text(self.earn_description.value)}
            save_json(EARN_EMBED_PATH, self.cog.earn_embed_data)
            await interaction.response.send_message("earn embed updated successfully!", ephemeral=True)

    @app_commands.command(name="earnedit", description="create/edit how to earn star points (server owner only).")
    async def earnedit_command(self, interaction: discord.Interaction):
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("only the server owner can use this command.", ephemeral=True)
            return
        modal = self.EarnModal(self)
        await interaction.response.send_modal(modal)

    @app_commands.command(name="earnq", description="show how to earn star points.")
    async def earnq_command(self, interaction: discord.Interaction):
        if not self.earn_embed_data:
            await interaction.response.send_message("the earn info hasn't been set up yet.", ephemeral=True)
            return
        embed = discord.Embed(
            title="﹒🪐﹒how to earn star points :: ﹑⋆",
            description=self.earn_embed_data.get('description', ''),
            color=discord.Color.gold()
        )
        await interaction.response.send_message(embed=embed)

    # ============================================================================
    # SERVICE EDITOR
    # ============================================================================

    class ServiceEditorModal(ui.Modal, title='service editor request'):
        def __init__(self, cog):
            super().__init__()
            self.cog = cog
            
        paid_or_free = ui.TextInput(label='paid or free request?', placeholder='e.g., paid', required=True)
        discord_user = ui.TextInput(label='discord user?', placeholder='e.g., yourusername#0000', required=True)
        description = ui.TextInput(label='detailed description on what you need:', style=discord.TextStyle.paragraph, placeholder='describe the service you are looking for in detail.', required=True)
        references = ui.TextInput(label='references:', placeholder='https://example.com/image.png or video link', required=False)
        comments = ui.TextInput(label='additional comments/accomodations:', style=discord.TextStyle.paragraph, placeholder='any other details, deadlines, or specific needs.', required=False)

        async def on_submit(self, interaction: discord.Interaction):
            embed = discord.Embed(title="new service request", color=discord.Color.from_rgb(173, 216, 230))
            embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.avatar.url if interaction.user.avatar else None)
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
        def __init__(self, cog):
            super().__init__()
            self.cog = cog
            
        discord_user = ui.TextInput(label='discord user', placeholder='e.g., yourusername#0000', required=True)
        description = ui.TextInput(label='what you need:', style=discord.TextStyle.paragraph, placeholder='describe what you need help with...', required=True)
        references = ui.TextInput(label='references:', placeholder='https://example.com/image.png or video link', required=False)

        async def on_submit(self, interaction: discord.Interaction):
            embed = discord.Embed(title="new free service request", color=discord.Color.from_rgb(144, 238, 144))
            embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.avatar.url if interaction.user.avatar else None)
            embed.add_field(name="requested by", value=f"{interaction.user.mention} (`@{interaction.user.name}`)", inline=False)
            embed.add_field(name="discord user", value=sanitize_text(self.discord_user.value), inline=True)
            embed.add_field(name="description", value=sanitize_text(self.description.value), inline=False)
            if sanitize_text(self.references.value):
                embed.add_field(name="references", value=sanitize_text(self.references.value), inline=False)
            embed.set_footer(text=f"submitted by @{interaction.user.name} ({interaction.user.id})")

            service_channel = self.bot.get_channel(BOT4_CONFIG['SERVICE_EDITOR_CHANNEL_ID'])
            if service_channel:
                await service_channel.send(embed=embed)
                await interaction.response.send_message("your free service request has been submitted!", ephemeral=True)
            else:
                await interaction.response.send_message("error: service editor channel not found. please contact staff.", ephemeral=True)

    @app_commands.command(name="freeservice", description="request a free service editor.")
    async def freeservice_command(self, interaction: discord.Interaction):
        await interaction.response.send_modal(self.FreeServiceModal(self))

    class FreeServiceView(ui.View):
        def __init__(self, cog):
            super().__init__(timeout=None)
            self.cog = cog

        @ui.button(label="Request Free Service", style=discord.ButtonStyle.green, custom_id="request_free_service")
        async def request_button(self, interaction: discord.Interaction, button: ui.Button):
            await interaction.response.send_modal(self.cog.FreeServiceModal(self.cog))

    @app_commands.command(name="free_service_menu", description="posts the free service editor request menu (admin only).")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def free_service_menu_command(self, interaction: discord.Interaction):
        view = self.FreeServiceView(self)
        await interaction.channel.send("need a free service editor? press the button below to request!", view=view)
        await interaction.response.send_message("free service menu posted", ephemeral=True)

    @free_service_menu_command.error
    async def free_service_menu_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message("you need 'manage server' permissions to use this command.", ephemeral=True)
        else:
            raise error


# ============================================================================
# SETUP FUNCTION
# ============================================================================

async def setup(bot):
    """Setup function to add the cog to the bot"""
    await bot.add_cog(Bot4Cog(bot))
    print("Bot4Cog setup complete")
