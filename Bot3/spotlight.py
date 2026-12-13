"""Spotlight announcements and screenshot proof submissions."""
import ipaddress
import re
from urllib.parse import urlparse

import discord
from discord import app_commands

SPOTLIGHT_CHANNEL_ID = 1562213722334691418
PROOF_CHANNEL_ID = 1404518101315489792
SPOTLIGHT_ROLE_ID = 1382050141531410483
MAX_PROOF_BYTES = 10 * 1024 * 1024


def clean_video_url(value: str) -> str | None:
    value = value.strip().strip('<>')
    try:
        parsed = urlparse(value)
        host = parsed.hostname or ''
        if parsed.scheme != 'https' or not host or parsed.username or parsed.password:
            return None
        if parsed.port not in (None, 443) or len(value) > 1200:
            return None
        if any(character.isspace() for character in value) or any(c in value for c in '<>'):
            return None
        if '.' not in host or host.endswith(('.local', '.localhost', '.internal')):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            pass
    except ValueError:
        return None
    return value


def spotlight_content(member: discord.Member, video_url: str, username: str | None) -> str:
    support_name = '@' + username if username else member.mention
    return (
        f'## NEW SHINING SPOTLIGHT from {member.mention}\n'
        f'⤷ <@&{SPOTLIGHT_ROLE_ID}> <:HiStar:1338304134818037841>\n\n'
        f'{video_url}\n\n'
        f'go support {support_name}\'s edit for +3 star points '
        f'(so you can be in <#{SPOTLIGHT_CHANNEL_ID}> too!)\n'
        'attach proof using the second button below.'
    )


class SpotlightProofModal(discord.ui.Modal, title='spotlight proof'):
    def __init__(self, spotlight_url: str, video_url: str):
        super().__init__(timeout=600)
        self.spotlight_url = spotlight_url
        self.video_url = video_url
        self.upload = discord.ui.FileUpload(min_values=1, max_values=1)
        self.add_item(discord.ui.Label(text='attach your proof screenshot', component=self.upload))

    async def on_submit(self, interaction: discord.Interaction):
        attachment = self.upload.values[0]
        if not (attachment.content_type or '').startswith('image/') or attachment.size > MAX_PROOF_BYTES:
            await interaction.response.send_message('upload an image no larger than 10 MB.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            channel = interaction.client.get_channel(PROOF_CHANNEL_ID)
            if channel is None:
                channel = await interaction.client.fetch_channel(PROOF_CHANNEL_ID)
            if not isinstance(channel, discord.TextChannel) or channel.guild.id != interaction.guild_id:
                await interaction.followup.send('the proof review channel is unavailable in this server.', ephemeral=True)
                return
            file = await attachment.to_file()
            try:
                embed = discord.Embed(title='spotlight support proof', color=discord.Color.yellow())
                embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.display_avatar.url)
                embed.add_field(name='submitted by', value=f'{interaction.user.mention} (@{discord.utils.escape_markdown(interaction.user.name)})\nuser id: {interaction.user.id}', inline=False)
                embed.add_field(name='spotlight', value=self.spotlight_url, inline=False)
                embed.add_field(name='edit', value=self.video_url, inline=False)
                embed.set_footer(text='pending review • reward: +3 star points')
                # The attachment remains on the review message, independent of the modal upload.
                embed.set_image(url=f'attachment://{file.filename}')
                await channel.send(embed=embed, file=file, allowed_mentions=discord.AllowedMentions.none())
            finally:
                file.close()
        except (discord.HTTPException, OSError):
            await interaction.followup.send('i couldn\'t send your proof. please try again or contact an administrator.', ephemeral=True)
            return
        await interaction.followup.send('your screenshot was sent for review for +3 star points.', ephemeral=True)


class SpotlightView(discord.ui.View):
    def __init__(self, video_url: str | None = None):
        super().__init__(timeout=None)
        # Keep the edit link first and proof second. Only proof requires registration.
        if video_url:
            self.remove_item(self.proof)
            self.add_item(discord.ui.Button(label='view edit', style=discord.ButtonStyle.link, url=video_url))
            self.add_item(self.proof)

    @discord.ui.button(label='proof', style=discord.ButtonStyle.secondary, custom_id='spotlight_support_proof')
    async def proof(self, interaction: discord.Interaction, button: discord.ui.Button):
        message = interaction.message
        if not interaction.guild or not message or message.channel.id != SPOTLIGHT_CHANNEL_ID:
            await interaction.response.send_message('use the proof button on a spotlight post.', ephemeral=True)
            return
        video_url = None
        for row in message.components:
            for component in row.children:
                if getattr(component, 'url', None):
                    video_url = clean_video_url(component.url)
                    break
        if not video_url:
            await interaction.response.send_message('i couldn\'t find the edit link on this spotlight.', ephemeral=True)
            return
        await interaction.response.send_modal(SpotlightProofModal(message.jump_url, video_url))


@app_commands.command(name='spotlight', description='feature an editor and collect support proof (admin only).')
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    discord_user='the editor being featured',
    video_link='direct HTTPS video link or a social media video post URL',
    tiktok_username='optional TikTok username, without @',
)
async def spotlight_command(
    interaction: discord.Interaction,
    discord_user: discord.Member,
    video_link: str,
    tiktok_username: str | None = None,
):
    if not interaction.guild or not getattr(interaction.user.guild_permissions, 'administrator', False):
        await interaction.response.send_message('only server administrators can use this command.', ephemeral=True)
        return
    video_url = clean_video_url(video_link)
    if not video_url:
        await interaction.response.send_message('enter a valid public HTTPS video or social media post link.', ephemeral=True)
        return
    username = (tiktok_username or '').strip().lstrip('@')
    if username and not re.fullmatch(r'[A-Za-z0-9_.]{1,24}', username):
        await interaction.response.send_message('enter only the TikTok username, such as @username.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        channel = interaction.client.get_channel(SPOTLIGHT_CHANNEL_ID)
        if channel is None:
            channel = await interaction.client.fetch_channel(SPOTLIGHT_CHANNEL_ID)
        if not isinstance(channel, discord.TextChannel) or channel.guild.id != interaction.guild_id:
            await interaction.followup.send('the spotlight channel is unavailable in this server.', ephemeral=True)
            return
        role = interaction.guild.get_role(SPOTLIGHT_ROLE_ID)
        permissions = channel.permissions_for(interaction.guild.me)
        if role is None or (not role.mentionable and not permissions.mention_everyone):
            await interaction.followup.send('make the spotlight role mentionable or grant me Mention Everyone in the spotlight channel.', ephemeral=True)
            return
        posted = await channel.send(
            spotlight_content(discord_user, video_url, username or None),
            view=SpotlightView(video_url),
            allowed_mentions=discord.AllowedMentions(everyone=False, users=[discord_user], roles=[role], replied_user=False),
        )
    except discord.HTTPException:
        await interaction.followup.send('i couldn\'t post the spotlight. check my Send Messages and Embed Links permissions.', ephemeral=True)
        return
    await interaction.followup.send(f'spotlight posted: {posted.jump_url}', ephemeral=True)
