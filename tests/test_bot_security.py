"""Security regressions without loading bot credentials or connecting to Discord."""

import ast
import asyncio
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands

from Bot1 import database
from bot_access import is_trusted_guild

ROOT = Path(__file__).resolve().parents[1]


def load_function(filename, name, namespace, class_name=None):
    """Execute the real handler in isolation from module startup and bot.run."""
    nodes = ast.parse((ROOT / filename).read_text()).body
    if class_name:
        nodes = next(node for node in nodes if isinstance(node, ast.ClassDef) and node.name == class_name).body
    node = next(node for node in nodes if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name)
    node.decorator_list = []
    module = ast.Module(
        body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), node],
        type_ignores=[],
    )
    exec(compile(ast.fix_missing_locations(module), filename, "exec"), namespace)
    return namespace[name]


class PersistentLimitsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path_patch = patch.object(database, "DATABASE_PATH", str(Path(self.directory.name) / "test.db"))
        self.path_patch.start()
        database.setup_database()

    def tearDown(self):
        self.path_patch.stop()
        self.directory.cleanup()

    def test_concurrent_ticket_reservations_and_restart(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: database.reserve_ticket_creation(1, 2), range(8)))
        self.assertEqual(results.count(None), 1)
        database.setup_database()  # restarting/migrating must preserve the reservation
        self.assertIsNotNone(database.reserve_ticket_creation(1, 2))

    def test_starmail_concurrency_persistence_and_separate_reply_budget(self):
        with patch.object(database.time, 'time', return_value=1000):
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(lambda _: database.reserve_starmail_action('submit', 1), range(8)))
            self.assertEqual(results.count(None), 1)
            database.setup_database()
            self.assertIsNotNone(database.reserve_starmail_action('submit', 1))
            self.assertIsNone(database.reserve_starmail_action('dm', 1))
            self.assertIsNotNone(database.reserve_starmail_action('dm', 1))
        with patch.object(database.time, 'time', return_value=1010):
            self.assertIsNone(database.reserve_starmail_action('dm', 1))
            self.assertIsNotNone(database.reserve_starmail_action('submit', 1))
        with patch.object(database.time, 'time', return_value=1300):
            self.assertIsNone(database.reserve_starmail_action('submit', 1))

    def test_starmail_global_caps_and_expiry(self):
        with patch.object(database.time, 'time', return_value=1000):
            for action, limit in (('submit', 10), ('dm', 30)):
                with ThreadPoolExecutor(max_workers=8) as pool:
                    results = list(pool.map(lambda uid: database.reserve_starmail_action(action, uid), range(limit + 5)))
                self.assertEqual(results.count(None), limit)
        with patch.object(database.time, 'time', return_value=1060):
            self.assertIsNone(database.reserve_starmail_action('submit', 100))
            self.assertIsNone(database.reserve_starmail_action('dm', 100))
        with patch.object(database.time, 'time', return_value=1400):
            self.assertIsNone(database.reserve_starmail_action('submit', 100))
            conn = database.get_db_connection()
            try:
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM starmail_limits').fetchone()[0], 1)
            finally:
                conn.close()

    def test_ticket_guild_burst_cap_and_cooldown_expiry(self):
        with patch.object(database.time, "time", return_value=1000):
            for user_id in range(10):
                self.assertIsNone(database.reserve_ticket_creation(1, user_id))
            self.assertIsNotNone(database.reserve_ticket_creation(1, 11))
            self.assertIsNone(database.reserve_ticket_creation(2, 11))
        with patch.object(database.time, "time", return_value=1601):
            self.assertIsNone(database.reserve_ticket_creation(1, 0))

    def test_ping_budget_and_channel_cooldown_persist(self):
        with patch.object(database.time, "time", return_value=1000):
            self.assertTrue(database.claim_moots_ping(1, 2, 3))
            self.assertFalse(database.claim_moots_ping(1, 4, 3))
        database.setup_database()
        with patch.object(database.time, "time", return_value=1061):
            self.assertFalse(database.claim_moots_ping(1, 2, 3))
            self.assertTrue(database.claim_moots_ping(1, 2, 3, repeat=True))
        with patch.object(database.time, "time", return_value=1122):
            self.assertTrue(database.claim_moots_ping(1, 2, 3, repeat=True))
        with patch.object(database.time, "time", return_value=1183):
            self.assertFalse(database.claim_moots_ping(1, 2, 3, repeat=True))


class StarmailAdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_dm_denial_stops_before_history_or_response(self):
        namespace = {
            '_claim_starmail_action': AsyncMock(return_value='cooldown'),
            '_find_open_starmail_case': AsyncMock(),
        }
        forward = load_function('Bot1/main.py', '_forward_starmail_dm', namespace)
        message = SimpleNamespace(author=SimpleNamespace(id=1), channel=SimpleNamespace(send=AsyncMock()))
        await forward(message)
        namespace['_find_open_starmail_case'].assert_not_awaited()
        message.channel.send.assert_not_awaited()

    async def test_submission_denial_stops_before_staff_channel_lookup(self):
        client = SimpleNamespace(get_channel=MagicMock())
        namespace = {'_claim_starmail_action': AsyncMock(return_value='cooldown'), 'bot': client}
        submit = load_function('Bot1/main.py', 'on_submit', namespace, 'StarMailModal')
        interaction = SimpleNamespace(
            user=SimpleNamespace(id=1),
            response=SimpleNamespace(defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        await submit(None, interaction)
        interaction.followup.send.assert_awaited_once_with('cooldown', ephemeral=True)
        client.get_channel.assert_not_called()

    async def test_admission_storage_failure_denies_and_busy_does_not_queue(self):
        lock = asyncio.Lock()
        storage = SimpleNamespace(reserve_starmail_action=MagicMock(side_effect=OSError('unavailable')))
        namespace = {'STARMAIL_ADMISSION_LOCK': lock, 'asyncio': asyncio, 'database': storage, 'logging': MagicMock()}
        claim = load_function('Bot1/main.py', '_claim_starmail_action', namespace)
        self.assertIn('unavailable', await claim('submit', 1))
        storage.reserve_starmail_action.reset_mock()
        async with lock:
            self.assertIn('busy', await claim('submit', 1))
        storage.reserve_starmail_action.assert_not_called()


class AccessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env_patch = patch.dict(os.environ, {"TRUSTED_GUILD_IDS": "1", "DISCORD_GUILD_ID": "", "GUILD_ID": ""})
        self.env_patch.start()
        self.client = SimpleNamespace(get_channel=lambda _: SimpleNamespace(guild=SimpleNamespace(id=1)))
        self.owner_config = SimpleNamespace(bot_owner_id=5, ROLE_MAPPINGS={}, has_permission=lambda uid, roles, perm: uid == 5)

    def tearDown(self):
        self.env_patch.stop()

    def interaction(self, guild_id=1, admin=False, user_id=9):
        guild = SimpleNamespace(id=guild_id, me=object(), owner_id=5)
        user = SimpleNamespace(id=user_id, guild=guild, roles=[], guild_permissions=SimpleNamespace(administrator=admin))
        return SimpleNamespace(
            guild=guild, user=user, client=self.client,
            response=SimpleNamespace(send_message=AsyncMock()),
        )

    def test_explicit_trust_anchor_fallback_and_invalid_config(self):
        self.assertTrue(is_trusted_guild(SimpleNamespace(id=1), self.client))
        self.assertFalse(is_trusted_guild(SimpleNamespace(id=2), self.client))
        with patch.dict(os.environ, {"TRUSTED_GUILD_IDS": ""}):
            self.assertTrue(is_trusted_guild(SimpleNamespace(id=1), self.client, (123,)))
            self.assertFalse(is_trusted_guild(SimpleNamespace(id=2), self.client, (123,)))
            self.assertFalse(is_trusted_guild(SimpleNamespace(id=1), self.client, ()))
        with patch.dict(os.environ, {"TRUSTED_GUILD_IDS": "invalid"}):
            self.assertFalse(is_trusted_guild(SimpleNamespace(id=1), self.client, (123,)))

    async def test_bot1_modmail_destination_owner_and_home_server_only(self):
        namespace = {"discord": discord, "os": os, "bot": self.client, "TICKET_CATEGORY_ID": 123,
                     "security_config": self.owner_config, "is_trusted_guild": is_trusted_guild}
        for name in ("is_bot_owner", "has_bot_admin_access", "set_modmail_channel"):
            load_function("Bot1/main.py", name, namespace)
        outsider = self.interaction(guild_id=2, admin=True)
        self.assertFalse(namespace["has_bot_admin_access"](outsider.user))
        home_admin = self.interaction(admin=True)
        self.assertTrue(namespace["has_bot_admin_access"](home_admin.user))
        channel = SimpleNamespace(id=123, guild=SimpleNamespace(id=1), mention="<#123>",
                                  permissions_for=lambda _: SimpleNamespace(send_messages=True, embed_links=True))
        with patch.dict(os.environ, {"MODMAIL_CHANNEL_ID": "456"}):
            await namespace["set_modmail_channel"](outsider, channel)
            await namespace["set_modmail_channel"](home_admin, channel)
            await namespace["set_modmail_channel"](self.interaction(guild_id=2, user_id=5), channel)
            self.assertEqual(os.environ["MODMAIL_CHANNEL_ID"], "456")
            await namespace["set_modmail_channel"](self.interaction(user_id=5), channel)
            self.assertEqual(os.environ["MODMAIL_CHANNEL_ID"], "123")

    async def test_bot2_posting_checks_and_work_ad_controls(self):
        namespace = {"is_trusted_guild": is_trusted_guild, "security_config": self.owner_config,
                     "REQUEST_MONITOR_FORUM_ID": 123, "PRESET_MODERATOR_ROLE_ID": 88}
        for name in ("check_bot_owner_permission", "check_star_admin_permission", "check_moderator_permission", "trusted_admin_app_check"):
            load_function("Bot2/star.py", name, namespace)
        check = load_function("Bot2/star.py", "interaction_check", namespace, "WorkAdApprovalView")
        for caller in (self.interaction(), self.interaction(guild_id=2, admin=True)):
            self.assertFalse(await check(None, caller))
            self.assertFalse(await namespace["trusted_admin_app_check"](caller))
        self.assertTrue(await check(None, self.interaction(admin=True)))
        self.assertTrue(await namespace["trusted_admin_app_check"](self.interaction(admin=True)))

        # Verify the actual registered command checks, including Discord overrides.
        tree = ast.parse((ROOT / "Bot2/star.py").read_text())
        for name in ("post_resource_req", "post_sticky", "post_apply_message", "post_supernova_info", "post_work_ad_button"):
            node = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == name)
            node.decorator_list = [decorator for decorator in node.decorator_list
                                   if isinstance(decorator, ast.Call) and ast.unparse(decorator.func) == "app_commands.check"]
            command_namespace = dict(namespace, app_commands=app_commands, Interaction=discord.Interaction)
            exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), "Bot2/star.py", "exec"), command_namespace)
            command = app_commands.Command(name=name, description="test", callback=command_namespace[name])
            self.assertEqual(len(command.checks), 1)
            self.assertFalse(await command.checks[0](self.interaction()))
            self.assertFalse(await command.checks[0](self.interaction(guild_id=2, admin=True)))
            self.assertTrue(await command.checks[0](self.interaction(admin=True)))

    async def test_bot3_unauthorized_access_does_not_change_allowlist(self):
        save = MagicMock()
        namespace = {"BOT_OWNER_ID": 5, "discord": discord, "is_trusted_guild": is_trusted_guild,
                     "UPSCALE_ACCESS": set(), "save_upscale_access": save}
        load_function("Bot3/bot.py", "is_star_admin", namespace)
        handler = load_function("Bot3/bot.py", "upscale_access", namespace)
        user = SimpleNamespace(id=7, bot=False, mention="<@7>")
        await handler(self.interaction(guild_id=2, admin=True), user)
        await handler(self.interaction(), user)
        self.assertEqual(namespace["UPSCALE_ACCESS"], set())
        save.assert_not_called()
        await handler(self.interaction(admin=True), user)
        self.assertEqual(namespace["UPSCALE_ACCESS"], {"7"})
        save.assert_called_once()

    async def test_bot1_concurrent_forms_and_existing_hold_ticket(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", str(Path(directory) / "test.db"),
        ):
            database.setup_database()
            database.add_ticket_type("support", "test")
            ticket_type_id = database.get_all_ticket_types()[0]['id']
            category = MagicMock(spec=discord.CategoryChannel)
            category.channels = []
            guild = MagicMock()
            guild.id = 1
            guild.me.guild_permissions.manage_channels = True
            guild.text_channels = []
            channels = {}
            guild.get_channel.side_effect = lambda cid: category if cid == 10 else channels.get(cid)
            guild.get_role.return_value = None

            async def create_channel(**kwargs):
                await asyncio.sleep(0)
                channel = MagicMock()
                channel.id = 100 + len(channels)
                channel.mention = f"<#{channel.id}>"
                channel.send = AsyncMock()
                channels[channel.id] = channel
                return channel

            guild.create_text_channel = AsyncMock(side_effect=create_channel)
            user = MagicMock()
            user.id = 9
            user.mention = "<@9>"
            namespace = {
                "discord": discord, "database": database, "bot": SimpleNamespace(user=SimpleNamespace(id=5)),
                "TICKET_CATEGORY_ID": 10, "TICKET_ACCESS_ROLE_ID": 20,
                "TICKET_CREATION_LOCK": asyncio.Lock(), "sanitize_text": lambda s: s,
                "_ticket_type_slug": lambda s: s, "_truncate_discord_text": lambda s, *args: s,
                "TicketManagementView": lambda _: discord.ui.View(timeout=None),
            }
            handler = load_function("Bot1/main.py", "on_submit", namespace, "TicketCreationModal")
            create = load_function("Bot1/main.py", "_create_ticket", namespace, "TicketCreationModal")
            modal = SimpleNamespace(ticket_type_id=ticket_type_id, title_input=SimpleNamespace(value="test"),
                                    description=SimpleNamespace(value="test"))
            modal._create_ticket = lambda interaction: create(modal, interaction)
            interaction = SimpleNamespace(guild=guild, user=user, response=SimpleNamespace(defer=AsyncMock()),
                                          followup=SimpleNamespace(send=AsyncMock()))
            await asyncio.gather(handler(modal, interaction), handler(modal, interaction))
            self.assertEqual(guild.create_text_channel.await_count, 1)
            ticket = database.get_all_tickets()[0]
            database.update_ticket_status(ticket['ticket_id'], 'hold')
            with patch.object(database.time, "time", return_value=database.time.time() + 601):
                await handler(modal, interaction)
            self.assertEqual(guild.create_text_channel.await_count, 1)


if __name__ == "__main__":
    unittest.main()
