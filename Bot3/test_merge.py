"""Build the merged command tree offline without credentials or Discord access."""
import ast
import asyncio
import importlib.util
import json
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
                scene_results = [{
                        'title': 'Post title',
                        'snippet': 'Instagram caption text',
                        'link': 'https://instagram.com/example',
                        'displayLink': 'instagram.com',
                    }] + [
                    {
                        'title': f'Post {index}',
                        'link': f'https://example.com/{index}',
                        'displayLink': 'example.com',
                    }
                    for index in range(3)
                ]
                scene_view = merged.SceneSearchView(
                    scene_results,
                    'search topic',
                    'free search 1/4 today.',
                )
                results_container = scene_view.children[0]
                result_sections = [
                    item for item in results_container.children
                    if isinstance(item, merged.discord.ui.Section)
                ]
                self.assertEqual(len(result_sections), 3)
                self.assertIn('**instagram caption text**', result_sections[0].children[0].content)
                self.assertIn('⤷ instagram', result_sections[0].children[0].content)
                self.assertEqual(result_sections[0].accessory.url, 'https://instagram.com/example')
                self.assertIn('**post 0**', result_sections[1].children[0].content)
                self.assertEqual(
                    str(results_container.to_component_dict()).count('instagram caption text'),
                    1,
                )
                page_controls = results_container.children[-1].children
                self.assertEqual([button.label for button in page_controls], ['previous', 'next'])
                self.assertTrue(page_controls[0].disabled)
                self.assertFalse(page_controls[1].disabled)
                last_page = merged.SceneSearchView(
                    scene_results,
                    'search topic',
                    'free search 1/4 today.',
                    current_page=2,
                )
                last_page_controls = last_page.children[0].children[-1].children
                self.assertFalse(last_page_controls[0].disabled)
                self.assertTrue(last_page_controls[1].disabled)
                self.assertTrue(scene_view.to_components())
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

    def test_exa_firecrawl_serper_tavily_serp_fallback_chain_and_env_security(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {
                'DISCORD_TOKEN': 'offline-test-secret-token',
                'BOT_OWNER_ID': '123456789',
                'EXA_API_KEYS': 'exa-secret-1',
                'FIRECRAWL_API_KEYS': 'fc-secret-1',
                'SERPER_API_KEYS': 'serper-secret-1',
                'TAVILY_API_KEYS': 'tvly-secret-1',
                'SERPAPI_API_KEYS': 'serpapi-secret-1',
                'GOOGLE_API_KEYS': 'google-key-1',
                'SEARCH_ENGINE_IDS': 'google-cx-1',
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
            spec = importlib.util.spec_from_file_location('merged_bot_chain_test', ROOT / 'Bot3/bot.py')
            merged = importlib.util.module_from_spec(spec)
            with patch.dict(os.environ, env, clear=True), patch.dict(sys.modules, mocks), patch('dotenv.load_dotenv'):
                spec.loader.exec_module(merged)
                self.assertEqual(
                    merged.SEARCH_PROVIDER_ORDER,
                    ['exa', 'firecrawl', 'serper', 'tavily', 'serp', 'google'],
                )

                # Verify secret redaction masks raw keys and api_key query params
                redacted = merged._redact_secrets(
                    "GET https://serpapi.com/search.json?q=test&api_key=serpapi-secret-1 failed with exa-secret-1"
                )
                self.assertNotIn('serpapi-secret-1', redacted)
                self.assertNotIn('exa-secret-1', redacted)
                self.assertIn('[REDACTED]', redacted)

                # Verify _ensure_private_env_permissions tightens 0644 -> 0600
                temp_env_file = Path(directory) / '.env'
                temp_env_file.write_text('DISCORD_TOKEN=test\n', encoding='utf-8')
                os.chmod(temp_env_file, 0o644)
                merged._ensure_private_env_permissions(str(temp_env_file))
                self.assertEqual(os.stat(temp_env_file).st_mode & 0o777, 0o600)

                def make_resp(payload_dict):
                    resp = MagicMock()
                    resp.__enter__ = MagicMock(return_value=resp)
                    resp.__exit__ = MagicMock(return_value=False)
                    resp.read.return_value = json.dumps(payload_dict).encode('utf-8')
                    return resp

                # 1) Exa searches Instagram and YouTube separately without provider fallbacks.
                exa_platform_responses = {
                    'instagram.com': make_resp({
                        'results': [{
                            'title': 'Spider-Man Scenepack',
                            'url': 'https://www.instagram.com/p/abc123/',
                            'highlights': ['hd 1080p'],
                        }]
                    }),
                    'youtube.com': make_resp({
                        'results': [{
                            'title': 'Spider-Man Scenepack',
                            'url': 'https://www.youtube.com/watch?v=abc123',
                            'highlights': ['scenes'],
                        }]
                    }),
                }

                def exa_by_platform(req, timeout=15):
                    payload = json.loads(req.data.decode('utf-8'))
                    return exa_platform_responses[payload['includeDomains'][0]]

                with patch.object(merged.urllib.request, 'urlopen', side_effect=exa_by_platform) as mock_open, \
                     patch.object(merged, 'search_with_google') as mock_google:
                    scp_results = merged.search_resources('spiderman', 'scenepack')
                    self.assertEqual(
                        [item['link'] for item in scp_results],
                        [
                            'https://www.instagram.com/p/abc123/',
                            'https://www.youtube.com/watch?v=abc123',
                        ],
                    )
                    self.assertEqual(mock_open.call_count, 2)
                    mock_google.assert_not_called()

                # 2) Trace exact fallback order on failures:
                # exa fails -> firecrawl fails -> serper fails -> tavily fails -> serp succeeds
                call_order = []
                serp_resp = make_resp({
                    'organic_results': [
                        {'title': 'Audio Hit', 'link': 'https://www.tiktok.com/@user/video/999', 'snippet': 'slowed audio'}
                    ]
                })

                def staged_urlopen(req, timeout=15):
                    url = req.full_url
                    if 'exa.ai' in url:
                        call_order.append('exa')
                        raise TimeoutError('exa down')
                    if 'firecrawl.dev' in url:
                        call_order.append('firecrawl')
                        raise TimeoutError('firecrawl down')
                    if 'serper.dev' in url:
                        call_order.append('serper')
                        raise TimeoutError('serper down')
                    if 'tavily.com' in url:
                        call_order.append('tavily')
                        raise TimeoutError('tavily down')
                    if 'serpapi.com' in url:
                        call_order.append('serp')
                        return serp_resp
                    raise AssertionError(f'Unexpected URL: {url}')

                with patch.object(merged.urllib.request, 'urlopen', side_effect=staged_urlopen), \
                     patch.object(merged, 'search_with_google') as mock_google:
                    audio_results = merged.search_resources('sad', 'audio')
                    self.assertEqual(call_order, ['exa', 'firecrawl', 'serper', 'tavily', 'serp'])
                    self.assertEqual(len(audio_results), 1)
                    self.assertEqual(audio_results[0]['link'], 'https://www.tiktok.com/@user/video/999')
                    mock_google.assert_not_called()

                # 3) Firecrawl & Tavily payload/response normalization + scenepack keyword filter check
                fc_resp = make_resp({
                    'data': {
                        'web': [
                            {'url': 'https://youtu.be/fc123', 'title': 'Batman Scenepack', 'description': 'from firecrawl'},
                            {'url': 'https://youtu.be/fc999', 'title': 'Batman Trailer', 'description': 'no keyword here'},
                            {'url': 'https://youtu.be/fc888', 'title': 'Batman Clips', 'description': '4k scenes ready'},
                        ]
                    }
                })
                with patch.object(merged.urllib.request, 'urlopen', return_value=fc_resp) as mock_open:
                    fc_results = merged.search_with_firecrawl('batman', 'scenepack')
                    self.assertEqual([item['link'] for item in fc_results], ['https://youtu.be/fc123', 'https://youtu.be/fc888'])
                    self.assertEqual(fc_results[0]['snippet'], 'from firecrawl')
                    self.assertEqual(mock_open.call_args.args[0].headers.get('Authorization'), 'Bearer fc-secret-1')

                # 4) Verify filter_scenepack_results & Google provider also require 'scenepack' or 'scenes'
                google_items = [
                    {'title': 'Valid Scenepack', 'link': 'https://www.instagram.com/p/g123/', 'snippet': 'hd'},
                    {'title': 'Best Scenes', 'link': 'https://www.youtube.com/watch?v=g456', 'snippet': 'clean'},
                    {'title': 'Just a Movie Edit', 'link': 'https://youtu.be/nokw', 'snippet': 'no keyword'},
                    {'title': 'Bad Partial Scenepacking', 'link': 'https://youtu.be/part', 'snippet': 'nope'},
                ]
                fake_cse = MagicMock()
                fake_cse.list.return_value.execute.return_value = {'items': google_items}
                fake_service = MagicMock()
                fake_service.cse.return_value = fake_cse
                with patch.object(merged, 'build', return_value=fake_service):
                    google_scp = merged.search_with_google('batman', 'scenepack')
                    self.assertEqual(
                        [item['link'] for item in google_scp],
                        ['https://www.instagram.com/p/g123/', 'https://www.youtube.com/watch?v=g456'],
                    )

                platform_queries = []
                platform_results = {
                    'site:instagram.com': [{
                        'title': 'Batman Scenepack',
                        'link': 'https://www.instagram.com/p/ig123/',
                        'snippet': 'scenes',
                    }],
                    'site:youtube.com': [{
                        'title': 'Batman Scenepack',
                        'link': 'https://www.youtube.com/watch?v=yt123',
                        'snippet': 'scenes',
                    }],
                }

                def search_by_platform(query, resource_type):
                    platform_queries.append(query)
                    for site, results in platform_results.items():
                        if site in query:
                            return results
                    return []

                with patch.object(merged, 'SEARCH_PROVIDER_ORDER', ['exa']), \
                     patch.object(merged, 'search_with_exa', side_effect=search_by_platform):
                    both_platforms = merged.search_resources('batman', 'scenepack')
                self.assertEqual(
                    [item['link'] for item in both_platforms],
                    [
                        'https://www.instagram.com/p/ig123/',
                        'https://www.youtube.com/watch?v=yt123',
                    ],
                )
                self.assertIn('site:instagram.com', platform_queries[0])
                self.assertIn('site:youtube.com OR site:youtu.be', platform_queries[1])

                tv_resp = make_resp({
                    'results': [{'url': 'https://www.dafont.com/bubblegum.font', 'title': 'Bubblegum', 'content': 'nice font'}]
                })
                with patch.object(merged.urllib.request, 'urlopen', return_value=tv_resp) as mock_open:
                    tv_results = merged.search_with_tavily('bubble', 'font')
                    self.assertEqual(tv_results[0]['link'], 'https://www.dafont.com/bubblegum.font')
                    self.assertEqual(tv_results[0]['snippet'], 'nice font')
                    body = json.loads(mock_open.call_args.args[0].data.decode('utf-8'))
                    self.assertEqual(body['api_key'], 'tvly-secret-1')

                async def cleanup():
                    await merged.client.close()
                asyncio.run(cleanup())


if __name__ == '__main__':
    unittest.main()
