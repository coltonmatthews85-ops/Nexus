"""ECHO — conversational, name-first server help for NEXUS.

Echo deliberately uses a deterministic intent matcher: it only answers when a
member addresses the configured persona name, then matches the request against
configured starter intents or owner-created trigger phrases.
"""
from __future__ import annotations

import copy
import re
import time
from typing import Any

import discord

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

def _contains_name(content: str, name: str, bot_id: int | None = None) -> bool:
    if bot_id and re.search(rf"<@!?{bot_id}>", content):
        return True
    name = _normalise(name)
    text = _normalise(content)
    if not name:
        return False
    return bool(re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", text))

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
        return f"NEXUS dashboard: https://nexus.onrender.com/\nUse the server's configured links for other destinations."
    return None

class EchoModule:
    def __init__(self, bot: discord.Client, management: Any):
        self.bot = bot
        self.management = management
        self.last_response: dict[tuple[int, int], float] = {}
        # Prevent duplicate listener calls for the same Discord message.
        self.processed_messages: dict[int, float] = {}

    async def send(self, message: discord.Message, content: str | None = None, embed: discord.Embed | None = None):
        cfg = self.management.gcfg(message.guild.id).get("echo", default_echo_config())
        identity = cfg.get("identity", {})
        name = str(identity.get("display_name") or "Echo").strip()[:80] or "Echo"
        avatar = identity.get("avatar_url")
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
                kwargs = {"username": name, "wait": True, "allowed_mentions": discord.AllowedMentions.none()}
                if avatar and isinstance(avatar, str) and avatar.startswith("https://"):
                    kwargs["avatar_url"] = avatar
                if isinstance(channel, discord.Thread):
                    kwargs["thread"] = channel
                await hook.send(content=content, embed=embed, **kwargs)
                return
            except (discord.Forbidden, discord.HTTPException):
                pass
        await message.reply(content=content, embed=embed, mention_author=False, allowed_mentions=discord.AllowedMentions.none())

    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        cfg = self.management.gcfg(message.guild.id).get("echo", default_echo_config())
        if not cfg.get("enabled"):
            return
        channel_ids = cfg.get("listen_channel_ids", [])
        if channel_ids and str(message.channel.id) not in {str(item) for item in channel_ids}:
            return
        identity = cfg.get("identity", {})
        name = identity.get("display_name") or "Echo"
        if not _contains_name(message.content or "", name, self.bot.user.id if self.bot.user else None):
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
        if action_words:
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
        selected = _intent(raw_content, starters)
        # A bare persona name is the shortest form of the built-in help request.
        remainder = _normalise(raw_content)
        normal_name = _normalise(str(name))
        if normal_name:
            remainder = re.sub(rf"(?<![\w]){re.escape(normal_name)}(?![\w])", " ", remainder)
        if self.bot.user:
            remainder = _normalise(re.sub(rf"<@!?{self.bot.user.id}>", " ", raw_content))
            if normal_name:
                remainder = re.sub(rf"(?<![\w]){re.escape(normal_name)}(?![\w])", " ", remainder)
        if selected is None and not remainder.strip():
            selected = next((item for item in starters if item.get("intent") == "help" and item.get("enabled", True)), None)
        if selected is None:
            await self.send(message, f"I'm here! Try asking me about **help**, **commands**, **rules**, **tickets**, **staff**, or **links**.")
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
