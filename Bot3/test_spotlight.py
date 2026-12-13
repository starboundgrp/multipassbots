import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
from spotlight import (
    SpotlightView, SpotlightProofModal, spotlight_command, clean_video_url,
    SPOTLIGHT_CHANNEL_ID, PROOF_CHANNEL_ID,
)


class SpotlightTests(unittest.IsolatedAsyncioTestCase):
    def interaction(self, channel_id):
        interaction = MagicMock()
        interaction.guild_id = 123
        interaction.user.id = 55
        interaction.user.name = 'supporter'
        interaction.user.display_name = 'Supporter'
        interaction.user.display_avatar.url = 'https://cdn.discordapp.com/avatar.png'
        interaction.response.send_message = AsyncMock()
        interaction.response.send_modal = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        channel = MagicMock(spec=discord.TextChannel)
        channel.id = channel_id
        channel.guild.id = 123
        channel.send = AsyncMock(return_value=SimpleNamespace(jump_url='https://discord.com/channels/123/456/789'))
        interaction.client.get_channel.return_value = channel
        return interaction, channel

    async def test_post_buttons_and_direct_link(self):
        interaction, channel = self.interaction(SPOTLIGHT_CHANNEL_ID)
        member = MagicMock(spec=discord.Member)
        member.mention = '<@77>'
        url = 'https://www.tiktok.com/@editor/video/123456789'
        await spotlight_command.callback(interaction, member, url, '@editor')
        content = channel.send.await_args.args[0]
        self.assertIn('## NEW SHINING SPOTLIGHT from <@77>', content)
        self.assertIn(url, content)
        self.assertIn('@editor', content)
        buttons = channel.send.await_args.kwargs['view'].children
        self.assertEqual([button.label for button in buttons], ['view edit', 'proof'])
        self.assertEqual(buttons[0].url, url)

    async def test_only_admin_can_post(self):
        interaction, channel = self.interaction(SPOTLIGHT_CHANNEL_ID)
        interaction.user.guild_permissions.administrator = False
        await spotlight_command.callback(interaction, MagicMock(), 'https://example.com/edit.mp4')
        channel.send.assert_not_awaited()

    async def test_persistent_proof_button_opens_upload(self):
        interaction, _ = self.interaction(SPOTLIGHT_CHANNEL_ID)
        interaction.message.channel.id = SPOTLIGHT_CHANNEL_ID
        interaction.message.jump_url = 'https://discord.com/channels/123/456/789'
        interaction.message.components = [SimpleNamespace(children=[SimpleNamespace(url='https://example.com/edit.mp4')])]
        view = SpotlightView()
        self.assertTrue(view.is_persistent())
        await view.children[0].callback(interaction)
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal, SpotlightProofModal)
        self.assertIsInstance(modal.children[0].component, discord.ui.FileUpload)

    async def test_proof_forwarded_with_username(self):
        interaction, channel = self.interaction(PROOF_CHANNEL_ID)
        modal = SpotlightProofModal('https://discord.com/channels/123/456/789', 'https://example.com/edit.mp4')
        attachment = MagicMock()
        attachment.content_type = 'image/png'
        attachment.size = 1024
        attachment.to_file = AsyncMock(return_value=MagicMock(filename='proof.png'))
        modal.upload._values = [attachment]
        await modal.on_submit(interaction)
        interaction.client.get_channel.assert_called_once_with(PROOF_CHANNEL_ID)
        embed = channel.send.await_args.kwargs['embed']
        self.assertIn('supporter', embed.fields[0].value)
        self.assertEqual(embed.image.url, 'attachment://proof.png')
        self.assertIn('pending review', embed.footer.text)

    async def test_non_image_rejected(self):
        interaction, channel = self.interaction(PROOF_CHANNEL_ID)
        modal = SpotlightProofModal('https://discord.com/channels/123/456/789', 'https://example.com/edit.mp4')
        modal.upload._values = [SimpleNamespace(content_type='application/pdf', size=100)]
        await modal.on_submit(interaction)
        channel.send.assert_not_awaited()
        interaction.response.send_message.assert_awaited_once()

    async def test_url_validation(self):
        self.assertIsNone(clean_video_url('https://127.0.0.1/test'))
        self.assertIsNone(clean_video_url('javascript:alert(1)'))
        self.assertEqual(clean_video_url('https://example.com/edit.mp4'), 'https://example.com/edit.mp4')


if __name__ == '__main__':
    unittest.main()
