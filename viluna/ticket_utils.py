"""Shared helpers and JSON persistence for Viluna's customizable ticket system."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional


DEFAULT_ACCENT_COLOR = "#330aab"
MAX_PANEL_TEXT_LENGTH = 3900

DEFAULT_PANEL_TITLE = "✦ viluna support"
DEFAULT_PANEL_DESCRIPTION = (
    "need a hand? choose the reason for your ticket below and someone will assist you soon. "
    "please include all relevant details in your first message."
)
DEFAULT_DROPDOWN_PLACEHOLDER = "select a reason to open a ticket…"
DEFAULT_WELCOME_MESSAGE = """thanks for making an order!

use the /botorder command for custom bots
use the /carrdorder command for custom carrds
use the /order command for custom gfx and other services

**for the favor codes section, choose from this list and type in the corresponding numbers**

posting my server/shop ads in your server (001)
posting my server/shop ads on other social media (002, template listed in next section)
inviting 1 person to my server/shop (003)
work as a staff member in my main server (004)
following the shop's tiktok page (005)
answering a feedback survey (006)
writing a review in ⁠┊reviews (007)
paying with robux / decor / boosts / kofi (put "00?")
using shop credits in replacement for favor (tbd)"""

VALID_TICKET_STATUSES = ("available", "waitlist", "closed")

DEFAULT_TICKET_TYPES = [
    {
        "id": 1,
        "name": "carrd / strawpage",
        "description": "order a carrd or strawpage.",
        "emoji": None,
        "ping_role_id": None,
        "service_key": "carrd-strawpage",
        "status": "available",
    },
    {
        "id": 2,
        "name": "server layouts / design",
        "description": "order a discord server layout or design.",
        "emoji": None,
        "ping_role_id": None,
        "service_key": "server-layouts-design",
        "status": "available",
    },
    {
        "id": 3,
        "name": "custom bots",
        "description": "order a custom discord bot.",
        "emoji": None,
        "ping_role_id": None,
        "service_key": "custom-bots",
        "status": "available",
    },
    {
        "id": 4,
        "name": "gfx",
        "description": "order photo or video graphics.",
        "emoji": None,
        "ping_role_id": None,
        "service_key": "gfx",
        "status": "available",
    },
]

COGS_DIR = Path(__file__).resolve().parent / "cogs"
DEFAULT_PANEL_CONFIG_FILE = COGS_DIR / "ticket_panel.json"
DEFAULT_TICKET_DATA_FILE = COGS_DIR / "ticket_data.json"


def truncate_discord_text(value: Any, max_length: int, fallback: str = "unknown") -> str:
    """Keep dynamic ticket text within Discord component limits."""
    text = str(value or "").strip() or fallback
    return text if len(text) <= max_length else text[: max_length - 3].rstrip() + "..."


def ticket_type_slug(name: Any) -> str:
    """Create a safe text-channel prefix from a ticket type name."""
    slug = re.sub(r"[^a-z0-9-]+", "-", str(name or "ticket").lower())
    slug = re.sub(r"-+", "-", slug).strip("-")
    return slug or "ticket"


def parse_hex_color(value: Any) -> Optional[int]:
    """Parse an integer color or 6-digit hex color string into an integer."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= 0xFFFFFF else None
    raw = str(value).strip().removeprefix("#")
    if len(raw) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in raw):
        return None
    return int(raw, 16)


def format_hex_color(value: Any, fallback: str = DEFAULT_ACCENT_COLOR) -> str:
    """Normalize a color int or hex string to lowercase #rrggbb."""
    parsed = parse_hex_color(value)
    if parsed is None:
        return fallback
    return f"#{parsed:06x}"


def normalize_image_url(value: Optional[str]) -> Optional[str]:
    """Validate an optional HTTP(S) image URL, returning None when blank."""
    cleaned = str(value or "").strip()
    if not cleaned:
        return None
    if not cleaned.startswith(("https://", "http://")):
        raise ValueError("image url must start with `https://` or `http://`.")
    return cleaned


def format_container_text(
    title: Optional[str],
    description: Optional[str],
    extra_sections: Iterable[str] = (),
    footer: Optional[str] = None,
    fallback: str = "panel",
) -> str:
    """Format title, description, optional sections, and footer for a Components V2 Container."""
    sections = []
    cleaned_title = str(title or "").strip()
    cleaned_description = str(description or "").strip()
    cleaned_footer = str(footer or "").strip()

    if cleaned_title:
        sections.append(f"## {cleaned_title}")
    if cleaned_description:
        sections.append(cleaned_description)
    for section in extra_sections:
        if section:
            sections.append(section)
    if cleaned_footer:
        sections.append(f"-# {cleaned_footer}")

    content = "\n\n".join(part for part in sections if part)
    return truncate_discord_text(content, MAX_PANEL_TEXT_LENGTH, fallback)


def build_ticket_panel_text(config: dict, ticket_types: Iterable[dict]) -> str:
    """Format the main ticket panel container text including configured options."""
    extra_sections = []
    show_categories = bool(config.get("show_categories", True))
    ticket_type_list = list(ticket_types)
    if show_categories and ticket_type_list:
        option_lines = ["**available ticket options**"]
        for tt in ticket_type_list[:25]:
            name = str(tt.get("name") or "").strip()
            if not name:
                continue
            emoji = str(tt.get("emoji") or "").strip()
            desc = str(tt.get("description") or "").strip()
            prefix = f"{emoji} " if emoji else "• "
            if desc:
                option_lines.append(f"{prefix}**{name}** — {desc}")
            else:
                option_lines.append(f"{prefix}**{name}**")
        if len(option_lines) > 1:
            extra_sections.append("\n".join(option_lines))

    return format_container_text(
        config.get("title") or DEFAULT_PANEL_TITLE,
        config.get("description") or "",
        extra_sections=extra_sections,
        footer=config.get("footer"),
        fallback=DEFAULT_PANEL_TITLE,
    )


def extract_component_custom_ids(components: Iterable[Any]) -> set[str]:
    """Collect all custom_ids across standard rows and Components V2 containers."""
    custom_ids: set[str] = set()

    def walk(items: Iterable[Any]) -> None:
        for item in items or ():
            custom_id = getattr(item, "custom_id", None)
            if custom_id:
                custom_ids.add(custom_id)
            children = getattr(item, "children", None)
            if children:
                walk(children)

    walk(components)
    return custom_ids


def extract_components_v2_text(components: Iterable[Any]) -> list[str]:
    """Extract readable text from Components V2 TextDisplay items for transcripts."""
    texts: list[str] = []

    def walk(items: Iterable[Any]) -> None:
        for item in items or ():
            content = getattr(item, "content", None)
            if isinstance(content, str) and content.strip():
                texts.append(content.strip())
            children = getattr(item, "children", None)
            if children:
                walk(children)

    walk(components)
    return texts


def build_transcript_filename(ticket_id: str, part_index: int = 1, total_parts: int = 1) -> str:
    """Create a clean transcript filename for Discord uploads."""
    base = re.sub(r"[^a-z0-9_-]+", "-", str(ticket_id or "ticket").lower()).strip("-") or "ticket"
    if total_parts <= 1:
        return f"{base}-transcript.txt"
    return f"{base}-transcript-part-{part_index}.txt"


async def build_ticket_transcript_parts(
    channel: Any,
    ticket: Optional[dict] = None,
    ticket_type_name: Optional[str] = None,
    exported_by: Optional[str] = None,
    reason: Optional[str] = None,
    max_part_bytes: int = 7 * 1024 * 1024,
) -> list[bytes]:
    """Build upload-sized plain-text transcript parts for a ticket channel."""
    ticket = ticket or {}
    header_lines = [
        "viluna ticket transcript",
        f"ticket id: {ticket.get('ticket_id', 'unknown')}",
    ]
    if ticket_type_name:
        header_lines.append(f"category: {ticket_type_name}")
    if ticket.get("title"):
        header_lines.append(f"title: {ticket['title']}")
    if ticket.get("status"):
        header_lines.append(f"status: {ticket['status']}")
    header_lines.extend([
        f"channel: #{channel.name} ({channel.id})",
        f"ticket owner id: {ticket.get('user_id', 'unknown')}",
        f"created at: {ticket.get('created_at', 'unknown')}",
    ])
    if exported_by:
        header_lines.append(f"exported by: {exported_by}")
    if reason:
        header_lines.append(f"reason: {reason}")
    header_lines.append("=" * 72 + "\n\n")
    header = "\n".join(header_lines)

    parts: list[bytes] = []
    current_blocks = [header]
    current_size = len(header.encode("utf-8"))

    async for message in channel.history(limit=None, oldest_first=True):
        timestamp = message.created_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S utc")
        block_lines = [f"[{timestamp}] {message.author} ({message.author.id})"]
        text = getattr(message, "clean_content", None) or getattr(message, "content", "")
        if text:
            block_lines.append(text)
        for attachment in getattr(message, "attachments", ()) or ():
            block_lines.append(f"attachment: {attachment.filename} — {attachment.url}")
        for embed in getattr(message, "embeds", ()) or ():
            if embed.title:
                block_lines.append(f"embed title: {embed.title}")
            if embed.description:
                block_lines.append(f"embed description: {embed.description}")
            for field in getattr(embed, "fields", ()) or ():
                block_lines.append(f"embed field — {field.name}: {field.value}")
        for text_block in extract_components_v2_text(getattr(message, "components", ()) or ()):
            block_lines.append(f"container text: {text_block}")
        block_lines.append("")
        block = "\n".join(block_lines) + "\n"
        block_size = len(block.encode("utf-8"))

        if current_blocks and current_size + block_size > max_part_bytes:
            parts.append("".join(current_blocks).encode("utf-8"))
            current_blocks = []
            current_size = 0

        current_blocks.append(block)
        current_size += block_size

    if current_blocks:
        parts.append("".join(current_blocks).encode("utf-8"))
    return parts


class TicketStore:
    """JSON-backed persistence for Viluna's ticket panel, ticket types, and tickets."""

    def __init__(
        self,
        panel_config_file: Path = DEFAULT_PANEL_CONFIG_FILE,
        data_file: Path = DEFAULT_TICKET_DATA_FILE,
    ):
        self.panel_config_file = Path(panel_config_file)
        self.data_file = Path(data_file)

    def _default_panel_config(self) -> dict:
        return {
            "title": DEFAULT_PANEL_TITLE,
            "description": DEFAULT_PANEL_DESCRIPTION,
            "footer": None,
            "accent_color": DEFAULT_ACCENT_COLOR,
            "color": parse_hex_color(DEFAULT_ACCENT_COLOR),
            "image_url": None,
            "dropdown_placeholder": DEFAULT_DROPDOWN_PLACEHOLDER,
            "show_categories": True,
            "welcome_message": DEFAULT_WELCOME_MESSAGE,
            "channel_id": None,
            "message_id": None,
        }

    def get_panel_config(self) -> dict:
        config = self._default_panel_config()
        try:
            saved = json.loads(self.panel_config_file.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                saved = {}
        except (OSError, json.JSONDecodeError):
            saved = {}

        for key in (
            "title",
            "description",
            "footer",
            "image_url",
            "dropdown_placeholder",
            "welcome_message",
            "channel_id",
            "message_id",
        ):
            if key in saved:
                config[key] = saved[key]

        if "show_categories" in saved:
            config["show_categories"] = bool(saved["show_categories"])

        raw_color = saved.get("accent_color") if "accent_color" in saved else saved.get("color")
        if raw_color is not None:
            hex_color = format_hex_color(raw_color, DEFAULT_ACCENT_COLOR)
            config["accent_color"] = hex_color
            config["color"] = parse_hex_color(hex_color)

        return config

    def save_panel_config(self, **kwargs) -> dict:
        config = self.get_panel_config()
        for key, value in kwargs.items():
            if key in ("accent_color", "color"):
                hex_color = format_hex_color(value, DEFAULT_ACCENT_COLOR)
                config["accent_color"] = hex_color
                config["color"] = parse_hex_color(hex_color)
            elif key == "show_categories":
                config["show_categories"] = bool(value)
            elif key in config:
                config[key] = value

        self.panel_config_file.parent.mkdir(parents=True, exist_ok=True)
        self.panel_config_file.write_text(
            json.dumps(config, indent=2) + "\n",
            encoding="utf-8",
        )
        return config

    def reset_panel_config(self) -> dict:
        current = self.get_panel_config()
        defaults = self._default_panel_config()
        defaults["channel_id"] = current.get("channel_id")
        defaults["message_id"] = current.get("message_id")
        self.panel_config_file.parent.mkdir(parents=True, exist_ok=True)
        self.panel_config_file.write_text(
            json.dumps(defaults, indent=2) + "\n",
            encoding="utf-8",
        )
        return defaults

    def _load_data(self) -> dict:
        if not self.data_file.exists():
            data = {
                "next_type_id": len(DEFAULT_TICKET_TYPES) + 1,
                "ticket_types": [dict(tt) for tt in DEFAULT_TICKET_TYPES],
                "tickets": [],
            }
            self._save_data(data)
            return data

        try:
            saved = json.loads(self.data_file.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                saved = {}
        except (OSError, json.JSONDecodeError):
            saved = {}

        ticket_types = saved.get("ticket_types")
        if not isinstance(ticket_types, list):
            ticket_types = [dict(tt) for tt in DEFAULT_TICKET_TYPES]

        tickets = saved.get("tickets")
        if not isinstance(tickets, list):
            tickets = []

        max_id = max((int(tt.get("id", 0)) for tt in ticket_types), default=0)
        next_type_id = max(int(saved.get("next_type_id", 1)), max_id + 1)

        return {
            "next_type_id": next_type_id,
            "ticket_types": ticket_types,
            "tickets": tickets,
        }

    def _save_data(self, data: dict) -> None:
        self.data_file.parent.mkdir(parents=True, exist_ok=True)
        self.data_file.write_text(
            json.dumps(data, indent=2) + "\n",
            encoding="utf-8",
        )

    def get_all_ticket_types(self) -> list[dict]:
        data = self._load_data()
        return sorted(data["ticket_types"], key=lambda tt: str(tt.get("name", "")).lower())

    def get_ticket_type(self, ticket_type_id: int) -> Optional[dict]:
        data = self._load_data()
        return next((tt for tt in data["ticket_types"] if tt.get("id") == ticket_type_id), None)

    def add_ticket_type(
        self,
        name: str,
        description: Optional[str] = None,
        emoji: Optional[str] = None,
        ping_role_id: Optional[int] = None,
        service_key: Optional[str] = None,
        status: str = "available",
    ) -> Optional[int]:
        cleaned_name = str(name or "").strip()
        if not cleaned_name:
            return None
        data = self._load_data()
        if any(str(tt.get("name", "")).lower() == cleaned_name.lower() for tt in data["ticket_types"]):
            return None

        clean_status = status if status in VALID_TICKET_STATUSES else "available"
        row_id = data["next_type_id"]
        data["next_type_id"] += 1
        data["ticket_types"].append({
            "id": row_id,
            "name": cleaned_name,
            "description": str(description).strip() if description and str(description).strip() else None,
            "emoji": str(emoji).strip() if emoji and str(emoji).strip() else None,
            "ping_role_id": ping_role_id,
            "service_key": service_key or ticket_type_slug(cleaned_name),
            "status": clean_status,
        })
        self._save_data(data)
        return row_id

    def update_ticket_type(self, ticket_type_id: int, **kwargs) -> bool:
        data = self._load_data()
        target = next((tt for tt in data["ticket_types"] if tt.get("id") == ticket_type_id), None)
        if target is None:
            return False

        if "name" in kwargs and kwargs["name"] is not None:
            new_name = str(kwargs["name"]).strip()
            if not new_name:
                return False
            if any(
                tt.get("id") != ticket_type_id and str(tt.get("name", "")).lower() == new_name.lower()
                for tt in data["ticket_types"]
            ):
                return False
            target["name"] = new_name

        for field in ("description", "emoji", "ping_role_id", "service_key"):
            if field in kwargs:
                target[field] = kwargs[field]
        if "status" in kwargs and kwargs["status"] in VALID_TICKET_STATUSES:
            target["status"] = kwargs["status"]

        self._save_data(data)
        return True

    def delete_ticket_type(self, ticket_type_id: int) -> bool:
        data = self._load_data()
        before = len(data["ticket_types"])
        data["ticket_types"] = [tt for tt in data["ticket_types"] if tt.get("id") != ticket_type_id]
        if len(data["ticket_types"]) == before:
            return False
        self._save_data(data)
        return True

    def create_ticket(
        self,
        ticket_id: str,
        user_id: int,
        ticket_type_id: int,
        channel_id: Optional[int] = None,
        title: Optional[str] = None,
        description: Optional[str] = None,
    ) -> dict:
        data = self._load_data()
        now = datetime.now(timezone.utc).isoformat()
        record = {
            "ticket_id": ticket_id,
            "user_id": user_id,
            "ticket_type_id": ticket_type_id,
            "channel_id": channel_id,
            "title": title,
            "description": description,
            "status": "open",
            "created_at": now,
            "closed_at": None,
            "closed_by": None,
        }
        data["tickets"].append(record)
        self._save_data(data)
        return record

    def get_ticket(self, ticket_id: str) -> Optional[dict]:
        data = self._load_data()
        return next((t for t in data["tickets"] if t.get("ticket_id") == ticket_id), None)

    def get_ticket_by_channel(self, channel_id: int) -> Optional[dict]:
        data = self._load_data()
        for ticket in reversed(data["tickets"]):
            if ticket.get("channel_id") == channel_id:
                return ticket
        return None

    def get_user_tickets(self, user_id: int, status: Optional[str] = "open") -> list[dict]:
        data = self._load_data()
        matches = [
            t for t in data["tickets"]
            if t.get("user_id") == user_id and (status is None or t.get("status") == status)
        ]
        return list(reversed(matches))

    def get_all_tickets(self) -> list[dict]:
        data = self._load_data()
        return list(reversed(data["tickets"]))

    def update_ticket_status(self, ticket_id: str, status: str, closed_by: Optional[int] = None) -> bool:
        data = self._load_data()
        ticket = next((t for t in data["tickets"] if t.get("ticket_id") == ticket_id), None)
        if ticket is None:
            return False
        ticket["status"] = status
        if status == "closed":
            ticket["closed_at"] = datetime.now(timezone.utc).isoformat()
            ticket["closed_by"] = closed_by
        else:
            ticket["closed_at"] = None
            ticket["closed_by"] = None
        self._save_data(data)
        return True

    def delete_ticket(self, ticket_id: str) -> bool:
        data = self._load_data()
        before = len(data["tickets"])
        data["tickets"] = [t for t in data["tickets"] if t.get("ticket_id") != ticket_id]
        if len(data["tickets"]) == before:
            return False
        self._save_data(data)
        return True
