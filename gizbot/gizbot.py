import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import error_logger
error_logger.setup()

import discord
from discord.ext import commands
from discord import app_commands
import json
from datetime import datetime
from dotenv import load_dotenv
import traceback

load_dotenv()


try:
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from secure_credentials_loader import get_secure_credentials
    creds = get_secure_credentials('gizbot', ['discord_token'])
    TOKEN = creds.get('discord_token')
except (ImportError, ValueError):
    TOKEN = os.getenv('TOKEN')
OWNER_IDS = [int(id) for id in os.getenv('OWNER_IDS', '').split(',') if id]

if not TOKEN:
    print("Error: TOKEN not found in .env file. Please create it with your bot token.")
    exit()

class DynamicBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        super().__init__(command_prefix='.', intents=intents)

    async def setup_hook(self):
        """This is called after login but self.user may not be set yet — log in on_ready instead."""
        try:
            synced = await self.tree.sync()
            print(f"Synced {len(synced)} slash command(s)")
        except Exception as e:
            print(f"Failed to sync commands: {e}")

bot = DynamicBot()

verification_codes = {}  # Format: {user_id: {"code": str, "guild_id": int}}
verify_channel_id = 1465407732998733926
verify_role_id = 1465419537607294996

checkin_data = {}  # Format: {user_id: last_checkin_timestamp}
checkin_channel_id = None  # Channel where check-in logs are sent

ticket_data = {}  # Format: {thread_id: {creator_id, claimed_by, locked}}
ticket_embed_text = "use any of the following buttons to create your inquiry."
ticket_greeting = "thanks for submitting an inquiry! our team will respond shortly."
ticket_logs_channel = None

modmail_channel_id = 1473019932794163413  # Channel where modmail threads are created
modmail_logs_channel_id = 1473020187593674794  # Channel where modmail logs are sent
modmail_threads = {}  # Format: {user_id: thread_id}
modmail_mod_role_id = 1473019412935213260  # Role ID for mods who can claim/close modmail

class TicketButtonView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
    
    async def create_ticket_thread(self, interaction: discord.Interaction, category: str):
        thread = await interaction.channel.create_thread(
            name=f"ticket-{category}-{interaction.user.name}",
            type=discord.ChannelType.private_thread,
            auto_archive_duration=1440
        )
        
        await thread.add_user(interaction.user)
        
        ticket_data[thread.id] = {
            "creator_id": interaction.user.id,
            "claimed_by": None,
            "locked": False,
            "category": category
        }
        
        embed = discord.Embed(
            title="ticket created",
            description=ticket_greeting,
            color=discord.Color.dark_gray()
        )
        embed.add_field(name="creator", value=interaction.user.mention, inline=False)
        embed.add_field(name="category", value=category, inline=False)
        embed.set_footer(text=f"ticket id: {thread.id}")
        
        await thread.send(embed=embed)
        
        control_view = TicketControlView(thread.id)
        control_embed = discord.Embed(
            title="ticket controls",
            description="use the buttons below to manage this ticket",
            color=discord.Color.dark_gray()
        )
        await thread.send(embed=control_embed, view=control_view)
        
        if ticket_logs_channel:
            channel = bot.get_channel(ticket_logs_channel)
            if channel:
                log_embed = discord.Embed(
                    title="ticket created",
                    color=discord.Color.dark_gray()
                )
                log_embed.add_field(name="creator", value=interaction.user.mention, inline=False)
                log_embed.add_field(name="category", value=category, inline=False)
                log_embed.add_field(name="thread", value=thread.mention, inline=False)
                log_embed.add_field(name="time", value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), inline=False)
                await channel.send(embed=log_embed)
        
        await interaction.response.send_message(f"ticket created! check {thread.mention}", ephemeral=True)
    
    @discord.ui.button(label="gfx art", style=discord.ButtonStyle.grey)
    async def gfx_art(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.create_ticket_thread(interaction, "gfx art")
    
    @discord.ui.button(label="animation", style=discord.ButtonStyle.grey)
    async def animation(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.create_ticket_thread(interaction, "animation")
    
    @discord.ui.button(label="custom discord bot", style=discord.ButtonStyle.grey)
    async def custom_bot(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.create_ticket_thread(interaction, "custom discord bot")
    
    @discord.ui.button(label="counseling", style=discord.ButtonStyle.grey)
    async def counseling(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.create_ticket_thread(interaction, "counseling")

class TicketControlView(discord.ui.View):
    def __init__(self, thread_id: int):
        super().__init__(timeout=None)
        self.thread_id = thread_id
    
    @discord.ui.button(label="claim", style=discord.ButtonStyle.grey)
    async def claim_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.thread_id not in ticket_data:
            await interaction.response.send_message("ticket not found", ephemeral=True)
            return
        
        ticket_data[self.thread_id]["claimed_by"] = interaction.user.id
        
        log_embed = discord.Embed(
            title="ticket claimed",
            description=f"claimed by {interaction.user.mention}",
            color=discord.Color.dark_gray()
        )
        await interaction.response.send_message(embed=log_embed)
        
        if ticket_logs_channel:
            channel = bot.get_channel(ticket_logs_channel)
            if channel:
                log_embed = discord.Embed(
                    title="ticket claimed",
                    color=discord.Color.dark_gray()
                )
                log_embed.add_field(name="claimed by", value=interaction.user.mention, inline=False)
                log_embed.add_field(name="thread id", value=str(self.thread_id), inline=False)
                log_embed.add_field(name="time", value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), inline=False)
                await channel.send(embed=log_embed)
    
    @discord.ui.button(label="lock", style=discord.ButtonStyle.grey)
    async def lock_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.thread_id not in ticket_data:
            await interaction.response.send_message("ticket not found", ephemeral=True)
            return
        
        ticket_data[self.thread_id]["locked"] = True
        
        thread = bot.get_channel(self.thread_id)
        if thread:
            await thread.edit(locked=True)
        
        log_embed = discord.Embed(
            title="ticket locked",
            description="this ticket is now locked",
            color=discord.Color.dark_gray()
        )
        await interaction.response.send_message(embed=log_embed)
        
        if ticket_logs_channel:
            channel = bot.get_channel(ticket_logs_channel)
            if channel:
                log_embed = discord.Embed(
                    title="ticket locked",
                    color=discord.Color.dark_gray()
                )
                log_embed.add_field(name="locked by", value=interaction.user.mention, inline=False)
                log_embed.add_field(name="thread id", value=str(self.thread_id), inline=False)
                log_embed.add_field(name="time", value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), inline=False)
                await channel.send(embed=log_embed)

class ModmailControlView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=None)
        self.user_id = user_id
    
    @discord.ui.button(label="claim", style=discord.ButtonStyle.grey)
    async def claim_modmail(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not any(role.id == modmail_mod_role_id for role in interaction.user.roles):
            await interaction.response.send_message("you don't have permission to use this button.", ephemeral=True)
            return
        
        claim_embed = discord.Embed(
            title="modmail claimed",
            description=f"claimed by {interaction.user.mention}",
            color=discord.Color.dark_gray()
        )
        await interaction.response.send_message(embed=claim_embed)
    
    @discord.ui.button(label="close", style=discord.ButtonStyle.red)
    async def close_modmail(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not any(role.id == modmail_mod_role_id for role in interaction.user.roles):
            await interaction.response.send_message("you don't have permission to use this button.", ephemeral=True)
            return
        
        await interaction.response.defer()
        
        try:
            channel = interaction.channel
            messages = []
            async for msg in channel.history(limit=None, oldest_first=True):
                messages.append(msg)
            
            transcript = f"=== MODMAIL TRANSCRIPT ===\n"
            transcript += f"User ID: {self.user_id}\n"
            transcript += f"Channel: {channel.name}\n"
            transcript += f"Closed by: {interaction.user.name} ({interaction.user.id})\n"
            transcript += f"Closed at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            transcript += f"{'='*50}\n\n"
            
            for msg in messages:
                timestamp = msg.created_at.strftime("%Y-%m-%d %H:%M:%S")
                author = msg.author.name
                content = msg.content
                
                if msg.embeds:
                    for embed in msg.embeds:
                        content += f"\n[EMBED] {embed.title}: {embed.description}"
                
                transcript += f"[{timestamp}] {author}: {content}\n"
            
            filename = f"modmail_{self.user_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
            with open(filename, 'w', encoding='utf-8') as f:
                f.write(transcript)
            
            logs_channel = bot.get_channel(modmail_logs_channel_id)
            if logs_channel:
                with open(filename, 'rb') as f:
                    await logs_channel.send(
                        f"Modmail closed for user {self.user_id} by {interaction.user.mention}",
                        file=discord.File(f, filename)
                    )
            
            os.remove(filename)
            
            if self.user_id in modmail_threads:
                del modmail_threads[self.user_id]
            
            close_embed = discord.Embed(
                title="modmail closed",
                description=f"closed by {interaction.user.mention}\ntranscript saved to logs",
                color=discord.Color.dark_gray()
            )
            await interaction.followup.send(embed=close_embed)
            
            import asyncio
            await asyncio.sleep(2)
            await channel.delete()
            
        except Exception as e:
            print(f"Error closing modmail: {e}")
            traceback.print_exc()
            await interaction.followup.send(f"error closing modmail: {str(e)}", ephemeral=True)

class CheckinView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
    
    @discord.ui.button(label="Check In", style=discord.ButtonStyle.grey)
    async def checkin_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        user_id = interaction.user.id
        now = datetime.now().isoformat()
        
        if user_id in checkin_data:
            last_checkin = datetime.fromisoformat(checkin_data[user_id])
            days_since = (datetime.now() - last_checkin).days
        else:
            days_since = 0
        
        checkin_data[user_id] = now
        
        if checkin_channel_id:
            channel = bot.get_channel(checkin_channel_id)
            if channel:
                embed = discord.Embed(
                    title="User Check-In",
                    color=discord.Color.greyple()
                )
                embed.add_field(name="User", value=interaction.user.mention, inline=False)
                embed.add_field(name="Days Since Last Check-in", value=str(days_since), inline=False)
                embed.add_field(name="Time", value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), inline=False)
                await channel.send(embed=embed)
        
        await interaction.response.send_message(
            f"Check-in received! It has been {days_since} days since your last check-in.",
            ephemeral=True
        )

@bot.command()
async def verify(ctx):
    print(f"Verify command called by {ctx.author} in {ctx.channel}")
    if verify_channel_id and ctx.channel.id != verify_channel_id:
        if isinstance(ctx.channel, discord.DMChannel):
            pass
        else:
            print(f"Channel check failed: {ctx.channel.id} != {verify_channel_id}")
            return
    
    import random
    import string
    code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
    guild_id = ctx.guild.id if ctx.guild else None
    verification_codes[ctx.author.id] = {"code": code, "guild_id": guild_id}
    print(f"Generated verification code for {ctx.author.id}: {code} (guild: {guild_id})")
    
    try:
        await ctx.author.send(f'your verification code is: `{code}`\nsend this code back to me to verify.')
        print(f"Successfully sent DM to {ctx.author}")
        if not isinstance(ctx.channel, discord.DMChannel):
            await ctx.send('check your DMs for the verification code!', delete_after=10)
        if not isinstance(ctx.channel, discord.DMChannel):
            await ctx.message.delete(delay=2)
    except discord.Forbidden as e:
        print(f"Forbidden error sending DM: {e}")
        if not isinstance(ctx.channel, discord.DMChannel):
            await ctx.send('i cannot DM you. please enable DMs from server members.', delete_after=10)
            await ctx.message.delete(delay=2)
        else:
            await ctx.send('failed to send verification code.')
    except Exception as e:
        print(f"Error sending verification code: {e}")
        traceback.print_exc()
        if not isinstance(ctx.channel, discord.DMChannel):
            await ctx.send(f'error: {str(e)}', delete_after=10)
            await ctx.message.delete(delay=2)

@bot.command(name='modmail')
async def modmail_command(ctx):
    """Opens a modmail thread for users in DMs."""
    if not isinstance(ctx.channel, discord.DMChannel):
        return
    
    try:
        if ctx.author.id in modmail_threads:
            thread_id = modmail_threads[ctx.author.id]
            modmail_channel = bot.get_channel(modmail_channel_id)
            if modmail_channel:
                try:
                    thread = modmail_channel.get_thread(thread_id)
                    if thread and not thread.archived:
                        await ctx.send("you already have an open modmail thread. your message will be sent there.")
                        return
                except Exception as e:
                    print(f"Error checking existing thread: {e}")
                    pass
        
        modmail_category = bot.get_channel(modmail_channel_id)
        if not modmail_category:
            await ctx.send("error: modmail category not found.")
            return
        
        if isinstance(modmail_category, discord.CategoryChannel):
            modmail_channel = await modmail_category.create_text_channel(
                name=f"modmail-{ctx.author.name}-{ctx.author.id}"
            )
        else:
            modmail_channel = modmail_category
        
        modmail_threads[ctx.author.id] = modmail_channel.id
        
        info_embed = discord.Embed(
            title="new modmail",
            description=f"user: {ctx.author.mention}\nuser id: {ctx.author.id}",
            color=discord.Color.dark_gray()
        )
        info_embed.add_field(name="time", value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), inline=False)
        await modmail_channel.send(embed=info_embed)
        
        try:
            await modmail_channel.send("<@&1473019412935213260>")
        except Exception as e:
            print(f"Error notifying role in channel: {e}")
        
        control_view = ModmailControlView(ctx.author.id)
        control_embed = discord.Embed(
            title="modmail controls",
            description="use the buttons below to manage this modmail",
            color=discord.Color.dark_gray()
        )
        await modmail_channel.send(embed=control_embed, view=control_view)
        
        await ctx.send("the modmail team has been notified of your message and will assist shortly.")
        
        logs_channel = bot.get_channel(modmail_logs_channel_id)
        if logs_channel:
            log_embed = discord.Embed(
                title="new modmail channel opened",
                description=f"user: {ctx.author.mention}\nuser id: {ctx.author.id}\nchannel: {modmail_channel.mention}",
                color=discord.Color.dark_gray()
            )
            log_embed.add_field(name="time", value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), inline=False)
            await logs_channel.send(embed=log_embed)
    
    except Exception as e:
        print(f"Error in modmail command: {e}")
        traceback.print_exc()
        try:
            await ctx.send(f"an error occurred while processing your request: {str(e)}")
        except Exception as e2:
            print(f"Failed to send error message: {e2}")
            traceback.print_exc()

@bot.tree.command(name='staffstatus', description='Update your staff activity status')
async def staffstatus(interaction: discord.Interaction):
    modal = StaffActivityModal()
    await interaction.response.send_modal(modal)

@bot.tree.command(name='setverifychannel', description='Set the verification channel')
@discord.app_commands.checks.has_permissions(administrator=True)
async def setverifychannel(interaction: discord.Interaction, channel: discord.TextChannel):
    global verify_channel_id
    verify_channel_id = channel.id
    try:
        await interaction.response.send_message(f'verification channel set to {channel.mention}')
    except:
        await interaction.followup.send(f'verification channel set to {channel.mention}')

@bot.tree.command(name='setverifyrole', description='Set the verification role')
@discord.app_commands.checks.has_permissions(administrator=True)
async def setverifyrole(interaction: discord.Interaction, role: discord.Role):
    global verify_role_id
    verify_role_id = role.id
    try:
        await interaction.response.send_message(f'verification role set to {role.mention}')
    except:
        await interaction.followup.send(f'verification role set to {role.mention}')

@bot.tree.command(name='setcheckinchannel', description='Set the check-in log channel')
@discord.app_commands.checks.has_permissions(administrator=True)
async def setcheckinchannel(interaction: discord.Interaction, channel: discord.TextChannel):
    global checkin_channel_id
    checkin_channel_id = channel.id
    try:
        await interaction.response.send_message(f'check-in channel set to {channel.mention}')
    except Exception as e:
        print(f"Error in setcheckinchannel: {e}")
        try:
            await interaction.followup.send(f'check-in channel set to {channel.mention}')
        except:
            print("Failed to send followup message")

@bot.tree.command(name='setupcheckinbutton', description='Send a check-in button in this channel')
@discord.app_commands.checks.has_permissions(administrator=True)
async def setupcheckinbutton(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        view = CheckinView()
        embed = discord.Embed(
            title="10 day check-in",
            description="press the button below to save your slot!",
            color=discord.Color.greyple()
        )
        await interaction.channel.send(embed=embed, view=view)
        await interaction.followup.send('Check-in button sent!', ephemeral=True)
    except Exception as e:
        print(f"Error in setupcheckinbutton: {e}")
        try:
            await interaction.followup.send(f'Error: {str(e)}', ephemeral=True)
        except:
            print("Failed to send error response")

@bot.tree.command(name='setupticketpanel', description='Send a ticket creation panel in this channel')
@discord.app_commands.checks.has_permissions(administrator=True)
async def setupticketpanel(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        view = TicketButtonView()
        embed = discord.Embed(
            title="support tickets",
            description=ticket_embed_text,
            color=discord.Color.dark_gray()
        )
        await interaction.channel.send(embed=embed, view=view)
        await interaction.followup.send('ticket panel sent!', ephemeral=True)
    except Exception as e:
        print(f"Error in setupticketpanel: {e}")
        try:
            await interaction.followup.send(f'error: {str(e)[:100]}', ephemeral=True)
        except Exception as e2:
            print(f"Failed to send error response: {e2}")

@bot.tree.command(name='setticketgreeting', description='Set the greeting message for new tickets')
@discord.app_commands.checks.has_permissions(administrator=True)
async def setticketgreeting(interaction: discord.Interaction, message: str):
    global ticket_greeting
    ticket_greeting = message
    try:
        await interaction.response.send_message(f'ticket greeting set to: {message}', ephemeral=True)
    except Exception as e:
        print(f"Error: {e}")

@bot.tree.command(name='setticketembed', description='Set the ticket panel embed text')
@discord.app_commands.checks.has_permissions(administrator=True)
async def setticketembed(interaction: discord.Interaction, text: str):
    global ticket_embed_text
    ticket_embed_text = text
    try:
        await interaction.response.send_message(f'ticket embed text set to: {text}', ephemeral=True)
    except Exception as e:
        print(f"Error: {e}")

@bot.tree.command(name='setticketlogs', description='Set the ticket logs channel')
@discord.app_commands.checks.has_permissions(administrator=True)
async def setticketlogs(interaction: discord.Interaction, channel: discord.TextChannel):
    global ticket_logs_channel
    ticket_logs_channel = channel.id
    try:
        await interaction.response.send_message(f'ticket logs channel set to {channel.mention}', ephemeral=True)
    except Exception as e:
        print(f"Error: {e}")

def load_data():
    """Loads data from data.json, creating it if it doesn't exist."""
    if not os.path.exists('data.json'):
        return {"commands": {}, "embeds": {}, "stickies": {}, "modals": {}}
    with open('data.json', 'r') as f:
        return json.load(f)

def save_data(data):
    """Saves data to data.json."""
    with open('data.json', 'w') as f:
        json.dump(data, f, indent=4)

data = load_data()


def is_owner():
    """A check to see if the command is being run by a bot owner."""
    async def predicate(ctx):
        return ctx.author.id in OWNER_IDS
    return commands.check(predicate)


staff_activity = {"gfx artist": {}, "animator": {}, "bot developer": {}, "counseling": {}, "uploader": {}}

class StaffActivityModal(discord.ui.Modal, title="Staff Activity Status"):
    category = discord.ui.TextInput(label="Category", placeholder="gfx artist, animator, bot developer, counseling, uploader", style=discord.TextStyle.short)
    status = discord.ui.TextInput(label="Status", placeholder="Active, Inactive, or Sleeping", style=discord.TextStyle.short)

    async def on_submit(self, interaction: discord.Interaction):
        status_map = {"active": "<@&1472645849753456835>", "inactive": "<@&1472645935292219624>", "sleeping": "<@&1472645991923716371>"}
        
        cat = self.category.value.lower().strip()
        stat = self.status.value.lower().strip()
        
        if cat not in staff_activity or stat not in status_map:
            await interaction.response.send_message("Invalid category or status", ephemeral=True)
            return
        
        staff_activity[cat][interaction.user.mention] = status_map[stat]
        
        desc = ""
        for category, users in staff_activity.items():
            desc += f"* {category}\n"
            if users:
                for user, status in users.items():
                    desc += f"\t⤷ User: {user} | {status}\n"
        
        channel = interaction.client.get_channel(1465407463351259268)
        if channel:
            try:
                embed = discord.Embed(description=desc, color=discord.Color.dark_gray())
                await channel.send(f"<@&1472645065787703407>", embed=embed)
            except discord.HTTPException:
                pass
        
        await interaction.response.send_message("Status updated!", ephemeral=True)

class DynamicModal(discord.ui.Modal):
    def __init__(self, modal_data: dict):
        super().__init__(title=modal_data['title'])
        self.modal_data = modal_data
        self.components_data = {}

        for item in modal_data['components']:
            text_input = discord.ui.TextInput(
                label=item['label'],
                placeholder=item.get('placeholder', None),
                style=discord.TextStyle.short if item.get('style', 'short') == 'short' else discord.TextStyle.paragraph,
                custom_id=item['label'].replace(" ", "_").lower() # Simple custom_id
            )
            self.add_item(text_input)
            self.components_data[text_input.custom_id] = text_input

    async def on_submit(self, interaction: discord.Interaction):
        """Handles the modal submission."""
        embed = discord.Embed(
            title=f"Modal Submission: {self.title}",
            color=discord.Color.green()
        )
        for custom_id, component in self.components_data.items():
            embed.add_field(name=component.label, value=component.value, inline=False)
        
        await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.event
async def on_ready():
    print("Bot is ready!")
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    print('------')
    print(f"Number of guilds: {len(bot.guilds)}")

@bot.event
async def on_message(message):
    try:
        print(f"Message received from {message.author}: {message.content}")
        
        if message.author.bot:
            return

        if isinstance(message.channel, discord.DMChannel):
            print(f"DM received from {message.author}: {message.content}")
            if message.author.id in verification_codes:
                verify_entry = verification_codes[message.author.id]
                expected_code = verify_entry["code"]
                stored_guild_id = verify_entry["guild_id"]
                if message.content.strip() == expected_code:
                    print(f"Verification code matched for {message.author}")
                    guild = bot.get_guild(stored_guild_id) if stored_guild_id else None
                    if not guild and bot.guilds:
                        for g in bot.guilds:
                            try:
                                m = g.get_member(message.author.id)
                                if m:
                                    guild = g
                                    break
                            except Exception:
                                pass
                    if guild and verify_role_id:
                        try:
                            member = await guild.fetch_member(message.author.id)
                            if member:
                                role = guild.get_role(verify_role_id)
                                if role:
                                    await member.add_roles(role)
                                    print(f"Role added to {message.author}")
                                    await message.channel.send('verification successful! you now have access to the server.')
                                    del verification_codes[message.author.id]
                                    return
                                else:
                                    print(f"Verify role {verify_role_id} not found in guild {guild.id}")
                                    await message.channel.send('verification failed: role not found. please contact an admin.')
                                    return
                        except discord.NotFound:
                            print(f"Member not found in guild for {message.author}")
                            await message.channel.send('verification failed: you are not a member of the server.')
                            return
                    else:
                        print(f"Guild or role not found. Guild: {guild}, Role ID: {verify_role_id}")
                        await message.channel.send('verification failed: server not found. please try running `.verify` in the server again.')
                        return
                else:
                    print(f"Invalid code from {message.author}. Expected: {expected_code}, Got: {message.content.strip()}")
                    await message.channel.send('incorrect verification code. please try again.')
                    return
            
            if message.author.id in modmail_threads:
                thread_id = modmail_threads[message.author.id]
                modmail_channel = bot.get_channel(modmail_channel_id)
                if modmail_channel:
                    try:
                        thread = modmail_channel.get_thread(thread_id)
                        if thread and not thread.archived:
                            user_embed = discord.Embed(
                                title=f"message from {message.author.name}",
                                description=message.content,
                                color=discord.Color.dark_gray()
                            )
                            user_embed.add_field(name="time", value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), inline=False)
                            await thread.send(embed=user_embed)
                            
                            logs_channel = bot.get_channel(modmail_logs_channel_id)
                            if logs_channel:
                                log_embed = discord.Embed(
                                    title="modmail message from user",
                                    description=f"user: {message.author.mention}\nmessage: {message.content}",
                                    color=discord.Color.dark_gray()
                                )
                                log_embed.add_field(name="time", value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), inline=False)
                                await logs_channel.send(embed=log_embed)
                            return
                    except Exception as e:
                        print(f"Error handling modmail in DM: {e}")
                        traceback.print_exc()
            await bot.process_commands(message)
            return
    except Exception as e:
        print(f"Error in on_message: {e}")
        traceback.print_exc()

    channel_id_str = str(message.channel.id)
    
    if isinstance(message.channel, discord.Thread) and message.channel.parent_id == modmail_channel_id:
        if not message.author.bot:
            user_id = None
            for uid, tid in modmail_threads.items():
                if tid == message.channel.id:
                    user_id = uid
                    break
            
            if user_id:
                try:
                    user = await bot.fetch_user(user_id)
                    if user:
                        mod_embed = discord.Embed(
                            title=f"message from {message.author.name}",
                            description=message.content,
                            color=discord.Color.dark_gray()
                        )
                        mod_embed.add_field(name="time", value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), inline=False)
                        await user.send(embed=mod_embed)
                        
                        logs_channel = bot.get_channel(modmail_logs_channel_id)
                        if logs_channel:
                            log_embed = discord.Embed(
                                title="modmail message from staff",
                                description=f"staff: {message.author.mention}\nmessage: {message.content}",
                                color=discord.Color.dark_gray()
                            )
                            log_embed.add_field(name="time", value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), inline=False)
                            await logs_channel.send(embed=log_embed)
                except Exception as e:
                    print(f"Error handling modmail thread response: {e}")
                    traceback.print_exc()
    
    channel_id_str = str(message.channel.id)
    if channel_id_str in data['stickies']:
        sticky_info = data['stickies'][channel_id_str]
        
        try:
            old_msg = await message.channel.fetch_message(sticky_info['last_message_id'])
            await old_msg.delete()
        except (discord.NotFound, discord.Forbidden):
            pass # Ignore if message is already deleted or permissions are missing

        new_msg = await message.channel.send(sticky_info['content'])
        data['stickies'][channel_id_str]['last_message_id'] = new_msg.id
        save_data(data)

    trigger = message.content.lower()
    if trigger in data['commands']:
        await message.channel.send(data['commands'][trigger])
    elif trigger in data['embeds']:
        embed_data = data['embeds'][trigger]
        embed = discord.Embed.from_dict(embed_data)
        await message.channel.send(embed=embed)
    elif trigger in data['modals']:
        modal_info = data['modals'][trigger]
        view = discord.ui.View()
        button = discord.ui.Button(label=modal_info.get('button_label', 'Open Form'), style=discord.ButtonStyle.secondary)
        
        async def button_callback(interaction: discord.Interaction):
            modal = DynamicModal(modal_info)
            await interaction.response.send_modal(modal)

        button.callback = button_callback
        view.add_item(button)
        await message.channel.send(modal_info.get('button_message', 'Click the button to open the form.'), view=view)


    await bot.process_commands(message) # Process built-in commands like .newcmd


@bot.command()
@is_owner()
async def newcmd(ctx):
    """Interactively creates a new simple text command."""
    await ctx.send("What should the command trigger be? (e.g., `!hello`)")
    
    def check(m):
        return m.author == ctx.author and m.channel == ctx.channel

    try:
        trigger_msg = await bot.wait_for('message', check=check, timeout=60.0)
        trigger = trigger_msg.content.lower()

        if trigger in data['commands'] or trigger in data['embeds']:
            await ctx.send("This trigger is already in use. Please use a different one.")
            return

        await ctx.send(f"Great! The trigger is `{trigger}`. What should the response be?")
        response_msg = await bot.wait_for('message', check=check, timeout=300.0)
        response = response_msg.content

        data['commands'][trigger] = response
        save_data(data)
        await ctx.send(f"Command `{trigger}` created successfully!")

    except TimeoutError:
        await ctx.send("You took too long to respond. Command creation cancelled.")

@bot.command()
@is_owner()
async def newembed(ctx):
    """Interactively creates a new embed command."""
    await ctx.send("What should the command trigger be for this embed?")
    
    def check(m):
        return m.author == ctx.author and m.channel == ctx.channel

    try:
        trigger_msg = await bot.wait_for('message', check=check, timeout=60.0)
        trigger = trigger_msg.content.lower()

        if trigger in data['commands'] or trigger in data['embeds']:
            await ctx.send("This trigger is already in use. Please use a different one.")
            return

        await ctx.send("What should the embed title be?")
        title_msg = await bot.wait_for('message', check=check, timeout=120.0)

        await ctx.send("What should the embed description be?")
        desc_msg = await bot.wait_for('message', check=check, timeout=300.0)

        await ctx.send("What should the embed color be? (e.g., `blue`, `0x00ff00`)")
        color_msg = await bot.wait_for('message', check=check, timeout=60.0)
        
        color_val = getattr(discord.Color, color_msg.content.lower(), discord.Color.default)()
        if isinstance(color_val, discord.Color):
            color_int = color_val.value
        else:
            try:
                color_int = int(color_msg.content, 16)
            except ValueError:
                await ctx.send("Invalid color. Using default.")
                color_int = discord.Color.default().value

        embed_dict = {
            "title": title_msg.content,
            "description": desc_msg.content,
            "color": color_int
        }

        data['embeds'][trigger] = embed_dict
        save_data(data)
        await ctx.send(f"Embed command `{trigger}` created successfully!")
        await ctx.send("Here is a preview:", embed=discord.Embed.from_dict(embed_dict))

    except TimeoutError:
        await ctx.send("You took too long to respond. Embed creation cancelled.")

@bot.command()
@is_owner()
async def newsticky(ctx):
    """Creates a new sticky message in the current channel."""
    await ctx.send("What should the content of the sticky message be?")

    def check(m):
        return m.author == ctx.author and m.channel == ctx.channel

    try:
        content_msg = await bot.wait_for('message', check=check, timeout=300.0)
        content = content_msg.content
        channel_id = str(ctx.channel.id)

        sticky_post = await ctx.send(content)

        data['stickies'][channel_id] = {
            "content": content,
            "last_message_id": sticky_post.id
        }
        save_data(data)
        await ctx.send(f"Sticky message has been set for this channel!")

    except TimeoutError:
        await ctx.send("You took too long to respond. Sticky message creation cancelled.")

@bot.command()
@is_owner()
async def newmodal(ctx):
    """Interactively creates a new modal form triggered by a command."""
    await ctx.send("Let's create a modal. What should the command trigger be?")
    
    def check(m):
        return m.author == ctx.author and m.channel == ctx.channel

    try:
        trigger_msg = await bot.wait_for('message', check=check, timeout=60.0)
        trigger = trigger_msg.content.lower()

        if any(trigger in d for d in [data['commands'], data['embeds'], data['modals']]):
            await ctx.send("This trigger is already in use. Please use a different one.")
            return

        await ctx.send("What should be the title of the modal window?")
        title_msg = await bot.wait_for('message', check=check, timeout=120.0)

        await ctx.send("What message should the bot send with the button to open this modal?")
        btn_msg = await bot.wait_for('message', check=check, timeout=120.0)

        await ctx.send("What should the button's label be?")
        btn_label_msg = await bot.wait_for('message', check=check, timeout=120.0)

        modal_data = {
            "title": title_msg.content,
            "button_message": btn_msg.content,
            "button_label": btn_label_msg.content,
            "components": []
        }

        while True:
            await ctx.send("Add a text input field? (yes/no)")
            add_field_msg = await bot.wait_for('message', check=check, timeout=60.0)
            if add_field_msg.content.lower() != 'yes':
                break

            await ctx.send("What is the label for this text input?")
            label_msg = await bot.wait_for('message', check=check, timeout=120.0)

            await ctx.send("What is the placeholder text? (Type `none` for no placeholder)")
            placeholder_msg = await bot.wait_for('message', check=check, timeout=120.0)
            
            await ctx.send("Should this be a short or long (paragraph) input? (short/long)")
            style_msg = await bot.wait_for('message', check=check, timeout=60.0)

            modal_data['components'].append({
                "label": label_msg.content,
                "placeholder": None if placeholder_msg.content.lower() == 'none' else placeholder_msg.content,
                "style": "paragraph" if style_msg.content.lower() == 'long' else "short"
            })
            await ctx.send("Text input added!")

        if not modal_data['components']:
            await ctx.send("A modal must have at least one component. Creation cancelled.")
            return

        data['modals'][trigger] = modal_data
        save_data(data)
        await ctx.send(f"Modal `{trigger}` created successfully! Try it out by typing `{trigger}`.")

    except TimeoutError:
        await ctx.send("You took too long to respond. Modal creation cancelled.")

@bot.command()
@is_owner()
async def reload(ctx):
    """Reloads the bot without restarting."""
    try:
        await bot.tree.sync()
        await ctx.send("Bot reloaded!")
    except Exception as e:
        await ctx.send(f"Error: {e}")

@bot.command()
@is_owner()
async def delcmd(ctx, *, trigger: str):
    """Deletes a dynamic command, embed, or modal."""
    trigger = trigger.lower()
    deleted = False
    for cmd_type in ['commands', 'embeds', 'modals', 'stickies']:
        if cmd_type == 'stickies':
            channel_id_str = str(ctx.channel.id)
            if trigger == 'sticky' and channel_id_str in data['stickies']:
                del data['stickies'][channel_id_str]
                await ctx.send(f"Sticky message for this channel has been removed.")
                deleted = True
                break
            continue

        if trigger in data[cmd_type]:
            del data[cmd_type][trigger]
            await ctx.send(f"Deleted `{trigger}` from {cmd_type}.")
            deleted = True
            break
    
    if deleted:
        save_data(data)
    else:
        await ctx.send(f"Could not find a command, embed, or modal with the trigger `{trigger}`. To delete a sticky, type `.delcmd sticky` in the respective channel.")

try:
    bot.run(TOKEN)
except discord.errors.LoginFailure:
    print("Error: Improper token has been passed. Please check your .env file for the correct bot token.")
except discord.errors.PrivilegedIntentsRequired:
    print("Error: Privileged intents are not enabled. Go to your bot's page in the Discord Developer Portal, then the 'Bot' tab. Under 'Privileged Gateway Intents', please enable 'SERVER MEMBERS INTENT' and 'MESSAGE CONTENT INTENT'.")
except Exception as e:
    print(f"An error occurred while running the bot: {e}")
