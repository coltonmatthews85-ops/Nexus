"""ECHO — conversational, name-first server help for NEXUS.

Echo deliberately uses a deterministic intent matcher: it only answers when a
member addresses the configured persona name, then matches the request against
configured starter intents or owner-created trigger phrases.
"""
from __future__ import annotations

import base64
import copy
import re
import time
from typing import Any

import discord
import logging
import os

DEFAULT_STARTERS = [
    {"id": "help", "label": "General help", "phrases": ["help", "can i get help", "need help", "what can you do"], "intent": "help", "response": "", "enabled": True},
    {"id": "commands", "label": "Command guide", "phrases": ["commands", "command list", "slash commands", "what commands"], "intent": "commands", "response": "", "enabled": True},
    {"id": "rules", "label": "Server rules", "phrases": ["rules", "server rules", "guidelines"], "intent": "rules", "response": "", "enabled": True},
    {"id": "tickets", "label": "Ticket help", "phrases": ["tickets", "ticket", "support ticket"], "intent": "tickets", "response": "", "enabled": True},
    {"id": "staff", "label": "Staff information", "phrases": ["staff", "moderators", "moderators", "admins", "admin team"], "intent": "staff", "response": "", "enabled": True},
    {"id": "links", "label": "Useful links", "phrases": ["links", "website", "invite link", "social links"], "intent": "links", "response": "", "enabled": True},
]

def default_echo_config() -> dict:
    return {
        "enabled": False,
        "identity": {"display_name": "Echo", "avatar_url": None},
        "starters": copy.deepcopy(DEFAULT_STARTERS),
        "listen_channel_ids": [],
        "cooldown_seconds": 5,
    }

def _normalise(value: str) -> str:
    value = value.casefold()
    value = re.sub(r"<@!?\d+>", " ", value)
    value = re.sub(r"[^\w\s'-]", " ", value)
    return re.sub(r"\s+", " ", value).strip()

PERSONA_ALIASES = ("kogane", "echo", "atlas")

def _persona_names(name: str) -> list[str]:
    values = [name, *PERSONA_ALIASES]
    return list(dict.fromkeys(value for value in (_normalise(str(item)) for item in values) if value))

def _contains_name(content: str, name: str, bot_id: int | None = None) -> bool:
    if bot_id and re.search(rf"<@!?{bot_id}>", content):
        return True
    text = _normalise(content)
    return any(re.search(rf"(?<![\w]){re.escape(alias)}(?![\w])", text) for alias in _persona_names(name))

def _starter_guide(starters: list[dict]) -> discord.Embed | str:
    """Show configured starter labels when someone simply addresses the persona."""
    enabled = [item for item in starters if item.get("enabled", True)]
    if not enabled:
        return "I'm here, but no starter phrases are enabled yet. A server administrator can add them in the NEXUS Echo dashboard."
    lines = []
    for item in enabled:
        label = str(item.get("label") or "Custom starter").strip()
        phrases = item.get("phrases", [])
        example = str(phrases[0]).strip() if isinstance(phrases, list) and phrases else ""
        lines.append(f"**{label}**" + (f" — try “{example}”" if example else ""))
    return discord.Embed(
        title="Hi! Here's how I can help",
        description="\n".join(lines),
        color=discord.Color.blurple(),
    )

def _intent(content: str, starters: list[dict]) -> dict | None:
    text = _normalise(content)
    # Longest phrase wins, so "help with commands" resolves to command help.
    matches: list[tuple[int, dict]] = []
    for starter in starters:
        if not starter.get("enabled", True):
            continue
        phrases = starter.get("phrases", [])
        if not isinstance(phrases, list):
            continue
        for phrase in phrases:
            phrase = _normalise(str(phrase))
            if phrase and re.search(rf"(?<![\w]){re.escape(phrase)}(?![\w])", text):
                matches.append((len(phrase), starter))
    if not matches:
        return None
    priority = {'commands': 6, 'rules': 5, 'tickets': 5, 'staff': 4, 'links': 4, 'help': 1}
    return max(matches, key=lambda item: (priority.get(str(item[1].get('intent', 'custom')), 2), item[0]))[1]

def _channel_words(value: str) -> set[str]:
    words = set(_normalise(value).replace("-", " ").replace("_", " ").split())
    ignored = {"a", "an", "the", "is", "are", "where", "which", "what", "channel", "channels", "server", "please", "can", "could", "i", "me", "do", "does", "to", "for", "in", "on", "at", "find", "look", "looking", "get", "go", "open", "submit", "post", "send", "access"}
    result = set()
    for word in words - ignored:
        result.add(word[:-1] if len(word) > 4 and word.endswith("s") else word)
    return result


def _channel_lookup_query(content: str) -> str | None:
    text = _normalise(content)
    patterns = (
        r"\bwhere\s+(?:is|are|can\s+i\s+find|do\s+i\s+find)\s+(?:the\s+)?(.+)",
        r"\bwhich\s+channel(?:\s+is)?\s+(?:for\s+)?(.+)",
        r"\bwhat\s+channel\s+(?:has|is|for)\s+(.+)",
        r"\b(?:find|locate)\s+(?:the\s+)?(.+?)\s+channel\b",
        r"\bchannel\s+(?:for|to)\s+(.+)",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            query = match.group(1).strip(" ?.!-")
            if query:
                return query
    return None


def _find_channel_matches(guild: discord.Guild, query: str) -> list[discord.abc.GuildChannel]:
    wanted = _channel_words(query)
    if not wanted:
        return []
    scored: list[tuple[int, float, discord.abc.GuildChannel]] = []
    channel_types = (discord.TextChannel, discord.VoiceChannel, discord.StageChannel, discord.ForumChannel)
    for channel in guild.channels:
        if not isinstance(channel, channel_types):
            continue
        available = _channel_words(channel.name)
        overlap = wanted & available
        if not overlap:
            continue
        score = (len(overlap), len(overlap) / max(len(wanted), len(available)))
        scored.append((score[0], score[1], channel))
    if not scored:
        return []
    best = max((count, ratio) for count, ratio, _ in scored)
    return [channel for count, ratio, channel in scored if (count, ratio) == best][:4]


def _link_channel_references(guild: discord.Guild, content: str) -> str:
    by_slug = {
        re.sub(r"[^a-z0-9_-]", "", channel.name.casefold()): channel
        for channel in guild.channels
        if isinstance(channel, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel, discord.ForumChannel))
    }
    def replace(match: re.Match) -> str:
        channel = by_slug.get(match.group(1).casefold())
        return channel.mention if channel else match.group(0)
    return re.sub(r"(?<![\w])#([a-zA-Z0-9_-]{1,100})\b", replace, content)


def _link_role_references(guild: discord.Guild, content: str) -> str:
    # Longest names first so multi-word roles are matched as a single role.
    roles = sorted(
        (role for role in guild.roles if not role.is_default() and not role.managed),
        key=lambda role: len(role.name),
        reverse=True,
    )
    for role in roles:
        if not role.name or role.name.casefold() in {"everyone", "here"}:
            continue
        pattern = rf"(?<![\w@])@{re.escape(role.name)}(?![\w])"
        content = re.sub(pattern, lambda _match, mention=role.mention: mention, content, flags=re.IGNORECASE)
    return content

def _explicit_role_mentions(guild: discord.Guild, content: str) -> list[discord.Role]:
    role_ids = {int(value) for value in re.findall(r"<@&(\d+)>", content)}
    return [role for role in guild.roles if role.id in role_ids and not role.is_default() and not role.managed]


def _module_guide(guild: discord.Guild, intent: str, cfg: dict, bot: discord.Client) -> discord.Embed | str | None:
    modules = cfg.get("enabled_modules", {})
    enabled = [name for name, active in modules.items() if active]
    if intent == "help":
        lines = []
        descriptions = {
            "server_management": ("Server Management", "Moderation, AutoMod, welcome cards, tickets, logging, roles, voice, and server tools."),
            "echo": ("Echo", "Ask questions by addressing Echo's configured name. Echo finds the relevant help or saved answer."),
            "games": ("Games", "Community games and game experiences."),
            "archives": ("Archives", "Save and organize notes, books, pages, and knowledge."),
        }
        for key in enabled:
            title, description = descriptions.get(key, (key.replace("_", " ").title(), "Available NEXUS module."))
            lines.append(f"**{title}** — {description}")
        if not lines:
            return "No modules are enabled in this server yet. A server administrator can enable modules from the NEXUS website."
        return discord.Embed(title="Here's how I can help", description="\n\n".join(lines), color=discord.Color.blurple())
    if intent == "commands":
        if not modules.get("server_management"):
            return "Server Management is not enabled here, so its commands are unavailable."
        commands = sorted({command.name for command in bot.tree.get_commands(guild=guild)})
        if not commands:
            return "I couldn't find any published module commands yet. Try again after the module finishes syncing."
        return discord.Embed(title="Available server commands", description="\n".join(f"• `/{name}`" for name in commands), color=discord.Color.blurple())
    if intent == "rules":
        return "I can help with the server rules, but an administrator hasn't added a rules answer for Echo yet."
    if intent == "tickets":
        if modules.get("server_management"):
            return "Use the server's ticket panel to open a support ticket. If you can't find it, ask a moderator where the panel is posted."
        return "The ticket system isn't available because Server Management is not enabled."
    if intent == "staff":
        members = [member for member in guild.members if not member.bot and (member.guild_permissions.administrator or member.guild_permissions.manage_guild)]
        if not members:
            return "I couldn't find any visible server administrators."
        return "Server administrators: " + ", ".join(member.mention for member in members[:15])
    if intent == "links":
        return f"NEXUS dashboard: {os.getenv('SITE_URL', 'https://nexus.nexus-bot.workers.dev').strip().rstrip('/')}\nUse the server's configured links for other destinations."
    return None

class EchoModule:
    def __init__(self, bot: discord.Client, management: Any):
        self.bot = bot
        self.management = management
        self.last_response: dict[tuple[int, int], float] = {}
        # Prevent duplicate listener calls for the same Discord message.
        self.processed_messages: dict[int, float] = {}
        self.webhook_identity_cache: dict[tuple[int, int], tuple[str, str | None]] = {}

    async def send(self, message: discord.Message, content: str | None = None, embed: discord.Embed | None = None):
        cfg = self.management.gcfg(message.guild.id).get("echo", default_echo_config())
        allowed_roles: list[discord.Role] = []
        if content:
            content = _link_channel_references(message.guild, content)
            content = _link_role_references(message.guild, content)
            allowed_roles = _explicit_role_mentions(message.guild, content)
        allowed_mentions = discord.AllowedMentions(everyone=False, users=False, roles=allowed_roles, replied_user=False)
        identity = cfg.get("identity", {})
        configured_name = str(identity.get("display_name") or "").strip()[:80]
        avatar = identity.get("avatar_url")
        name = configured_name or "NEXUS"
        if not configured_name and not avatar or configured_name == "Echo" and not avatar:
            await message.reply(content=content, embed=embed, mention_author=False, allowed_mentions=allowed_mentions)
            return
        channel = message.channel
        if isinstance(channel, discord.Thread):
            parent = channel.parent
        else:
            parent = channel
        if isinstance(parent, discord.TextChannel) and message.guild.me and message.guild.me.guild_permissions.manage_webhooks:
            try:
                hooks = await parent.webhooks()
                hook = discord.utils.get(hooks, name="NEXUS Echo")
                if hook is None:
                    hook = await parent.create_webhook(name="NEXUS Echo", reason="NEXUS Echo module replies")
                identity_key = (name, avatar)
                cache_key = (message.guild.id, parent.id)
                if self.webhook_identity_cache.get(cache_key) != identity_key:
                    avatar_bytes = None
                    avatar_ready = False
                    try:
                        if isinstance(avatar, str) and avatar.startswith("data:image/") and ";base64," in avatar:
                            avatar_bytes = base64.b64decode(avatar.split(",", 1)[1], validate=True)
                            avatar_ready = True
                        elif isinstance(avatar, str) and avatar.startswith("https://"):
                            avatar_bytes = await self.management._download_webhook_avatar(avatar)
                            avatar_ready = avatar_bytes is not None
                        else:
                            # A custom display name without an uploaded picture keeps
                            # the normal NEXUS avatar rather than a stale webhook image.
                            avatar_bytes = await self.bot.user.display_avatar.read() if self.bot.user else None
                            avatar_ready = True
                    except (RuntimeError, ValueError, discord.HTTPException) as exc:
                        logging.getLogger("nexus.echo").warning(
                            "Echo avatar could not be imported; using the NEXUS avatar fallback (guild=%s channel=%s): %s",
                            message.guild.id, parent.id, exc,
                        )
                        try:
                            avatar_bytes = await self.bot.user.display_avatar.read() if self.bot.user else None
                            avatar_ready = True
                        except discord.HTTPException:
                            avatar_ready = False
                    if avatar_ready:
                        hook = await hook.edit(name="NEXUS Echo", avatar=avatar_bytes, reason="Update NEXUS Echo profile picture")
                    else:
                        hook = await hook.edit(name="NEXUS Echo", reason="Update NEXUS Echo profile name")
                    self.webhook_identity_cache[cache_key] = identity_key
                kwargs = {"username": name, "wait": True, "allowed_mentions": allowed_mentions}
                if isinstance(channel, discord.Thread):
                    kwargs["thread"] = channel
                await hook.send(content=content, embed=embed, **kwargs)
                return
            except (discord.Forbidden, discord.HTTPException):
                pass
        await message.reply(content=content, embed=embed, mention_author=False, allowed_mentions=allowed_mentions)

    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        try:
            await self._handle_message(message)
        except Exception:
            logging.getLogger("nexus.echo").exception(
                "Echo failed while handling a message (guild=%s channel=%s message=%s)",
                message.guild.id, message.channel.id, message.id,
            )
            try:
                await message.reply(
                    "I ran into an internal problem while preparing that reply. Please let a server administrator know so they can check the NEXUS logs.",
                    mention_author=False,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except Exception:
                logging.getLogger("nexus.echo").exception(
                    "Echo could not send its error notice (guild=%s channel=%s)",
                    message.guild.id, message.channel.id,
                )

    async def _handle_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        cfg = self.management.gcfg(message.guild.id).get("echo", default_echo_config())
        identity = cfg.get("identity", {})
        name = str(identity.get("display_name") or "").strip() or "NEXUS"
        addressed = _contains_name(message.content or "", name, self.bot.user.id if self.bot.user else None)
        if not cfg.get("enabled"):
            if addressed:
                logging.getLogger("nexus.echo").info(
                    "Ignored addressed message because Echo is disabled (guild=%s)", message.guild.id
                )
            return
        # Echo intentionally listens in every channel where Discord grants access.
        if not addressed:
            return
        now = time.monotonic()
        # Claim the message before awaited work so concurrent callbacks cannot race.
        if message.id in self.processed_messages:
            return
        self.processed_messages[message.id] = now
        if len(self.processed_messages) > 5000:
            cutoff = now - 600
            self.processed_messages = {mid: seen for mid, seen in self.processed_messages.items() if seen >= cutoff}
        key = (message.guild.id, message.author.id)
        cooldown = max(1, min(60, int(cfg.get("cooldown_seconds", 5))))
        if now - self.last_response.get(key, 0) < cooldown:
            return
        starters = cfg.get("starters", DEFAULT_STARTERS)
        raw_content = message.content or ""
        # Role actions are natural-language requests addressed to Echo. The two
        # Discord mentions identify the member and role; their order does not matter.
        action_words = re.findall(r"(?<![\w])(give|add|remove|take|strip)(?![\w])", _normalise(raw_content))
        if action_words and (message.mentions or message.role_mentions):
            action = "give" if action_words[-1] in {"give", "add"} else "remove"
            members = list({member.id: member for member in message.mentions}.values())
            roles = list({role.id: role for role in message.role_mentions}.values())
            if len(members) != 1 or len(roles) != 1:
                await self.send(message, "For a role change, mention exactly one member and one role. Example: Kogane give @john @staff.")
                self.last_response[key] = now
                return
            member, role = members[0], roles[0]
            requester = message.author
            bot_member = message.guild.me
            if not isinstance(requester, discord.Member):
                await self.send(message, "I couldn't verify your server role permissions for that request.")
                self.last_response[key] = now
                return
            if not requester.guild_permissions.manage_roles:
                await self.send(message, "You need Manage Roles permission to ask me to change roles.")
                self.last_response[key] = now
                return
            if role.is_default() or role.managed or not role.is_assignable():
                await self.send(message, "That role can't be managed by Echo. Choose a normal server role.")
                self.last_response[key] = now
                return
            if requester.top_role <= role:
                await self.send(message, "Your highest role must be higher than the role you're changing.")
                self.last_response[key] = now
                return
            if bot_member is None or not bot_member.guild_permissions.manage_roles:
                await self.send(message, "I can't change roles because NEXUS is missing Manage Roles permission.")
                self.last_response[key] = now
                return
            if bot_member.top_role <= role:
                await self.send(message, "I can't manage that role because it is not below NEXUS's highest role. Move the NEXUS role above it.")
                self.last_response[key] = now
                return
            try:
                if action == "give":
                    if role in member.roles:
                        result = f"{member.mention} already has {role.mention}."
                    else:
                        await member.add_roles(role, reason=f"Echo role request by {requester} ({requester.id})")
                        result = f"Added {role.mention} to {member.mention}."
                else:
                    if role not in member.roles:
                        result = f"{member.mention} doesn't have {role.mention}."
                    else:
                        await member.remove_roles(role, reason=f"Echo role request by {requester} ({requester.id})")
                        result = f"Removed {role.mention} from {member.mention}."
                await self.send(message, result)
            except discord.Forbidden:
                await self.send(message, "Discord blocked that role change. Check NEXUS's Manage Roles permission and role position.")
            except discord.HTTPException:
                await self.send(message, "Discord couldn't complete that role change. Please try again.")
            self.last_response[key] = now
            return
        lookup_text = _normalise(raw_content)
        normal_name_for_lookup = _normalise(str(name))
        if normal_name_for_lookup:
            lookup_text = re.sub(rf"(?<![\w]){re.escape(normal_name_for_lookup)}(?![\w])", " ", lookup_text)
        if self.bot.user:
            lookup_text = re.sub(rf"<@!?{self.bot.user.id}>", " ", lookup_text)
        lookup_query = _channel_lookup_query(lookup_text)
        if lookup_query:
            matches = _find_channel_matches(message.guild, lookup_query)
            if len(matches) == 1:
                await self.send(message, f"You can find that here: {matches[0].mention}")
                self.last_response[key] = now
                return
            if len(matches) > 1:
                options = "\n".join(f"• {channel.mention}" for channel in matches)
                await self.send(message, f"I found a few channels that might fit:\n{options}")
                self.last_response[key] = now
                return
        selected = _intent(raw_content, starters)
        # A bare persona name is the shortest form of the built-in help request.
        remainder = _normalise(raw_content)
        for persona_name in _persona_names(str(name)):
            remainder = re.sub(rf"(?<![\w]){re.escape(persona_name)}(?![\w])", " ", remainder)
        if self.bot.user:
            remainder = _normalise(re.sub(rf"<@!?{self.bot.user.id}>", " ", raw_content))
            for persona_name in _persona_names(str(name)):
                remainder = re.sub(rf"(?<![\w]){re.escape(persona_name)}(?![\w])", " ", remainder)
        # A bare persona/bot mention should introduce the configured starter names,
        # not list NEXUS module names or fall back to a hard-coded phrase list.
        if selected is None and not remainder.strip():
            guide = _starter_guide(starters)
            if isinstance(guide, discord.Embed):
                await self.send(message, embed=guide)
            else:
                await self.send(message, guide)
            self.last_response[key] = now
            return
        if selected is None:
            guide = _starter_guide(starters)
            if isinstance(guide, discord.Embed):
                await self.send(message, embed=guide)
            else:
                await self.send(message, guide)
            self.last_response[key] = now
            return
        response = str(selected.get("response") or "").strip()
        if response:
            await self.send(message, response)
        else:
            result = _module_guide(message.guild, str(selected.get("intent", "")), self.management.gcfg(message.guild.id), self.bot)
            if result is None:
                await self.send(message, "I found your request, but this starter doesn't have a response configured yet.")
            elif isinstance(result, discord.Embed):
                await self.send(message, embed=result)
            else:
                await self.send(message, result)
        self.last_response[key] = now

def install(bot: discord.Client, management: Any) -> EchoModule:
    # Avoid registering the same listener twice on one Discord client.
    existing = getattr(bot, "_nexus_echo_module", None)
    if existing is not None:
        return existing
    module = EchoModule(bot, management)
    bot.add_listener(module.on_message, "on_message")
    setattr(bot, "_nexus_echo_module", module)
    return module
