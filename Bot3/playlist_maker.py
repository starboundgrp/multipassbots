"""Components V2 no-code Playlist Maker & custom dropdown panel builder for Bot3."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

import discord
from discord import app_commands, ui


DEFAULT_ACCENT_COLOR = "#2b2d31"
DEFAULT_DATA_PATH = Path(__file__).resolve().parent / "playlists_panels.json"
MAX_CONTAINER_TEXT = 3900
PLAYLIST_CONTRIBUTOR_ROLE_ID = 1577427736908136529
AUDIOS_PER_PAGE = 3


def _truncate(value: Any, max_len: int, fallback: str = "") -> str:
    text = str(value or "").strip()
    if not text:
        return fallback
    if len(text) <= max_len:
        return text
    return text[: max_len - 3].rstrip() + "..."


def _slugify(value: Any, existing: set[str] | tuple[str, ...] = ()) -> str:
    base = re.sub(r"[^a-z0-9-]+", "-", str(value or "panel").lower()).strip("-") or "panel"
    base = base[:48]
    taken = set(existing)
    if base not in taken:
        return base
    index = 2
    while f"{base[:42]}-{index}" in taken:
        index += 1
    return f"{base[:42]}-{index}"


def parse_hex_color(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= 0xFFFFFF else None
    raw = str(value).strip().removeprefix("#")
    if len(raw) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in raw):
        return None
    return int(raw, 16)


def format_hex_color(value: Any, fallback: str = DEFAULT_ACCENT_COLOR) -> str:
    parsed = parse_hex_color(value)
    return f"#{parsed:06x}" if parsed is not None else fallback


def normalize_http_url(value: Optional[str]) -> Optional[str]:
    cleaned = str(value or "").strip()
    if not cleaned:
        return None
    if not cleaned.startswith(("https://", "http://")):
        raise ValueError("url must start with `https://` or `http://`.")
    return cleaned


def parse_links_block(raw_text: Optional[str], added_by: Optional[int] = None) -> list[dict]:
    """Parse one-per-line links (either `https://...` or `title | https://...`) into audio entries."""
    text = str(raw_text or "").strip()
    if not text:
        return []
    entries: list[dict] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        url_match = re.search(r"https?://\S+", line)
        if not url_match:
            raise ValueError(f"invalid link line (must include `https://` or `http://`): `{line[:60]}`")
        url = url_match.group(0).rstrip(".,);]>")
        prefix = line[: url_match.start()].strip()
        if "|" in prefix:
            prefix = prefix.split("|", 1)[0].strip()
        prefix = prefix.rstrip("-:—| ").strip()
        if not prefix:
            host = re.sub(r"^https?://(?:www\.)?", "", url).split("/", 1)[0]
            prefix = host or f"link {len(entries) + 1}"
        entries.append({
            "title": _truncate(prefix, 120, f"link {len(entries) + 1}"),
            "url": url,
            "notes": None,
            "added_by": int(added_by) if added_by else None,
        })
    return entries


class PlaylistMakerStore:
    """JSON persistence for custom Components V2 dropdown panels and their options."""

    def __init__(self, data_path: Path = DEFAULT_DATA_PATH):
        self.data_path = Path(data_path)

    def _load(self) -> dict[str, dict]:
        if not self.data_path.exists():
            return {}
        try:
            raw = json.loads(self.data_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        panels = raw.get("panels")
        return panels if isinstance(panels, dict) else {}

    def _save(self, panels: dict[str, dict]) -> None:
        self.data_path.parent.mkdir(parents=True, exist_ok=True)
        self.data_path.write_text(
            json.dumps({"panels": panels}, indent=2) + "\n",
            encoding="utf-8",
        )

    def list_panels(self) -> list[dict]:
        panels = self._load()
        return sorted(panels.values(), key=lambda p: str(p.get("id", "")))

    def get_panel(self, panel_id: str) -> Optional[dict]:
        return self._load().get(panel_id)

    def create_panel(
        self,
        name: str,
        title: Optional[str] = None,
        description: Optional[str] = None,
        accent_color: str = DEFAULT_ACCENT_COLOR,
        dropdown_placeholder: str = "choose an option…",
    ) -> dict:
        panels = self._load()
        panel_id = _slugify(name, panels.keys())
        panel = {
            "id": panel_id,
            "title": str(title or name).strip() or panel_id,
            "description": str(description or "pick an option below to view details.").strip(),
            "footer": None,
            "accent_color": format_hex_color(accent_color),
            "image_url": None,
            "dropdown_placeholder": str(dropdown_placeholder or "choose an option…").strip(),
            "show_options": True,
            "channel_id": None,
            "message_id": None,
            "options": [],
        }
        panels[panel_id] = panel
        self._save(panels)
        return panel

    def update_panel(self, panel_id: str, **kwargs) -> Optional[dict]:
        panels = self._load()
        panel = panels.get(panel_id)
        if panel is None:
            return None
        for key in (
            "title",
            "description",
            "footer",
            "image_url",
            "dropdown_placeholder",
            "channel_id",
            "message_id",
        ):
            if key in kwargs:
                panel[key] = kwargs[key]
        if "accent_color" in kwargs:
            panel["accent_color"] = format_hex_color(kwargs["accent_color"])
        if "show_options" in kwargs:
            panel["show_options"] = bool(kwargs["show_options"])
        panels[panel_id] = panel
        self._save(panels)
        return panel

    def delete_panel(self, panel_id: str) -> bool:
        panels = self._load()
        if panel_id not in panels:
            return False
        del panels[panel_id]
        self._save(panels)
        return True

    def add_option(
        self,
        panel_id: str,
        label: str,
        description: Optional[str] = None,
        category: Optional[str] = None,
        emoji: Optional[str] = None,
        response_title: Optional[str] = None,
        response_body: str = "",
        response_color: Optional[str] = None,
        response_image_url: Optional[str] = None,
        button_label: Optional[str] = None,
        button_url: Optional[str] = None,
    ) -> Optional[dict]:
        panels = self._load()
        panel = panels.get(panel_id)
        if panel is None:
            return None
        options = panel.setdefault("options", [])
        if len(options) >= 25:
            raise ValueError("discord dropdowns support up to 25 options per panel.")

        existing_ids = {opt.get("id", "") for opt in options}
        option_id = _slugify(label, existing_ids)
        clean_label = _truncate(label, 100, "option")
        option = {
            "id": option_id,
            "label": clean_label,
            "description": _truncate(description, 100, "") or None,
            "category": _truncate(category, 80, "") or None,
            "emoji": str(emoji or "").strip() or None,
            "response_title": _truncate(response_title or clean_label, 256, clean_label),
            "response_body": str(response_body or "").strip() or "no details added yet.",
            "response_color": format_hex_color(response_color or panel.get("accent_color")),
            "response_image_url": response_image_url or None,
            "button_label": _truncate(button_label, 80, "") or None,
            "button_url": button_url or None,
        }
        options.append(option)
        self._save(panels)
        return option

    def update_option(self, panel_id: str, option_id: str, **kwargs) -> Optional[dict]:
        panels = self._load()
        panel = panels.get(panel_id)
        if panel is None:
            return None
        option = next((opt for opt in panel.get("options", []) if opt.get("id") == option_id), None)
        if option is None:
            return None

        if "label" in kwargs and kwargs["label"] is not None:
            option["label"] = _truncate(kwargs["label"], 100, option["label"])
        if "description" in kwargs:
            option["description"] = _truncate(kwargs["description"], 100, "") or None
        if "category" in kwargs:
            option["category"] = _truncate(kwargs["category"], 80, "") or None
        if "emoji" in kwargs:
            option["emoji"] = str(kwargs["emoji"] or "").strip() or None
        if "response_title" in kwargs and kwargs["response_title"] is not None:
            option["response_title"] = _truncate(kwargs["response_title"], 256, option["label"])
        if "response_body" in kwargs and kwargs["response_body"] is not None:
            option["response_body"] = str(kwargs["response_body"]).strip() or "no details added yet."
        if "response_color" in kwargs:
            option["response_color"] = format_hex_color(kwargs["response_color"] or panel.get("accent_color"))
        if "response_image_url" in kwargs:
            option["response_image_url"] = kwargs["response_image_url"] or None
        if "button_label" in kwargs:
            option["button_label"] = _truncate(kwargs["button_label"], 80, "") or None
        if "button_url" in kwargs:
            option["button_url"] = kwargs["button_url"] or None

        self._save(panels)
        return option

    def remove_option(self, panel_id: str, option_id: str) -> bool:
        panels = self._load()
        panel = panels.get(panel_id)
        if panel is None:
            return False
        options = panel.get("options", [])
        filtered = [opt for opt in options if opt.get("id") != option_id]
        if len(filtered) == len(options):
            return False
        panel["options"] = filtered
        self._save(panels)
        return True

    def add_audio(
        self,
        panel_id: str,
        option_id: str,
        title: str,
        url: str,
        added_by: int,
        notes: Optional[str] = None,
    ) -> Optional[dict]:
        panels = self._load()
        panel = panels.get(panel_id)
        if panel is None:
            return None
        option = next((opt for opt in panel.get("options", []) if opt.get("id") == option_id), None)
        if option is None:
            return None
        audios = option.setdefault("audios", [])
        entry = {
            "title": _truncate(title, 120, "untitled audio"),
            "url": str(url).strip(),
            "notes": _truncate(notes, 200, "") or None,
            "added_by": int(added_by),
        }
        audios.append(entry)
        self._save(panels)
        return entry


store = PlaylistMakerStore()


def build_panel_container_text(panel: dict) -> str:
    sections = []
    title = str(panel.get("title") or "").strip()
    description = str(panel.get("description") or "").strip()
    footer = str(panel.get("footer") or "").strip()
    options = panel.get("options") or []

    if title:
        sections.append(f"## {title}")
    if description:
        sections.append(description)

    if panel.get("show_options", True) and options:
        lines = ["**options**"]
        for opt in options[:25]:
            prefix = f"{opt['emoji']} " if opt.get("emoji") else "• "
            desc = f" — {opt['description']}" if opt.get("description") else ""
            lines.append(f"{prefix}**{opt['label']}**{desc}")
        sections.append("\n".join(lines))

    if footer:
        sections.append(f"-# {footer}")

    return _truncate("\n\n".join(sections), MAX_CONTAINER_TEXT, "playlist panel")


class PlaylistResponseView(ui.LayoutView):
    """Ephemeral Components V2 card shown when a user picks an option from a panel."""

    def __init__(
        self,
        options: list[dict] | dict,
        current_index: int = 0,
        audio_page: int = 0,
    ):
        super().__init__(timeout=900.0)
        if isinstance(options, dict):
            options = [options]
        self.options_list = list(options)
        self.total_options = len(self.options_list)
        self.current_index = max(0, min(current_index, max(0, self.total_options - 1)))
        option = self.options_list[self.current_index]

        audios = list(option.get("audios") or [])
        if not audios and option.get("button_url"):
            audios = [{
                "title": option.get("button_label") or option.get("response_title") or "open playlist",
                "url": option["button_url"],
                "notes": None,
                "added_by": None,
            }]

        total_audio_pages = max(1, (len(audios) + AUDIOS_PER_PAGE - 1) // AUDIOS_PER_PAGE)
        self.audio_page = max(0, min(audio_page, total_audio_pages - 1))
        self.total_audio_pages = total_audio_pages

        accent = parse_hex_color(option.get("response_color")) or 0x2B2D31
        title = str(option.get("response_title") or option.get("label") or "playlist").strip()
        category = str(option.get("category") or "").strip()
        body = str(option.get("response_body") or "").strip()

        header_lines = [f"★ **{title}**"]
        if category:
            header_lines.append(f"category: {category}")
        if body and body != "no details added yet.":
            header_lines.append(body)

        children: list[ui.Item] = [
            ui.TextDisplay(_truncate("\n".join(header_lines), MAX_CONTAINER_TEXT, title)),
            ui.Separator(),
        ]

        image_url = option.get("response_image_url")
        if image_url and hasattr(ui, "MediaGallery") and hasattr(discord, "MediaGalleryItem"):
            try:
                children.append(ui.MediaGallery(discord.MediaGalleryItem(image_url)))
                children.append(ui.Separator())
            except Exception:
                pass

        if audios:
            start = self.audio_page * AUDIOS_PER_PAGE
            page_audios = audios[start : start + AUDIOS_PER_PAGE]
            for idx, entry in enumerate(page_audios):
                entry_title = _truncate(entry.get("title") or "audio", 200, "audio")
                entry_url = entry.get("url") or ""
                safe_url = entry_url if entry_url.startswith(("https://", "http://")) else None
                host = re.sub(r"^https?://(?:www\.)?", "", safe_url).split("/", 1)[0] if safe_url else "link"
                meta_parts = [host]
                if entry.get("notes"):
                    meta_parts.append(entry["notes"])
                if entry.get("added_by"):
                    meta_parts.append(f"<@{entry['added_by']}>")
                link_btn = ui.Button(
                    label="view link" if safe_url else "unavailable",
                    style=discord.ButtonStyle.link if safe_url else discord.ButtonStyle.secondary,
                    url=safe_url,
                    disabled=not safe_url,
                )
                children.append(
                    ui.Section(
                        ui.TextDisplay(f"**{entry_title}**\n⤷ {' • '.join(meta_parts)}"),
                        accessory=link_btn,
                    )
                )
                if idx < len(page_audios) - 1:
                    children.append(ui.Separator())
            children.append(ui.Separator())
        else:
            children.append(ui.TextDisplay("-# no links or audios added yet."))
            children.append(ui.Separator())

        at_first = self.current_index <= 0 and self.audio_page <= 0
        at_last = (
            self.current_index >= self.total_options - 1
            and self.audio_page >= self.total_audio_pages - 1
        )
        prev_btn = ui.Button(
            label="previous",
            style=discord.ButtonStyle.secondary,
            custom_id="bot3:playlist_resp_previous",
            disabled=at_first,
        )
        next_btn = ui.Button(
            label="next",
            style=discord.ButtonStyle.secondary,
            custom_id="bot3:playlist_resp_next",
            disabled=at_last,
        )
        prev_btn.callback = self.previous_option
        next_btn.callback = self.next_option
        children.append(ui.ActionRow(prev_btn, next_btn))

        self.add_item(ui.Container(*children, accent_color=accent))

        footer_bits = []
        if self.total_options > 1:
            footer_bits.append(f"playlist {self.current_index + 1}/{self.total_options}")
        if total_audio_pages > 1:
            footer_bits.append(f"page {self.audio_page + 1}/{total_audio_pages}")
        if audios:
            footer_bits.append(f"{len(audios)} link(s)")
        footer_text = f"-# {' • '.join(footer_bits)}" if footer_bits else "-# playlist"
        self.add_item(ui.Container(ui.TextDisplay(footer_text), accent_color=accent))

    async def previous_option(self, interaction: discord.Interaction):
        if self.audio_page > 0:
            await self._show_page(interaction, self.current_index, self.audio_page - 1)
            return
        prev_idx = max(0, self.current_index - 1)
        prev_audios = self.options_list[prev_idx].get("audios") or []
        prev_last_page = max(0, ((len(prev_audios) + AUDIOS_PER_PAGE - 1) // AUDIOS_PER_PAGE) - 1)
        await self._show_page(interaction, prev_idx, prev_last_page)

    async def next_option(self, interaction: discord.Interaction):
        if self.audio_page < self.total_audio_pages - 1:
            await self._show_page(interaction, self.current_index, self.audio_page + 1)
            return
        next_idx = min(self.total_options - 1, self.current_index + 1)
        await self._show_page(interaction, next_idx, 0)

    async def _show_page(self, interaction: discord.Interaction, index: int, audio_page: int):
        view = PlaylistResponseView(self.options_list, current_index=index, audio_page=audio_page)
        await interaction.response.edit_message(view=view)
        self.stop()


class PlaylistPanelSelect(ui.Select):
    """Persistent dropdown attached to a custom Components V2 panel."""

    def __init__(self, panel: dict):
        self.panel_id = panel["id"]
        options_data = panel.get("options") or []
        select_options = []
        for opt in options_data[:25]:
            kwargs: dict[str, Any] = {
                "label": _truncate(opt.get("label"), 100, "option"),
                "value": opt["id"],
            }
            if opt.get("description"):
                kwargs["description"] = _truncate(opt["description"], 100, "")
            if opt.get("emoji"):
                kwargs["emoji"] = opt["emoji"]
            try:
                select_options.append(discord.SelectOption(**kwargs))
            except Exception:
                kwargs.pop("emoji", None)
                select_options.append(discord.SelectOption(**kwargs))

        super().__init__(
            custom_id=f"bot3:playlist_select:{self.panel_id}",
            placeholder=_truncate(panel.get("dropdown_placeholder"), 150, "choose an option…"),
            min_values=1,
            max_values=1,
            options=select_options if select_options else [discord.SelectOption(label="no options added yet", value="__empty__")],
        )

    async def callback(self, interaction: discord.Interaction):
        selected = self.values[0]
        if selected == "__empty__":
            await interaction.response.send_message(
                "no options have been added to this panel yet. use `/playlistmaker` to add some!",
                ephemeral=True,
            )
            return

        panel = store.get_panel(self.panel_id)
        if not panel:
            await interaction.response.send_message("this panel no longer exists.", ephemeral=True)
            return

        options = panel.get("options", [])
        selected_index = next((idx for idx, opt in enumerate(options) if opt.get("id") == selected), None)
        if selected_index is None:
            await interaction.response.send_message(
                "that option was removed or updated. please ask staff to refresh the panel.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            view=PlaylistResponseView(options, current_index=selected_index),
            ephemeral=True,
        )


class PlaylistPanelView(ui.LayoutView):
    """Persistent Components V2 panel with custom text, media, and dropdown."""

    def __init__(self, panel: dict):
        super().__init__(timeout=None)
        accent = parse_hex_color(panel.get("accent_color")) or 0x2B2D31
        children: list[ui.Item] = [ui.TextDisplay(build_panel_container_text(panel))]

        image_url = panel.get("image_url")
        if image_url and hasattr(ui, "MediaGallery") and hasattr(discord, "MediaGalleryItem"):
            try:
                children.append(ui.MediaGallery(discord.MediaGalleryItem(image_url)))
            except Exception:
                pass

        children.append(ui.Separator())
        children.append(ui.ActionRow(PlaylistPanelSelect(panel)))
        self.add_item(ui.Container(*children, accent_color=accent))


def register_playlist_views(client: discord.Client) -> None:
    """Register all saved playlist panels as persistent views on startup."""
    for panel in store.list_panels():
        client.add_view(PlaylistPanelView(panel))


async def refresh_live_playlist_panel(client: discord.Client, panel_id: str) -> tuple[bool, str]:
    panel = store.get_panel(panel_id)
    if not panel:
        return False, "panel not found."
    channel_id = panel.get("channel_id")
    message_id = panel.get("message_id")
    if not channel_id or not message_id:
        return False, "not posted yet — click **post / update panel** to post it."

    channel = client.get_channel(channel_id)
    if channel is None:
        try:
            channel = await client.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            channel = None
    if channel is None or not isinstance(channel, discord.abc.Messageable):
        return False, "the recorded channel is unavailable. click **post / update panel** to repost."

    try:
        message = await channel.fetch_message(message_id)
    except discord.NotFound:
        return False, "the live panel message was deleted. click **post / update panel** to repost."
    except (discord.Forbidden, discord.HTTPException) as error:
        return False, f"couldn't fetch live message ({error})."

    view = PlaylistPanelView(panel)
    try:
        await message.edit(view=view)
        client.add_view(view)
        return True, f"updated live panel in <#{channel_id}>."
    except (discord.Forbidden, discord.HTTPException) as error:
        return False, f"couldn't edit live message ({error})."


class NewPanelModal(ui.Modal, title="create new dropdown panel"):
    panel_name = ui.TextInput(label="panel name / id", placeholder="e.g. playlists, scenepack-packs", max_length=48)
    panel_title = ui.TextInput(label="panel title", placeholder="e.g. starbound playlists", max_length=256)
    panel_description = ui.TextInput(
        label="panel description",
        style=discord.TextStyle.paragraph,
        default="pick an option below to view details.",
        max_length=2000,
    )
    accent_color = ui.TextInput(label="accent hex color", default=DEFAULT_ACCENT_COLOR, max_length=7)
    dropdown_placeholder = ui.TextInput(label="dropdown placeholder", default="choose an option…", max_length=150)

    async def on_submit(self, interaction: discord.Interaction):
        if parse_hex_color(self.accent_color.value) is None:
            await interaction.response.send_message("accent color must be a 6-digit hex like `#2b2d31`.", ephemeral=True)
            return
        panel = store.create_panel(
            name=self.panel_name.value,
            title=self.panel_title.value,
            description=self.panel_description.value,
            accent_color=self.accent_color.value,
            dropdown_placeholder=self.dropdown_placeholder.value,
        )
        interaction.client.add_view(PlaylistPanelView(panel))
        await interaction.response.edit_message(
            view=PlaylistBuilderView(panel["id"], status_note=f"created panel `{panel['id']}`!")
        )


class EditPanelModal(ui.Modal, title="edit dropdown panel"):
    panel_title = ui.TextInput(label="panel title", max_length=256)
    panel_description = ui.TextInput(label="panel description", style=discord.TextStyle.paragraph, max_length=2000)
    accent_color = ui.TextInput(label="accent hex color", max_length=7)
    image_url = ui.TextInput(label="banner image url (blank to remove)", required=False, max_length=1000)
    footer = ui.TextInput(label="footer note (blank to remove)", required=False, max_length=300)

    def __init__(self, panel: dict):
        super().__init__()
        self.panel_id = panel["id"]
        self.panel_title.default = panel.get("title") or ""
        self.panel_description.default = panel.get("description") or ""
        self.accent_color.default = format_hex_color(panel.get("accent_color"))
        self.image_url.default = panel.get("image_url") or ""
        self.footer.default = panel.get("footer") or ""

    async def on_submit(self, interaction: discord.Interaction):
        if parse_hex_color(self.accent_color.value) is None:
            await interaction.response.send_message("accent color must be a 6-digit hex like `#2b2d31`.", ephemeral=True)
            return
        try:
            cleaned_image = normalize_http_url(self.image_url.value)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return

        await interaction.response.defer()
        store.update_panel(
            self.panel_id,
            title=self.panel_title.value.strip(),
            description=self.panel_description.value.strip(),
            accent_color=self.accent_color.value,
            image_url=cleaned_image,
            footer=self.footer.value.strip() or None,
        )
        _, note = await refresh_live_playlist_panel(interaction.client, self.panel_id)
        await interaction.edit_original_response(
            view=PlaylistBuilderView(self.panel_id, status_note=f"panel saved ({note})")
        )


class EditDropdownModal(ui.Modal, title="edit dropdown placeholder"):
    placeholder = ui.TextInput(label="dropdown placeholder text", max_length=150)

    def __init__(self, panel: dict):
        super().__init__()
        self.panel_id = panel["id"]
        self.placeholder.default = panel.get("dropdown_placeholder") or "choose an option…"

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        store.update_panel(self.panel_id, dropdown_placeholder=self.placeholder.value.strip() or "choose an option…")
        _, note = await refresh_live_playlist_panel(interaction.client, self.panel_id)
        await interaction.edit_original_response(
            view=PlaylistBuilderView(self.panel_id, status_note=f"dropdown updated ({note})")
        )


class OptionDetailsModal(ui.Modal, title="option details — step 2/2"):
    """Second modal for filling out multiple links, category, and description."""

    links = ui.TextInput(
        label="links (one per line, or title | url)",
        placeholder="Chill Mix | https://open.spotify.com/...\nhttps://youtube.com/...",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=2000,
    )
    category = ui.TextInput(
        label="category",
        placeholder="e.g. chill, edits, phonk",
        required=False,
        max_length=80,
    )
    response_body = ui.TextInput(
        label="description",
        placeholder="playlist description, tracklist, or notes",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=2000,
    )
    response_image_url = ui.TextInput(
        label="cover image url (optional)",
        required=False,
        max_length=1000,
    )

    def __init__(self, panel_id: str, option: dict):
        super().__init__()
        self.panel_id = panel_id
        self.option_id = option["id"]
        existing_links = [
            f"{a['title']} | {a['url']}" if a.get("title") else a["url"]
            for a in (option.get("audios") or [])
            if a.get("url")
        ]
        if not existing_links and option.get("button_url"):
            existing_links = [option["button_url"]]
        self.links.default = "\n".join(existing_links)[:2000]
        self.category.default = option.get("category") or ""
        raw_body = option.get("response_body") or ""
        self.response_body.default = "" if raw_body == "no details added yet." else raw_body
        self.response_image_url.default = option.get("response_image_url") or ""

    async def on_submit(self, interaction: discord.Interaction):
        try:
            parsed_links = parse_links_block(self.links.value, added_by=interaction.user.id)
            cleaned_image = normalize_http_url(self.response_image_url.value)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return

        await interaction.response.defer()
        panels = store._load()
        panel = panels.get(self.panel_id)
        option = next((opt for opt in (panel or {}).get("options", []) if opt.get("id") == self.option_id), None)
        if option is not None:
            option["category"] = _truncate(self.category.value, 80, "") or None
            option["response_body"] = str(self.response_body.value or "").strip() or "no details added yet."
            option["response_image_url"] = cleaned_image
            option["audios"] = parsed_links
            option["button_url"] = None
            store._save(panels)

        _, note = await refresh_live_playlist_panel(interaction.client, self.panel_id)
        label = option["label"] if option else self.option_id
        await interaction.edit_original_response(
            view=PlaylistBuilderView(
                self.panel_id,
                status_note=f"saved {len(parsed_links)} link(s) for `{label}` ({note})",
            )
        )


class OptionDetailsPromptView(ui.LayoutView):
    """Bridge view after Modal 1 so the user can open Modal 2 (link, category, description)."""

    def __init__(self, panel_id: str, option: dict, status_note: str):
        super().__init__(timeout=300.0)
        self.panel_id = panel_id
        self.option_id = option["id"]

        next_btn = ui.Button(label="next: add link & description", style=discord.ButtonStyle.primary)
        done_btn = ui.Button(label="done / back to builder", style=discord.ButtonStyle.secondary)
        next_btn.callback = self._open_next_modal
        done_btn.callback = self._back_to_builder

        self.add_item(
            ui.Container(
                ui.TextDisplay(
                    f"## {option['label']} — step 1 saved\n"
                    f"{status_note}\n\n"
                    "click **next: add link & description** to fill out the link, category, and description."
                ),
                ui.Separator(),
                ui.ActionRow(next_btn, done_btn),
                accent_color=parse_hex_color(option.get("response_color")) or 0x2B2D31,
            )
        )

    async def _open_next_modal(self, interaction: discord.Interaction):
        panel = store.get_panel(self.panel_id)
        option = next((opt for opt in (panel or {}).get("options", []) if opt.get("id") == self.option_id), None)
        if not option:
            await interaction.response.edit_message(
                view=PlaylistBuilderView(self.panel_id, status_note="option not found.")
            )
            return
        await interaction.response.send_modal(OptionDetailsModal(self.panel_id, option))

    async def _back_to_builder(self, interaction: discord.Interaction):
        await interaction.response.edit_message(view=PlaylistBuilderView(self.panel_id))


class OptionModal(ui.Modal):
    """Step 1 modal for adding or editing a dropdown option."""

    option_label = ui.TextInput(label="dropdown option label", placeholder="e.g. late night vibes", max_length=100)
    category = ui.TextInput(label="category (optional)", placeholder="e.g. chill, edits, phonk", required=False, max_length=80)
    option_description = ui.TextInput(
        label="dropdown short description (optional)",
        required=False,
        max_length=100,
    )
    response_title = ui.TextInput(
        label="response card title (optional)",
        placeholder="defaults to option label",
        required=False,
        max_length=256,
    )

    def __init__(self, panel_id: str, existing_option: Optional[dict] = None):
        super().__init__(title="edit option — step 1/2" if existing_option else "add option — step 1/2")
        self.panel_id = panel_id
        self.option_id = existing_option["id"] if existing_option else None
        if existing_option:
            self.option_label.default = existing_option.get("label") or ""
            self.category.default = existing_option.get("category") or ""
            self.option_description.default = existing_option.get("description") or ""
            self.response_title.default = existing_option.get("response_title") or ""

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        if self.option_id:
            option = store.update_option(
                self.panel_id,
                self.option_id,
                label=self.option_label.value,
                category=self.category.value,
                description=self.option_description.value,
                response_title=self.response_title.value or self.option_label.value,
            )
            action_note = f"updated option `{self.option_label.value.strip()}`"
        else:
            try:
                option = store.add_option(
                    self.panel_id,
                    label=self.option_label.value,
                    category=self.category.value,
                    description=self.option_description.value,
                    response_title=self.response_title.value or self.option_label.value,
                )
            except ValueError as error:
                await interaction.followup.send(str(error), ephemeral=True)
                return
            action_note = f"added option `{self.option_label.value.strip()}`"

        _, note = await refresh_live_playlist_panel(interaction.client, self.panel_id)
        if option is None:
            await interaction.edit_original_response(
                view=PlaylistBuilderView(self.panel_id, status_note="panel or option not found.")
            )
            return
        await interaction.edit_original_response(
            view=OptionDetailsPromptView(self.panel_id, option, status_note=f"{action_note} ({note})")
        )


class OptionStyleModal(ui.Modal, title="edit option card style"):
    emoji = ui.TextInput(label="dropdown emoji (blank to remove)", required=False, max_length=32)
    response_color = ui.TextInput(label="response card hex color", default=DEFAULT_ACCENT_COLOR, max_length=7)
    response_image_url = ui.TextInput(label="cover image url (blank to remove)", required=False, max_length=1000)
    button_label = ui.TextInput(label="link button label", default="open playlist", required=False, max_length=80)

    def __init__(self, panel_id: str, option: dict):
        super().__init__()
        self.panel_id = panel_id
        self.option_id = option["id"]
        self.emoji.default = option.get("emoji") or ""
        self.response_color.default = format_hex_color(option.get("response_color"))
        self.response_image_url.default = option.get("response_image_url") or ""
        self.button_label.default = option.get("button_label") or "open playlist"

    async def on_submit(self, interaction: discord.Interaction):
        if parse_hex_color(self.response_color.value) is None:
            await interaction.response.send_message("color must be a 6-digit hex like `#2b2d31`.", ephemeral=True)
            return
        try:
            cleaned_image = normalize_http_url(self.response_image_url.value)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return

        await interaction.response.defer()
        store.update_option(
            self.panel_id,
            self.option_id,
            emoji=self.emoji.value,
            response_color=self.response_color.value,
            response_image_url=cleaned_image,
            button_label=self.button_label.value.strip() or "open playlist",
        )
        _, note = await refresh_live_playlist_panel(interaction.client, self.panel_id)
        await interaction.edit_original_response(
            view=PlaylistBuilderView(self.panel_id, status_note=f"option style updated ({note})")
        )


class OptionPickerView(ui.LayoutView):
    """Inline V2 picker to edit, style, or remove an option from a panel."""

    def __init__(self, panel: dict, mode: str):
        super().__init__(timeout=180.0)
        self.panel_id = panel["id"]
        self.mode = mode
        options = panel.get("options") or []
        select = ui.Select(
            placeholder=f"pick an option to {mode}…",
            options=[
                discord.SelectOption(
                    label=_truncate(opt["label"], 100, "option"),
                    value=opt["id"],
                    description=_truncate(opt.get("description"), 100, "") or None,
                )
                for opt in options[:25]
            ],
        )
        select.callback = self._on_pick
        back_btn = ui.Button(label="back", style=discord.ButtonStyle.secondary)
        back_btn.callback = self._on_back

        container = ui.Container(
            ui.TextDisplay(f"## {mode} option\nchoose an option from `{panel['id']}`:"),
            ui.ActionRow(select),
            ui.ActionRow(back_btn),
            accent_color=parse_hex_color(panel.get("accent_color")) or 0x2B2D31,
        )
        self.add_item(container)

    async def _on_back(self, interaction: discord.Interaction):
        await interaction.response.edit_message(view=PlaylistBuilderView(self.panel_id))

    async def _on_pick(self, interaction: discord.Interaction):
        option_id = interaction.data["values"][0]
        panel = store.get_panel(self.panel_id)
        option = next((opt for opt in (panel or {}).get("options", []) if opt.get("id") == option_id), None)
        if not option:
            await interaction.response.edit_message(
                view=PlaylistBuilderView(self.panel_id, status_note="option not found.")
            )
            return

        if self.mode == "edit":
            await interaction.response.send_modal(OptionModal(self.panel_id, existing_option=option))
        elif self.mode == "style":
            await interaction.response.send_modal(OptionStyleModal(self.panel_id, option=option))
        elif self.mode == "remove":
            await interaction.response.defer()
            store.remove_option(self.panel_id, option_id)
            _, note = await refresh_live_playlist_panel(interaction.client, self.panel_id)
            await interaction.edit_original_response(
                view=PlaylistBuilderView(self.panel_id, status_note=f"removed `{option['label']}` ({note})")
            )


class PlaylistBuilderView(ui.LayoutView):
    """Interactive Components V2 no-code builder for custom dropdown panels."""

    def __init__(self, panel_id: Optional[str] = None, status_note: Optional[str] = None):
        super().__init__(timeout=600.0)
        panels = store.list_panels()
        panel = store.get_panel(panel_id) if panel_id else (panels[0] if panels else None)
        self.panel_id = panel["id"] if panel else None

        if panel is None:
            summary = (
                "## playlist maker (components v2)\n"
                "you don't have any custom dropdown panels yet.\n\n"
                "click **new panel** below to create your first panel!"
            )
            if status_note:
                summary += f"\n\n-# {status_note}"
            new_btn = ui.Button(label="new panel", style=discord.ButtonStyle.primary)
            new_btn.callback = self._new_panel
            self.add_item(
                ui.Container(
                    ui.TextDisplay(summary),
                    ui.Separator(),
                    ui.ActionRow(new_btn),
                    accent_color=0x2B2D31,
                )
            )
            return

        options = panel.get("options") or []
        live_location = (
            f"<#{panel['channel_id']}> (`{panel['message_id']}`)"
            if panel.get("channel_id") and panel.get("message_id")
            else "not posted yet"
        )
        summary_lines = [
            f"## playlist maker — `{panel['id']}`",
            status_note or "edit this Components V2 dropdown panel and its options below without touching code.",
            f"**title:** {panel.get('title')}\n"
            f"**color:** `{format_hex_color(panel.get('accent_color'))}` • "
            f"**options list:** {'on' if panel.get('show_options', True) else 'off'} • "
            f"**options:** {len(options)}/25\n"
            f"**placeholder:** {panel.get('dropdown_placeholder')}\n"
            f"**live message:** {live_location}",
        ]
        accent = parse_hex_color(panel.get("accent_color")) or 0x2B2D31

        new_btn = ui.Button(label="new panel", style=discord.ButtonStyle.secondary)
        edit_btn = ui.Button(label="edit panel", style=discord.ButtonStyle.primary)
        dropdown_btn = ui.Button(label="edit dropdown", style=discord.ButtonStyle.secondary)
        toggle_btn = ui.Button(label="toggle list", style=discord.ButtonStyle.secondary)
        post_btn = ui.Button(label="post / update panel", style=discord.ButtonStyle.success)

        add_opt_btn = ui.Button(label="add option", style=discord.ButtonStyle.primary)
        edit_opt_btn = ui.Button(label="edit option", style=discord.ButtonStyle.secondary, disabled=not options)
        style_opt_btn = ui.Button(label="style option", style=discord.ButtonStyle.secondary, disabled=not options)
        rem_opt_btn = ui.Button(label="remove option", style=discord.ButtonStyle.danger, disabled=not options)
        del_panel_btn = ui.Button(label="delete panel", style=discord.ButtonStyle.danger)

        new_btn.callback = self._new_panel
        edit_btn.callback = self._edit_panel
        dropdown_btn.callback = self._edit_dropdown
        toggle_btn.callback = self._toggle_list
        post_btn.callback = self._post_or_update
        add_opt_btn.callback = self._add_option
        edit_opt_btn.callback = self._edit_option
        style_opt_btn.callback = self._style_option
        rem_opt_btn.callback = self._remove_option
        del_panel_btn.callback = self._delete_panel

        children: list[ui.Item] = [
            ui.TextDisplay(_truncate("\n\n".join(summary_lines), MAX_CONTAINER_TEXT, "playlist maker")),
            ui.Separator(),
            ui.ActionRow(new_btn, edit_btn, dropdown_btn, toggle_btn, post_btn),
            ui.ActionRow(add_opt_btn, edit_opt_btn, style_opt_btn, rem_opt_btn, del_panel_btn),
        ]

        if len(panels) > 1:
            switcher = ui.Select(
                placeholder="switch panel…",
                options=[
                    discord.SelectOption(
                        label=_truncate(p.get("title") or p["id"], 100, p["id"]),
                        value=p["id"],
                        description=f"{len(p.get('options') or [])} options",
                        default=(p["id"] == panel["id"]),
                    )
                    for p in panels[:25]
                ],
            )
            switcher.callback = self._switch_panel
            children.append(ui.ActionRow(switcher))

        self.add_item(ui.Container(*children, accent_color=accent))

    async def _new_panel(self, interaction: discord.Interaction):
        await interaction.response.send_modal(NewPanelModal())

    async def _edit_panel(self, interaction: discord.Interaction):
        panel = store.get_panel(self.panel_id or "")
        if not panel:
            await interaction.response.edit_message(view=PlaylistBuilderView(status_note="panel not found."))
            return
        await interaction.response.send_modal(EditPanelModal(panel))

    async def _edit_dropdown(self, interaction: discord.Interaction):
        panel = store.get_panel(self.panel_id or "")
        if not panel:
            await interaction.response.edit_message(view=PlaylistBuilderView(status_note="panel not found."))
            return
        await interaction.response.send_modal(EditDropdownModal(panel))

    async def _toggle_list(self, interaction: discord.Interaction):
        panel = store.get_panel(self.panel_id or "")
        if not panel:
            return
        await interaction.response.defer()
        new_val = not bool(panel.get("show_options", True))
        store.update_panel(panel["id"], show_options=new_val)
        _, note = await refresh_live_playlist_panel(interaction.client, panel["id"])
        await interaction.edit_original_response(
            view=PlaylistBuilderView(panel["id"], status_note=f"options list {'on' if new_val else 'off'} ({note})")
        )

    async def _post_or_update(self, interaction: discord.Interaction):
        panel = store.get_panel(self.panel_id or "")
        if not panel or not isinstance(interaction.channel, discord.abc.Messageable):
            return
        await interaction.response.defer()
        refreshed, _ = await refresh_live_playlist_panel(interaction.client, panel["id"])
        if refreshed:
            await interaction.edit_original_response(
                view=PlaylistBuilderView(panel["id"], status_note=f"updated live panel in <#{panel['channel_id']}>!")
            )
            return

        view = PlaylistPanelView(panel)
        try:
            sent = await interaction.channel.send(view=view)
        except discord.Forbidden:
            await interaction.edit_original_response(
                view=PlaylistBuilderView(panel["id"], status_note="i can't send messages in this channel.")
            )
            return
        interaction.client.add_view(view)
        store.update_panel(panel["id"], channel_id=interaction.channel.id, message_id=sent.id)
        await interaction.edit_original_response(
            view=PlaylistBuilderView(panel["id"], status_note=f"posted live panel in {interaction.channel.mention}!")
        )

    async def _add_option(self, interaction: discord.Interaction):
        if not self.panel_id:
            return
        await interaction.response.send_modal(OptionModal(self.panel_id))

    async def _edit_option(self, interaction: discord.Interaction):
        panel = store.get_panel(self.panel_id or "")
        if panel and panel.get("options"):
            await interaction.response.edit_message(view=OptionPickerView(panel, "edit"))

    async def _style_option(self, interaction: discord.Interaction):
        panel = store.get_panel(self.panel_id or "")
        if panel and panel.get("options"):
            await interaction.response.edit_message(view=OptionPickerView(panel, "style"))

    async def _remove_option(self, interaction: discord.Interaction):
        panel = store.get_panel(self.panel_id or "")
        if panel and panel.get("options"):
            await interaction.response.edit_message(view=OptionPickerView(panel, "remove"))

    async def _delete_panel(self, interaction: discord.Interaction):
        if not self.panel_id:
            return
        await interaction.response.defer()
        deleted_id = self.panel_id
        store.delete_panel(deleted_id)
        await interaction.edit_original_response(
            view=PlaylistBuilderView(status_note=f"deleted panel `{deleted_id}`.")
        )

    async def _switch_panel(self, interaction: discord.Interaction):
        selected_id = interaction.data["values"][0]
        await interaction.response.edit_message(view=PlaylistBuilderView(selected_id))


def _has_playlist_contributor_access(interaction: discord.Interaction, owner_id: int) -> bool:
    if interaction.user.id == owner_id:
        return True
    if not isinstance(interaction.user, discord.Member):
        return False
    return any(role.id == PLAYLIST_CONTRIBUTOR_ROLE_ID for role in interaction.user.roles)


def register_playlist_commands(
    client: discord.Client,
    admin_check=None,
    owner_id: int = 849354637861191742,
) -> None:
    """Register /playlistmaker (owner only) and /playlistadd (role + owner) on Bot3."""

    @client.tree.command(
        name="playlistmaker",
        description="(owner only) create and edit custom Components V2 dropdown panels without code.",
    )
    @app_commands.describe(panel="optional existing panel to open in the builder")
    async def playlistmaker(interaction: discord.Interaction, panel: Optional[str] = None):
        if interaction.user.id != owner_id:
            await interaction.response.send_message(
                "only the bot owner can create or edit playlist panels.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(view=PlaylistBuilderView(panel), ephemeral=True)

    @playlistmaker.autocomplete("panel")
    async def playlistmaker_panel_autocomplete(
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        query = current.lower().strip()
        return [
            app_commands.Choice(name=f"{p.get('title', p['id'])} ({p['id']})"[:100], value=p["id"])
            for p in store.list_panels()
            if not query or query in p["id"].lower() or query in str(p.get("title", "")).lower()
        ][:25]

    @client.tree.command(
        name="playlistshow",
        description="(owner only) post or repost a custom playlist dropdown panel in a channel.",
    )
    @app_commands.describe(
        panel="the playlist panel to display",
        channel="channel to post in (defaults to this channel)",
    )
    async def playlistshow(
        interaction: discord.Interaction,
        panel: str,
        channel: Optional[discord.TextChannel] = None,
    ):
        if interaction.user.id != owner_id:
            await interaction.response.send_message(
                "only the bot owner can post playlist panels.",
                ephemeral=True,
            )
            return

        panel_data = store.get_panel(panel)
        if not panel_data:
            await interaction.response.send_message(f"playlist panel `{panel}` was not found.", ephemeral=True)
            return

        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message("choose a server text channel.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        view = PlaylistPanelView(panel_data)
        try:
            sent = await target.send(view=view)
        except discord.Forbidden:
            await interaction.followup.send(f"i don't have permission to send messages in {target.mention}.", ephemeral=True)
            return

        client.add_view(view)
        store.update_panel(panel_data["id"], channel_id=target.id, message_id=sent.id)
        await interaction.followup.send(
            f"posted `{panel_data.get('title', panel_data['id'])}` in {target.mention}!",
            ephemeral=True,
        )

    @playlistshow.autocomplete("panel")
    async def playlistshow_panel_autocomplete(
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        query = current.lower().strip()
        return [
            app_commands.Choice(name=f"{p.get('title', p['id'])} ({p['id']})"[:100], value=p["id"])
            for p in store.list_panels()
            if not query or query in p["id"].lower() or query in str(p.get("title", "")).lower()
        ][:25]

    @client.tree.command(
        name="playlistadd",
        description="submit an mp3 or audio link to a designated playlist.",
    )
    @app_commands.describe(
        panel="the playlist panel to add to",
        option="the specific playlist dropdown option to add your audio to",
        title="title of the song or edit audio",
        audio_url="link to the audio or mp3 (https://...)",
        audio_file="or upload an mp3 / audio file directly",
        notes="optional short note (e.g. bpm, credit)",
    )
    async def playlistadd(
        interaction: discord.Interaction,
        panel: str,
        option: str,
        title: str,
        audio_url: Optional[str] = None,
        audio_file: Optional[discord.Attachment] = None,
        notes: Optional[str] = None,
    ):
        if not _has_playlist_contributor_access(interaction, owner_id):
            await interaction.response.send_message(
                f"you need <@&{PLAYLIST_CONTRIBUTOR_ROLE_ID}> or owner access to use `/playlistadd`.",
                ephemeral=True,
            )
            return

        resolved_url = None
        if audio_file is not None:
            filename_lower = (audio_file.filename or "").lower()
            content_type = (audio_file.content_type or "").lower()
            if not (
                content_type.startswith("audio/")
                or filename_lower.endswith((".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac"))
            ):
                await interaction.response.send_message(
                    "please upload a valid audio file (`.mp3`, `.wav`, `.ogg`, `.m4a`, `.flac`, or `.aac`).",
                    ephemeral=True,
                )
                return
            resolved_url = audio_file.url
        elif audio_url:
            try:
                resolved_url = normalize_http_url(audio_url)
            except ValueError as error:
                await interaction.response.send_message(str(error), ephemeral=True)
                return

        if not resolved_url:
            await interaction.response.send_message(
                "please provide either an `audio_url` link or an `audio_file` attachment.",
                ephemeral=True,
            )
            return

        panel_data = store.get_panel(panel)
        if not panel_data:
            await interaction.response.send_message(f"playlist panel `{panel}` was not found.", ephemeral=True)
            return

        option_data = next((opt for opt in panel_data.get("options", []) if opt.get("id") == option), None)
        if not option_data:
            await interaction.response.send_message(
                f"option `{option}` was not found in `{panel_data.get('title', panel)}`.",
                ephemeral=True,
            )
            return

        entry = store.add_audio(
            panel_id=panel,
            option_id=option,
            title=title,
            url=resolved_url,
            added_by=interaction.user.id,
            notes=notes,
        )
        if entry is None:
            await interaction.response.send_message("could not save your audio submission.", ephemeral=True)
            return

        await interaction.response.send_message(
            f"added **[{entry['title']}]({entry['url']})** to **{option_data['label']}** in `{panel_data.get('title', panel)}`!",
            ephemeral=True,
        )

    @playlistadd.autocomplete("panel")
    async def playlistadd_panel_autocomplete(
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        query = current.lower().strip()
        return [
            app_commands.Choice(name=f"{p.get('title', p['id'])} ({p['id']})"[:100], value=p["id"])
            for p in store.list_panels()
            if not query or query in p["id"].lower() or query in str(p.get("title", "")).lower()
        ][:25]

    @playlistadd.autocomplete("option")
    async def playlistadd_option_autocomplete(
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        query = current.lower().strip()
        selected_panel = getattr(interaction.namespace, "panel", None)
        if selected_panel:
            panel_data = store.get_panel(selected_panel)
            options = panel_data.get("options", []) if panel_data else []
            return [
                app_commands.Choice(name=opt["label"][:100], value=opt["id"])
                for opt in options
                if not query or query in opt["label"].lower() or query in opt["id"].lower()
            ][:25]

        choices = []
        for p in store.list_panels():
            for opt in p.get("options", []):
                display = f"{opt['label']} ({p['id']})"
                if not query or query in display.lower():
                    choices.append(app_commands.Choice(name=display[:100], value=opt["id"]))
        return choices[:25]
