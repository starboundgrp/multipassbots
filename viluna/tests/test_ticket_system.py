import asyncio
import json
import py_compile
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import sys

VILUNA_DIR = Path(__file__).resolve().parents[1]
if str(VILUNA_DIR) not in sys.path:
    sys.path.insert(0, str(VILUNA_DIR))

from ticket_utils import (  # noqa: E402
    DEFAULT_ACCENT_COLOR,
    DEFAULT_PANEL_TITLE,
    TicketStore,
    build_ticket_panel_text,
    build_ticket_transcript_parts,
    build_transcript_filename,
    format_hex_color,
    normalize_image_url,
    parse_hex_color,
    ticket_type_slug,
)


class FakeChannel:
    def __init__(self, channel_id: int, name: str, messages: list):
        self.id = channel_id
        self.name = name
        self._messages = messages

    async def history(self, limit=None, oldest_first=True):
        items = list(self._messages)
        if not oldest_first:
            items.reverse()
        if limit is not None:
            items = items[:limit]
        for item in items:
            yield item


class TicketUtilsTests(unittest.TestCase):
    def test_ticket_system_compiles(self):
        py_compile.compile(str(VILUNA_DIR / "cogs" / "ticket_system.py"), doraise=True)
        py_compile.compile(str(VILUNA_DIR / "ticket_utils.py"), doraise=True)

    def test_color_and_url_helpers(self):
        self.assertEqual(parse_hex_color("#330AAB"), 0x330AAB)
        self.assertEqual(parse_hex_color(3345067), 0x330AAB)
        self.assertIsNone(parse_hex_color("not-a-color"))
        self.assertEqual(format_hex_color(3345067), "#330aab")
        self.assertEqual(format_hex_color("invalid", DEFAULT_ACCENT_COLOR), DEFAULT_ACCENT_COLOR)
        self.assertEqual(normalize_image_url("  https://example.com/a.png "), "https://example.com/a.png")
        self.assertIsNone(normalize_image_url("   "))
        with self.assertRaises(ValueError):
            normalize_image_url("ftp://example.com/a.png")

    def test_slug_and_transcript_filename(self):
        self.assertEqual(ticket_type_slug("Carrd / Strawpage"), "carrd-strawpage")
        self.assertEqual(ticket_type_slug("!!!"), "ticket")
        self.assertEqual(build_transcript_filename("TICKET-ABC123"), "ticket-abc123-transcript.txt")
        self.assertEqual(
            build_transcript_filename("TICKET-ABC123", part_index=2, total_parts=3),
            "ticket-abc123-transcript-part-2.txt",
        )

    def test_store_panel_config_migration_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            panel_file = Path(tmp) / "ticket_panel.json"
            data_file = Path(tmp) / "ticket_data.json"
            panel_file.write_text(
                json.dumps({
                    "title": "custom title",
                    "description": "custom desc",
                    "color": 3345067,
                    "channel_id": 111,
                    "message_id": 222,
                }),
                encoding="utf-8",
            )
            store = TicketStore(panel_config_file=panel_file, data_file=data_file)
            cfg = store.get_panel_config()
            self.assertEqual(cfg["title"], "custom title")
            self.assertEqual(cfg["accent_color"], "#330aab")
            self.assertEqual(cfg["color"], 0x330AAB)
            self.assertEqual(cfg["channel_id"], 111)
            self.assertEqual(cfg["message_id"], 222)

            store.save_panel_config(title="updated", footer="footer note", show_categories=False)
            updated = store.get_panel_config()
            self.assertEqual(updated["title"], "updated")
            self.assertEqual(updated["footer"], "footer note")
            self.assertFalse(updated["show_categories"])

            reset = store.reset_panel_config()
            self.assertEqual(reset["title"], DEFAULT_PANEL_TITLE)
            self.assertEqual(reset["channel_id"], 111)
            self.assertEqual(reset["message_id"], 222)

    def test_store_ticket_types_and_tickets_crud(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TicketStore(
                panel_config_file=Path(tmp) / "ticket_panel.json",
                data_file=Path(tmp) / "ticket_data.json",
            )
            types = store.get_all_ticket_types()
            self.assertEqual(len(types), 4)

            new_id = store.add_ticket_type("partnership", description="apply for partner", emoji="✨", ping_role_id=999)
            self.assertIsNotNone(new_id)
            self.assertIsNone(store.add_ticket_type("Partnership"))  # duplicate case-insensitive

            self.assertTrue(store.update_ticket_type(new_id, description="updated desc", emoji=None))
            fetched = store.get_ticket_type(new_id)
            self.assertEqual(fetched["description"], "updated desc")
            self.assertIsNone(fetched["emoji"])

            panel_text = build_ticket_panel_text(store.get_panel_config(), store.get_all_ticket_types())
            self.assertIn("**partnership** — updated desc", panel_text)

            self.assertTrue(store.delete_ticket_type(new_id))
            self.assertIsNone(store.get_ticket_type(new_id))

            store.create_ticket("TICKET-XYZ999", user_id=42, ticket_type_id=1, channel_id=777, title="help", description="details")
            self.assertEqual(store.get_ticket("TICKET-XYZ999")["status"], "open")
            self.assertEqual(len(store.get_user_tickets(42, "open")), 1)
            store.update_ticket_status("TICKET-XYZ999", "hold", closed_by=1)
            self.assertEqual(store.get_ticket_by_channel(777)["status"], "hold")
            store.update_ticket_status("TICKET-XYZ999", "closed", closed_by=1)
            self.assertEqual(store.get_ticket("TICKET-XYZ999")["status"], "closed")
            self.assertTrue(store.delete_ticket("TICKET-XYZ999"))
            self.assertIsNone(store.get_ticket("TICKET-XYZ999"))

    def test_transcript_generation(self):
        msg = SimpleNamespace(
            created_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
            author=SimpleNamespace(id=123, __str__=lambda self: "user#0001"),
            clean_content="hello world",
            attachments=[],
            embeds=[],
            components=[SimpleNamespace(content="panel text", children=[])],
        )
        channel = FakeChannel(555, "carrd-1", [msg])
        parts = asyncio.run(
            build_ticket_transcript_parts(
                channel,
                {"ticket_id": "TICKET-1", "title": "order", "status": "open", "user_id": 123, "created_at": "2026-01-01"},
                ticket_type_name="carrd / strawpage",
                exported_by="owner",
            )
        )
        self.assertEqual(len(parts), 1)
        text = parts[0].decode("utf-8")
        self.assertIn("ticket id: TICKET-1", text)
        self.assertIn("hello world", text)
        self.assertIn("container text: panel text", text)


if __name__ == "__main__":
    unittest.main()
