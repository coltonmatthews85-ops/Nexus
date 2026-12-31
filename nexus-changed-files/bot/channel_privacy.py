"""Who may see a channel NEXUS creates, decided by what the channel is for."""
from __future__ import annotations

import discord

PRIVATE_WORDS = frozenset("log logs modlog modlogs staff mod mods moderation moderator admin security jail exempt audit".split())
PUBLIC_NAMES = ("welcome", "rules", "info", "announcements", "ticket-panel", "tickets")


def is_private(name: str) -> bool:
    words = name.lower().replace("_", "-").split("-")
    return any(word in PRIVATE_WORDS for word in words)


def overwrites_for(guild, name: str, staff_roles=()) -> dict:
    """Overwrites to pass when creating the channel. Empty means inherit from the server/category."""
    bot = discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True)
    if is_private(name):
        rules = {guild.default_role: discord.PermissionOverwrite(view_channel=False), guild.me: bot}
        for role in staff_roles:
            if role is not None and role != guild.default_role:
                rules[role] = discord.PermissionOverwrite(view_channel=True, read_message_history=True)
        return rules
    if name.lower() in PUBLIC_NAMES:
        return {guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False), guild.me: bot}
    return {}


async def lock_existing(channel, name: str) -> None:
    """Hide a reused private channel from @everyone, leaving its other rules alone.

    Raises discord.Forbidden if NEXUS may not change it, so callers never report a public log as ready.
    """
    guild = channel.guild
    if not is_private(name) or channel.overwrites_for(guild.default_role).view_channel is False:
        return
    mine = channel.overwrites_for(guild.me)
    mine.view_channel = mine.send_messages = mine.embed_links = True
    await channel.set_permissions(guild.me, overwrite=mine, reason="NEXUS keeps its access")
    everyone = channel.overwrites_for(guild.default_role)
    everyone.view_channel = False
    await channel.set_permissions(guild.default_role, overwrite=everyone, reason="NEXUS private channel")
