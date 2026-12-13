# Bot2 + Bot4 Merge Plan

## Combined Bot Features

### From Bot2 (Starbound - Presets/Scenepacks/Audios):
- Preset submission and approval system
- Scenepack submission and approval system  
- Audio submission system
- Star points for downloads
- Custom commands system
- Sticky messages
- Shine video submissions
- Suggestion system
- Edit jar system
- Work ad system with approval flow
- Supernova application system
- Help/opinions modals
- Resource requests
- Staff applications

### From Bot4 (Games/Trivia/Requests):
- Trivia game system with leaderboard
- Star points integration (merged with Bot2's)
- Request submission system (`/req`)
- Collab posting system (`/collab`)
- Service editor requests
- Tutorial search (`/how2`)
- Custom games framework
- Number guessing, RPS, word games, memory games, 20 questions
- Shop/earn embed displays
- Newest request command for staff

## File Structure

Bot2/ (combined bot directory)
├── star.py (main combined bot file)
├── utils.py (shared utilities)
├── security_config.py (security framework)
├── masterlist.json (presets data)
├── scenepacks.json (scenepacks data)
├── audios.json (audios data)
├── commands.json (custom commands)
├── editjar.json (edit jar data)
├── star_points.json (SHARED between both bots)
├── trivia_questions.json (from Bot4)
├── scores.json (trivia scores from Bot4)
├── names.json (leaderboard names from Bot4)
├── custom_games.json (from Bot4)
├── shop_embed.json (from Bot4)
├── config.json (from Bot4 - for Bot4-specific configs)
└── .env (Discord token and API keys)

## Integration Points

1. **Star Points System**: Both bots use star_points.json - already compatible
2. **Utils Module**: Both use sanitize_text, load_json, save_json
3. **Rate Limiting**: Bot4 has RateLimiter class - will be added
4. **Channel IDs**: Both have different channel configurations
5. **Security**: Bot2 has comprehensive security_config, Bot4 has basic rate limiting

## Environment Variables Needed

```
DISCORD_TOKEN=<token>
OR_API_KEY=<openrouter key>
MODEL=<model name>
BOT_OWNER_ID=<owner id>

# Bot2 channels
SUGGESTION_CHANNEL_ID=
PRESET_APPROVAL_CHANNEL_ID=
PRESET_MODERATOR_ROLE_ID=
SHINE_CHANNEL_ID=
HELP_CHANNEL_ID=
... (all Bot2 channels)

# Bot4 channels (from config.json or env)
REQUESTS_CHANNEL_ID=
LEADERBOARD_CHANNEL_ID=
COLLAB_CHANNEL_ID=
SERVICE_EDITOR_CHANNEL_ID=
STAFF_ROLE_ID=
GOOGLE_API_KEYS=
GOOGLE_SEARCH_ENGINE_IDS=
```

## Command Summary

### Bot2 Commands:
- /presetreq - Submit preset
- /scenepackreq - Submit scenepack
- /submitaudio - Submit audio
- /postpreset - Post approved preset
- /postscenepack - Post approved scenepack  
- /postaudio - Post approved audio
- /shine - Submit video
- /suggest - Anonymous suggestion
- /help - Help modal
- /opinions - Opinion submission
- /resourcereq - Resource request
- /staffapply - Staff application
- /supernova - Supernova application
- /editjar - Edit jar submission
- /workad - Work advertisement
- Custom prefix commands for viewing data

### Bot4 Commands (to be added):
- /trivia - Start trivia game
- /req - Submit request
- /newest - View latest request (staff only)
- /how2 - Search tutorials
- /collab - Post collab request
- /leaderboard - View trivia leaderboard
- /balance - Check star points
- /shop - View shop
- /earn - View ways to earn
- Game commands (number, rps, word, memory, 20q)

## Next Steps

1. ✅ Copy data files from Bot4 to Bot2
2. Create combined star.py with organized sections
3. Test token loading and basic startup
4. Test Bot2 features still work
5. Test Bot4 features work
6. Verify star_points integration
7. Test all commands
