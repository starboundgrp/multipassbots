"""Atomic star-point charges used by Bot3 commands."""

import fcntl
import json
import os
import tempfile
import urllib.error
import urllib.request


def _gateway_credentials() -> tuple[str, str] | None:
    gateway_url = (os.getenv("STAR_POINTS_GATEWAY_URL") or "").strip().rstrip("/")
    sync_secret = (os.getenv("BOT3_SYNC_SECRET") or "").strip()
    return (gateway_url, sync_secret) if gateway_url and sync_secret else None


def _gateway_request(payload: dict):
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
        raise OSError(f"Star-points gateway request failed: {error}") from error


def _sync_balances(points: dict[str, int]) -> None:
    """Seed balances that do not exist remotely without overwriting web charges."""
    if not _gateway_credentials() or not points:
        return
    for user_id, balance in points.items():
        try:
            _gateway_request({
                "operation": "seed",
                "discord_user_id": str(user_id),
                "balance": max(0, int(balance)),
            })
        except OSError as error:
            print(f"Could not sync star points through the gateway: {error}")


def sync_all_points(path: str) -> dict[str, int]:
    """Upload all existing local balances to Supabase and return a summary."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    with open(f"{path}.lock", "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_SH)
        points = _load_points(path)
    _sync_balances(points)
    return {"users": len(points), "total": sum(points.values())}


def add_points(path: str, user_id: int, amount: int) -> int:
    """Add points atomically to the shared store."""
    if amount <= 0:
        raise ValueError("amount must be positive")

    key = str(user_id)
    if _gateway_credentials():
        result = _gateway_request({
            # The gateway's existing refund operation credits a balance and
            # is also safe for administrator-issued awards.
            "operation": "refund",
            "discord_user_id": key,
            "amount": amount,
        })
        if not isinstance(result, dict):
            raise OSError("Gateway returned an invalid star-points response")
        balance = max(0, int(result.get("balance", 0)))
        _replace_local_balance(path, key, balance)
        return balance

    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    with open(f"{path}.lock", "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        points = _load_points(path)
        points[key] = points.get(key, 0) + amount
        balance = points[key]
        _save_points(path, points)
    return balance


def _load_points(path: str) -> dict[str, int]:
    if not os.path.exists(path):
        return {}

    with open(path, "r", encoding="utf-8") as points_file:
        raw_points = json.load(points_file)

    if not isinstance(raw_points, dict):
        raise ValueError("star points data must be a JSON object")

    normalized: dict[str, int] = {}
    for user_id, points in raw_points.items():
        try:
            normalized[str(user_id)] = max(0, int(points))
        except (TypeError, ValueError):
            normalized[str(user_id)] = 0
    return normalized


def _save_points(path: str, points: dict[str, int]) -> None:
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    descriptor, temporary_path = tempfile.mkstemp(
        dir=directory,
        prefix=".star_points_",
        suffix=".tmp",
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as points_file:
            json.dump(points, points_file, indent=4, sort_keys=True)
            points_file.flush()
            os.fsync(points_file.fileno())
        os.replace(temporary_path, path)
    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)


def reserve_points(path: str, user_id: int, cost: int) -> tuple[bool, int]:
    """Deduct cost when affordable and return (charged, resulting balance)."""
    if cost <= 0:
        raise ValueError("cost must be positive")

    key = str(user_id)
    if _gateway_credentials():
        result = _gateway_request({
            "operation": "reserve",
            "discord_user_id": key,
            "amount": cost,
        })
        if not isinstance(result, dict):
            raise OSError("Gateway returned an invalid star-points response")
        charged = bool(result.get("charged"))
        remaining_balance = max(0, int(result.get("balance", 0)))
        if charged:
            _replace_local_balance(path, key, remaining_balance)
        return charged, remaining_balance

    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    with open(f"{path}.lock", "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        points = _load_points(path)
        current_balance = points.get(key, 0)
        if current_balance < cost:
            return False, current_balance

        remaining_balance = current_balance - cost
        points[key] = remaining_balance
        _save_points(path, points)
    _sync_balances({key: remaining_balance})
    return True, remaining_balance


def get_points(path: str, user_id: int) -> int:
    """Return a user's current balance while holding the store lock."""
    key = str(user_id)
    if _gateway_credentials():
        result = _gateway_request({
            "operation": "get",
            "discord_user_id": key,
        })
        if not isinstance(result, dict):
            raise OSError("Gateway returned an invalid star-points response")
        balance = max(0, int(result.get("balance", 0)))
        _replace_local_balance(path, key, balance)
        return balance

    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    with open(f"{path}.lock", "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_SH)
        points = _load_points(path)
        balance = points.get(key, 0)
    _sync_balances({key: balance})
    return balance


def refund_points(path: str, user_id: int, amount: int) -> int:
    """Return points from a failed job and return the restored balance."""
    if amount <= 0:
        raise ValueError("refund amount must be positive")

    key = str(user_id)
    if _gateway_credentials():
        result = _gateway_request({
            "operation": "refund",
            "discord_user_id": key,
            "amount": amount,
        })
        if not isinstance(result, dict):
            raise OSError("Gateway returned an invalid refund response")
        try:
            restored_balance = max(0, int(result.get("balance")))
        except (TypeError, ValueError) as error:
            raise OSError("Gateway returned an invalid refund response") from error
        _replace_local_balance(path, key, restored_balance)
        return restored_balance

    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    with open(f"{path}.lock", "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        points = _load_points(path)
        restored_balance = points.get(key, 0) + amount
        points[key] = restored_balance
        _save_points(path, points)
    _sync_balances({key: restored_balance})
    return restored_balance


def _replace_local_balance(path: str, key: str, balance: int) -> None:
    """Keep the JSON mirror current after an authoritative remote operation."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    with open(f"{path}.lock", "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        points = _load_points(path)
        points[key] = max(0, int(balance))
        _save_points(path, points)
