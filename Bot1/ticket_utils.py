"""Shared helpers for Bot1's Components V2 ticket panel and transcript exports."""

import re
from typing import Any, Iterable, Optional


DEFAULT_ACCENT_COLOR = "#2b2d31"
MAX_PANEL_TEXT_LENGTH = 3900


def truncate_discord_text(value: Any, max_length: int, fallback: str = "unknown") -> str:
    """Keep dynamic ticket text within Discord component limits."""
    text = str(value or "").strip() or fallback
    return text if len(text) <= max_length else text[: max_length - 3].rstrip() + "..."


def ticket_type_slug(name: Any) -> str:
    """Create a safe text-channel prefix from a ticket type name."""
    slug = re.sub(r"[^a-z0-9-]+", "-", str(name or "ticket").lower())
    slug = re.sub(r"-+", "-", slug).strip("-")
    return slug or "ticket"


def parse_hex_color(value: Optional[str]) -> Optional[int]:
    """Parse a 6-digit hex color (with or without #) into an integer."""
    if value is None:
        return None
    raw = str(value).strip().removeprefix("#")
    if len(raw) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in raw):
        return None
    return int(raw, 16)


def format_hex_color(value: Optional[str], fallback: str = DEFAULT_ACCENT_COLOR) -> str:
    """Normalize a hex color string to lowercase #rrggbb."""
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


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    """Read a key from either a dict or sqlite3.Row safely."""
    if isinstance(row, dict):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return default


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


def build_ticket_panel_text(config: dict, ticket_types: Iterable[Any]) -> str:
    """Format the main ticket panel container text including configured options."""
    extra_sections = []
    show_categories = bool(config.get("show_categories", True))
    ticket_type_list = list(ticket_types)
    if show_categories and ticket_type_list:
        option_lines = ["**available ticket options**"]
        for tt in ticket_type_list[:25]:
            name = str(_row_get(tt, "name", "") or "").strip()
            if not name:
                continue
            emoji = str(_row_get(tt, "emoji", "") or "").strip()
            desc = str(_row_get(tt, "description", "") or "").strip()
            prefix = f"{emoji} " if emoji else "• "
            if desc:
                option_lines.append(f"{prefix}**{name}** — {desc}")
            else:
                option_lines.append(f"{prefix}**{name}**")
        if len(option_lines) > 1:
            extra_sections.append("\n".join(option_lines))

    return format_container_text(
        config.get("title") or "starbound support tickets",
        config.get("description") or "",
        extra_sections=extra_sections,
        footer=config.get("footer"),
        fallback="starbound support tickets",
    )


def build_staff_panel_text(config: dict) -> str:
    """Format the main staff application panel container text."""
    return format_container_text(
        config.get("embed_title") or "join our staff team ‧₊˚",
        config.get("embed_description") or "",
        footer=config.get("footer"),
        fallback="join our staff team ‧₊˚",
    )


def slugify_position_id(name: Any, existing_ids: Iterable[str] = ()) -> str:
    """Create a unique slug ID for a staff position."""
    base = re.sub(r"[^a-z0-9_]+", "_", str(name or "position").lower()).strip("_") or "position"
    base = base[:64]
    taken = set(existing_ids)
    if base not in taken:
        return base
    suffix = 2
    while f"{base[:58]}_{suffix}" in taken:
        suffix += 1
    return f"{base[:58]}_{suffix}"


def parse_questions_lines(raw_text: str) -> list[dict]:
    """Parse newline-separated question labels into modal question dicts (max 5)."""
    lines = [line.strip() for line in str(raw_text or "").splitlines() if line.strip()]
    if not lines:
        raise ValueError("please enter at least 1 question (up to 5, one per line).")
    if len(lines) > 5:
        raise ValueError(f"discord forms support up to 5 questions per position (you entered {len(lines)}).")

    questions = []
    for line in lines:
        required = True
        multiline = True
        cleaned = line
        if re.search(r"\[short\]\s*$", cleaned, re.IGNORECASE):
            multiline = False
            cleaned = re.sub(r"\[short\]\s*$", "", cleaned, flags=re.IGNORECASE).strip()
        if re.search(r"(\(optional\)|\[optional\])\s*$", cleaned, re.IGNORECASE):
            required = False
            cleaned = re.sub(r"(\(optional\)|\[optional\])\s*$", "", cleaned, flags=re.IGNORECASE).strip()
        label = truncate_discord_text(cleaned, 45, "question")
        questions.append({
            "label": label,
            "placeholder": "",
            "multiline": multiline,
            "required": required,
        })
    return questions


def normalize_staff_positions(
    config: dict,
    default_mod_questions: list[dict],
    default_resource_questions: list[dict],
) -> list[dict]:
    """Ensure staff config has a normalized list of positions with questions."""
    raw_positions = config.get("positions")
    if isinstance(raw_positions, list) and raw_positions:
        normalized = []
        seen_ids: set[str] = set()
        for entry in raw_positions:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            if not name:
                continue
            pos_id = str(entry.get("id") or "").strip() or slugify_position_id(name, seen_ids)
            if pos_id in seen_ids:
                pos_id = slugify_position_id(pos_id, seen_ids)
            seen_ids.add(pos_id)
            raw_qs = entry.get("questions") or []
            questions = [
                {
                    "label": truncate_discord_text(q.get("label"), 45, "question"),
                    "placeholder": str(q.get("placeholder") or "")[:100],
                    "multiline": bool(q.get("multiline", True)),
                    "required": bool(q.get("required", True)),
                }
                for q in raw_qs[:5]
                if isinstance(q, dict) and str(q.get("label") or "").strip()
            ]
            if not questions:
                questions = [{"label": "tell us about yourself", "placeholder": "", "multiline": True, "required": True}]
            normalized.append({
                "id": pos_id,
                "name": truncate_discord_text(name, 100, "position"),
                "description": truncate_discord_text(entry.get("description"), 100, "") if entry.get("description") else "",
                "emoji": str(entry.get("emoji") or "").strip() or None,
                "color": format_hex_color(entry.get("color"), "#5865f2"),
                "questions": questions,
            })
        if normalized:
            return normalized

    mod_qs = config.get("moderator_questions") or default_mod_questions
    res_qs = config.get("resource_questions") or default_resource_questions
    return [
        {
            "id": "moderator",
            "name": "moderator",
            "description": "trial staff & server moderation",
            "emoji": None,
            "color": "#5865f2",
            "questions": [dict(q) for q in mod_qs[:5]],
        },
        {
            "id": "resource_creator",
            "name": "resource creator/other",
            "description": "scenepacks, presets, assets & other",
            "emoji": None,
            "color": "#a855f7",
            "questions": [dict(q) for q in res_qs[:5]],
        },
    ]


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
    ticket: Any,
    ticket_type_name: Optional[str] = None,
    exported_by: Optional[str] = None,
    max_part_bytes: int = 7 * 1024 * 1024,
) -> list[bytes]:
    """Build upload-sized plain-text transcript parts for a ticket channel."""
    header_lines = [
        "ticket transcript",
        f"ticket id: {_row_get(ticket, 'ticket_id', 'unknown')}",
    ]
    if ticket_type_name:
        header_lines.append(f"category: {ticket_type_name}")
    title = _row_get(ticket, "title")
    if title:
        header_lines.append(f"title: {title}")
    status = _row_get(ticket, "status")
    if status:
        header_lines.append(f"status: {status}")
    header_lines.extend([
        f"channel: #{channel.name} ({channel.id})",
        f"ticket owner id: {_row_get(ticket, 'user_id', 'unknown')}",
        f"created at: {_row_get(ticket, 'created_at', 'unknown')}",
    ])
    if exported_by:
        header_lines.append(f"exported by: {exported_by}")
    header_lines.append("=" * 72 + "\n\n")
    header = "\n".join(header_lines)

    parts: list[bytes] = []
    current_blocks = [header]
    current_size = len(header.encode("utf-8"))

    async for message in channel.history(limit=None, oldest_first=True):
        timestamp = message.created_at.strftime("%Y-%m-%d %H:%M:%S utc")
        block_lines = [f"[{timestamp}] {message.author} ({message.author.id})"]
        if message.content:
            block_lines.append(message.content)
        for attachment in getattr(message, "attachments", ()) or ():
            block_lines.append(f"attachment: {attachment.filename} — {attachment.url}")
        for embed in getattr(message, "embeds", ()) or ():
            if embed.title:
                block_lines.append(f"embed title: {embed.title}")
            if embed.description:
                block_lines.append(f"embed description: {embed.description}")
            for field in embed.fields:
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
