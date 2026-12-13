"""Cross-bot star-point storage with process-safe updates."""

import fcntl
import json
import os
import tempfile
import urllib.error
import urllib.request
from contextlib import contextmanager


DEFAULT_STAR_POINTS_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "star_points.json",
)


def _gateway_credentials():
    """Return the website gateway settings when remote sync is configured."""
    gateway_url = (os.getenv("STAR_POINTS_GATEWAY_URL") or "").strip().rstrip("/")
    sync_secret = (os.getenv("BOT3_SYNC_SECRET") or "").strip()
    return (gateway_url, sync_secret) if gateway_url and sync_secret else None


def _gateway_request(payload):
    credentials = _gateway_credentials()
    if not credentials:
        return None

    gateway_url, sync_secret = credentials
    request = urllib.request.Request(
        gateway_url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "x-bot3-sync-secret": sync_secret,
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            body = response.read()
            return json.loads(body) if body else None
    except (OSError, urllib.error.URLError) as error:
        raise OSError(f"Star-points website gateway request failed: {error}") from error


def _remote_balance(result):
    if not isinstance(result, dict):
        raise OSError("Star-points website gateway returned an invalid response")
    try:
        return max(0, int(result.get("balance", 0)))
    except (TypeError, ValueError) as error:
        raise OSError("Star-points website gateway returned an invalid balance") from error


def _normalize(points):
    normalized = {}
    for user_id, balance in (points or {}).items():
        try:
            normalized[str(user_id)] = max(0, int(balance))
        except (TypeError, ValueError):
            normalized[str(user_id)] = 0
    return normalized


@contextmanager
def _locked(path, exclusive):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    lock_path = f"{path}.lock"
    with open(lock_path, "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _read_unlocked(path):
    try:
        with open(path, "r", encoding="utf-8") as points_file:
            return _normalize(json.load(points_file))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _write_unlocked(path, points):
    directory = os.path.dirname(path) or "."
    descriptor, temporary_path = tempfile.mkstemp(
        dir=directory,
        prefix=".star_points_",
        suffix=".tmp",
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as points_file:
            json.dump(_normalize(points), points_file, indent=4, sort_keys=True)
            points_file.flush()
            os.fsync(points_file.fileno())
        os.replace(temporary_path, path)
    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)


def load_points(path=DEFAULT_STAR_POINTS_PATH):
    with _locked(path, exclusive=False):
        return _read_unlocked(path)


def save_points(points, path=DEFAULT_STAR_POINTS_PATH):
    with _locked(path, exclusive=True):
        _write_unlocked(path, points)


def get_points(user_id, path=DEFAULT_STAR_POINTS_PATH):
    """Read one balance from the website when remote sync is enabled."""
    key = str(user_id)
    if _gateway_credentials():
        balance = _remote_balance(_gateway_request({
            "operation": "get",
            "discord_user_id": key,
        }))
        _replace_local_balance(path, key, balance)
        return balance

    with _locked(path, exclusive=False):
        return _read_unlocked(path).get(key, 0)


def add_points(user_id, amount, path=DEFAULT_STAR_POINTS_PATH):
    amount = int(amount)
    if amount <= 0:
        raise ValueError("amount must be positive")
    key = str(user_id)
    if _gateway_credentials():
        balance = _remote_balance(_gateway_request({
            "operation": "refund",
            "discord_user_id": key,
            "amount": amount,
        }))
        _replace_local_balance(path, key, balance)
        return balance

    with _locked(path, exclusive=True):
        points = _read_unlocked(path)
        points[key] = points.get(key, 0) + amount
        _write_unlocked(path, points)
        return points[key]


def add_points_for_users(user_ids, amount, path=DEFAULT_STAR_POINTS_PATH):
    amount = int(amount)
    if amount <= 0:
        raise ValueError("amount must be positive")
    if _gateway_credentials():
        balances = {}
        for user_id in user_ids:
            key = str(user_id)
            balance = _remote_balance(_gateway_request({
                "operation": "refund",
                "discord_user_id": key,
                "amount": amount,
            }))
            _replace_local_balance(path, key, balance)
            balances[key] = balance
        return balances

    with _locked(path, exclusive=True):
        points = _read_unlocked(path)
        balances = {}
        for user_id in user_ids:
            key = str(user_id)
            points[key] = points.get(key, 0) + amount
            balances[key] = points[key]
        _write_unlocked(path, points)
        return balances


def remove_points(user_id, amount, path=DEFAULT_STAR_POINTS_PATH):
    amount = int(amount)
    if amount <= 0:
        raise ValueError("amount must be positive")
    key = str(user_id)
    if _gateway_credentials():
        result = _gateway_request({
            "operation": "reserve",
            "discord_user_id": key,
            "amount": amount,
        })
        balance = _remote_balance(result)
        _replace_local_balance(path, key, balance)
        return balance

    with _locked(path, exclusive=True):
        points = _read_unlocked(path)
        points[key] = max(0, points.get(key, 0) - amount)
        _write_unlocked(path, points)
        return points[key]


def sync_points(path=DEFAULT_STAR_POINTS_PATH, legacy_paths=()):
    """Normalize the shared store and merge legacy balances conservatively."""
    with _locked(path, exclusive=True):
        points = _read_unlocked(path)
        changed = False
        for legacy_path in legacy_paths:
            legacy = _read_unlocked(legacy_path)
            for user_id, balance in legacy.items():
                if balance > points.get(user_id, 0):
                    points[user_id] = balance
                    changed = True
        if changed or os.path.exists(path):
            _write_unlocked(path, points)
    if _gateway_credentials():
        # The gateway's seed operation only creates missing website rows; it
        # does not overwrite balances earned or spent on the website.
        for user_id, balance in points.items():
            _gateway_request({
                "operation": "seed",
                "discord_user_id": str(user_id),
                "balance": balance,
            })
    return {"users": len(points), "total": sum(points.values())}


def _replace_local_balance(path, key, balance):
    """Mirror an authoritative website balance into the local JSON store."""
    with _locked(path, exclusive=True):
        points = _read_unlocked(path)
        points[str(key)] = max(0, int(balance))
        _write_unlocked(path, points)
