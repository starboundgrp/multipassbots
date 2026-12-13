"""Build the merged command tree offline without credentials or Discord access."""
import ast
import asyncio
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]


class MergeTests(unittest.TestCase):
    def test_single_client_contains_both_command_sets_and_startup_hooks(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {
                'DISCORD_TOKEN': 'offline-test', 'BOT_OWNER_ID': '123456789',
                'GOOGLE_API_KEYS': 'offline-test', 'SEARCH_ENGINE_IDS': 'offline-test',
                'FONT_GOOGLE_API_KEYS': 'font-test-key', 'FONT_SEARCH_ENGINE_IDS': 'font-test-engine',
                'COMMUNITY_DATA_DIR': directory,
                'STAR_POINTS_PATH': str(Path(directory) / 'points.json'),
            }
            fake_loader = MagicMock()
            fake_loader.get_secure_credentials.return_value = {}
            mocks = {name: MagicMock() for name in (
                'googleapiclient', 'googleapiclient.discovery', 'googleapiclient.errors',
                'httplib2', 'error_logger',
            )}
            mocks['secure_credentials_loader'] = fake_loader
            mocks['googleapiclient.errors'].HttpError = type('HttpError', (Exception,), {})
            spec = importlib.util.spec_from_file_location('merged_bot_under_test', ROOT / 'Bot3/bot.py')
            merged = importlib.util.module_from_spec(spec)
            with patch.dict(os.environ, env, clear=True), patch.dict(sys.modules, mocks), patch('dotenv.load_dotenv'):
                spec.loader.exec_module(merged)
                import community
                self.assertIs(merged.client, community.bot)
                names = [command.name for command in merged.client.tree.get_commands()]
                self.assertEqual(len(names), len(set(names)))
                original = ast.parse((ROOT / 'Bot2/star.py').read_text())
                expected = set()
                for node in original.body:
                    for decorator in getattr(node, 'decorator_list', []):
                        if isinstance(decorator, ast.Call) and ast.unparse(decorator.func) == 'bot.tree.command':
                            expected.update(k.value.value for k in decorator.keywords if k.arg == 'name')
                expected.discard('freeservice')  # Replaced by /commission.
                expected.discard('how2')
                self.assertTrue(expected.issubset(names), expected - set(names))
                self.assertNotIn('how2', names)
                self.assertIn('commission', names)
                self.assertNotIn('freeservice', names)
                self.assertTrue({'starfind', 'fontfind', 'audiomatch', 'upscale', 'upscale_access'}.issubset(names))
                font_query, kind = merged.resolve_resource_search('handwritten audio', 'font')
                self.assertEqual(kind, 'font')
                self.assertIn('handwritten audio font', font_query)
                self.assertIn('site:fonts.google.com', font_query)
                for description, expected_terms in (
                    ('fancy wedding writing', 'elegant calligraphy script'),
                    ('old computer text', 'retro pixel monospace'),
                    ('cute chunky letters', 'rounded bold display'),
                    ('messy handwritten', 'rough handwritten script'),
                    ('2000s magazine', 'y2k editorial display'),
                    ('Futura', 'futura'),
                    ('unusual seashell lettering', 'unusual seashell lettering'),
                    ('scary but thin', 'horror distressed display but thin light'),
                ):
                    self.assertEqual(merged.translate_font_style(description), expected_terms)
                    translated_query, _ = merged.resolve_resource_search(description, 'font')
                    self.assertTrue(translated_query.startswith(expected_terms + ' font '))
                self.assertEqual(merged.translate_font_style('scarytown'), 'scarytown')
                with patch.object(merged, 'build') as provider:
                    request = provider.return_value.cse.return_value.list
                    request.return_value.execute.return_value = {'items': []}
                    fallback = merged.search_resources('bubble', 'font')
                    self.assertEqual(request.call_count, 2)
                    self.assertEqual(request.call_args.kwargs['q'], 'bubble font download')
                    self.assertEqual(request.call_args.kwargs['cx'], 'font-test-engine')
                    self.assertEqual(provider.call_args.kwargs['developerKey'], 'font-test-key')
                    self.assertEqual(fallback, [])
                    request.return_value.execute.return_value = {
                        'items': [{'link': 'https://www.dafont.com/example.font'}],
                    }
                    matches = merged.search_resources('bubble', 'font')
                    self.assertNotIn('font_search_fallback', matches[0])
                    self.assertEqual(merged.filter_font_results([
                        {'link': 'https://youtube.com/watch?v=123'},
                        {'link': 'https://dafont.com.evil.example/font'},
                        {'link': 'https://www.fontspace.com/test-f123'},
                        {'link': 'https://www.dafont.com/theme.php?cat=1'},
                    ]), [{'link': 'https://www.fontspace.com/test-f123'}])
                async def check_search_tools():
                    interaction = MagicMock()
                    interaction.response.send_message = AsyncMock()
                    with patch.object(merged, 'starfind', callback=AsyncMock()) as command:
                        search = command.callback
                        await merged.audiomatch.callback(interaction)
                        search.assert_not_awaited()
                        interaction.response.send_message.assert_awaited_once()
                        await merged.audiomatch.callback(interaction, ' r&b ', ' dreamy ')
                        self.assertEqual(search.await_args.args[1], 'r&b dreamy')
                        self.assertEqual(search.await_args.args[2].value, 'audio')
                        await merged.audiomatch.callback(interaction, mood='sad')
                        self.assertEqual(search.await_args.args[1], 'sad')
                        await merged.fontfind.callback(interaction, 'bold serif')
                        self.assertEqual(search.await_args.args[2].value, 'font')
                        await merged.fontfind.callback(interaction, style='y2k', mood=' dreamy ')
                        self.assertEqual(search.await_args.args[1], 'y2k dreamy')
                        search.reset_mock()
                        await merged.fontfind.callback(interaction, style='  ')
                        search.assert_not_awaited()
                    self.assertEqual(len(merged.fontfind.parameters), 4)
                    self.assertTrue(all(not parameter.required for parameter in merged.fontfind.parameters))
                    suggestions = await merged.font_style_autocomplete(interaction, '')
                    self.assertEqual(len(suggestions), 15)
                    suggestions = await merged.font_style_autocomplete(interaction, 'HAND')
                    self.assertEqual([item.value for item in suggestions], ['handwritten'])
                    self.assertEqual(await merged.font_style_autocomplete(interaction, 'custom style'), [])
                asyncio.run(check_search_tools())
                async def check_forum_ping():
                    interaction = MagicMock()
                    interaction.guild_id = 123
                    interaction.guild.id = 123
                    interaction.user.guild_permissions.administrator = True
                    interaction.response.defer = AsyncMock()
                    interaction.response.send_message = AsyncMock()
                    interaction.followup.send = AsyncMock()
                    channel = MagicMock(spec=community.discord.TextChannel)
                    channel.guild.id = 123
                    interaction.channel = MagicMock()  # Invocation channel is not the destination.
                    interaction.client.get_channel.return_value = channel
                    channel.fetch_message = AsyncMock(return_value=MagicMock(
                        content='how do i mask? @everyone',
                        jump_url='https://discord.com/channels/123/456/789',
                    ))
                    posted = MagicMock()
                    posted.create_thread = AsyncMock()
                    channel.send = AsyncMock(return_value=posted)
                    role = MagicMock()
                    role.guild.id = 123
                    role.is_default.return_value = False
                    role.mention = '<@&987>'
                    await community.forumping_command.callback(
                        interaction, role, 'https://discord.com/channels/123/456/789', 'masking help',
                    )
                    channel.send.assert_awaited_once()
                    interaction.client.get_channel.assert_any_call(1562614363440025642)
                    self.assertIn('editing help with <@&987>', channel.send.await_args.args[0])
                    self.assertIn('how do i mask?', channel.send.await_args.args[0])
                    self.assertNotIn('@everyone', channel.send.await_args.args[0])
                    self.assertEqual(channel.send.await_args.kwargs['allowed_mentions'].roles, [role])
                    posted.create_thread.assert_awaited_once()
                    channel.send.reset_mock()
                    interaction.user.guild_permissions.administrator = False
                    await community.forumping_command.callback(interaction, role, 'bad link', 'help')
                    channel.send.assert_not_awaited()
                    interaction.response.send_message.assert_awaited_once()
                asyncio.run(check_forum_ping())
                self.assertIs(merged.client.tree.get_command('starpoints').callback, merged.starpoints.callback)
                self.assertTrue(merged.client.intents.message_content)
                self.assertTrue(merged.client.intents.members)
                self.assertIn(merged.sync_resource_points, merged.client.extra_events['on_ready'])
                async def startup():
                    with patch.object(merged.client.tree, 'sync', new=AsyncMock(return_value=[])):
                        await merged.client.setup_hook()
                        self.assertIsNotNone(merged.client.session)
                        registered_ids = {
                            child.custom_id
                            for view in merged.client.persistent_views
                            for child in view.children
                        }
                        self.assertIn('service_editor_request_button', registered_ids)
                        self.assertIn('free_service_request_button', registered_ids)
                        interaction = MagicMock()
                        interaction.response.send_modal = AsyncMock()
                        for view_type in (community.ServiceEditorView, community.FreeServiceView):
                            view = view_type()
                            await view.children[0].callback(interaction)
                            modal = interaction.response.send_modal.await_args.args[0]
                            self.assertIsInstance(modal, community.ServiceEditorModal)
                            self.assertEqual(len(modal.children), 5)
                        await merged.client.close()
                asyncio.run(startup())


if __name__ == '__main__':
    unittest.main()
