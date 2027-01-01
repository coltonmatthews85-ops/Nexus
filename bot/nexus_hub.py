"""NEXUS Command Hub — one small, coherent Discord surface with native UIs.

Instead of publishing dozens of top-level slash commands, NEXUS publishes only
a handful of entry points per server:

* ``/nexus``  — the Control Center (global): jump into any enabled module.
* ``/mod``    — Moderation Console UI + one-shot slash actions.
* ``/server`` — Server Toolkit UI (member/role/channel lookups, AFK).
* ``/community`` — Community Studio (suggestions, polls, announcements, review).
* ``/setup``  — Setup console that launches the per-system control panels.
* ``/raid``   — Raid Console UI + persistent Join/Start/Attack buttons on raid posts.
* ``/archive`` and ``/quote`` — the Archive group, now with a browsable library UI.

Deep configuration still lives on the NEXUS website; everyday work happens here.
The legacy command objects stay registered internally so existing callbacks,
permission checks, and validation tests keep working — this module only decides
what actually gets published to Discord.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import os
import time
from typing import Any, Optional

import discord
from discord import app_commands

from . import builder_sessions, move_history, nxl

log = logging.getLogger("nexus.hub")

SITE_URL = os.getenv("SITE_URL", "https://nexus.nexus-bot.workers.dev").strip().rstrip("/")


def _site(path: str = "") -> str:
    return f"{SITE_URL}{path}"


def _enabled(management: Any, guild: Optional[discord.Guild]) -> dict:
    if guild is None:
        return {}
    try:
        modules = management.gcfg(guild.id).get("enabled_modules")
    except Exception:
        return {}
    return modules if isinstance(modules, dict) else {}


def _bar(value: int, maximum: int, width: int = 18) -> str:
    maximum = max(1, int(maximum))
    filled = max(0, min(width, round(width * max(0, int(value)) / maximum)))
    return "█" * filled + "░" * (width - filled)


async def _reply(interaction: discord.Interaction, content: str | None = None, *, embed=None, view=None, ephemeral: bool = True):
    # discord.py 2.7 expects an omitted view to be MISSING, not explicit None.
    payload = {"content": content, "embed": embed, "ephemeral": ephemeral}
    if view is not None:
        payload["view"] = view
    if interaction.response.is_done():
        return await interaction.followup.send(**payload)
    return await interaction.response.send_message(**payload)


async def _notify_error(interaction: discord.Interaction, message: str):
    try:
        await _reply(interaction, message, ephemeral=True)
    except (discord.NotFound, discord.HTTPException):
        pass


def _manager_allowed(management: Any, member: Optional[discord.Member], guild: discord.Guild) -> bool:
    if member is None:
        return False
    if member.guild_permissions.administrator or member.id == guild.owner_id:
        return True
    config = management.gcfg(guild.id)
    ids = {
        str(x) for x in (((config.get("games") or {}).get("raid_config") or {}).get("raid_manager_role_ids") or [])
    }
    return any(str(role.id) in ids for role in getattr(member, "roles", []))


def _build_index(management: Any) -> dict:
    """Index every legacy command by name (and parent:name for group children)."""
    index: dict[str, Any] = {}

    def add(command, parent: str | None = None):
        name = getattr(command, "name", None)
        if not name:
            return
        index[f"{parent}:{name}" if parent else name] = command
        if isinstance(command, app_commands.Group):
            for child in command.commands:
                add(child, name)

    for command in getattr(management, "_module_command_templates", []) or []:
        add(command)
    for attr in (
        "moderation_group", "utility_group", "community_group", "events_group",
        "tickets_group", "logging_group", "welcome_group", "voice_group",
        "security_group", "settings_group",
    ):
        group = getattr(management, attr, None)
        if group is not None:
            add(group)
    return index


# ===========================================================================
# Shared button helpers
# ===========================================================================

def _back_button(hub: "Hub", row: int = 4) -> discord.ui.Button:
    button = discord.ui.Button(label="Back to hub", emoji="↩", style=discord.ButtonStyle.secondary, row=row)

    async def go_back(interaction: discord.Interaction):
        await hub.back_to_hub(interaction)

    button.callback = go_back
    return button


def _link_button(label: str, url: str, row: int = 4, emoji: str | None = None) -> discord.ui.Button:
    return discord.ui.Button(label=label, url=url, style=discord.ButtonStyle.link, row=row, emoji=emoji)


# ===========================================================================
# Moderation console
# ===========================================================================

MOD_ACTIONS = [
    ("warn", "Warn member", "Adds a warning strike; 5 strikes auto-timeout"),
    ("timeout", "Timeout member", "Temporarily time out a member"),
    ("kick", "Kick member", "Remove a member from the server"),
    ("ban", "Ban member", "Ban a member from the server"),
    ("jail", "Jail member", "Restrict to the jail channel"),
    ("unjail", "Release from jail", "Restore a jailed member's access"),
    ("note", "Add staff note", "Private note on a member record"),
    ("history", "View mod history", "Warnings and staff notes"),
    ("warnings", "View warnings", "Current warning strikes"),
    ("clear_warnings", "Clear warnings", "Reset a member's strikes"),
    ("lock_channel", "Lock this channel", "Stop @everyone from sending messages here"),
    ("unlock_channel", "Unlock this channel", "Restore @everyone messaging here"),
    ("slowmode_10", "Set 10s slowmode", "Limit how often members can send messages"),
    ("slowmode_off", "Remove slowmode", "Clear this channel's slowmode"),
    ("purge_25", "Purge last 25", "Delete the latest 25 messages"),
]

CHANNEL_ACTIONS = [
    ("lock", "Lock channel", "Stop @everyone from sending messages"),
    ("unlock", "Unlock channel", "Allow @everyone to send again"),
    ("slowmode_10", "Slowmode · 10s", "Set slowmode on this channel"),
    ("slowmode_off", "Slowmode · off", "Clear slowmode on this channel"),
    ("purge_25", "Purge last 25", "Delete the most recent 25 messages"),
]


def _mod_embed(view: "ModerationConsoleView") -> discord.Embed:
    guild = view.guild
    embed = discord.Embed(
        title="🛡 Moderation Console",
        description="Choose a member and an action. Channel actions apply to the channel where you opened this panel.",
        color=discord.Color.from_str("#376794"),
    )
    if view.target is not None:
        member = view.target
        try:
            warns = len(view.hub.management.gcfg(guild.id)["warnings"].get(str(member.id), []))
        except Exception:
            warns = 0
        joined = f"<t:{int(member.joined_at.timestamp())}:R>" if getattr(member, "joined_at", None) else "Unknown"
        embed.add_field(
            name="Selected member",
            value=f"{member.mention}\n**Top role:** {member.top_role.mention}\n**Joined:** {joined}\n**Warnings:** {warns}/5",
            inline=False,
        )
    else:
        embed.add_field(name="Selected member", value="_No member selected yet._", inline=False)
    embed.set_footer(text="Private moderation panel · permissions are checked for every action")
    return embed


class ModMemberSelect(discord.ui.UserSelect):
    def __init__(self, view: "ModerationConsoleView"):
        super().__init__(placeholder="Pick a member to moderate…", min_values=1, max_values=1, row=0)
        self.panel = view

    async def callback(self, interaction: discord.Interaction):
        member = self.values[0] if self.values else None
        if not isinstance(member, discord.Member) and member is not None:
            member = interaction.guild.get_member(member.id)
        if member is None:
            return await _notify_error(interaction, "That user is not a member of this server.")
        self.panel.target = member
        await interaction.response.edit_message(embed=_mod_embed(self.panel), view=self.panel)


class ModActionSelect(discord.ui.Select):
    def __init__(self, view: "ModerationConsoleView"):
        super().__init__(
            placeholder="Choose a moderation action…",
            min_values=1,
            max_values=1,
            row=1,
            options=[discord.SelectOption(label=label, value=value, description=desc[:100]) for value, label, desc in MOD_ACTIONS],
        )
        self.panel = view

    async def callback(self, interaction: discord.Interaction):
        action = self.values[0]
        panel = self.panel
        if action in {"lock_channel", "unlock_channel"}:
            await panel.hub.dispatch_mod(interaction, "lock" if action == "lock_channel" else "unlock")
            return
        if action == "slowmode_10":
            await panel.hub.dispatch_mod(interaction, "slowmode", amount=10)
            return
        if action == "slowmode_off":
            await panel.hub.dispatch_mod(interaction, "slowmode", amount=0)
            return
        if action == "purge_25":
            await panel.hub.dispatch_mod(interaction, "purge", amount=25)
            return
        if panel.target is None:
            return await _notify_error(interaction, "Pick a member first, then choose a member action.")
        if action in {"history", "clear_warnings"}:
            await panel.hub.dispatch_mod(interaction, action, member=panel.target)
            return
        if action in {"warn", "timeout", "kick", "ban", "jail", "note"}:
            await interaction.response.send_modal(ModActionModal(panel, action))
            return
        await panel.hub.dispatch_mod(interaction, action, member=panel.target)


class ModActionModal(discord.ui.Modal):
    TITLES = {
        "warn": "Warn member", "timeout": "Timeout member", "kick": "Kick member",
        "ban": "Ban member", "jail": "Jail member", "note": "Add staff note",
    }

    def __init__(self, panel: "ModerationConsoleView", action: str):
        super().__init__(title=f"{self.TITLES.get(action, action.title())} • NEXUS"[:45], timeout=300)
        self.panel = panel
        self.action = action
        self.duration = None
        if action == "timeout":
            self.duration = discord.ui.TextInput(
                label="Duration", required=True, default="10m", max_length=20,
                placeholder="30s, 10m, 2h, 3d (max 28 days)",
            )
            self.add_item(self.duration)
        if action == "note":
            self.reason = discord.ui.TextInput(
                label="Staff note", required=True, max_length=800,
                style=discord.TextStyle.paragraph, placeholder="Visible to moderators only",
            )
        else:
            self.reason = discord.ui.TextInput(
                label="Reason", required=action in {"warn", "kick", "ban", "jail"},
                max_length=400, default="" if action == "timeout" else "Rule violation",
                placeholder="Why is this action being taken?",
            )
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction):
        panel = self.panel
        target = panel.target
        if target is None:
            return await _notify_error(interaction, "That member is no longer selected. Reopen the console.")
        kwargs = {"member": target, "reason": (self.reason.value or "").strip() or None}
        if self.duration is not None:
            kwargs["duration"] = (self.duration.value or "10m").strip() or "10m"
        if self.action == "note":
            kwargs["note"] = (self.reason.value or "").strip()
        await panel.hub.dispatch_mod(interaction, self.action, **kwargs)


class ModerationConsoleView(discord.ui.View):
    def __init__(self, hub: "Hub", interaction: discord.Interaction, from_hub: bool = False):
        super().__init__(timeout=600)
        self.hub = hub
        self.owner_id = interaction.user.id
        self.guild = interaction.guild
        self.target: Optional[discord.Member] = None
        self.add_item(ModMemberSelect(self))
        self.add_item(ModActionSelect(self))
        if from_hub:
            self.add_item(_back_button(hub, row=3))
        refresh = discord.ui.Button(label="Refresh", emoji="🔄", style=discord.ButtonStyle.secondary, row=3)

        async def do_refresh(click: discord.Interaction):
            self.target = self.guild.get_member(self.target.id) if self.target else None
            await click.response.edit_message(embed=_mod_embed(self), view=self)

        refresh.callback = do_refresh
        self.add_item(refresh)
        self.add_item(_link_button("Open dashboard", _site("/server-management"), row=4, emoji="🌐"))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await _notify_error(interaction, "This console belongs to someone else. Run `/mod` to open your own.")
            return False
        return True


# ===========================================================================
# Server toolkit
# ===========================================================================

def _toolkit_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        title="🧭 Server Toolkit",
        description="Use the pickers below to inspect a member, role, or channel — or run a quick server check.",
        color=discord.Color.from_rgb(123, 92, 255),
    )
    embed.add_field(name="Members", value=f"{guild.member_count or len(guild.members)}", inline=True)
    embed.add_field(name="Roles", value=str(max(0, len(guild.roles) - 1)), inline=True)
    embed.add_field(name="Channels", value=str(len(guild.channels)), inline=True)
    embed.set_footer(text="Private panel · lookups stay ephemeral")
    return embed


class ToolkitUserSelect(discord.ui.UserSelect):
    def __init__(self, view: "ServerToolkitView"):
        super().__init__(placeholder="Look up a member…", min_values=1, max_values=1, row=0)
        self.panel = view

    async def callback(self, interaction: discord.Interaction):
        user = self.values[0]
        member = interaction.guild.get_member(user.id) or user
        await self.panel.hub.invoke("userinfo", interaction, member=member)


class ToolkitRoleSelect(discord.ui.RoleSelect):
    def __init__(self, view: "ServerToolkitView"):
        super().__init__(placeholder="Inspect a role…", min_values=1, max_values=1, row=1)
        self.panel = view

    async def callback(self, interaction: discord.Interaction):
        await self.panel.hub.invoke("roleinfo", interaction, role=self.values[0])


class ToolkitChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, view: "ServerToolkitView"):
        super().__init__(
            placeholder="Inspect a channel…", min_values=1, max_values=1, row=2,
            channel_types=[discord.ChannelType.text, discord.ChannelType.voice, discord.ChannelType.category, discord.ChannelType.news, discord.ChannelType.forum],
        )
        self.panel = view

    async def callback(self, interaction: discord.Interaction):
        channel = self.values[0]
        if hasattr(channel, "resolve"):
            channel = channel.resolve() or channel
        await self.panel.hub.invoke("channelinfo", interaction, channel=channel)


class AfkModal(discord.ui.Modal, title="Set AFK status"):
    def __init__(self, hub: "Hub"):
        super().__init__(timeout=300)
        self.hub = hub
        self.reason = discord.ui.TextInput(
            label="Away message", required=False, max_length=150, placeholder="AFK", default="AFK",
        )
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction):
        await self.hub.invoke("afk", interaction, reason=(self.reason.value or "AFK").strip() or "AFK")


class ServerToolkitView(discord.ui.View):
    def __init__(self, hub: "Hub", interaction: discord.Interaction, from_hub: bool = False):
        super().__init__(timeout=600)
        self.hub = hub
        self.owner_id = interaction.user.id
        self.guild = interaction.guild
        self.from_hub = from_hub
        self.add_item(ToolkitUserSelect(self))
        self.add_item(ToolkitRoleSelect(self))
        self.add_item(ToolkitChannelSelect(self))

        for label, emoji, handler in (
            ("Server overview", "🏠", lambda i: hub.invoke("serverinfo", i)),
            ("My avatar", "🖼", lambda i: hub.invoke("avatar", i)),
        ):
            button = discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.secondary, row=3)

            async def run(click: discord.Interaction, _handler=handler):
                await _handler(click)

            button.callback = run
            self.add_item(button)

        afk_button = discord.ui.Button(label="Set AFK", emoji="💤", style=discord.ButtonStyle.primary, row=3)

        async def open_afk(click: discord.Interaction):
            await click.response.send_modal(AfkModal(hub))

        afk_button.callback = open_afk
        self.add_item(afk_button)
        if from_hub:
            self.add_item(_back_button(hub, row=3))
        self.add_item(_link_button("Member tools on the web", _site("/server-management"), row=4, emoji="🌐"))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await _notify_error(interaction, "This toolkit belongs to someone else. Run `/server` to open your own.")
            return False
        return True


# ===========================================================================
# Community studio
# ===========================================================================

class SuggestModal(discord.ui.Modal, title="Suggest an idea"):
    def __init__(self, hub: "Hub"):
        super().__init__(timeout=300)
        self.hub = hub
        self.idea = discord.ui.TextInput(
            label="Your suggestion", required=True, max_length=1500, style=discord.TextStyle.paragraph,
            placeholder="Describe the idea for the server…",
        )
        self.add_item(self.idea)

    async def on_submit(self, interaction: discord.Interaction):
        await self.hub.invoke("suggest", interaction, idea=self.idea.value.strip())


class PollModal(discord.ui.Modal, title="Create a poll"):
    def __init__(self, hub: "Hub"):
        super().__init__(timeout=300)
        self.hub = hub
        self.question = discord.ui.TextInput(label="Question", required=True, max_length=220, placeholder="What should we play tonight?")
        self.options = discord.ui.TextInput(
            label="Choices (separate with |)", required=True, max_length=450,
            style=discord.TextStyle.paragraph, placeholder="Raids | Movie night | Free chat",
        )
        self.add_item(self.question)
        self.add_item(self.options)

    async def on_submit(self, interaction: discord.Interaction):
        await self.hub.invoke("poll", interaction, question=self.question.value.strip(), options=self.options.value.strip())


class AnnounceModal(discord.ui.Modal, title="Publish an announcement"):
    def __init__(self, hub: "Hub"):
        super().__init__(timeout=300)
        self.hub = hub
        self.title_text = discord.ui.TextInput(label="Title", required=True, max_length=180, placeholder="Important update")
        self.message = discord.ui.TextInput(
            label="Message", required=True, max_length=1800, style=discord.TextStyle.paragraph,
            placeholder="Write the announcement…",
        )
        self.ping = discord.ui.TextInput(label="Ping @everyone? (yes/no)", required=False, max_length=5, default="no")
        self.add_item(self.title_text)
        self.add_item(self.message)
        self.add_item(self.ping)

    async def on_submit(self, interaction: discord.Interaction):
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            return await _notify_error(interaction, "Run this from a regular text channel so the announcement has somewhere to go.")
        ping = (self.ping.value or "no").strip().casefold() in {"yes", "y", "true", "1", "everyone"}
        await self.hub.invoke(
            "announce", interaction, channel=channel, title=self.title_text.value.strip(),
            message=self.message.value.strip(), ping_everyone=ping,
        )


class ReviewDecisionModal(discord.ui.Modal):
    def __init__(self, hub: "Hub", message_id: str, decision: str):
        title = "Approve suggestion" if decision == "approved" else "Decline suggestion"
        super().__init__(title=f"{title} • NEXUS"[:45], timeout=300)
        self.hub = hub
        self.message_id = message_id
        self.decision = decision
        self.note = discord.ui.TextInput(
            label="Note for the suggestion (optional)", required=False, max_length=400,
            style=discord.TextStyle.paragraph,
        )
        self.add_item(self.note)

    async def on_submit(self, interaction: discord.Interaction):
        label = "Approve" if self.decision == "approved" else "Decline"
        await self.hub.invoke(
            "review", interaction, message_id=self.message_id,
            action=app_commands.Choice(name=label, value=self.decision),
            note=(self.note.value or "").strip() or None,
        )


class ReviewSuggestionSelect(discord.ui.Select):
    def __init__(self, view: "ReviewSuggestionsView", entries: list[tuple[str, str]]):
        options = [
            discord.SelectOption(label=label[:100] or "Suggestion", value=message_id, description=f"Message {message_id}")
            for message_id, label in entries[:25]
        ]
        super().__init__(placeholder="Choose a suggestion to review…", min_values=1, max_values=1, options=options, row=0)
        self.panel = view

    async def callback(self, interaction: discord.Interaction):
        self.panel.message_id = self.values[0]
        await interaction.response.edit_message(
            content=f"Selected suggestion `{self.values[0]}`. Now press **Approve** or **Decline**.",
            view=self.panel,
        )


class ReviewSuggestionsView(discord.ui.View):
    def __init__(self, hub: "Hub", entries: list[tuple[str, str]]):
        super().__init__(timeout=600)
        self.hub = hub
        self.message_id: Optional[str] = None
        self.add_item(ReviewSuggestionSelect(self, entries))
        approve = discord.ui.Button(label="Approve", emoji="✅", style=discord.ButtonStyle.success, row=1)

        async def do_approve(interaction: discord.Interaction):
            if not self.message_id:
                return await _notify_error(interaction, "Pick a suggestion first.")
            await interaction.response.send_modal(ReviewDecisionModal(hub, self.message_id, "approved"))

        approve.callback = do_approve
        self.add_item(approve)
        decline = discord.ui.Button(label="Decline", emoji="⛔", style=discord.ButtonStyle.danger, row=1)

        async def do_decline(interaction: discord.Interaction):
            if not self.message_id:
                return await _notify_error(interaction, "Pick a suggestion first.")
            await interaction.response.send_modal(ReviewDecisionModal(hub, self.message_id, "declined"))

        decline.callback = do_decline
        self.add_item(decline)


class CommunityStudioView(discord.ui.View):
    def __init__(self, hub: "Hub", interaction: discord.Interaction, from_hub: bool = False):
        super().__init__(timeout=600)
        self.hub = hub
        self.owner_id = interaction.user.id
        self.guild = interaction.guild
        for label, emoji, style, modal in (
            ("Suggest", "💡", discord.ButtonStyle.primary, SuggestModal),
            ("Create poll", "📊", discord.ButtonStyle.primary, PollModal),
            ("Announce", "📢", discord.ButtonStyle.secondary, AnnounceModal),
        ):
            button = discord.ui.Button(label=label, emoji=emoji, style=style, row=0)

            async def open_modal(click: discord.Interaction, _modal=modal):
                await click.response.send_modal(_modal(hub))

            button.callback = open_modal
            self.add_item(button)

        review = discord.ui.Button(label="Review suggestions", emoji="🛠", style=discord.ButtonStyle.secondary, row=0)

        async def open_review(click: discord.Interaction):
            cfg = hub.management.gcfg(interaction.guild.id).get("community_config") or {}
            channel_id = cfg.get("suggestion_channel_id")
            channel = interaction.guild.get_channel(int(channel_id)) if str(channel_id or "").isdigit() else None
            if not isinstance(channel, discord.TextChannel):
                return await _notify_error(click, "No suggestions channel is configured. Set one on the NEXUS dashboard → Community.")
            try:
                messages = [m async for m in channel.history(limit=40)]
            except discord.Forbidden:
                return await _notify_error(click, "I need View Channel and Read Message History in the suggestions channel.")
            entries: list[tuple[str, str]] = []
            for message in messages:
                if not message.embeds:
                    continue
                embed = message.embeds[0]
                if not (embed.footer.text or "").startswith("NEXUS_SUGGESTION|"):
                    continue
                if any((field.name or "").casefold() == "staff decision" for field in embed.fields):
                    continue
                label = " ".join((embed.description or "Suggestion").split())[:80]
                entries.append((str(message.id), f"💡 {label}"))
            if not entries:
                return await _notify_error(click, "No pending suggestions were found in the suggestions channel.")
            await click.response.send_message(
                content=f"Found **{len(entries)}** pending suggestion(s). Pick one, then Approve or Decline.",
                view=ReviewSuggestionsView(hub, entries), ephemeral=True,
            )

        review.callback = open_review
        self.add_item(review)

        if from_hub:
            self.add_item(_back_button(hub, row=1))
        self.add_item(_link_button("Community settings", _site("/server-management?tab=community"), row=2, emoji="🌐"))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await _notify_error(interaction, "This studio belongs to someone else. Run `/community` to open your own.")
            return False
        return True


def _community_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        title="📣 Community Studio",
        description="Share ideas, run quick polls, publish announcements, and review member suggestions — all without leaving Discord.",
        color=discord.Color.from_rgb(123, 92, 255),
    )
    embed.add_field(name="Suggestion box", value="Suggest an idea → posted with 👍/👎 reactions", inline=False)
    embed.add_field(name="Polls", value="2–5 choices, one-click reaction voting", inline=False)
    embed.add_field(name="Review", value="Approve or decline pending suggestions with an optional note", inline=False)
    embed.set_footer(text="Private panel · channel destinations are configured on the web dashboard")
    return embed


# ===========================================================================
# Setup console
# ===========================================================================

SETUP_SECTIONS = [
    ("reaction_roles", "🎭 Reaction roles", "Build self-assignable role menus"),
    ("automod", "🛡 AutoMod", "Filters, limits, punishments, exemptions"),
    ("roles", "🏷 Roles & self-role panels", "Give roles, build role menus"),
    ("welcome", "✨ Welcome card", "Greeting, image, test preview"),
    ("tickets", "🎫 Tickets", "Staff access, add/remove/rename"),
    ("events", "📅 Events", "Schedule, list, cancel events"),
    ("logging", "📋 Logging", "Test log entries and destination"),
    ("security", "🔒 Security", "Anti-nuke alert routing"),
    ("voice", "🔊 Voice rooms", "Temporary voice hub status"),
    ("access", "🔑 Access & locks", "Command, channel and role locks"),
    ("appearance", "🎨 Module appearance", "Names, avatars and module switches"),
]


class SetupSectionSelect(discord.ui.Select):
    def __init__(self, view: "SetupConsoleView"):
        super().__init__(
            placeholder="Choose a system to configure…", min_values=1, max_values=1, row=0,
            options=[discord.SelectOption(label=label[:100], value=value, description=desc[:100]) for value, label, desc in SETUP_SECTIONS],
        )
        self.panel = view

    async def callback(self, interaction: discord.Interaction):
        section = self.values[0]
        hub = self.panel.hub
        if section == "reaction_roles":
            await hub.management.role_button(interaction)
            return
        if section in {"automod", "roles", "welcome", "tickets", "events", "logging"}:
            await hub.invoke(section, interaction)
            return
        embed, view = hub.setup_info(interaction, section)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class SetupConsoleView(discord.ui.View):
    def __init__(self, hub: "Hub", interaction: discord.Interaction, from_hub: bool = False):
        super().__init__(timeout=600)
        self.hub = hub
        self.owner_id = interaction.user.id
        self.guild = interaction.guild
        self.add_item(SetupSectionSelect(self))
        if from_hub:
            self.add_item(_back_button(hub, row=1))
        refresh = discord.ui.Button(label="Refresh", emoji="🔄", style=discord.ButtonStyle.secondary, row=1)

        async def do_refresh(click: discord.Interaction):
            await click.response.edit_message(embed=_setup_embed(self.guild), view=self)

        refresh.callback = do_refresh
        self.add_item(refresh)
        self.add_item(_link_button("Open dashboard", _site("/server-management"), row=2, emoji="🌐"))
        self.add_item(_link_button("Moderation console", _site("/server-management?tab=automod"), row=2, emoji="🛡"))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await _notify_error(interaction, "This console belongs to someone else. Run `/setup` to open your own.")
            return False
        return True


def _setup_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        title="⚙ Setup Console",
        description=(
            "Quick controls live right here. Pick a system to open its control panel in Discord.\n"
            "Detailed setup — welcome card design, AutoMod tuning, ticket topics, module switches — lives on the web dashboard."
        ),
        color=discord.Color.from_rgb(123, 92, 255),
    )
    embed.add_field(name="🛡 AutoMod", value="Toggle rules, limits, exemptions, test the filter", inline=True)
    embed.add_field(name="🏷 Roles", value="Give/remove roles, build self-role panels", inline=True)
    embed.add_field(name="✨ Welcome", value="Edit greeting text, colors, preview, test", inline=True)
    embed.add_field(name="🎫 Tickets", value="Manage active tickets and staff access", inline=True)
    embed.add_field(name="📅 Events", value="Schedule, list and cancel events", inline=True)
    embed.add_field(name="📋 Logging", value="Check destination and send a test entry", inline=True)
    embed.set_footer(text="Private panel · select a system above")
    return embed


# ===========================================================================
# Raid console + persistent activity buttons
# ===========================================================================

def _active_raid(management: Any, guild: discord.Guild) -> Optional[dict]:
    try:
        raid = management.gcfg(guild.id).get("active_raid")
    except Exception:
        return None
    if not isinstance(raid, dict) or raid.get("status") not in {"lobby", "active"}:
        return None
    now = time.time()
    if now - float(raid.get("created_at", 0)) > 43200:
        return None
    expires = raid.get("expires_at")
    if expires and now >= float(expires):
        return None
    return raid


def _raid_console_embed(management: Any, guild: discord.Guild) -> discord.Embed:
    raid = _active_raid(management, guild)
    if not raid:
        embed = discord.Embed(
            title="⚔ Raid Console",
            description=(
                "**No raid is open right now.**\n"
                "Raid Managers can open a lobby here, or build bosses and loot in the Moveset Forge on the website."
            ),
            color=discord.Color.from_rgb(123, 92, 255),
        )
        embed.set_footer(text="Join, attack, and track raids with buttons — no command typing needed")
        return embed
    hp, max_hp = int(raid.get("boss_hp", 0)), max(1, int(raid.get("boss_max_hp", 1)))
    status = str(raid.get("status", "lobby"))
    players = raid.get("players") or {}
    lines = []
    for uid, player in list(players.items())[:15]:
        php, pmax = int(player.get("hp", 0)), max(1, int(player.get("max_hp", 100)))
        lines.append(f"<@{uid}> · `{_bar(php, pmax, 10)}` {php}/{pmax} HP · {int(player.get('damage', 0))} dmg")
    color = discord.Color.gold() if status == "lobby" else discord.Color.from_rgb(123, 92, 255)
    embed = discord.Embed(
        title=f"⚔ Raid · {raid.get('boss_name', 'Unknown Boss')}",
        description=(
            f"**Boss HP** `{_bar(hp, max_hp)}` **{hp:,}/{max_hp:,}**\n"
            f"**Status:** {'🟡 Lobby — waiting to start' if status == 'lobby' else '🔴 Battle in progress'}"
            f" · **Round** {int(raid.get('round', 0)) or '—'} · **Party** {len(players)}/{int(raid.get('max_players', 5))}"
        ),
        color=color,
    )
    embed.add_field(name="Party", value="\n".join(lines)[:1024] if lines else "No players have joined yet.", inline=False)
    if status == "lobby":
        embed.add_field(name="Next step", value="Players press **Join**, then a Raid Manager presses **Start**.", inline=False)
    elif raid.get("expires_at"):
        embed.add_field(name="Time limit", value=f"Ends <t:{int(raid['expires_at'])}:R>", inline=False)
    embed.set_footer(text=f"NEXUS Raids · boss HP bar updates as the party attacks")
    return embed


def _raid_actions(management: Any, guild: discord.Guild) -> list[tuple[str, str, str, str]]:
    return [
        ("join", "Join", "➕", "raid_join"),
        ("leave", "Leave", "🚪", "raid_leave"),
        ("start", "Start", "▶", "raid_start"),
        ("attack", "Attack", "🗡", "raid_attack"),
        ("status", "Status", "📜", "raid_status"),
        ("close", "Close", "✖", "raid_close"),
        ("inventory", "Inventory", "🎒", "raid_inventory"),
        ("leaderboard", "Leaderboard", "🏆", "raid_leaderboard"),
    ]


class RaidTechniqueSelect(discord.ui.Select):
    def __init__(self, hub: "Hub", guild: discord.Guild, row: int = 0):
        techniques = move_history.available(hub.management.gcfg(guild.id))
        options = [discord.SelectOption(label="Basic strike", value="__basic__", description="Unarmed attack · 30 base damage", emoji="✊")]
        if isinstance(techniques, dict):
            for name, data in list(techniques.items())[:24]:
                if not isinstance(data, dict):
                    data = {}
                damage = data.get("damage", data.get("base_damage", 30))
                options.append(discord.SelectOption(
                    label=str(name)[:100], value=str(name)[:100],
                    description=f"{damage} base damage" + (f" · {data.get('rarity')}" if data.get("rarity") else ""),
                ))
        super().__init__(placeholder="Choose your moveset…", min_values=1, max_values=1, options=options, row=row)
        self.hub = hub

    async def callback(self, interaction: discord.Interaction):
        value = self.values[0]
        technique = None if value == "__basic__" else value
        await self.hub.invoke("attack", interaction, parent="raid", technique=technique)


class RaidTechniqueView(discord.ui.View):
    def __init__(self, hub: "Hub", guild: discord.Guild):
        super().__init__(timeout=180)
        self.add_item(RaidTechniqueSelect(hub, guild))


class RaidBossSelect(discord.ui.Select):
    def __init__(self, hub: "Hub", guild: discord.Guild):
        bosses = [
            b for b in (hub.management.gcfg(guild.id).get("custom_bosses") or [])
            if isinstance(b, dict) and str(b.get("name", "")).strip()
        ]
        options = [discord.SelectOption(label="🎲 Random boss", value="__random__", description="Let NEXUS pick a configured boss")]
        for boss in bosses[:24]:
            hp = boss.get("hp", boss.get("health", "?"))
            options.append(discord.SelectOption(label=str(boss["name"])[:100], value=str(boss["name"])[:100], description=f"{hp} HP"))
        super().__init__(placeholder="Choose a boss for the lobby…", min_values=1, max_values=1, options=options, row=0)
        self.hub = hub

    async def callback(self, interaction: discord.Interaction):
        value = self.values[0]
        await self.hub.invoke("open", interaction, parent="raid", boss_name=None if value == "__random__" else value)


class RaidBossView(discord.ui.View):
    def __init__(self, hub: "Hub", guild: discord.Guild):
        super().__init__(timeout=180)
        self.add_item(RaidBossSelect(hub, guild))


class RaidConsoleView(discord.ui.View):
    def __init__(self, hub: "Hub", interaction: discord.Interaction, from_hub: bool = False):
        super().__init__(timeout=600)
        self.hub = hub
        self.owner_id = interaction.user.id
        self.guild = interaction.guild
        self.from_hub = from_hub
        raid = _active_raid(hub.management, interaction.guild)
        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        is_manager = _manager_allowed(hub.management, member, interaction.guild)
        status = raid.get("status") if raid else None
        have_bosses = bool(hub.management.gcfg(interaction.guild.id).get("custom_bosses"))

        def add_button(label, emoji, style, row, enabled, handler):
            button = discord.ui.Button(label=label, emoji=emoji, style=style, row=row, disabled=not enabled)

            async def run(click: discord.Interaction, _handler=handler):
                await _handler(click)

            button.callback = run
            self.add_item(button)
            return button

        add_button("Join", "➕", discord.ButtonStyle.success, 0, status == "lobby", lambda c: hub.invoke("join", c, parent="raid"))
        add_button("Leave", "🚪", discord.ButtonStyle.secondary, 0, status == "lobby", lambda c: hub.invoke("leave", c, parent="raid"))
        add_button("Start", "▶", discord.ButtonStyle.primary, 0, status == "lobby" and is_manager, lambda c: hub.invoke("start", c, parent="raid"))
        add_button("Attack", "🗡", discord.ButtonStyle.danger, 0, status == "active", lambda c: c.response.send_message("Choose your technique:", view=RaidTechniqueView(hub, c.guild), ephemeral=True))
        add_button("Status", "📜", discord.ButtonStyle.secondary, 0, raid is not None, lambda c: hub.invoke("status", c, parent="raid"))

        async def open_lobby(click: discord.Interaction):
            if have_bosses:
                await click.response.send_message("Choose a boss for the lobby:", view=RaidBossView(hub, click.guild), ephemeral=True)
            else:
                await hub.invoke("open", click, parent="raid")

        add_button("Open lobby", "⚔", discord.ButtonStyle.primary, 1, raid is None and is_manager, open_lobby)
        add_button("Inventory", "🎒", discord.ButtonStyle.secondary, 1, True, lambda c: hub.invoke("inventory", c, parent="raid"))
        add_button("Leaderboard", "🏆", discord.ButtonStyle.secondary, 1, True, lambda c: hub.invoke("leaderboard", c, parent="raid"))

        async def do_refresh(click: discord.Interaction):
            fresh = RaidConsoleView(hub, click, from_hub=self.from_hub)
            await click.response.edit_message(embed=_raid_console_embed(hub.management, click.guild), view=fresh)

        add_button("Refresh", "🔄", discord.ButtonStyle.secondary, 1, True, do_refresh)
        if from_hub:
            add_button("Back to hub", "↩", discord.ButtonStyle.secondary, 2, True, lambda c: hub.back_to_hub(c))
        workshop = discord.ui.Button(label="Moveset Forge", url=_site(f"/raids?guild_id={interaction.guild.id}"), style=discord.ButtonStyle.link, emoji="🛠", row=3 if from_hub else 2)
        self.add_item(workshop)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await _notify_error(interaction, "This raid console belongs to someone else. Run `/raid` to open your own.")
            return False
        return True


class RaidActivityView(discord.ui.View):
    """Persistent buttons attached to every raid lobby / battle post."""

    def __init__(self, hub: "Hub", guild_id: int | None = None):
        super().__init__(timeout=None)
        self.hub = hub

        def add(custom_id: str, label: str, emoji: str, style: discord.ButtonStyle, row: int, handler):
            button = discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=custom_id, row=row)

            async def callback(interaction: discord.Interaction, _handler=handler):
                await _handler(interaction)

            button.callback = callback
            self.add_item(button)

        def invoke(name):
            async def handler(interaction: discord.Interaction):
                await hub.invoke(name, interaction, parent="raid")
            return handler

        async def attack(interaction: discord.Interaction):
            await interaction.response.send_message("Choose your technique:", view=RaidTechniqueView(hub, interaction.guild), ephemeral=True)

        add("nexus:raid:join", "Join", "➕", discord.ButtonStyle.success, 0, invoke("join"))
        add("nexus:raid:attack", "Attack", "🗡", discord.ButtonStyle.danger, 0, attack)
        add("nexus:raid:status", "Status", "📜", discord.ButtonStyle.secondary, 0, invoke("status"))
        add("nexus:raid:leave", "Leave", "🚪", discord.ButtonStyle.secondary, 0, invoke("leave"))
        add("nexus:raid:start", "Start", "▶", discord.ButtonStyle.primary, 1, invoke("start"))
        add("nexus:raid:close", "Close", "✖", discord.ButtonStyle.secondary, 1, invoke("close"))
        add("nexus:raid:inventory", "Inventory", "🎒", discord.ButtonStyle.secondary, 1, invoke("inventory"))
        add("nexus:raid:leaderboard", "Leaderboard", "🏆", discord.ButtonStyle.secondary, 1, invoke("leaderboard"))
        if guild_id:
            self.add_item(_link_button("Workshop", _site(f"/raids?guild_id={guild_id}"), row=2, emoji="🛠"))


# ===========================================================================
# Hub
# ===========================================================================

class HubSectionSelect(discord.ui.Select):
    def __init__(self, view: "NexusHubView", options: list[discord.SelectOption]):
        super().__init__(placeholder="Choose a module or tool…", min_values=1, max_values=1, options=options, row=0)
        self.panel = view

    async def callback(self, interaction: discord.Interaction):
        embed, view = self.panel.hub.section(interaction, self.values[0])
        await interaction.response.edit_message(embed=embed, view=view)


class NexusHubView(discord.ui.View):
    def __init__(self, hub: "Hub", interaction: discord.Interaction, options: list[discord.SelectOption]):
        super().__init__(timeout=600)
        self.hub = hub
        self.owner_id = interaction.user.id
        self.guild = interaction.guild
        self.add_item(HubSectionSelect(self, options))
        refresh = discord.ui.Button(label="Refresh", emoji="🔄", style=discord.ButtonStyle.secondary, row=1)

        async def do_refresh(click: discord.Interaction):
            embed, view = hub.build_hub(click)
            await click.response.edit_message(embed=embed, view=view)

        refresh.callback = do_refresh
        self.add_item(refresh)
        self.add_item(_link_button("Dashboard", _site("/server-management"), row=1, emoji="🌐"))
        self.add_item(_link_button("How do I…?", _site("/guide"), row=1, emoji="❓"))
        if _enabled(hub.management, interaction.guild).get("games"):
            self.add_item(_link_button("Moveset Forge", _site("/raids"), row=1, emoji="🛠"))
        if _enabled(hub.management, interaction.guild).get("archives"):
            self.add_item(_link_button("Archives", _site("/archives"), row=1, emoji="📚"))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await _notify_error(interaction, "This Control Center belongs to someone else. Run `/nexus` to open your own.")
            return False
        return True


class InfoView(discord.ui.View):
    def __init__(self, hub: "Hub", links: list[tuple[str, str]], from_hub: bool = True):
        super().__init__(timeout=600)
        if from_hub:
            self.add_item(_back_button(hub, row=0))
        for label, url in links[:4]:
            self.add_item(_link_button(label, url, row=1))


class Hub:
    def __init__(self, bot: Any, management: Any):
        self.bot = bot
        self.management = management
        self.index = _build_index(management)
        self.commands: dict[str, app_commands.Command] = {}

    # -- legacy bridge ------------------------------------------------------
    def find(self, name: str, parent: str | None = None):
        key = f"{parent}:{name}" if parent else name
        command = self.index.get(key)
        if command is None and parent is None:
            command = self.index.get(name)
        return command

    async def invoke(self, name: str, interaction: discord.Interaction, parent: str | None = None, **kwargs):
        command = self.find(name, parent)
        if command is None:
            return await _notify_error(interaction, "That action is not available right now.")
        for check in getattr(command, "checks", []) or []:
            try:
                passed = await discord.utils.maybe_coroutine(check, interaction)
            except app_commands.CheckFailure as exc:
                return await _notify_error(interaction, str(exc) or "You do not have permission to use that action.")
            except Exception:
                passed = False
            if not passed:
                return await _notify_error(interaction, "You do not have permission to use that action.")
        try:
            await command.callback(interaction, **kwargs)
        except app_commands.CheckFailure as exc:
            await _notify_error(interaction, str(exc) or "You do not have permission to use that action.")
        except Exception:
            log.exception("NEXUS hub action failed: %s:%s", parent, name)
            if not interaction.response.is_done():
                await _notify_error(interaction, "That action hit an unexpected error. Check the bot logs for details.")
            else:
                try:
                    await interaction.followup.send("That action hit an unexpected error. Check the bot logs for details.", ephemeral=True)
                except (discord.NotFound, discord.HTTPException):
                    pass

    async def dispatch_mod(
        self, interaction: discord.Interaction, action: str, *, member: discord.Member | discord.User | None = None,
        reason: str | None = None, duration: str | None = None, note: str | None = None,
        text: str | None = None, amount: int | None = None, channel: discord.TextChannel | None = None,
        contains: str | None = None, user: discord.User | None = None,
    ):
        guild = interaction.guild
        if guild is None:
            return await _notify_error(interaction, "Use this in a server.")
        target = member
        if isinstance(target, discord.User) and not isinstance(target, discord.Member):
            target = guild.get_member(target.id)
        target_user = user or member
        mapping = {"timeout": "mute"}
        legacy = mapping.get(action, action)
        if legacy == "unban":
            if target_user is None:
                return await _notify_error(interaction, "Provide the user to unban (`target:`).")
            return await self.invoke(legacy, interaction, parent="moderation", user=target_user, reason=reason or "No reason provided")
        if legacy == "warnings" and target is None:
            return await self.invoke("warnings", interaction, parent="moderation")
        # Channel-level tools never need a selected member.
        # Channel actions target the channel where /mod was invoked. A generic
        # channel option exposed an irrelevant picker for member actions like warn.
        active_channel = interaction.channel
        if legacy == "slowmode":
            if not isinstance(active_channel, discord.TextChannel):
                return await _notify_error(interaction, "Run slowmode in a text channel.")
            return await self.invoke("slowmode", interaction, parent="moderation", seconds=int(amount if amount is not None else 10), channel=active_channel)
        if legacy in {"lock", "unlock"}:
            kwargs_channel: dict[str, Any] = {}
            if isinstance(active_channel, discord.TextChannel):
                kwargs_channel["channel"] = active_channel
            if reason:
                kwargs_channel["reason"] = reason
            return await self.invoke(legacy, interaction, parent="moderation", **kwargs_channel)
        if legacy == "purge":
            if not isinstance(active_channel, discord.TextChannel):
                return await _notify_error(interaction, "Run purge in a text channel.")
            return await self.invoke("purge", interaction, parent="moderation", amount=int(amount or 25), member=target, contains=contains or text, channel=active_channel)
        if target is None:
            return await _notify_error(interaction, "Pick a member first.")
        if legacy in {"warn", "mute", "kick", "ban", "jail", "note", "history", "warnings", "clear_warnings", "unjail", "report", "unmute"}:
            kwargs: dict[str, Any] = {"member": target}
            if legacy == "warn":
                kwargs["reason"] = reason or "Rule violation"
            elif legacy == "mute":
                kwargs["duration"] = duration or "10m"
                kwargs["reason"] = reason or "No reason provided"
            elif legacy in {"kick", "ban"}:
                kwargs["reason"] = reason or "No reason provided"
            elif legacy == "jail":
                kwargs["reason"] = reason or "No reason provided"
            elif legacy == "note":
                value = (note or text or reason or "").strip()
                if len(value) < 3:
                    return await _notify_error(interaction, "Write a staff note of at least 3 characters.")
                kwargs["note"] = value
            elif legacy == "report":
                kwargs["reason"] = reason or text or ""
            elif legacy == "unjail":
                pass
            elif legacy == "unmute":
                kwargs["reason"] = reason or "No reason provided"
            return await self.invoke(legacy, interaction, parent="moderation", **kwargs)
        if legacy == "nickname":
            return await self.invoke("nickname", interaction, parent="moderation", member=target, nickname=text)
        return await _notify_error(interaction, f"Unknown moderation action: {action}")

    # -- publishing ---------------------------------------------------------
    def templates_for(self, module_key: str) -> list:
        if module_key == "server_management":
            return [self.commands[k] for k in ("mod", "server", "community", "setup", "reaction-roles") if k in self.commands] + [
                command for command in map(self.index.get, ("calendar", "custom", "form", "lockdown")) if command is not None]
        if module_key == "community":
            return [command for command in map(self.index.get, ("roadmap", "intro", "wrapped", "level")) if command is not None]
        if module_key == "games":
            return [
                self.commands[key]
                for key in ("raid", "raid-finder", "builder")
                if key in self.commands
            ]
        if module_key == "archives":
            items = []
            for key in ("archive", "quote", "Quote message"):
                command = self.index.get(key)
                if command is not None:
                    items.append(command)
            return items
        return []

    def new_raid_activity_view(self, guild_id: int | None = None) -> RaidActivityView:
        return RaidActivityView(self, guild_id)

    # -- hub rendering ------------------------------------------------------
    def build_hub(self, interaction: discord.Interaction):
        guild = interaction.guild
        management = self.management
        if guild is None:
            embed = discord.Embed(
                title="NEXUS · Control Center",
                description="Add NEXUS to a server and use `/nexus` there to open the interactive Control Center.",
                color=discord.Color.from_rgb(123, 92, 255),
            )
            view = InfoView(self, [("Invite NEXUS", "https://discord.com/oauth2/authorize?client_id=1578591755048063149&scope=bot%20applications.commands&permissions=8"), ("Open dashboard", _site("/"))], from_hub=False)
            return embed, view
        modules = _enabled(management, guild)
        cfg = management.gcfg(guild.id)
        sm = bool(modules.get("server_management"))
        echo_on = bool(modules.get("echo"))
        games_on = bool(modules.get("games"))
        archives_on = bool(modules.get("archives"))

        embed = discord.Embed(
            title="NEXUS · Control Center",
            description=f"**{discord.utils.escape_markdown(guild.name)}**\nChoose a tool below. Everything here is private to you and permission-checked.",
            color=discord.Color.from_rgb(123, 92, 255),
        )
        lib = cfg.get("archive_library") or {}
        raid = _active_raid(management, guild)
        module_lines = []
        module_lines.append(("🛡 **Server Management**", "Online · moderation, setup panels, tickets, logging" if sm else "Off · enable it on the dashboard"))
        module_lines.append(("◉ **Echo**", "Listening for its name in chat" if echo_on else "Off · enable it on the dashboard"))
        if games_on:
            raid_txt = f"Raid open: {raid.get('boss_name')} ({raid.get('status')})" if raid else "Raid console ready"
            module_lines.append(("⚔ **Games**", raid_txt))
        else:
            module_lines.append(("⚔ **Games**", "Off · enable it on the dashboard"))
        if archives_on:
            module_lines.append(("📚 **Archive**", f"{len(lib.get('conversations') or [])} books · {len(lib.get('quotes') or [])} quotes saved"))
        else:
            module_lines.append(("📚 **Archive**", "Off · enable it on the dashboard"))
        embed.add_field(name="Modules", value="\n".join(f"{name} — {status}" for name, status in module_lines)[:1024], inline=False)
        embed.add_field(
            name="How it works",
            value="Daily tasks run from Discord panels. Deep setup (module switches, appearance, welcome cards, AutoMod tuning) stays on the web dashboard.",
            inline=False,
        )
        embed.set_footer(text="/help for the quick guide · /mod /server /community /setup /raid /archive also open their panels directly")

        options: list[discord.SelectOption] = []
        if sm:
            options.append(discord.SelectOption(label="Moderation Console", value="moderation", emoji="🛡", description="Warn, timeout, kick, ban, jail, notes, channel tools"))
            options.append(discord.SelectOption(label="Server Toolkit", value="server", emoji="🧭", description="Member, role and channel lookups · AFK"))
            options.append(discord.SelectOption(label="Community Studio", value="community", emoji="📣", description="Suggestions, polls, announcements, review"))
            options.append(discord.SelectOption(label="Setup Console", value="setup", emoji="⚙", description="AutoMod, roles, welcome, tickets, events, logging"))
        if games_on:
            options.append(discord.SelectOption(label="Raid Console", value="raid", emoji="⚔", description="Open lobbies, join, attack, loot and leaderboard"))
        if archives_on:
            options.append(discord.SelectOption(label="Archive Library", value="archive", emoji="📚", description="Browse books and quotes, open a book reader"))
        if echo_on:
            options.append(discord.SelectOption(label="Echo", value="echo", emoji="◉", description="How Echo works and where to customize it"))
        if not options:
            options.append(discord.SelectOption(label="No modules enabled yet", value="none", emoji="🌙", description="Enable modules on the NEXUS website dashboard"))
        view = NexusHubView(self, interaction, options)
        return embed, view

    def section(self, interaction: discord.Interaction, key: str):
        if key == "moderation":
            return self._mod_section(interaction)
        if key == "server":
            view = ServerToolkitView(self, interaction, from_hub=True)
            return _toolkit_embed(interaction.guild), view
        if key == "community":
            view = CommunityStudioView(self, interaction, from_hub=True)
            return _community_embed(interaction.guild), view
        if key == "setup":
            view = SetupConsoleView(self, interaction, from_hub=True)
            return _setup_embed(interaction.guild), view
        if key == "raid":
            view = RaidConsoleView(self, interaction, from_hub=True)
            return _raid_console_embed(self.management, interaction.guild), view
        if key == "archive":
            return self._archive_section(interaction)
        if key == "echo":
            modules = _enabled(self.management, interaction.guild)
            embed = discord.Embed(
                title="◉ Echo",
                description=(
                    "Echo is NEXUS's name-first assistant. In any channel NEXUS can read, address Echo by its "
                    "configured name (or mention NEXUS) and it answers with server-aware guides or your custom starters.\n\n"
                    "**Try:** `Echo, can you explain the ticket system?`\n**Or:** `Atlas, show me the commands` (if renamed)"
                ),
                color=discord.Color.from_rgb(123, 92, 255),
            )
            embed.add_field(name="Status", value="Enabled in this server" if modules.get("echo") else "Not enabled yet", inline=False)
            embed.add_field(name="Customize", value="Identity, starter phrases, response overrides, and cooldown live on the Echo dashboard.", inline=False)
            view = InfoView(self, [("Echo dashboard", _site("/echo"))], from_hub=True)
            return embed, view
        embed = discord.Embed(
            title="No modules enabled yet",
            description="Enable Server Management, Echo, Games, or Archive on the NEXUS website dashboard to unlock these tools here.",
            color=discord.Color.from_rgb(123, 92, 255),
        )
        return embed, InfoView(self, [("Open dashboard", _site("/server-management"))], from_hub=True)

    def _mod_section(self, interaction: discord.Interaction):
        view = ModerationConsoleView(self, interaction, from_hub=True)
        return _mod_embed(view), view

    def _archive_section(self, interaction: discord.Interaction):
        module = getattr(self.bot, "_nexus_archives_module", None)
        if module is None:
            embed = discord.Embed(title="📚 Archive", description="Archive module is not loaded.", color=discord.Color.from_rgb(123, 92, 255))
            return embed, InfoView(self, [("Archive dashboard", _site("/archives"))], from_hub=True)
        from . import archives as archive_module

        view = archive_module.ArchiveLibraryView(
            module, interaction.guild,
            back_callback=lambda i: self.back_to_hub(i),
        )
        return view.make_embed(), view

    async def back_to_hub(self, interaction: discord.Interaction):
        embed, view = self.build_hub(interaction)
        await interaction.response.edit_message(embed=embed, view=view)

    async def open_hub(self, interaction: discord.Interaction):
        embed, view = self.build_hub(interaction)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    def setup_info(self, interaction: discord.Interaction, section: str):
        guild = interaction.guild
        cfg = self.management.gcfg(guild.id)
        links = [("Open dashboard", _site("/server-management"))]
        back = True
        if section == "security":
            channel_id = cfg.get("antinuke_log_id")
            channel = guild.get_channel(int(channel_id)) if str(channel_id or "").isdigit() else None
            embed = discord.Embed(title="🔒 Security", color=discord.Color.from_rgb(123, 92, 255))
            embed.add_field(name="Anti-nuke alerts", value=f"Routed to {channel.mention}" if isinstance(channel, discord.TextChannel) else "Not configured yet", inline=False)
            embed.add_field(name="What it protects", value="Mass bans, channel/role deletions and bot additions trigger alerts and role stripping for offenders.", inline=False)
            embed.add_field(name="Configure", value="Choose the alert channel and thresholds on the NEXUS dashboard → Security.", inline=False)
            links.insert(0, ("Security settings", _site("/server-management?tab=security")))
        elif section == "voice":
            hub_id = cfg.get("tempvoice_hub_id")
            channel = guild.get_channel(int(hub_id)) if str(hub_id or "").isdigit() else None
            embed = discord.Embed(title="🔊 Temporary voice rooms", color=discord.Color.from_rgb(123, 92, 255))
            embed.add_field(name="Creator channel", value=channel.mention if channel else "Not configured yet", inline=False)
            embed.add_field(name="How it works", value="Members join the creator channel and NEXUS builds a temporary room with its own control panel.", inline=False)
            links.insert(0, ("Voice settings", _site("/server-management?tab=voice")))
        elif section == "access":
            command_locks = cfg.get("command_locks") or {}
            channel_locks = cfg.get("channel_locks") or {}
            embed = discord.Embed(title="🔑 Access & locks", color=discord.Color.from_rgb(123, 92, 255))
            embed.add_field(name="Command locks", value=f"{len(command_locks)} locked command(s)", inline=True)
            embed.add_field(name="Channel locks", value=f"{len(channel_locks)} locked channel(s)", inline=True)
            embed.add_field(name="Manage locks", value="Use the Command Access tab on the dashboard to lock commands, channels, or bot-wide roles. Quick channel lock/unlock lives in `/mod`.", inline=False)
            links.insert(0, ("Command access", _site("/server-management?tab=general")))
        else:
            embed = discord.Embed(
                title="🎨 Module appearance",
                description="Give each module its own display name and avatar, and switch modules on or off for this server.",
                color=discord.Color.from_rgb(123, 92, 255),
            )
            embed.add_field(name="Server Management", value="Dashboard → Server Management → Appearance", inline=False)
            embed.add_field(name="Echo", value="Dashboard → Echo → Appearance", inline=False)
            embed.add_field(name="Games & Archive", value="Their dashboards include an Appearance tab.", inline=False)
            links = [("Dashboard", _site("/server-management"))]
        return embed, InfoView(self, links, from_hub=back)


# ===========================================================================
# Published slash commands
# ===========================================================================

def _make_commands(hub: Hub) -> dict[str, app_commands.Command]:
    commands: dict[str, app_commands.Command] = {}

    @app_commands.command(name="mod", description="Open the private Moderation Console.")
    async def mod_command(interaction: discord.Interaction):
        if interaction.guild is None:
            return await _notify_error(interaction, "Use `/mod` inside a server.")
        view = ModerationConsoleView(hub, interaction)
        await interaction.response.send_message(embed=_mod_embed(view), view=view, ephemeral=True)

    commands["mod"] = mod_command

    @app_commands.command(name="server", description="Open the Server Toolkit: member, role, channel lookups and AFK.")
    async def server_command(interaction: discord.Interaction):
        if interaction.guild is None:
            return await _notify_error(interaction, "Use `/server` inside a server.")
        view = ServerToolkitView(hub, interaction)
        await interaction.response.send_message(embed=_toolkit_embed(interaction.guild), view=view, ephemeral=True)

    commands["server"] = server_command

    @app_commands.command(name="community", description="Open the Community Studio: suggestions, polls, announcements.")
    async def community_command(interaction: discord.Interaction):
        if interaction.guild is None:
            return await _notify_error(interaction, "Use `/community` inside a server.")
        view = CommunityStudioView(hub, interaction)
        await interaction.response.send_message(embed=_community_embed(interaction.guild), view=view, ephemeral=True)

    commands["community"] = community_command

    # Temporary builder access is managed in Discord. Tokens are one-use,
    # bound to one member and stored only as hashes by builder_sessions.
    builder_group = app_commands.Group(name="builder", description="Moveset Forge builders and temporary access.")
    BUILDER_LABELS = {
        "movesets": "Moveset", "abilities": "Ability", "crates": "Crate", "bosses": "Boss", "recipes": "Recipe",
        "weapons": "Weapon", "accessories_titles": "Accessories & Titles", "affixes": "Affix",
    }
    workspace_choices = [
        app_commands.Choice(name="Move Sets", value="movesets"),
        app_commands.Choice(name="Abilities", value="abilities"),
        app_commands.Choice(name="Crates", value="crates"),
        app_commands.Choice(name="Bosses", value="bosses"),
        app_commands.Choice(name="Recipes", value="recipes"),
        app_commands.Choice(name="Weapons", value="weapons"),
        app_commands.Choice(name="Accessories & Titles", value="accessories_titles"),
        app_commands.Choice(name="Affixes", value="affixes"),
    ]

    async def persist_builder_config(interaction: discord.Interaction, config: dict, previous_sessions: dict):
        try:
            future = hub.management.save_config(hub.management.config)
            if future is not None:
                await asyncio.wrap_future(future)
            return True
        except Exception:
            config["builder_sessions"] = previous_sessions
            log.exception("Could not persist builder access for guild %s", interaction.guild_id)
            await _notify_error(interaction, "Builder access could not be saved. No access change was confirmed.")
            return False

    @builder_group.command(name="invite", description="Invite one member to a builder workspace temporarily.")
    @app_commands.describe(member="The member receiving access", workspace="The workspace they may use", hours="Access duration (1–72 hours)", allow_code="Let them use Advanced Coding (off by default)")
    @app_commands.choices(workspace=workspace_choices)
    async def builder_invite(
        interaction: discord.Interaction,
        member: discord.Member,
        workspace: app_commands.Choice[str],
        hours: app_commands.Range[int, 1, builder_sessions.MAX_HOURS] = 24,
        allow_code: bool = False,
    ):
        guild = interaction.guild
        actor = interaction.user
        if guild is None or not isinstance(actor, discord.Member):
            return await _notify_error(interaction, "Use this command inside a server.")
        if not (actor.guild_permissions.administrator or actor.id == guild.owner_id):
            return await _notify_error(interaction, "Only this server's owner or an Administrator can invite builders.")
        if not hub.management.gcfg(guild.id).get("enabled_modules", {}).get("games", False):
            return await _notify_error(interaction, "Games is disabled in this server.")
        config = hub.management.gcfg(guild.id)
        previous = copy.deepcopy(config.get("builder_sessions", {}))
        try:
            token = builder_sessions.invite(
                config, str(member.id), [workspace.value], int(hours), str(actor.id), time.time(), allow_code
            )
        except (TypeError, ValueError) as exc:
            return await _notify_error(interaction, str(exc))
        if not await persist_builder_config(interaction, config, previous):
            return
        message = (
            f"You have a temporary NEXUS Raid Builder invitation for **{workspace.name}** in **{guild.name}**. "
            f"It expires in {int(hours)} hour(s). Redeem it with /builder redeem and the token below. "
            "The token works once and only for your Discord account."
            f"\n\n{token}"
        )
        try:
            await member.send(message)
        except (discord.Forbidden, discord.HTTPException):
            # A builder invitation is private by design. Never expose its bearer
            # token in a server response or leave an undelivered session active.
            config["builder_sessions"] = previous
            try:
                future = hub.management.save_config(hub.management.config)
                if future is not None:
                    await asyncio.wrap_future(future)
            except Exception:
                log.exception("Could not roll back undelivered builder invite for guild %s", guild.id)
                return await _notify_error(
                    interaction,
                    "I couldn't DM that member, and the invite rollback could not be confirmed. Check builder sessions before retrying.",
                )
            return await _notify_error(
                interaction,
                "I couldn't DM that member, so no builder invitation was left active. Ask them to enable DMs from server members and try again.",
            )
        await _reply(interaction, f"Temporary {workspace.name} invitation sent privately to {member.mention}. It expires in {int(hours)} hour(s).")

    @builder_group.command(name="redeem", description="Redeem a one-use Raid Builder invitation sent to you.")
    @app_commands.describe(token="The private one-use token from your invitation")
    async def builder_redeem(interaction: discord.Interaction, token: str):
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            return await _notify_error(interaction, "Use this command inside the server where you were invited.")
        if not hub.management.gcfg(guild.id).get("enabled_modules", {}).get("games", False):
            return await _notify_error(interaction, "Games is disabled in this server.")
        config = hub.management.gcfg(guild.id)
        previous = copy.deepcopy(config.get("builder_sessions", {}))
        try:
            grant = builder_sessions.redeem(config, str(interaction.user.id), token.strip(), time.time())
        except (TypeError, ValueError) as exc:
            return await _notify_error(interaction, str(exc))
        if not await persist_builder_config(interaction, config, previous):
            return
        workspace = next((w for w in grant["workspaces"] if w in BUILDER_LABELS), None)
        if workspace is None:
            return await _notify_error(interaction, "Your invitation was redeemed, but its workspace destination is not recognized. Ask a server administrator to issue a new invitation.")
        label = BUILDER_LABELS[workspace]
        url = _site(f"/forge?guild_id={guild.id}&section={workspace}")
        await _reply(
            interaction,
            f"Builder invitation redeemed. Your temporary access is active for **{label}** in **{guild.name}**.\n"
            f"[Open your {label} Builder]({url})",
        )

    @builder_group.command(name="open", description="Open one of your builders.")
    @app_commands.describe(workspace="The builder to open")
    @app_commands.choices(workspace=workspace_choices)
    async def builder_open(interaction: discord.Interaction, workspace: app_commands.Choice[str]):
        guild = interaction.guild
        if guild is None:
            return await _notify_error(interaction, "Use this command inside a server.")
        if not hub.management.gcfg(guild.id).get("enabled_modules", {}).get("games", False):
            return await _notify_error(interaction, "Games is disabled in this server.")
        # The website checks access again on every load and save, so this only links.
        url = _site(f"/forge?guild_id={guild.id}&section={workspace.value}")
        await _reply(interaction, f"[Open the {workspace.name} Builder]({url}). Sign in with Discord; you'll need a raid role or an invitation.")

    commands["builder"] = builder_group

    @app_commands.command(name="setup", description="Open the Setup Console for moderation, roles, welcome, tickets and more.")
    async def setup_command(interaction: discord.Interaction):
        if interaction.guild is None:
            return await _notify_error(interaction, "Use `/setup` inside a server.")
        view = SetupConsoleView(hub, interaction)
        await interaction.response.send_message(embed=_setup_embed(interaction.guild), view=view, ephemeral=True)

    commands["setup"] = setup_command

    @app_commands.command(name="reaction-roles", description="Make a menu where members pick their own roles.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_roles=True)
    async def reaction_roles_command(interaction: discord.Interaction):
        await hub.management.role_button(interaction)

    commands["reaction-roles"] = reaction_roles_command

    async def raid_technique_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        if interaction.guild is None:
            return []
        techniques = move_history.available(hub.management.gcfg(interaction.guild.id))
        needle = (current or "").casefold()
        names = [str(name) for name in techniques.keys()] if isinstance(techniques, dict) else []
        return [app_commands.Choice(name=name[:100], value=name[:100]) for name in names if needle in name.casefold()][:25]

    @app_commands.command(name="raid", description="Open a raid in the configured Raid Channel or run a raid action.")
    @app_commands.describe(
        action="Raid action (leave blank to open a raid in the configured Raid Channel)",
        boss_name="Boss for an open lobby (leave blank for random)",
        technique="Technique for your attack",
        crate_id="Crate ID shown in your inventory",
    )
    @app_commands.choices(action=[
        app_commands.Choice(name="Open lobby", value="open"),
        app_commands.Choice(name="Join lobby", value="join"),
        app_commands.Choice(name="Start battle", value="start"),
        app_commands.Choice(name="Attack boss", value="attack"),
        app_commands.Choice(name="Raid status", value="status"),
        app_commands.Choice(name="Leave lobby", value="leave"),
        app_commands.Choice(name="Close raid", value="close"),
        app_commands.Choice(name="My stats", value="stats"),
        app_commands.Choice(name="Inventory", value="inventory"),
        app_commands.Choice(name="Open a crate", value="open_crate"),
        app_commands.Choice(name="Leaderboard", value="leaderboard"),
        app_commands.Choice(name="Open Moveset Forge", value="workshop"),
        app_commands.Choice(name="NXL language dictionary", value="nxl_help"),
    ])
    @app_commands.autocomplete(technique=raid_technique_autocomplete)
    async def raid_command(
        interaction: discord.Interaction,
        action: Optional[app_commands.Choice[str]] = None,
        boss_name: Optional[str] = None,
        technique: Optional[str] = None,
        crate_id: Optional[str] = None,
    ):
        if interaction.guild is None:
            return await _notify_error(interaction, "Use `/raid` inside a server.")
        if action is None:
            # The default /raid action opens a real lobby in the configured Raid Channel.
            # The Games handler validates the channel and refuses to create a raid if none is set.
            await hub.invoke("open", interaction, parent="raid")
            return
        choice = action.value
        if choice == "nxl_help":
            dictionary = nxl.dictionary()
            embed = discord.Embed(
                title="NXL v1 · Executable language dictionary",
                description=(
                    f"Grammar: `{dictionary['grammar']}`\n"
                    f"Triggers: {', '.join(dictionary['triggers'])}\n"
                    f"Scopes: {', '.join(dictionary['scopes'])}\n"
                    f"Opcodes: {', '.join(dictionary['opcodes'])}\n"
                    "Only the listed triggers and opcodes execute in the current raid engine. "
                    "Unsupported language families are rejected rather than treated as working features."
                ),
                color=discord.Color.from_str("#376794"),
            )
            embed.add_field(name="Triggers", value="\n".join(f"`!{key}` — {value}" for key, value in dictionary["triggers"].items())[:1024], inline=False)
            embed.add_field(name="Scopes", value="\n".join(f"`~{key}` — {value}" for key, value in dictionary["scopes"].items())[:1024], inline=False)
            embed.add_field(name="Opcodes", value="\n".join(f"`{key}` — {value['name']}: {value['description']}" for key, value in dictionary["opcodes"].items())[:1024], inline=False)
            embed.add_field(name="Limits", value="\n".join(f"{key.replace('_', ' ')}: {value}" for key, value in dictionary["limits"].items())[:1024], inline=False)
            embed.add_field(name="Not implemented yet", value="\n".join(dictionary["not_yet_supported"])[:1024], inline=False)
            return await interaction.response.send_message(embed=embed, ephemeral=True)
        if choice == "workshop":
            view = InfoView(hub, [("Open Moveset Forge", _site(f"/raids?guild_id={interaction.guild.id}"))], from_hub=False)
            embed = discord.Embed(
                title="🛠 Moveset Forge",
                description="build bosses, loot, Movesets and rewards in the connected Moveset Forge on the website.",
                color=discord.Color.from_rgb(123, 92, 255),
            )
            return await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        if choice == "open_crate" and not crate_id:
            return await _notify_error(interaction, "Add `crate_id:` — run `/raid action:Inventory` to see your crate IDs.")
        if choice == "attack":
            await hub.invoke("attack", interaction, parent="raid", technique=technique)
            return
        if choice == "open":
            await hub.invoke("open", interaction, parent="raid", boss_name=boss_name)
            return
        if choice == "open_crate":
            await hub.invoke("open_crate", interaction, parent="raid", crate_id=crate_id)
            return
        await hub.invoke(choice, interaction, parent="raid")

    commands["raid"] = raid_command
    return commands


def install(bot: Any, management: Any) -> Hub:
    existing = getattr(bot, "_nexus_hub", None)
    if existing is not None:
        return existing
    hub = Hub(bot, management)
    hub.commands = _make_commands(hub)
    # Module command groups are indexed from the registered templates, but are
    # not created by _make_commands. Expose Raid Finder to the Games publisher.
    raid_finder = hub.index.get("raid-finder")
    if raid_finder is not None:
        hub.commands["raid-finder"] = raid_finder
    setattr(bot, "_nexus_hub", hub)
    # Persistent raid buttons stay live across restarts.
    try:
        bot.add_view(hub.new_raid_activity_view())
    except Exception:
        log.exception("Could not register the persistent raid activity view")
    return hub
