try:
    import discord
except Exception:  # pragma: no cover - supports test environments without discord runtime
    class _DiscordFallback:
        class NotFound(Exception):
            pass

        class Forbidden(Exception):
            pass

        class HTTPException(Exception):
            pass

    discord = _DiscordFallback()


async def sync_sticky_message_pin(current_message, previous_message=None):
    """Ensure only the active sticky message remains pinned in a channel."""
    if previous_message and previous_message is not current_message:
        try:
            await previous_message.unpin(reason="replaced sticky message")
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            print(f"[STICKY PIN] Failed to unpin previous sticky message: {exc}")

    if current_message and not getattr(current_message, "pinned", False):
        try:
            await current_message.pin(reason="sticky message")
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            print(f"[STICKY PIN] Failed to pin sticky message: {exc}")
