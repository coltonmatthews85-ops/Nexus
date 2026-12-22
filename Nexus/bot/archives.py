"""ARCHIVES — explicit conversation and quote preservation for NEXUS."""
from __future__ import annotations
import base64, io, re, secrets, asyncio, html as html_lib
from datetime import datetime, timezone
from typing import Any
import discord
from discord import app_commands

MAX_MESSAGES = 500
MAX_BYTES = 1_000_000
LINK_RE = re.compile(r"(?:https?://)?(?:canary\.|ptb\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)", re.I)
ID_RE = re.compile(r"^\d{15,25}$")

def bucket(management: Any, guild_id: int) -> dict:
    cfg = management.gcfg(guild_id)
    cfg.setdefault("archives", {"identity": {"display_name": "Archives", "avatar_url": None}, "archive_channel_id": None, "retention_days": 0})
    cfg.setdefault("archive_library", {"conversations": [], "quotes": []})
    cfg["archive_library"].setdefault("conversations", [])
    cfg["archive_library"].setdefault("quotes", [])
    return cfg

async def persist(management: Any) -> None:
    future = management.save_config(management.config)
    if future is not None:
        await asyncio.wrap_future(future)

def parse_ref(value: str) -> tuple[int | None, int]:
    # Accept plain snowflakes, Discord message links, and links wrapped in
    # Discord/Markdown angle brackets or pasted with surrounding text.
    raw = str(value or "").strip().strip("<>").strip()
    match = LINK_RE.search(raw)
    if match:
        return int(match.group(2)), int(match.group(3))
    id_match = re.search(r"(?<!\d)(\d{15,25})(?!\d)", raw)
    if id_match:
        return None, int(id_match.group(1))
    raise ValueError("I couldn't read that message reference. Paste the message's Copy Message Link URL or its numeric message ID.")

def archive_text(record: dict) -> str:
    """Render a conversation as a paginated, book-like chat archive."""
    esc = lambda value: html_lib.escape(str(value or ""), quote=True)
    entries = []
    for index, msg in enumerate(record.get("messages", []), 1):
        reply = msg.get("reply_to") or {}
        if reply:
            rid = f"reply-{index}"
            reply_author = esc(reply.get("author_name", "Unknown"))
            reply_content = esc(reply.get("content") or "[No text content]").replace("\\n", "<br>")
            reply_link = reply.get("jump_url", "")
            link_html = f'<a href="{esc(reply_link)}" target="_blank" rel="noopener">Open original ↗</a>' if reply_link.startswith("https://discord.com/channels/") else ""
            entries.append(
                f'<article class="reply-entry"><button class="reply-toggle" type="button" aria-expanded="false" aria-controls="{rid}"><span class="arrow">›</span> Replying to <b>{reply_author}</b></button><div class="reply-context" id="{rid}" hidden><p>{reply_content}</p>{link_html}</div></article>'
            )
        body = esc(msg.get("content") or "[No text content]").replace("\\n", "<br>")
        stamp = esc(msg.get("created_at", ""))
        jump = msg.get("jump_url", "")
        jump_html = f'<a class="jump" href="{esc(jump)}" target="_blank" rel="noopener">Open in Discord ↗</a>' if jump.startswith("https://discord.com/channels/") else ""
        entries.append(
            f'<article class="message"><header><b>{esc(msg.get("author_name", "Unknown"))}</b><small>{stamp}</small></header><p>{body}</p>{jump_html}</article>'
        )
    pages = [entries[i:i + 8] for i in range(0, len(entries), 8)] or [[]]
    panels = []
    for page_index, page in enumerate(pages):
        panels.append(f'<section class="page" data-page="{page_index}" {"hidden" if page_index else ""}>{"".join(page)}</section>')
    title = esc(record.get("title", "Conversation"))
    guild = esc(record.get("guild_name", ""))
    channel = esc(record.get("channel_name", ""))
    total_entries = len(entries)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · NEXUS Archives</title><style>
*{{box-sizing:border-box}}body{{margin:0;padding:30px 16px;background:radial-gradient(ellipse at top,#1c2b4b,#090d18 70%);color:#edf2ff;font:15px/1.65 "Times New Roman",Times,serif}}main{{max-width:820px;margin:auto}}.book{{padding:26px;border:1px solid #344461;border-radius:22px;background:linear-gradient(135deg,#263b61,#111a2c);box-shadow:0 22px 65px #0006}}.eyebrow{{color:#aebfff;letter-spacing:.18em;font-size:11px;font-weight:800}}h1{{font-size:clamp(26px,5vw,40px);line-height:1.15;margin:10px 0}}.meta,small{{color:#a5b2ca}}.shelf{{margin-top:22px;padding:14px;border:1px solid #344461;border-radius:16px;background:#0d1526;min-height:380px}}.page[hidden]{{display:none}}article{{padding:15px 17px;margin:10px 0;border:1px solid #283752;border-radius:13px;background:#111a2c}}header{{display:flex;gap:12px;align-items:baseline;border-bottom:1px solid #ffffff18;padding-bottom:8px}}small{{font-size:11px}}p{{overflow-wrap:anywhere;margin:12px 0}}a{{color:#bdceff}}.message{{border-left:3px solid #7089ce}}.reply-entry{{padding:0;background:#1a2740;border-color:#394d76}}.reply-toggle{{display:flex;align-items:center;gap:9px;width:100%;padding:14px 16px;border:0;background:transparent;color:#cbd8ff;text-align:left;font:inherit;cursor:pointer}}.reply-toggle b{{color:#fff}}.arrow{{display:inline-grid;place-items:center;width:23px;height:23px;border-radius:7px;background:#344b78;font-size:21px;line-height:1;transition:transform .16s}}.reply-toggle[aria-expanded="true"] .arrow{{transform:rotate(90deg)}}.reply-context{{padding:0 16px 13px 48px;color:#d5def2;font-size:13px}}.reply-context p{{margin:0 0 8px;padding:10px 12px;border-left:2px solid #91a8ef;background:#111a2c;border-radius:0 8px 8px 0}}.jump{{display:inline-block;font-size:12px;text-decoration:none;margin-top:2px}}.pager{{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-top:16px}}.pager button{{border:1px solid #3c527b;border-radius:10px;padding:10px 16px;background:#1a2946;color:#edf2ff;font:inherit;cursor:pointer}}.pager button:disabled{{opacity:.35;cursor:not-allowed}}#page-count{{font-size:13px;color:#b8c5df;font-variant-numeric:tabular-nums}}footer{{text-align:center;color:#8494b2;font-size:12px;padding:22px}}@media(max-width:600px){{body{{padding:14px 9px}}.book{{padding:18px}}.shelf{{padding:8px;min-height:340px}}article{{padding:12px}}.reply-entry{{padding:0}}.reply-context{{padding-left:38px}}}}
</style></head><body><main><div class="book"><div class="eyebrow">NEXUS ARCHIVES · CONVERSATION BOOK</div><h1>{title}</h1><div class="meta">{guild} · #{channel} · {len(record.get("messages", []))} messages · {total_entries} chat panels</div><div class="shelf">{"".join(panels)}</div><nav class="pager"><button id="previous" type="button" disabled>← Previous</button><span id="page-count">Page 1 of {len(pages)}</span><button id="next" type="button" {"disabled" if len(pages) <= 1 else ""}>Next →</button></nav></div><footer>Preserved by NEXUS Archives · {esc(record.get("id", ""))}</footer></main><script>
(function(){{
const pages=[...document.querySelectorAll(".page")];let current=0;
const previous=document.getElementById("previous"),next=document.getElementById("next"),counter=document.getElementById("page-count");
function showPage(n){{current=Math.max(0,Math.min(pages.length-1,n));pages.forEach((p,i)=>p.hidden=i!==current);previous.disabled=current===0;next.disabled=current===pages.length-1;counter.textContent="Page "+(current+1)+" of "+pages.length;}}
previous.addEventListener("click",()=>showPage(current-1));next.addEventListener("click",()=>showPage(current+1));
document.querySelectorAll(".reply-toggle").forEach(button=>button.addEventListener("click",()=>{{const open=button.getAttribute("aria-expanded")==="true";button.setAttribute("aria-expanded",String(!open));document.getElementById(button.getAttribute("aria-controls")).hidden=open;}}));
}})();
</script></body></html>"""

def identity_avatar_attachment(identity: dict) -> discord.File | None:
    avatar = identity.get("avatar_url")
    if isinstance(avatar, str) and avatar.startswith("data:image/png;base64,"):
        try:
            raw = base64.b64decode(avatar.split(",", 1)[1], validate=True)
            return discord.File(io.BytesIO(raw), filename="archives-avatar.png") if raw else None
        except Exception:
            return None
    return None


class ArchiveBookView(discord.ui.View):
    """Native Discord book reader with eight chat panels per page."""

    def __init__(self, record: dict):
        super().__init__(timeout=900)
        self.record = record
        self.entries = []
        for msg in record.get("messages", []):
            reply = msg.get("reply_to") or {}
            if reply:
                self.entries.append({"kind": "reply", "author": reply.get("author_name", "Unknown"),
                                     "content": reply.get("content") or "[No text content]",
                                     "url": reply.get("jump_url", ""), "stamp": "Original message"})
            attachments = msg.get("attachments") or []
            body = msg.get("content") or "[No text content]"
            if attachments:
                body += "\n" + "\n".join(f"Attachment: {a.get('filename', 'file')} — {a.get('url', '')}" for a in attachments[:5])
            self.entries.append({"kind": "message", "author": msg.get("author_name", "Unknown"),
                                 "content": body, "url": msg.get("jump_url", ""),
                                 "stamp": msg.get("created_at", "")})
        self.pages = [self.entries[i:i + 8] for i in range(0, len(self.entries), 8)] or [[]]
        self.page = 0
        self._sync_buttons()

    def _sync_buttons(self):
        for item in self.children:
            if item.label == "Previous":
                item.disabled = self.page <= 0
            elif item.label == "Next":
                item.disabled = self.page >= len(self.pages) - 1

    def make_embed(self):
        record = self.record
        embed = discord.Embed(
            title=f"📖 {str(record.get('title', 'Conversation'))[:240]}",
            description=f"**{record.get('guild_name', 'Server')}** · #{record.get('channel_name', 'unknown')}\n"
                        f"{len(record.get('messages', []))} messages · Page {self.page + 1} of {len(self.pages)}",
            color=discord.Color.from_rgb(120, 145, 255),
        )
        for entry in self.pages[self.page]:
            author = discord.utils.escape_markdown(str(entry["author"]))[:180]
            name = (f"↳ Replying to {author}" if entry["kind"] == "reply" else f"{author} · {entry['stamp']}")[:256]
            value = discord.utils.escape_mentions(str(entry["content"]))[:500]
            if entry["kind"] == "reply":
                # Make the exact message being replied to unmistakable.
                value = f"> **{author} wrote:**\n> " + value.replace("\n", "\n> ")
            if entry.get("url", "").startswith("https://discord.com/channels/"):
                value += f"\n[Open original message]({entry['url']})"
            embed.add_field(name=name or "Message", value=value or "[No text content]", inline=False)
        embed.set_footer(text=f"NEXUS Archives · {record.get('id', '')} · Use the arrows to turn pages")
        return embed

    @discord.ui.button(label="Previous", emoji="◀️", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(0, self.page - 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.make_embed(), view=self)

    @discord.ui.button(label="Next", emoji="▶️", style=discord.ButtonStyle.primary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = min(len(self.pages) - 1, self.page + 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.make_embed(), view=self)


class ArchiveLibrarySelect(discord.ui.Select):
    def __init__(self, view: "ArchiveLibraryView"):
        self.panel = view
        super().__init__(
            placeholder="Open a saved book or quote…",
            min_values=1, max_values=1,
            row=0,
            options=[
                discord.SelectOption(label=label[:100], value=value, description=desc[:100])
                for value, label, desc in view.entries[:25]
            ],
        )

    async def callback(self, interaction: discord.Interaction):
        kind, _, record_id = str(self.values[0]).partition(":")
        await self.panel.module.view_saved(interaction, record_id)


class ArchiveLibraryView(discord.ui.View):
    """Visual shelf for /archive list and the /nexus Control Center."""

    def __init__(self, module: "ArchivesModule", guild: discord.Guild, back_callback=None):
        super().__init__(timeout=600)
        self.module = module
        self.guild = guild
        self.entries: list[tuple[str, str, str]] = []
        library = bucket(module.management, guild.id)["archive_library"]
        for record in reversed(library.get("conversations", [])):
            title = str(record.get("title") or "Untitled book")
            desc = f"{len(record.get('messages') or [])} messages · #{record.get('channel_name', 'unknown')}"
            self.entries.append((f"c:{record.get('id')}", f"📖 {title}", desc))
        for record in reversed(library.get("quotes", [])):
            title = str(record.get("title") or "Untitled quote")
            desc = f"Quote · {record.get('author', 'Unknown')}"
            self.entries.append((f"q:{record.get('id')}", f"❝ {title}", desc))
        if self.entries:
            self.add_item(ArchiveLibrarySelect(self))
        refresh = discord.ui.Button(label="Refresh", emoji="✦", style=discord.ButtonStyle.secondary, row=1)

        async def do_refresh(interaction: discord.Interaction):
            fresh = ArchiveLibraryView(self.module, self.guild, back_callback=self._back_callback)
            await interaction.response.edit_message(embed=fresh.make_embed(), view=fresh)

        refresh.callback = do_refresh
        self.add_item(refresh)
        self._back_callback = back_callback
        if back_callback is not None:
            back = discord.ui.Button(label="Back to hub", emoji="↩", style=discord.ButtonStyle.secondary, row=1)

            async def go_back(interaction: discord.Interaction):
                await back_callback(interaction)

            back.callback = go_back
            self.add_item(back)

    def make_embed(self) -> discord.Embed:
        library = bucket(self.module.management, self.guild.id)["archive_library"]
        books = len(library.get("conversations", []))
        quotes = len(library.get("quotes", []))
        embed = discord.Embed(
            title="📚 Archive Library",
            description=(
                "A private library of conversations and quotes your server chose to keep.\n"
                "Pick an item below to open it right here in Discord."
            ),
            color=discord.Color.from_rgb(123, 92, 255),
        )
        embed.add_field(name="Conversation books", value=str(books), inline=True)
        embed.add_field(name="Quotes", value=str(quotes), inline=True)
        if self.entries:
            embed.add_field(name="On this shelf", value=f"{min(len(self.entries), 25)} most recent item(s)", inline=True)
            embed.set_footer(text="Save new items with /archive conversation, /quote, or the Quote message app")
        else:
            embed.add_field(
                name="Shelf is empty",
                value="Use `/archive conversation` with message links to save a book, or `/quote` to keep a line.",
                inline=False,
            )
            embed.set_footer(text="Add covers and manage your shelves on the Archive dashboard")
        return embed


def snapshot(message: discord.Message, reply_to: dict | None = None) -> dict:
    return {
        "id": str(message.id), "author_id": str(message.author.id),
        "author_name": str(message.author.display_name)[:100],
        "content": message.content or "",
        "created_at": message.created_at.astimezone(timezone.utc).isoformat(),
        "jump_url": message.jump_url, "reply_to": reply_to,
        "attachments": [{"filename": a.filename[:160], "url": a.url} for a in message.attachments[:10]],
    }

class ArchivesModule:
    def __init__(self, bot: discord.Client, management: Any):
        self.bot, self.management = bot, management
        self.group = app_commands.Group(name="archive", description="Save and retrieve server conversations.")

        @self.group.command(name="conversation", description="Save every message between two messages.")
        @app_commands.describe(first_message="Message link or ID to start the archive", last_message="Optional ending message; leave blank to archive only the first message", channel="Source channel when using IDs", title="Name of this book/page")
        @app_commands.checks.has_permissions(manage_messages=True)
        async def conversation(interaction: discord.Interaction, first_message: str, last_message: str | None = None, channel: discord.TextChannel | None = None, title: str | None = None):
            await self.save_conversation(interaction, first_message, last_message or first_message, channel, title)

        @self.group.command(name="list", description="List saved conversations and quotes.")
        async def list_saved(interaction: discord.Interaction):
            await self.list_saved(interaction)

        @self.group.command(name="search", description="Search saved conversations and quotes.")
        @app_commands.describe(query="Words to search for in saved titles, messages, and quotes")
        @app_commands.checks.has_permissions(manage_messages=True)
        async def search_saved(interaction: discord.Interaction, query: str):
            await self.search_saved(interaction, query)

        @self.group.command(name="view", description="Download a saved archive by its ID.")
        @app_commands.describe(archive_id="The short ID shown in the archive list")
        @app_commands.checks.has_permissions(manage_messages=True)
        async def view_saved(interaction: discord.Interaction, archive_id: str):
            await self.view_saved(interaction, archive_id)

        @self.group.command(name="unshelve", description="Recall a conversation book by its page name.")
        @app_commands.describe(page_name="The saved conversation's book/page name")
        @app_commands.checks.has_permissions(manage_messages=True)
        async def unshelve(interaction: discord.Interaction, page_name: str):
            await self.unshelve_saved(interaction, page_name)

        @self.group.command(name="delete", description="Delete a saved archive.")
        @app_commands.describe(archive_id="The short ID shown in the archive list")
        @app_commands.checks.has_permissions(manage_messages=True)
        async def delete_saved(interaction: discord.Interaction, archive_id: str):
            await self.delete_saved(interaction, archive_id)

        @bot.tree.command(name="quote", description="Save a message as a titled quote in Archives.")
        @app_commands.describe(title="Name this quote", message_id="Message ID or link", channel="Channel containing the message")
        async def quote(interaction: discord.Interaction, title: str, message_id: str | None = None, channel: discord.TextChannel | None = None):
            await self.quote_from_command(interaction, title, message_id, channel)

        # Keep the command object directly; tree lookups can return None when
        # command registration has been altered during module initialization.
        self.quote_command = quote

        async def quote_message_callback(interaction: discord.Interaction, message: discord.Message):
            if not interaction.guild or not self.management.gcfg(interaction.guild.id).get("enabled_modules", {}).get("archives", False):
                await interaction.response.send_message("ARCHIVES is disabled in this server. Enable it from the NEXUS website.", ephemeral=True)
                return
            await self.save_quote(interaction, message.content, source_message=message)

        self.quote_context = app_commands.ContextMenu(name="Quote message", callback=quote_message_callback)
        bot.tree.add_command(self.group)
        bot.tree.add_command(self.quote_context)

    async def archive_destination(self, interaction: discord.Interaction, *, require_attachments: bool = True):
        async def notify(message: str):
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)

        if not interaction.guild:
            await notify("Archives can only be used in a server.")
            return None
        cfg = bucket(self.management, interaction.guild.id)
        channel_id = cfg["archives"].get("archive_channel_id")
        channel = interaction.guild.get_channel(int(channel_id)) if str(channel_id or "").isdigit() else None
        if not isinstance(channel, discord.TextChannel):
            await notify("Set an Archive destination channel in the NEXUS Archives dashboard first.")
            return None
        perms = channel.permissions_for(interaction.guild.me)
        if not (perms.view_channel and perms.send_messages and (perms.attach_files or not require_attachments)):
            missing = "View Channel, Send Messages, and Attach Files" if require_attachments else "View Channel and Send Messages"
            await notify(f"I need {missing} in the Archive destination.")
            return None
        return cfg, channel

    async def save_conversation(self, interaction, first_ref, last_ref, source_channel, title):
        if not interaction.guild:
            await interaction.response.send_message("Archives can only be used in a server.", ephemeral=True); return
        # Raw message IDs do not contain a channel. If the user leaves the
        # optional channel blank, use the channel where /archive was invoked.
        source_channel = source_channel or interaction.channel
        try:
            first_channel, first_id = parse_ref(first_ref)
            last_channel, last_id = parse_ref(last_ref)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True); return
        if first_channel and last_channel and first_channel != last_channel:
            await interaction.response.send_message("Both links must point to the same channel.", ephemeral=True); return
        channel_id = first_channel or last_channel or (source_channel.id if source_channel else None)
        if not channel_id or (source_channel and source_channel.id != channel_id):
            await interaction.response.send_message("Provide a source channel, or use two message links from the same channel.", ephemeral=True); return
        channel = interaction.guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("That source channel is unavailable or is not a text channel.", ephemeral=True); return
        perms = channel.permissions_for(interaction.guild.me)
        if not (perms.view_channel and perms.read_message_history):
            await interaction.response.send_message("I need View Channel and Read Message History in the source channel.", ephemeral=True); return
        destination = await self.archive_destination(interaction)
        if destination is None:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            first = await channel.fetch_message(first_id)
            last = await channel.fetch_message(last_id)
            if first.created_at > last.created_at:
                raise ValueError("The first message must be older than the last message.")
            messages = [first]
            async for item in channel.history(after=first, before=last, oldest_first=True, limit=MAX_MESSAGES - 1):
                messages.append(item)
            if first.id != last.id:
                messages.append(last)
            messages.sort(key=lambda m: m.created_at)
            if len(messages) > MAX_MESSAGES:
                raise ValueError(f"This range exceeds {MAX_MESSAGES} messages. Split it into smaller archives.")
            record = {
                "id": secrets.token_hex(4), "type": "conversation",
                "title": (title or f"#{channel.name} conversation")[:100],
                "guild_id": str(interaction.guild.id), "guild_name": interaction.guild.name[:100],
                "channel_id": str(channel.id), "channel_name": channel.name[:100],
                "created_by": str(interaction.user.id), "created_by_name": str(interaction.user)[:100],
                "created_at": datetime.now(timezone.utc).isoformat(),
                "cover_image": None,
                "first_message_id": str(first.id), "last_message_id": str(last.id),
                "first_message_url": first.jump_url, "last_message_url": last.jump_url,
                "messages": [snapshot(m) for m in messages],
            }
            message_ids = {m.id for m in messages}
            semaphore = asyncio.Semaphore(8)
            async def resolve_reply(message):
                ref = message.reference
                target_id = getattr(ref, "message_id", None) if ref else None
                if not target_id:
                    return message.id, None
                resolved = ref.resolved if ref else None
                if not isinstance(resolved, discord.Message):
                    if target_id in message_ids:
                        resolved = next((item for item in messages if item.id == target_id), None)
                    else:
                        try:
                            async with semaphore:
                                resolved = await channel.fetch_message(target_id)
                        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                            resolved = None
                if not isinstance(resolved, discord.Message):
                    return message.id, {"author_name": "Original message unavailable", "content": "The replied-to message could not be fetched.", "jump_url": ""}
                return message.id, {"id": str(resolved.id), "author_name": str(resolved.author.display_name)[:100], "content": (resolved.content or "[No text content]")[:1500], "jump_url": resolved.jump_url}
            reply_map = dict(await asyncio.gather(*(resolve_reply(item) for item in messages)))
            record["messages"] = [snapshot(m, reply_map.get(m.id)) for m in messages]
            cfg, archive_channel = destination
            library = cfg["archive_library"]
            library["conversations"].append(record)
            library["conversations"] = library["conversations"][-15:]
            await persist(self.management)
            identity = cfg["archives"].get("identity", {})
            reader = ArchiveBookView(record)
            embed = reader.make_embed()
            embed.set_author(name=identity.get("display_name") or "Archives")
            posted = await self.management.send_module_message(
                archive_channel, persona="archives",
                embed=embed, view=reader,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            record["archive_post_url"] = posted.jump_url
            await persist(self.management)
            await interaction.followup.send(f"Saved **{len(messages)} messages** as archive {record['id']}. [Open archive]({posted.jump_url})", ephemeral=True)
        except discord.NotFound:
            await interaction.followup.send("I couldn't find one of those messages. Check the links and try again.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("Discord denied access. Check the bot's source and destination channel permissions.", ephemeral=True)
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
        except Exception:
            await interaction.followup.send("The conversation could not be archived. Check the NEXUS logs.", ephemeral=True)
            raise

    async def quote_from_command(self, interaction, title, message_id, channel=None):
        if not interaction.guild:
            await interaction.response.send_message("Quotes can only be saved in a server.", ephemeral=True)
            return
        source_channel = channel or interaction.channel
        if not isinstance(source_channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message("Choose the channel containing the message.", ephemeral=True)
            return
        replied_message = getattr(interaction, "message", None)
        if replied_message is None:
            reference = getattr(interaction, "message_reference", None)
            reference_id = getattr(reference, "message_id", None)
            if reference_id:
                try:
                    replied_message = await source_channel.fetch_message(int(reference_id))
                except (discord.NotFound, discord.Forbidden):
                    replied_message = None
        if replied_message is not None and not message_id:
            await self.save_quote(interaction, replied_message.content, source_message=replied_message, title=title)
            return
        if not message_id:
            await interaction.response.send_message("Reply to the message and use **Quote message** from its Apps menu, or paste its message ID into this command.", ephemeral=True)
            return
        match = re.search(r"(?:/channels/\d+/\d+/)?(\d{15,25})", str(message_id))
        if not match:
            await interaction.response.send_message("That doesn't look like a Discord message ID or message link.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            source_message = await source_channel.fetch_message(int(match.group(1)))
        except discord.NotFound:
            await interaction.followup.send("I couldn't find that message in the selected channel.", ephemeral=True)
            return
        except discord.Forbidden:
            await interaction.followup.send("I can't read that channel. Check View Channel and Read Message History permissions.", ephemeral=True)
            return
        await self.save_quote(interaction, source_message.content, source_message=source_message, title=title)

    async def save_quote(self, interaction, text, author=None, source=None, source_message=None, title=None):
        async def notify(message: str):
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)

        if not interaction.guild:
            await notify("Quotes can only be saved in a server."); return
        content = (source_message.content if source_message else text).strip()
        if not content:
            await notify("There is no text to quote."); return
        if len(content) > 3500:
            await notify("Quotes must be 3,500 characters or fewer."); return
        destination = await self.archive_destination(interaction, require_attachments=False)
        if destination is None: return
        cfg, channel = destination
        # quote_from_command may already have deferred while fetching the
        # source message. Context-menu quotes arrive here unacknowledged.
        # A Discord interaction can only be acknowledged once.
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)
        if source_message:
            author_name, source_url = source_message.author.display_name, source_message.jump_url
            source_channel_id, source_message_id = str(source_message.channel.id), str(source_message.id)
        else:
            author_name, source_url = (author or interaction.user.display_name)[:100], (source or "")[:500]
            source_channel_id = source_message_id = ""
        record = {
            "id": secrets.token_hex(4), "type": "quote", "title": (title or f"Quote from {author_name}")[:100], "text": content,
            "author": author_name, "source_url": source_url,
            "source_channel_id": source_channel_id, "source_message_id": source_message_id,
            "created_by": str(interaction.user.id), "created_by_name": str(interaction.user)[:100],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        cfg["archive_library"]["quotes"].append(record)
        cfg["archive_library"]["quotes"] = cfg["archive_library"]["quotes"][-150:]
        await persist(self.management)
        embed = discord.Embed(title=record["title"], description=f"> {content}", color=discord.Color.from_rgb(120, 145, 255))
        embed.add_field(name="Attributed to", value=author_name[:256], inline=True)
        if source_url.startswith("https://"):
            embed.add_field(name="Source", value=f"[Open source]({source_url})", inline=True)
        identity = cfg["archives"].get("identity", {})
        # Avoid passing stored/imported avatar strings to Discord's
        # author.icon_url field; use the attachment thumbnail for PNG avatars.
        embed.set_author(name=identity.get("display_name") or "Archives")
        embed.set_footer(text=f"NEXUS Archives · Quote {record['id']}")
        await self.management.send_module_message(
            channel, persona="archives", embed=embed,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        await interaction.followup.send(f"Quote saved as {record['id']}.", ephemeral=True)

    async def quote_message(self, interaction: discord.Interaction, message: discord.Message):
        await self.save_quote(interaction, message.content, source_message=message)

    async def list_saved(self, interaction):
        if not interaction.guild:
            await interaction.response.send_message("Use this command in a server.", ephemeral=True); return
        view = ArchiveLibraryView(self, interaction.guild)
        await interaction.response.send_message(embed=view.make_embed(), view=view, ephemeral=True)

    async def search_saved(self, interaction, query):
        if not interaction.guild:
            await interaction.response.send_message("Use this command in a server.", ephemeral=True); return
        needle = query.strip().casefold()
        if len(needle) < 2:
            await interaction.response.send_message("Enter at least two characters to search.", ephemeral=True); return
        library = bucket(self.management, interaction.guild.id)["archive_library"]
        results = []
        for record in reversed(library["conversations"]):
            haystack = (record.get("title", "") + " " + record.get("channel_name", "") + " " + " ".join(m.get("author_name", "") + " " + m.get("content", "") for m in record.get("messages", []))).casefold()
            if needle in haystack:
                results.append(f"Conversation · {record.get('id')} · {record.get('title', 'Untitled')} · {len(record.get('messages', []))} messages")
        for record in reversed(library["quotes"]):
            if needle in (record.get("title", "") + " " + record.get("text", "") + " " + record.get("author", "")).casefold():
                quote_link = record.get("source_url") or (f"https://discord.com/channels/{interaction.guild.id}/{record.get('source_channel_id')}/{record.get('source_message_id')}" if record.get("source_channel_id") and record.get("source_message_id") else "")
                label = f"Quote · {record.get('id')} · {record.get('title', 'Untitled quote')} · {record.get('author', 'Unknown')}"
                results.append(f"[{label}]({quote_link})" if quote_link.startswith("https://discord.com/channels/") else label)
        embed = discord.Embed(title="Archive search", description="\n".join(results[:10]) if results else "No saved records matched that search.", color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def view_saved(self, interaction, archive_id):
        if not interaction.guild:
            await interaction.response.send_message("Use this command in a server.", ephemeral=True); return
        library = bucket(self.management, interaction.guild.id)["archive_library"]
        record = next((r for key in ("conversations", "quotes") for r in library[key] if r.get("id") == archive_id), None)
        if not record:
            await interaction.response.send_message("I couldn't find that archive ID.", ephemeral=True); return
        if record.get("type") == "quote":
            embed = discord.Embed(title=record.get("title", "Untitled quote"), description=f"> {record.get('text', '')}", color=discord.Color.from_rgb(120, 145, 255))
            embed.add_field(name="From", value=record.get("author", "Unknown"), inline=True)
            source_url = record.get("source_url") or (f"https://discord.com/channels/{interaction.guild.id}/{record.get('source_channel_id')}/{record.get('source_message_id')}" if record.get("source_channel_id") and record.get("source_message_id") else "")
            if source_url.startswith("https://discord.com/channels/"):
                embed.add_field(name="Original message", value=f"[Jump back to message]({source_url})", inline=False)
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return
        reader = ArchiveBookView(record)
        await interaction.response.send_message(embed=reader.make_embed(), view=reader, ephemeral=True)

    async def unshelve_saved(self, interaction, page_name):
        if not interaction.guild:
            await interaction.response.send_message("Use this command in a server.", ephemeral=True); return
        library = bucket(self.management, interaction.guild.id)["archive_library"]
        books = [r for r in library["conversations"] if r.get("type") == "conversation"]
        needle = page_name.strip().casefold()
        exact = [r for r in books if r.get("title", "").casefold() == needle or r.get("id", "").casefold() == needle]
        matches = exact or [r for r in books if r.get("title", "").casefold().startswith(needle)]
        if not matches:
            await interaction.response.send_message(f"No book named {page_name[:100]} was found. Use /archive list to browse the catalog.", ephemeral=True); return
        if len(matches) > 1:
            names = "\n".join(f"• {r.get('title', 'Untitled')} · {r.get('id')}" for r in matches[:8])
            await interaction.response.send_message("More than one book matches that name. Try its full page name or ID:\n" + names, ephemeral=True); return
        record = matches[0]
        reader = ArchiveBookView(record)
        embed = reader.make_embed()
        await interaction.response.send_message(embed=embed, view=reader, ephemeral=True)

    async def delete_saved(self, interaction, archive_id):
        if not interaction.guild:
            await interaction.response.send_message("Use this command in a server.", ephemeral=True); return
        cfg = bucket(self.management, interaction.guild.id)
        lib = cfg["archive_library"]
        before = len(lib["conversations"]) + len(lib["quotes"])
        lib["conversations"] = [r for r in lib["conversations"] if r.get("id") != archive_id]
        lib["quotes"] = [r for r in lib["quotes"] if r.get("id") != archive_id]
        if before == len(lib["conversations"]) + len(lib["quotes"]):
            await interaction.response.send_message("I couldn't find that archive ID.", ephemeral=True); return
        await persist(self.management)
        await interaction.response.send_message(f"Deleted archive {archive_id} from the saved library. The Discord channel copy remains.", ephemeral=True)

def install(bot: discord.Client, management: Any) -> ArchivesModule:
    existing = getattr(bot, "_nexus_archives_module", None)
    if existing is not None:
        return existing
    module = ArchivesModule(bot, management)
    setattr(bot, "_nexus_archives_module", module)
    return module
