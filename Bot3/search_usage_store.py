"""Persistent, process-safe daily usage counters for Bot3 searches."""

from __future__ import annotations

from datetime import date
import fcntl
import json
import os
import tempfile


def _load_usage(path: str) -> dict[str, dict[str, int | str]]:
    if not os.path.exists(path):
        return {}

    with open(path, "r", encoding="utf-8") as usage_file:
        raw_usage = json.load(usage_file)

    if not isinstance(raw_usage, dict):
        raise ValueError("search usage data must be a JSON object")

    normalized: dict[str, dict[str, int | str]] = {}
    for user_id, entry in raw_usage.items():
        if not isinstance(entry, dict):
            continue
        entry_date = entry.get("date")
        try:
            count = max(0, int(entry.get("count", 0)))
        except (TypeError, ValueError):
            count = 0
        if isinstance(entry_date, str):
            normalized[str(user_id)] = {"date": entry_date, "count": count}
    return normalized


def _save_usage(path: str, usage: dict[str, dict[str, int | str]]) -> None:
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    descriptor, temporary_path = tempfile.mkstemp(
        dir=directory,
        prefix=".starfind_usage_",
        suffix=".tmp",
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as usage_file:
            json.dump(usage, usage_file, indent=2, sort_keys=True)
            usage_file.flush()
            os.fsync(usage_file.fileno())
        os.replace(temporary_path, path)
    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)


def get_daily_search_count(path: str, user_id: int, day: date) -> int:
    """Return how many admitted searches the user has made on ``day``."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    with open(f"{path}.lock", "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_SH)
        usage = _load_usage(path)

    entry = usage.get(str(user_id), {})
    if entry.get("date") != day.isoformat():
        return 0
    return int(entry.get("count", 0))


def record_search(path: str, user_id: int, day: date) -> int:
    """Record an admitted search and return the user's new count for ``day``."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    day_text = day.isoformat()
    key = str(user_id)

    with open(f"{path}.lock", "a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        usage = _load_usage(path)
        entry = usage.get(key, {})
        previous_count = int(entry.get("count", 0)) if entry.get("date") == day_text else 0
        new_count = previous_count + 1

        # Old dates cannot affect future limits, so keep the file bounded to active users.
        usage = {
            stored_user_id: stored_entry
            for stored_user_id, stored_entry in usage.items()
            if stored_entry.get("date") == day_text
        }
        usage[key] = {"date": day_text, "count": new_count}
        _save_usage(path, usage)

    return new_count
