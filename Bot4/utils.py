import discord
import os
import json
from urllib.parse import urlparse
import time

allowed_domains = {"catbox.moe", "imgur.com", "mega.nz", "drive.google.com",
                   "youtube.com", "youtu.be", "discord.com", "cdn.discordapp.com"}

def validate_url(url: str, allowed_domains_set: set = None) -> bool:
    if not url:
        return False
    try:
        parsed = urlparse(url.strip())
        if parsed.scheme not in ("http", "https"):
            return False
        if allowed_domains_set and parsed.netloc.lower() not in allowed_domains_set:
            return False
        return True
    except Exception:
        return False

def sanitize_text(text: str, max_length: int = 1024) -> str:
    """
    Advanced sanitization to protect against markdown injection,
    mention spam, and layout breaking.
    """
    if not text:
        return ""
    
    clean = str(text).strip()
    
    if len(clean) > max_length:
        clean = clean[:max_length - 3] + "..."
    
    clean = discord.utils.escape_mentions(clean)
    
    clean = discord.utils.escape_markdown(clean)
    
    return clean

def load_json(file_path, max_retries=5, retry_delay=0.1):
    """
    Loads data from a json file with retry logic for file locks.
    Handles OSError: [Errno 35] Resource deadlock avoided (common with Syncthing).
    
    Args:
        file_path: Path to the JSON file
        max_retries: Maximum number of retry attempts
        retry_delay: Initial delay in seconds between retries (exponential backoff)
    """
    if not os.path.exists(file_path):
        return {}
    
    last_error = None
    
    for attempt in range(max_retries):
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except json.JSONDecodeError as e:
            try:
                backup_path = file_path + ".corrupt"
                with open(file_path, 'r', encoding='utf-8') as f:
                    raw = f.read()
                with open(backup_path, 'w', encoding='utf-8') as bf:
                    bf.write(raw)
                print(f"WARNING: JSON decode error for {file_path}. Backed up to {backup_path}.")
            except Exception:
                pass
            return {}
        except FileNotFoundError:
            return {}
        except (OSError, IOError) as e:
            if attempt < max_retries - 1:
                last_error = e
                wait_time = retry_delay * (2 ** attempt)  # Exponential backoff
                print(f"File lock on {file_path}, retrying in {wait_time:.2f}s (attempt {attempt + 1}/{max_retries})...")
                time.sleep(wait_time)
            else:
                print(f"ERROR: Failed to load {file_path} after {max_retries} attempts: {e}")
                return {}
    
    return {}

def save_json(file_path, data, max_retries=5, retry_delay=0.1):
    """
    Saves data to a json file with retry logic for file locks.
    Uses atomic write to prevent corruption.
    
    Args:
        file_path: Path to the JSON file
        data: Data to save
        max_retries: Maximum number of retry attempts
        retry_delay: Initial delay in seconds between retries (exponential backoff)
    """
    dir_path = os.path.dirname(file_path)
    if dir_path and not os.path.exists(dir_path):
        try:
            os.makedirs(dir_path, exist_ok=True)
        except Exception as e:
            print(f"ERROR: Could not create directory {dir_path}: {e}")
            return False

    import tempfile
    
    for attempt in range(max_retries):
        fd = None
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(dir=dir_path or None)
            with os.fdopen(fd, 'w', encoding='utf-8') as tmpf:
                fd = None  # fdopen takes ownership
                json.dump(data, tmpf, indent=4)
                tmpf.flush()
                os.fsync(tmpf.fileno())
            
            try:
                os.replace(tmp_path, file_path)
            except (OSError, IOError) as e:
                if attempt < max_retries - 1:
                    wait_time = retry_delay * (2 ** attempt)
                    print(f"File lock on {file_path}, retrying in {wait_time:.2f}s (attempt {attempt + 1}/{max_retries})...")
                    time.sleep(wait_time)
                    continue
                else:
                    raise
            
            return True
        except (OSError, IOError) as e:
            if attempt < max_retries - 1:
                wait_time = retry_delay * (2 ** attempt)
                print(f"File lock on {file_path}, retrying in {wait_time:.2f}s (attempt {attempt + 1}/{max_retries})...")
                time.sleep(wait_time)
            else:
                print(f"ERROR: Failed to save JSON to {file_path} after {max_retries} attempts: {e}")
                return False
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except Exception:
                    pass
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
    
    return False
