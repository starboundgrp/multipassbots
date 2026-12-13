# ============================================================================
# BOT4 FEATURES - To be integrated into star.py
# ============================================================================
# This file contains features from Bot4 that need to be added to Bot2
# 
# Features to add:
# 1. Request system (/req command)
# 2. Collab system (/collab command with claim button)
# 3. Tutorial search (/how2 command)
# 4. Service editor modals
# 5. Trivia game with leaderboard
# 6. Additional games (number, rps, word, memory, 20q)
# 7. Newest request command (/newest for staff)
# 8. Config.json loading for Bot4-specific settings
#
# Integration notes:
# - Bot2 already has star_points system - Bot4's will integrate with it
# - Bot2 has security_config rate limiting - Bot4's RateLimiter is simpler
# - Both use same utils (sanitize_text, load_json, save_json)
# ============================================================================

# Add these imports to star.py if not already present:
import requests
from collections import defaultdict
from urllib.parse import quote

# Add Bot4's RateLimiter class (simpler than security_config's)
class Bot4RateLimiter:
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

# Create instances
req_limiter = Bot4RateLimiter(max_calls=3, period=60)
trivia_limiter = Bot4RateLimiter(max_calls=1, period=3)

# Add Bot4 helper functions
def resolve_media_preview(url: str) -> str | None:
    """Return an image URL suitable for embed.set_image, or None."""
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

# Load Bot4 config
def load_bot4_config():
    """Load Bot4-specific configuration"""
    CONFIG_PATH = os.path.join(script_dir, "config.json")
    try:
        with open(CONFIG_PATH, "r") as f:
            config = json.load(f)
        
        # Parse config values
        REQUESTS_CHANNEL_ID = int(config.get("REQUESTS_CHANNEL_ID") or 0)
        LEADERBOARD_CHANNEL_ID = int(config.get("LEADERBOARD_CHANNEL_ID") or 0)
        COLLAB_CHANNEL_ID = int(config.get("COLLAB_CHANNEL_ID") or 0)
        SERVICE_EDITOR_CHANNEL_ID = int(config.get("SERVICE_EDITOR_CHANNEL_ID") or 0)
        STAFF_ROLE_ID = int(config.get("STAFF_ROLE_ID") or 0)
        
        # Google API keys for /how2 command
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
            'REQUESTS_CHANNEL_ID': REQUESTS_CHANNEL_ID,
            'LEADERBOARD_CHANNEL_ID': LEADERBOARD_CHANNEL_ID,
            'COLLAB_CHANNEL_ID': COLLAB_CHANNEL_ID,
            'SERVICE_EDITOR_CHANNEL_ID': SERVICE_EDITOR_CHANNEL_ID,
            'STAFF_ROLE_ID': STAFF_ROLE_ID,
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
            'STAFF_ROLE_ID': 0,
            'GOOGLE_API_KEYS': [],
            'GOOGLE_SEARCH_ENGINE_IDS': []
        }

# Add to bot initialization in MyBot class:
# self.trivia_scores = {int(k): v for k, v in load_json(os.path.join(script_dir, "scores.json")).items()}
# self.leaderboard_names = {int(k): v for k, v in load_json(os.path.join(script_dir, "names.json")).items()}
# self.custom_games = {str(k): v for k, v in load_json(os.path.join(script_dir, "custom_games.json")).items()}
# self.shop_embed_data = load_json(os.path.join(script_dir, "shop_embed.json"))

print("=" * 80)
print("BOT4 ADDITIONS FILE")
print("This outlines what needs to be added to star.py to merge Bot4 features")
print("See MERGE_PLAN.md for full details")
print("=" * 80)
