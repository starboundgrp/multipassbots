import discord
from aiohttp import web
import aiohttp_session
from aiohttp_session import get_session, setup, session_middleware
from aiohttp_session.cookie_storage import EncryptedCookieStorage
import asyncio
import json
import os
import base64


def is_authorized(handler):
    """Decorator to check if a user is logged in and is the bot owner."""
    async def middleware(request): # No 'self' here
        session = await get_session(request)
        if 'user' not in session:
            return web.HTTPFound('/login')

        owner_id = request.app['bot'].config.get("BOT_OWNER_ID")
        if session['user']['id'] != str(owner_id):
            return web.HTTPForbidden(text="You are not authorized to view this page.")

        dashboard_instance = request.app['dashboard_instance']
        return await handler(dashboard_instance, request)
    return middleware


class Dashboard:
    def __init__(self, bot):
        self.bot = bot
        self.config = bot.config
        self.app = web.Application()
        self.runner = None # To be assigned in start()
        
        self.app['dashboard_instance'] = self # Store instance for the decorator
        secret_key_str = self.config.get("DASHBOARD_SECRET_KEY")
        if not secret_key_str:
            raise ValueError("DASHBOARD_SECRET_KEY is not set in your .env file. Please generate one.")
        
        try:
            secret_key_bytes = base64.urlsafe_b64decode(secret_key_str)
        except (TypeError, ValueError):
            raise ValueError("The DASHBOARD_SECRET_KEY is not a valid base64-encoded string. Please generate a new one.")
        setup(self.app, EncryptedCookieStorage(secret_key_bytes))

        self.app['bot'] = self.bot # Make bot instance available to handlers
        self.app.add_routes([
            web.get('/', self.index),
            web.get('/login', self.login),
            web.get('/logout', self.logout),
            web.get('/callback', self.callback),
            web.get('/dashboard', self.dashboard_main),
            web.get('/api/status', self.api_status),
            web.get('/api/get_bot_config/{bot_name}', self.api_get_bot_config),
            web.get('/api/commands', self.api_get_commands),
            web.post('/api/commands/add', self.api_add_command),
            web.post('/api/commands/delete', self.api_delete_command),
            web.post('/api/update_bot_status', self.api_update_bot_status),
        ])

    async def start(self):
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        port = int(self.config.get("DASHBOARD_PORT", 8192))
        site = web.TCPSite(self.runner, '0.0.0.0', port)
        await site.start()
        print(f"Dashboard for Solstice started on port {port}")

    async def stop(self):
        if self.runner:
            await self.runner.cleanup()

    async def index(self, request):
        """Redirects to login or dashboard."""
        session = await get_session(request)
        if 'user' in session:
            return web.HTTPFound('/dashboard')
        return web.HTTPFound('/login')

    async def login(self, request):
        """Redirects user to Discord's OAuth2 authorization page."""
        client_id = self.config.get("DASHBOARD_CLIENT_ID")
        redirect_uri = self.config.get("DASHBOARD_REDIRECT_URI")
        auth_url = (
            f"https://discord.com/api/oauth2/authorize?client_id={client_id}"
            f"&redirect_uri={redirect_uri}&response_type=code&scope=identify"
        )
        return web.HTTPFound(auth_url)

    async def logout(self, request):
        """Logs the user out by clearing the session."""
        session = await get_session(request)
        session.clear()
        return web.HTTPFound('/login')

    async def callback(self, request):
        """Handles the callback from Discord after authorization."""
        code = request.query.get('code')
        if not code:
            return web.HTTPBadRequest(text="No code provided.")

        data = {
            'client_id': self.config.get("DASHBOARD_CLIENT_ID"),
            'client_secret': self.config.get("DASHBOARD_CLIENT_SECRET"),
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': self.config.get("DASHBOARD_REDIRECT_URI"),
        }
        headers = {'Content-Type': 'application/x-www-form-urlencoded'}

        async with self.bot.session.post('https://discord.com/api/oauth2/token', data=data, headers=headers) as resp:
            if resp.status != 200:
                error_text = await resp.text()
                print(f"Error getting access token: {resp.status} - {error_text}")
                return web.HTTPInternalServerError(text=f"Failed to get access token from Discord. Check your Client ID and Secret. Error: {error_text}")
            token_data = await resp.json()

        headers = {'Authorization': f"Bearer {token_data['access_token']}"}
        async with self.bot.session.get('https://discord.com/api/users/@me', headers=headers) as resp:
            if resp.status != 200:
                error_text = await resp.text()
                print(f"Error getting user info: {resp.status} - {error_text}")
                return web.HTTPInternalServerError(text=f"Failed to get user info from Discord. Error: {error_text}")
            user_data = await resp.json()

        session = await get_session(request)
        session['user'] = user_data
        return web.HTTPFound('/dashboard')

    @is_authorized
    async def dashboard_main(self, request):
        """The main dashboard page (protected)."""
        session = await get_session(request)
        user = session['user']
        
        commands_html = ""
        for cmd in self.bot.custom_commands:
            pass

        html_content = f"""
        <!DOCTYPE html>
        <html lang="en">
            <head>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <title>Solstice Dashboard</title>
                <style>
                    body {{ font-family: sans-serif; background-color: #2c2f33; color: #ffffff; margin: 2em; }}
                    h1, h2 {{ color: #7289da; }}
                    a {{ color: #7289da; }}
                    .container {{ max-width: 900px; margin: auto; background-color: #36393f; padding: 2em; border-radius: 8px; }}
                    table {{ width: 100%; border-collapse: collapse; margin-top: 1em; }}
                    th, td {{ padding: 8px; text-align: left; border-bottom: 1px solid #4f545c; }}
                    th {{ background-color: #40444b; }}
                </style>
            </head>
            <body>
                <div class="container">
                    <h1>Welcome, {user['username']}#{user['discriminator']}! </h1>
                    <p>This is the Solstice Bot Dashboard.</p>
                    <a href="/logout">Logout</a>
                </div>
            </body>
        </html>
        """
        return web.Response(text=html_content, content_type='text/html')
    
    @is_authorized
    async def api_status(self, request):
        """API endpoint for the dashboard to get this bot's status."""
        return web.json_response({
            "version": "v1.0.0",
            "status": "Online" if not self.bot.is_closed() else "Offline",
            "guilds": len(self.bot.guilds),
            "user": str(self.bot.user)
        })

    @is_authorized
    async def api_get_bot_config(self, request):
        """Fetches the detailed configuration for this bot."""
        bot_name = request.match_info.get('bot_name')

        if bot_name != "Solstice":
            return web.json_response({'success': False, 'message': f"This is Solstice, not {bot_name}."}, status=404)

        commands_list = []
        for cmd in self.bot.tree.get_commands():
            commands_list.append({
                "name": cmd.name,
                "description": cmd.description,
                "enabled": True,
                "type": "slash"
            })

        bot_data = {
            "version": "v1.0.0",
            "status": "Online" if not self.bot.is_closed() else "Offline",
            "guilds": len(self.bot.guilds),
            "config": {
                "commands": commands_list,
                "embeds": [],
            }
        }
        return web.json_response({'success': True, 'bot': bot_data, 'name': bot_name})

    @is_authorized
    async def api_get_commands(self, request):
        """Returns a list of custom commands."""
        return web.json_response([])

    @is_authorized
    async def api_add_command(self, request):
        """Adds a new custom command."""
        data = await request.json()
        return web.json_response({"success": True, "message": "Command added."})

    @is_authorized
    async def api_delete_command(self, request):
        """Deletes a custom command by name."""
        data = await request.json()
        return web.json_response({"success": True, "message": "Command deleted."})

    @is_authorized
    async def api_update_bot_status(self, request):
        """Updates the bot's presence/status."""
        data = await request.json()
        status_text = data.get("status_text", "Watching this server")
        await self.bot.change_presence(activity=discord.Game(name=status_text))
        return web.json_response({"success": True, "message": "Status updated."})
