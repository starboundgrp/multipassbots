"""Resolve the home server before granting access to shared bot administration."""

import os


def is_trusted_guild(guild, client, anchor_channel_ids=()):
    if guild is None:
        return False

    # Explicit configuration takes precedence. Invalid configuration denies access.
    configured = (
        os.getenv("TRUSTED_GUILD_IDS", "").strip()
        or os.getenv("DISCORD_GUILD_ID", "").strip()
        or os.getenv("GUILD_ID", "").strip()
    )
    if configured:
        try:
            ids = {int(value.strip()) for value in configured.split(",")}
        except ValueError:
            return False
        return guild.id in ids and all(value > 0 for value in ids)

    # Existing installations can identify their home server by a fixed channel.
    # Never infer trust from the list of servers that happen to install the bot.
    for channel_id in anchor_channel_ids:
        channel = client.get_channel(channel_id) if channel_id else None
        home_guild = getattr(channel, "guild", None)
        if home_guild is not None:
            return guild.id == home_guild.id
    return False
