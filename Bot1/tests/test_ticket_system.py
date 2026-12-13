import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord import app_commands

import database
import ticket_utils


class TicketDatabaseAndUtilsTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db_path = database.DATABASE_PATH
        database.DATABASE_PATH = os.path.join(self.tmpdir.name, "test_bot.db")
        database.setup_database()

    def tearDown(self):
        database.DATABASE_PATH = self.orig_db_path
        self.tmpdir.cleanup()

    def test_ticket_panel_config_defaults_save_and_reset(self):
        cfg = database.get_ticket_panel_config()
        self.assertEqual(cfg["title"], "starbound support tickets")
        self.assertEqual(cfg["accent_color"], "#2b2d31")
        self.assertEqual(cfg["show_categories"], 1)

        updated = database.save_ticket_panel_config(
            title="custom tickets",
            description="pick a category below",
            accent_color="#7c3aed",
            image_url=None,
            footer="staff reply asap",
            dropdown_placeholder="choose an option",
            show_categories=0,
            channel_id=1001,
            message_id=2002,
        )
        self.assertEqual(updated["title"], "custom tickets")
        self.assertEqual(updated["accent_color"], "#7c3aed")
        self.assertIsNone(updated["image_url"])
        self.assertEqual(updated["footer"], "staff reply asap")
        self.assertEqual(updated["show_categories"], 0)
        self.assertEqual(updated["channel_id"], 1001)
        self.assertEqual(updated["message_id"], 2002)

        reset = database.reset_ticket_panel_config()
        self.assertEqual(reset["title"], database.DEFAULT_TICKET_PANEL_CONFIG["title"])
        self.assertEqual(reset["channel_id"], 1001)
        self.assertEqual(reset["message_id"], 2002)

    def test_ticket_type_update_and_channel_lookup(self):
        tt_id = database.add_ticket_type("support", description="general help", emoji="🎫")
        self.assertIsNotNone(tt_id)
        self.assertTrue(
            database.update_ticket_type(
                tt_id,
                name="general support",
                description="questions & help",
                emoji="✨",
                ping_role_id=999,
            )
        )
        tt = database.get_ticket_type(tt_id)
        self.assertEqual(tt["name"], "general support")
        self.assertEqual(tt["description"], "questions & help")
        self.assertEqual(tt["emoji"], "✨")
        self.assertEqual(tt["ping_role_id"], 999)

        database.create_ticket("TICKET-ABC123", 42, tt_id, channel_id=5555, title="need help", description="details")
        found = database.get_ticket_by_channel(5555)
        self.assertIsNotNone(found)
        self.assertEqual(found["ticket_id"], "TICKET-ABC123")

    def test_panel_text_and_validation_helpers(self):
        self.assertEqual(ticket_utils.parse_hex_color("#2B2D31"), 0x2B2D31)
        self.assertEqual(ticket_utils.parse_hex_color("abcdef"), 0xABCDEF)
        self.assertIsNone(ticket_utils.parse_hex_color("zzzzzz"))
        self.assertEqual(ticket_utils.format_hex_color("123456"), "#123456")
        self.assertIsNone(ticket_utils.normalize_image_url("   "))
        self.assertEqual(
            ticket_utils.normalize_image_url("https://example.com/banner.png"),
            "https://example.com/banner.png",
        )
        with self.assertRaises(ValueError):
            ticket_utils.normalize_image_url("ftp://example.com/banner.png")

        text = ticket_utils.build_ticket_panel_text(
            {
                "title": "support",
                "description": "open a ticket",
                "footer": "no spam",
                "show_categories": 1,
            },
            [
                {"name": "help", "emoji": "🎫", "description": "ask a question"},
                {"name": "report", "emoji": None, "description": None},
            ],
        )
        self.assertIn("## support", text)
        self.assertIn("**available ticket options**", text)
        self.assertIn("🎫 **help** — ask a question", text)
        self.assertIn("• **report**", text)
        self.assertIn("-# no spam", text)

        hidden_list = ticket_utils.build_ticket_panel_text(
            {"title": "support", "description": "open a ticket", "show_categories": 0},
            [{"name": "help", "emoji": "🎫", "description": "ask a question"}],
        )
        self.assertNotIn("available ticket options", hidden_list)


class TicketTranscriptAndComponentsTests(unittest.IsolatedAsyncioTestCase):
    async def test_build_transcript_includes_components_v2_and_splits(self):
        nested = [
            SimpleNamespace(
                children=[
                    SimpleNamespace(content="container welcome text", children=[]),
                    SimpleNamespace(
                        children=[SimpleNamespace(custom_id="bot1_close_ticket", children=[])]
                    ),
                ]
            )
        ]
        self.assertEqual(ticket_utils.extract_component_custom_ids(nested), {"bot1_close_ticket"})
        self.assertEqual(ticket_utils.extract_components_v2_text(nested), ["container welcome text"])

        msg1 = SimpleNamespace(
            created_at=datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc),
            author=SimpleNamespace(__str__=lambda s: "alice#0", id=101),
            content="hello, i need help",
            attachments=[],
            embeds=[],
            components=[],
        )
        msg2 = SimpleNamespace(
            created_at=datetime(2026, 12, 6, 12, 1, 0, tzinfo=timezone.utc),
            author=SimpleNamespace(__str__=lambda s: "bot#0", id=202),
            content="",
            attachments=[SimpleNamespace(filename="proof.png", url="https://example.com/proof.png")],
            embeds=[SimpleNamespace(title="notice", description="ticket paused", fields=[])],
            components=nested,
        )

        class FakeChannel:
            id = 777
            name = "general-support-1"

            async def history(self, limit=None, oldest_first=True):
                for m in (msg1, msg2):
                    yield m

        ticket = {
            "ticket_id": "TICKET-XYZ999",
            "title": "billing issue",
            "status": "hold",
            "user_id": 101,
            "created_at": "2026-12-06 12:00:00",
        }
        parts = await ticket_utils.build_ticket_transcript_parts(
            FakeChannel(),
            ticket,
            ticket_type_name="general support",
            exported_by="owner (1)",
        )
        self.assertEqual(len(parts), 1)
        body = parts[0].decode("utf-8")
        self.assertIn("ticket id: TICKET-XYZ999", body)
        self.assertIn("category: general support", body)
        self.assertIn("status: hold", body)
        self.assertIn("exported by: owner (1)", body)
        self.assertIn("hello, i need help", body)
        self.assertIn("proof.png", body)
        self.assertIn("container welcome text", body)


class TicketMainCommandsAndContainerTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.env_patch = patch.dict(
            os.environ,
            {
                "DATA_DIR": cls.tmpdir.name,
                "DISCORD_TOKEN": "dummy_token_for_tests",
                "BOT_OWNER_ID": "999000111",
                "WELCOME_CHANNEL_ID": "111",
                "VERIFIED_ROLE_IDS": "222",
                "BOUND_CHANNEL_ID": "333",
                "FORUM_CHANNEL_ID": "444",
                "PARTNERSHIP_CHANNEL_ID": "555",
                "BOUND_CHANNEL_ALLOWED_COMMANDS": "ping",
            },
        )
        cls.env_patch.start()
        cls.orig_db_path = database.DATABASE_PATH
        database.DATABASE_PATH = os.path.join(cls.tmpdir.name, "main_test.db")
        database.setup_database()
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        if repo_root not in sys.path:
            sys.path.append(repo_root)
        import error_logger
        cls.error_logger_patch = patch.object(error_logger, "setup")
        cls.error_logger_patch.start()
        import main as bot1_main
        cls.main = bot1_main

    @classmethod
    def tearDownClass(cls):
        database.DATABASE_PATH = cls.orig_db_path
        cls.error_logger_patch.stop()
        cls.env_patch.stop()
        cls.tmpdir.cleanup()

    def setUp(self):
        database.DATABASE_PATH = os.path.join(self.tmpdir.name, "main_test.db")
        database.setup_database()

    def _make_interaction(self, user_id, channel=None, guild=None):
        response = SimpleNamespace(
            send_message=AsyncMock(),
            send_modal=AsyncMock(),
            defer=AsyncMock(),
            edit_message=AsyncMock(),
            is_done=lambda: False,
        )
        followup = SimpleNamespace(send=AsyncMock())
        return SimpleNamespace(
            user=SimpleNamespace(id=user_id, mention=f"<@{user_id}>", __str__=lambda s: f"user{user_id}"),
            channel=channel,
            guild=guild,
            response=response,
            followup=followup,
            edit_original_response=AsyncMock(),
        )

    def test_ticket_panel_view_builds_container_with_all_options(self):
        database.add_ticket_type("general support", description="get help", emoji="🎫")
        database.add_ticket_type("partnerships", description="partner with us", emoji="🤝")
        database.save_ticket_panel_config(
            title="help desk",
            description="pick an option",
            accent_color="#5865f2",
            footer="owner only close",
            dropdown_placeholder="choose ticket category",
        )
        panel = self.main.TicketPanelView()
        self.assertTrue(panel.is_persistent())
        payload = panel.to_components()
        self.assertEqual(len(payload), 1)
        container = payload[0]
        self.assertEqual(container["type"], 17)
        self.assertEqual(container["accent_color"], 0x5865F2)
        component_types = [c["type"] for c in container["components"]]
        self.assertIn(10, component_types)  # TextDisplay
        self.assertIn(14, component_types)  # Separator
        self.assertIn(1, component_types)   # ActionRow with Select
        action_row = next(c for c in container["components"] if c["type"] == 1)
        select_data = action_row["components"][0]
        self.assertEqual(select_data["custom_id"], "bot1_ticket_type_select")
        self.assertEqual(select_data["placeholder"], "choose ticket category")
        labels = [opt["label"] for opt in select_data["options"]]
        self.assertIn("general support", labels)
        self.assertIn("partnerships", labels)

    async def test_owner_only_commands_reject_non_owner(self):
        non_owner = self._make_interaction(12345)
        await self.main.ticket_close.callback(non_owner)
        self.assertIn("only the bot owner", non_owner.response.send_message.await_args.args[0])

        non_owner2 = self._make_interaction(12345)
        await self.main.close_ticket.callback(non_owner2)
        self.assertIn("only the bot owner", non_owner2.response.send_message.await_args.args[0])

        non_owner3 = self._make_interaction(12345)
        await self.main.ticket_pause.callback(non_owner3)
        self.assertIn("only the bot owner", non_owner3.response.send_message.await_args.args[0])

        non_owner4 = self._make_interaction(12345)
        await self.main.ticket_transcript.callback(non_owner4)
        self.assertIn("only the bot owner", non_owner4.response.send_message.await_args.args[0])

        non_owner5 = self._make_interaction(12345)
        await self.main.edit_ticket_panel.callback(non_owner5)
        self.assertIn("only the bot owner", non_owner5.response.send_message.await_args.args[0])

    def _isolate_staff_config(self):
        """Point STAFF_CONFIG_PATH at a temp copy so tests never touch the real file."""
        return patch.object(
            self.main,
            "STAFF_CONFIG_PATH",
            os.path.join(self.tmpdir.name, "staff_app_config.json"),
        )

    GUIDE_COMMANDS = (
        "create_guide",
        "add_guide_button",
        "add_guide_dropdown",
        "configure_component",
        "post_guide",
        "list_guides",
        "delete_guide",
        "view_guide_components",
        "remove_guide_component",
    )

    def _make_guide_interaction(self, user_id, **kwargs):
        inter = self._make_interaction(user_id, **kwargs)
        inter.command = SimpleNamespace(name="guide-command")
        return inter

    def _run_guide_checks(self, command, interaction):
        """Run a command's registered app checks; return True if all pass."""
        for check in command.checks:
            if not check(interaction):
                return False
        return True

    async def test_guide_commands_require_owner_not_admin(self):
        """Guide commands must reject server admins; only the owner passes."""
        admin_guild = SimpleNamespace(id=1)
        admin_user = SimpleNamespace(
            id=555,
            guild=admin_guild,
            guild_permissions=SimpleNamespace(administrator=True),
            roles=[SimpleNamespace(id=self.main.security_config.ROLE_MAPPINGS["ADMIN"])],
            __str__=lambda s: "admin",
        )
        admin_inter = self._make_guide_interaction(555, guild=admin_guild)
        admin_inter.user = admin_user

        owner_inter = self._make_guide_interaction(999000111)

        for name in self.GUIDE_COMMANDS:
            with self.subTest(command=name):
                command = getattr(self.main, name)
                self.assertEqual(
                    [getattr(c, "__name__", str(c)) for c in command.checks],
                    ["bot_owner_app_check"],
                    f"{name} must use the owner-only check",
                )
                self.assertFalse(
                    self._run_guide_checks(command, admin_inter),
                    f"{name} must reject a server administrator",
                )
                self.assertTrue(
                    self._run_guide_checks(command, owner_inter),
                    f"{name} must allow the bot owner",
                )

    async def test_guide_modals_reject_non_owner(self):
        """Guide modals bypass app checks, so each must self-guard on submit."""
        for modal in (
            self.main.ServerGuideEmbedModal(),
            self.main.ComponentResponseModal(component_id=1),
        ):
            with self.subTest(modal=type(modal).__name__):
                non_owner = self._make_interaction(12345)
                await modal.on_submit(non_owner)
                self.assertIn(
                    "only the bot owner",
                    non_owner.response.send_message.await_args.args[0],
                )

    async def test_owner_only_modals_reject_non_owner(self):
        """Modal submissions bypass a View's interaction_check, so each must self-guard."""
        with self._isolate_staff_config():
            for modal_cls in (
                self.main.TicketPanelContentModal,
                self.main.TicketPanelDropdownModal,
                self.main.StaffEmbedEditorModal,
                self.main.StaffOverviewAndFormModal,
                self.main.PositionQuestionsEditorModal,
                self.main.AddStaffPositionModal,
                self.main.EditStaffPositionDetailsModal,
            ):
                with self.subTest(modal=modal_cls.__name__):
                    # "moderator" is a seeded default position in the staff config.
                    args = ("moderator",) if modal_cls.__name__ in {
                        "PositionQuestionsEditorModal",
                        "EditStaffPositionDetailsModal",
                    } else ()
                    modal = modal_cls(*args)
                    non_owner = self._make_interaction(12345)
                    await modal.on_submit(non_owner)
                    self.assertIn(
                        "only the bot owner",
                        non_owner.response.send_message.await_args.args[0],
                    )
                    # The guard must reject before any state is written.
                    non_owner.response.defer.assert_not_awaited()
                    non_owner.response.edit_message.assert_not_awaited()

    async def test_owner_only_modals_still_accept_owner(self):
        """The owner must keep working: the guard rejects only non-owners."""
        with self._isolate_staff_config():
            modal = self.main.AddStaffPositionModal()
            owner = self._make_interaction(999000111)
            # TextInput.value is read-only; submissions populate the private attribute.
            for field, value in (
                (modal.pos_name, "activity monitor"),
                (modal.pos_description, "keep chat active"),
                (modal.pos_questions, "discord username?\nwhy do you want this role?"),
                (modal.pos_emoji, "⭐"),
                (modal.pos_color, "#5865f2"),
            ):
                field._value = value

            with patch.object(self.main, "refresh_live_staff_panel", new=AsyncMock(return_value=(True, "ok"))):
                await modal.on_submit(owner)

            # With no editor/manager view attached the modal replies via send_message.
            note = owner.response.send_message.await_args.args[0]
            self.assertIn("added position **activity monitor**", note)
            self.assertNotIn("only the bot owner", note)
            names = [p["name"] for p in self.main.load_staff_config().get("positions", [])]
            self.assertIn("activity monitor", names)

    async def test_owner_pause_close_reopen_and_transcript_flow(self):
        tt_id = database.add_ticket_type("support")
        database.create_ticket("TICKET-OWN1", 500, tt_id, channel_id=8888, title="issue", description="desc")

        ticket_owner_member = SimpleNamespace(id=500, mention="<@500>")
        transcript_channel = MagicMock(spec=discord.TextChannel)
        transcript_channel.id = self.main.TICKET_TRANSCRIPT_CHANNEL_ID
        transcript_channel.send = AsyncMock()

        guild = SimpleNamespace(
            get_member=lambda uid: ticket_owner_member if uid == 500 else None,
            get_channel=lambda cid: transcript_channel if cid == self.main.TICKET_TRANSCRIPT_CHANNEL_ID else None,
        )

        channel = MagicMock(spec=discord.TextChannel)
        channel.id = 8888
        channel.name = "support-1"
        channel.guild = guild
        channel.set_permissions = AsyncMock()
        channel.edit = AsyncMock(side_effect=lambda **kw: setattr(channel, "name", kw.get("name", channel.name)))
        channel.send = AsyncMock()

        msg = SimpleNamespace(
            created_at=datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc),
            author=SimpleNamespace(__str__=lambda s: "user#0", id=500),
            content="transcript line 1",
            attachments=[],
            embeds=[],
            components=[],
        )

        async def fake_history(**kwargs):
            yield msg

        channel.history = fake_history

        owner_id = 999000111
        # Pause
        pause_inter = self._make_interaction(owner_id, channel=channel, guild=guild)
        await self.main.ticket_pause.callback(pause_inter, reason="waiting on client")
        self.assertEqual(channel.name, "on-hold-support-1")
        self.assertEqual(database.get_ticket("TICKET-OWN1")["status"], "hold")

        # Reopen
        reopen_inter = self._make_interaction(owner_id, channel=channel, guild=guild)
        await self.main.ticket_reopen.callback(reopen_inter)
        self.assertEqual(channel.name, "support-1")
        self.assertEqual(database.get_ticket("TICKET-OWN1")["status"], "open")

        # Export transcript
        tx_inter = self._make_interaction(owner_id, channel=channel, guild=guild)
        await self.main.ticket_transcript.callback(tx_inter, destination="both")
        transcript_channel.send.assert_awaited_once()
        tx_inter.followup.send.assert_awaited_once()
        self.assertEqual(len(tx_inter.followup.send.await_args.kwargs["files"]), 1)

        # Close (keep channel)
        close_inter = self._make_interaction(owner_id, channel=channel, guild=guild)
        await self.main.ticket_close.callback(close_inter, reason="resolved", delete_channel=False)
        self.assertEqual(channel.name, "closed-support-1")
        self.assertEqual(database.get_ticket("TICKET-OWN1")["status"], "closed")

        # Close and delete channel (exports transcript first)
        channel.delete = AsyncMock()
        transcript_channel.send.reset_mock()
        delete_inter = self._make_interaction(owner_id, channel=channel, guild=guild)
        await self.main.ticket_close.callback(delete_inter, reason="done", delete_channel=True)
        transcript_channel.send.assert_awaited_once()
        channel.delete.assert_awaited_once()
        self.assertIsNone(database.get_ticket("TICKET-OWN1"))

    async def test_container_edit_modal_saves_and_refreshes_live_message(self):
        database.add_ticket_type("support", description="help")
        live_message = MagicMock()
        live_message.edit = AsyncMock()
        panel_channel = MagicMock(spec=discord.TextChannel)
        panel_channel.id = 4444
        panel_channel.fetch_message = AsyncMock(return_value=live_message)
        database.save_ticket_panel_config(channel_id=4444, message_id=5555)

        with patch.object(self.main.bot, "get_channel", return_value=panel_channel), patch.object(
            self.main.bot, "add_view"
        ):
            modal = self.main.TicketPanelContentModal()
            modal.panel_title._value = "updated support"
            modal.panel_description._value = "updated description"
            modal.accent_color._value = "#ff66aa"
            modal.image_url._value = ""
            modal.footer._value = "new footer"

            inter = self._make_interaction(999000111)
            await modal.on_submit(inter)

        saved = database.get_ticket_panel_config()
        self.assertEqual(saved["title"], "updated support")
        self.assertEqual(saved["description"], "updated description")
        self.assertEqual(saved["accent_color"], "#ff66aa")
        self.assertIsNone(saved["image_url"])
        self.assertEqual(saved["footer"], "new footer")
        live_message.edit.assert_awaited_once()
        self.assertIn("view", live_message.edit.await_args.kwargs)
        inter.edit_original_response.assert_awaited_once()

    async def test_starmail_dm_replies_with_star_emoji(self):
        modmail_channel = MagicMock(spec=discord.TextChannel)
        modmail_channel.send = AsyncMock(return_value=SimpleNamespace(id=7777))

        dm_message = SimpleNamespace(
            author=SimpleNamespace(id=600, bot=False, __str__=lambda s: "sender#0"),
            content="checking on my starmail",
            attachments=[],
            created_at=datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc),
            channel=SimpleNamespace(send=AsyncMock()),
            reply=AsyncMock(),
        )

        with patch.object(self.main, "_claim_starmail_action", AsyncMock(return_value=None)), patch.object(
            self.main,
            "_find_open_starmail_case",
            AsyncMock(return_value={"case_id": "SM-1234", "user_id": 600, "message_id": 111}),
        ), patch.object(self.main, "_get_modmail_channel", AsyncMock(return_value=modmail_channel)):
            await self.main._forward_starmail_dm(dm_message)

        modmail_channel.send.assert_awaited_once()
        dm_message.reply.assert_awaited_once_with("⭐", mention_author=False)

    def test_staff_panel_view_builds_container_with_all_options(self):
        cfg_path = os.path.join(self.tmpdir.name, "staff_app_config.json")
        with patch.object(self.main, "STAFF_CONFIG_PATH", cfg_path):
            self.main.save_staff_config({
                **self.main._DEFAULT_STAFF_CONFIG,
                "embed_title": "join starbound staff",
                "embed_description": "apply below!",
                "accent_color": "#a855f7",
                "footer": "apps reviewed weekly",
                "google_form_url": "https://forms.gle/example123",
                "submissions_channel_id": 7777,
            })
            panel = self.main.StaffApplicationPanelView()
            self.assertTrue(panel.is_persistent())
            payload = panel.to_components()
            self.assertEqual(len(payload), 1)
            container = payload[0]
            self.assertEqual(container["type"], 17)
            self.assertEqual(container["accent_color"], 0xA855F7)
            text_display = next(c for c in container["components"] if c["type"] == 10)
            self.assertIn("## join starbound staff", text_display["content"])
            self.assertIn("-# apps reviewed weekly", text_display["content"])
            action_row = next(c for c in container["components"] if c["type"] == 1)
            buttons = action_row["components"]
            self.assertEqual([b["label"] for b in buttons], ["overview", "apply", "apply 2"])
            self.assertEqual(buttons[0]["custom_id"], "bot1_staff_app_overview_v2")
            self.assertEqual(buttons[1]["custom_id"], "bot1_staff_app_apply_v2")
            self.assertEqual(buttons[2]["url"], "https://forms.gle/example123")

    async def test_staff_application_owner_only_and_live_container_edit(self):
        non_owner = self._make_interaction(12345)
        await self.main.edit_staff_application.callback(non_owner)
        self.assertIn("only the owner", non_owner.response.send_message.await_args.args[0])

        non_owner2 = self._make_interaction(12345)
        await self.main.post_apply_message.callback(non_owner2)
        self.assertIn("only the owner", non_owner2.response.send_message.await_args.args[0])

        cfg_path = os.path.join(self.tmpdir.name, "staff_app_config_edit.json")
        live_message = MagicMock()
        live_message.edit = AsyncMock()
        panel_channel = MagicMock(spec=discord.TextChannel)
        panel_channel.id = 4444
        panel_channel.fetch_message = AsyncMock(return_value=live_message)

        with patch.object(self.main, "STAFF_CONFIG_PATH", cfg_path), patch.object(
            self.main.bot, "get_channel", return_value=panel_channel
        ), patch.object(self.main.bot, "add_view"):
            self.main.save_staff_config({
                **self.main._DEFAULT_STAFF_CONFIG,
                "submissions_channel_id": 7777,
                "panel_channel_id": 4444,
                "panel_message_id": 5555,
            })

            editor = self.main.StaffPanelEditorView()
            modal = self.main.StaffEmbedEditorModal(editor_view=editor)
            modal.embed_title._value = "updated staff team"
            modal.embed_description._value = "new requirements"
            modal.accent_color._value = "#123456"
            modal.image_url._value = ""
            modal.footer._value = "updated footer"

            inter = self._make_interaction(999000111)
            await modal.on_submit(inter)

            saved = self.main.load_staff_config()
            self.assertEqual(saved["embed_title"], "updated staff team")
            self.assertEqual(saved["accent_color"], "#123456")
            self.assertEqual(saved["footer"], "updated footer")
            live_message.edit.assert_awaited_once()
            self.assertIn("view", live_message.edit.await_args.kwargs)
            inter.edit_original_response.assert_awaited_once()

            form_modal = self.main.StaffOverviewAndFormModal(editor_view=editor)
            form_modal.overview_text._value = "custom role overview"
            form_modal.google_form_url._value = ""
            inter2 = self._make_interaction(999000111)
            await form_modal.on_submit(inter2)

            saved2 = self.main.load_staff_config()
            self.assertEqual(saved2["overview_text"], "custom role overview")
            self.assertIsNone(saved2["google_form_url"])
            self.assertEqual(live_message.edit.await_count, 2)

    async def test_custom_staff_positions_and_questions(self):
        parsed = ticket_utils.parse_questions_lines(
            "discord username? [short]\nwhy activity monitor?\nanything else? (optional)"
        )
        self.assertEqual(len(parsed), 3)
        self.assertFalse(parsed[0]["multiline"])
        self.assertTrue(parsed[0]["required"])
        self.assertTrue(parsed[1]["multiline"])
        self.assertFalse(parsed[2]["required"])

        with self.assertRaises(ValueError):
            ticket_utils.parse_questions_lines("1\n2\n3\n4\n5\n6")

        cfg_path = os.path.join(self.tmpdir.name, "staff_positions_test.json")
        submissions_channel = MagicMock(spec=discord.TextChannel)
        submissions_channel.send = AsyncMock()
        guild = SimpleNamespace(get_channel=lambda cid: submissions_channel if cid == 7777 else None)

        with patch.object(self.main, "STAFF_CONFIG_PATH", cfg_path):
            self.main.save_staff_config({
                **self.main._DEFAULT_STAFF_CONFIG,
                "submissions_channel_id": 7777,
            })

            non_owner = self._make_interaction(12345)
            await self.main.add_staff_position.callback(non_owner, name="gfx artist", question_1="portfolio?")
            self.assertIn("only the owner", non_owner.response.send_message.await_args.args[0])

            owner_inter = self._make_interaction(999000111)
            await self.main.add_staff_position.callback(
                owner_inter,
                name="gfx artist",
                question_1="discord username?",
                question_2="portfolio link?",
                description="make banners & thumbnails",
                emoji="🎨",
                color="#ec4899",
            )
            cfg = self.main.load_staff_config()
            gfx_pos = self.main._get_staff_position(cfg, "gfx artist")
            self.assertIsNotNone(gfx_pos)
            self.assertEqual([q["label"] for q in gfx_pos["questions"]], ["discord username?", "portfolio link?"])
            self.assertEqual(gfx_pos["color"], "#ec4899")

            # Applicant applies via DynamicStaffApplicationModal for custom position
            app_modal = self.main.DynamicStaffApplicationModal(gfx_pos, 7777)
            app_modal._fields[0]._value = "alice_gfx"
            app_modal._fields[1]._value = "https://example.com/portfolio"
            applicant_inter = self._make_interaction(555, guild=guild)
            await app_modal.on_submit(applicant_inter)
            submissions_channel.send.assert_awaited_once()
            sent_embed = submissions_channel.send.await_args.kwargs["embed"]
            self.assertEqual(sent_embed.title, "new gfx artist application")
            self.assertEqual(sent_embed.fields[1].value, r"alice\_gfx")

            # Edit questions via PositionQuestionsEditorModal
            q_modal = self.main.PositionQuestionsEditorModal("gfx_artist")
            q_modal.q1._value = "updated username?"
            q_modal.q2._value = "updated portfolio?"
            q_modal.q3._value = "what software?"
            edit_inter = self._make_interaction(999000111)
            await q_modal.on_submit(edit_inter)
            cfg_after = self.main.load_staff_config()
            gfx_after = self.main._get_staff_position(cfg_after, "gfx_artist")
            self.assertEqual(
                [q["label"] for q in gfx_after["questions"]],
                ["updated username?", "updated portfolio?", "what software?"],
            )

            # Delete custom position
            del_inter = self._make_interaction(999000111)
            await self.main.delete_staff_position.callback(del_inter, position="gfx_artist")
            cfg_final = self.main.load_staff_config()
            self.assertIsNone(self.main._get_staff_position(cfg_final, "gfx_artist"))

    async def test_safe_edit_interaction_message_handles_40060_fallback(self):
        inter = self._make_interaction(999000111)
        inter.id = 424242
        err_40060 = discord.HTTPException(SimpleNamespace(status=400, reason="Bad Request"), {"code": 40060, "message": "already ack"})
        inter.response.edit_message = AsyncMock(side_effect=err_40060)
        await self.main._safe_edit_interaction_message(inter, embed=discord.Embed(title="ok"))
        inter.edit_original_response.assert_awaited_once()

        inter2 = self._make_interaction(999000111)
        inter2.id = 424243
        err_other = discord.HTTPException(SimpleNamespace(status=400, reason="Bad Request"), {"code": 50035, "message": "invalid"})
        inter2.response.edit_message = AsyncMock(side_effect=err_other)
        with self.assertRaises(discord.HTTPException):
            await self.main._safe_edit_interaction_message(inter2, embed=discord.Embed(title="bad"))

    async def test_staff_apply_dedup_and_40060_send_fallback(self):
        cfg_path = os.path.join(self.tmpdir.name, "staff_apply_flow.json")
        with patch.object(self.main, "STAFF_CONFIG_PATH", cfg_path):
            self.main.save_staff_config({
                **self.main._DEFAULT_STAFF_CONFIG,
                "submissions_channel_id": 7777,
            })

            inter = self._make_interaction(555)
            inter.id = 919191
            await self.main._handle_staff_apply(inter)
            inter.response.send_message.assert_awaited_once()
            self.assertIsInstance(
                inter.response.send_message.await_args.kwargs["view"],
                self.main.StaffPositionSelectView,
            )

            # Duplicate gateway delivery of same interaction ID is ignored
            inter_dup = self._make_interaction(555)
            inter_dup.id = 919191
            await self.main._handle_staff_apply(inter_dup)
            inter_dup.response.send_message.assert_not_awaited()

            # 40060 fallback uses followup.send
            inter_40060 = self._make_interaction(556)
            inter_40060.id = 919192
            err_40060 = discord.HTTPException(
                SimpleNamespace(status=400, reason="Bad Request"),
                {"code": 40060, "message": "already ack"},
            )
            inter_40060.response.send_message = AsyncMock(side_effect=err_40060)
            await self.main._handle_staff_apply(inter_40060)
            inter_40060.followup.send.assert_awaited_once()

    async def test_manage_positions_interactive_flow_and_direct_section(self):
        cfg_path = os.path.join(self.tmpdir.name, "staff_manage_positions.json")
        with patch.object(self.main, "STAFF_CONFIG_PATH", cfg_path):
            self.main.save_staff_config(dict(self.main._DEFAULT_STAFF_CONFIG))

            # Direct /edit_staff_application section="positions"
            direct_inter = self._make_interaction(999000111)
            await self.main.edit_staff_application.callback(direct_inter, section="positions")
            direct_inter.response.send_message.assert_awaited_once()
            self.assertIsInstance(
                direct_inter.response.send_message.await_args.kwargs["view"],
                self.main.StaffPositionsManagerView,
            )

            # Interactive button flow from StaffPanelEditorView -> manage_positions
            editor_view = self.main.StaffPanelEditorView()
            manage_btn = next(
                child for child in editor_view.children
                if isinstance(child, discord.ui.Button) and child.label == "manage positions"
            )
            btn_inter = self._make_interaction(999000111)
            await manage_btn.callback(btn_inter)
            btn_inter.response.edit_message.assert_awaited_once()
            mgr_view = btn_inter.response.edit_message.await_args.kwargs["view"]
            self.assertIsInstance(mgr_view, self.main.StaffPositionsManagerView)

            # Add position via AddStaffPositionModal inside manager view
            add_modal = self.main.AddStaffPositionModal(editor_view=editor_view, manager_view=mgr_view)
            add_modal.pos_name._value = "events host"
            add_modal.pos_description._value = "host server events"
            add_modal.pos_questions._value = "username?\nevent ideas?"
            add_modal.pos_emoji._value = "🎉"
            add_modal.pos_color._value = "#22c55e"
            add_inter = self._make_interaction(999000111)
            await add_modal.on_submit(add_inter)
            add_inter.response.edit_message.assert_awaited_once()
            updated_mgr = add_inter.response.edit_message.await_args.kwargs["view"]
            self.assertIsInstance(updated_mgr, self.main.StaffPositionsManagerView)

            # Select new position in dropdown -> StaffPositionActionView -> delete
            select = next(c for c in updated_mgr.children if isinstance(c, self.main.StaffPositionManageSelect))
            select._values = ["events_host"]
            sel_inter = self._make_interaction(999000111)
            await select.callback(sel_inter)
            action_view = sel_inter.response.edit_message.await_args.kwargs["view"]
            self.assertIsInstance(action_view, self.main.StaffPositionActionView)

            del_btn = next(
                c for c in action_view.children
                if isinstance(c, discord.ui.Button) and c.label == "delete position"
            )
            del_inter = self._make_interaction(999000111)
            await del_btn.callback(del_inter)
            self.assertIsNone(self.main._get_staff_position(self.main.load_staff_config(), "events_host"))

            # Back to container editor
            back_btn = next(
                c for c in mgr_view.children
                if isinstance(c, discord.ui.Button) and c.label == "back to container editor"
            )
            back_inter = self._make_interaction(999000111)
            await back_btn.callback(back_inter)
            self.assertIs(back_inter.response.edit_message.await_args.kwargs["view"], editor_view)

            # Edit text & style button opens StaffEmbedEditorModal and dedups duplicate IDs
            edit_btn = next(
                c for c in editor_view.children
                if isinstance(c, discord.ui.Button) and c.label == "edit text & style"
            )
            edit_inter = self._make_interaction(999000111)
            edit_inter.id = 777101
            await edit_btn.callback(edit_inter)
            edit_inter.response.send_modal.assert_awaited_once()
            self.assertIsInstance(
                edit_inter.response.send_modal.await_args.args[0],
                self.main.StaffEmbedEditorModal,
            )

            dup_edit_inter = self._make_interaction(999000111)
            dup_edit_inter.id = 777101
            await edit_btn.callback(dup_edit_inter)
            dup_edit_inter.response.send_modal.assert_not_awaited()

            # 40060 from Discord during send_modal sends ephemeral followup instead of silent failure
            err_inter = self._make_interaction(999000111)
            err_inter.id = 777102
            err_40060 = discord.HTTPException(
                SimpleNamespace(status=400, reason="Bad Request"),
                {"code": 40060, "message": "already ack"},
            )
            err_inter.response.send_modal = AsyncMock(side_effect=err_40060)
            await edit_btn.callback(err_inter)
            err_inter.followup.send.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
