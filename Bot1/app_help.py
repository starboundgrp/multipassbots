import logging
import re

import discord
from discord.ext import commands


APP_NAMES = {
    "blurrr": ("blurrr",),
    "videostar": ("videostar", "video star", "vs"),
    "after effects": ("after effects", "ae"),
    "alight motion": ("alight motion", "am"),
    "capcut": ("capcut",),
}
APP_ROLE_IDS = {
    "blurrr": 1428896163687305346,
    "videostar": 1259572508147978430,
    "after effects": 1259572633113071626,
    "alight motion": 1259572795822706788,
    "capcut": 1259572666919030836,
}
APP_PATTERNS = {
    app: re.compile(r"(?<!\w)(?:" + "|".join(re.escape(alias) for alias in aliases) + r")(?!\w)", re.IGNORECASE)
    for app, aliases in APP_NAMES.items()
}
USER_COOLDOWN = commands.CooldownMapping.from_cooldown(1, 30, commands.BucketType.member)
CHANNEL_COOLDOWN = commands.CooldownMapping.from_cooldown(3, 10, commands.BucketType.channel)


def find_app_roles(content, guild):
    matches = []
    for app, pattern in APP_PATTERNS.items():
        if not pattern.search(content):
            continue
        role = guild.get_role(APP_ROLE_IDS[app])
        if role is not None:
            matches.append((app, role))
        else:
            logging.warning("Role for app %s is unavailable in guild %s", app, guild.id)
    return matches


class AppHelpButton(discord.ui.Button):
    def __init__(self, app, role_id):
        super().__init__(label=f"ping {app}", style=discord.ButtonStyle.secondary)
        self.role_id = role_id

    async def callback(self, interaction):
        view = self.view
        if view.claimed:
            await interaction.response.send_message("this prompt has already been used.", ephemeral=True)
            return
        role = interaction.guild.get_role(self.role_id) if interaction.guild else None
        if role is None:
            await interaction.response.send_message("that app role is no longer available.", ephemeral=True)
            return
        permissions = interaction.channel.permissions_for(interaction.guild.me)
        if not role.mentionable and not permissions.mention_everyone:
            await interaction.response.send_message("i don't have permission to ping that role.", ephemeral=True)
            return
        view.claimed = True
        view.stop()
        try:
            await interaction.response.send_message(
                content=f"a {role.mention} user needs help!",
                allowed_mentions=discord.AllowedMentions(everyone=False, users=False, roles=[role], replied_user=False),
            )
        except discord.HTTPException:
            logging.exception("Could not send app help role ping")
        finally:
            if view.message is not None:
                try:
                    await view.message.delete()
                except discord.NotFound:
                    pass
                except discord.HTTPException:
                    logging.exception("Could not remove app help prompt")


class AppHelpView(discord.ui.View):
    def __init__(self, author_id, matches):
        super().__init__(timeout=5)
        self.author_id = author_id
        self.claimed = False
        self.message = None
        for app, role in matches:
            self.add_item(AppHelpButton(app, role.id))
        self.add_item(DismissHelpButton())

    async def interaction_check(self, interaction):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("only the person who sent the message can use this button.", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if self.message is not None and not self.claimed:
            try:
                await self.message.delete()
            except discord.NotFound:
                pass
            except discord.HTTPException:
                logging.exception("Could not remove expired app help prompt")


class DismissHelpButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="no", style=discord.ButtonStyle.secondary)

    async def callback(self, interaction):
        view = self.view
        if view.claimed:
            await interaction.response.send_message("this prompt has already been used.", ephemeral=True)
            return
        view.claimed = True
        view.stop()
        try:
            await interaction.response.defer()
            await interaction.delete_original_response()
        except discord.NotFound:
            pass
        except discord.HTTPException:
            logging.exception("Could not remove dismissed app help prompt")


async def maybe_prompt_app_help(message):
    if message.author.bot or message.webhook_id is not None or not message.content:
        return
    matches = find_app_roles(message.content, message.guild)
    if not matches:
        return
    if USER_COOLDOWN.get_bucket(message).update_rate_limit() or CHANNEL_COOLDOWN.get_bucket(message).update_rate_limit():
        return
    view = AppHelpView(message.author.id, matches)
    try:
        view.message = await message.reply(
            "would you like to ping the designated role for this message?", view=view, mention_author=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.HTTPException:
        view.stop()
        logging.exception("Could not send app help prompt")
