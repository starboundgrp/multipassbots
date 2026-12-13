# Combined Bot2 + Bot3

The entry point is `Bot3/bot.py`, using Bot3's Discord application/token.
`community.py` contains Bot2's features; the original Bot2 folder is unchanged.
The root loader now starts Bot1 and the combined Bot3. It no longer starts Bot2
or the legacy Bot4, whose games already exist in Bot2's current star.py.
No running host has been changed by these local edits.

## Before deployment

1. Back up the host's current code, environment/configuration, shared points file,
   Bot2 data folder (including runtime_data), and Bot3 usage/access files.
2. Keep Bot3's token as BOT3_DISCORD_TOKEN (or its secrets-file equivalent), or
   DISCORD_TOKEN for a separately hosted process. Do not substitute Bot2's token.
3. Add Bot2's non-token settings to Bot3's environment: BOT_OWNER_ID,
   role/channel IDs and other settings from Bot2/.env.example.
   Keep Bot3's Google search, Modal and points-gateway settings.
4. Enable Server Members and Message Content intents for Bot3 in the Discord
   Developer Portal. Give Bot3 the channel/role permissions previously used by
   Bot2, including access to resource and application channels.
5. Stop standalone Bot2 and Bot3 before the final data copy and merged startup.
6. Copy the latest Bot2 data into Bot3 without overwriting Bot3's existing files:
   masterlist.json, scenepacks.json, audios.json, editjar.json, trivia_questions.json,
   commands.json, custom_games.json, runtime_data/, names.json, shop_embed.json,
   earn_embed.json, trivia_drop_config.json and resource_channel_config.json,
   plus any locally used config.json. Copy data, not Bot2's .env/token.
   Alternatively set COMMUNITY_DATA_DIR to an absolute path containing that
   complete existing Bot2 data folder; this also supports a persistent volume.
   Included JSON files are defaults, not a replacement for host data.
7. Preserve the current shared star_points.json and STAR_POINTS_PATH. Bot1 and
   the merged bot must use the same store/gateway configuration. Keep Bot3's
   starfind_usage.json and upscale_access.json, including their latest contents.
8. Install Bot3/requirements.txt and start Bot3/bot.py from the project checkout.
   Root helpers (shared_star_points.py, bot_access.py, error_logger.py and
   secure_credentials_loader.py) are still required. Uploading Bot3 alone is
   insufficient. Use Python 3.11+ on Linux/macOS (file locks use fcntl).
9. Repost Bot2's application/resource/shop panels with the merged bot. Old
   messages remain owned by Bot2; approval/download flows that edit those
   messages need special attention. Resolve pending approvals with the old bot
   before switching. Do not delete Bot2's application.
10. Check resource searches, Google searches and daily limits, point awards and
    charges, games, shop, applications, approvals and an actual Modal upscale.
    Stop the original Bot2 process in any host-specific startup configuration;
    changing loader.py only affects hosts that use that loader.

## Rollback

Stop the combined Bot3, back up the newest data, then restore the previous code
and startup configuration and restart the original Bot2 and Bot3. Transfer updated
community data back into Bot2 if it was copied into Bot3; if COMMUNITY_DATA_DIR
still points at Bot2's folder, it is already there. Keep the latest points,
search usage and upscale permissions instead of restoring stale balances.
Panels posted by the merged Bot3 will need replacing under Bot2 after rollback.
Keep the subscription until live testing and rollback preparation are complete.
