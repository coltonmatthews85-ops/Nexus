"""One record of what NEXUS does, written to each server's log channel."""
from __future__ import annotations

import logging

import discord

log = logging.getLogger("nexus.action_log")
SECRET_OPTIONS = {"token"}
UNLOGGED_COMMANDS = {"owner"}  # the bot owner's private panel keeps its own audit log


def describe_command(interaction, command) -> str:
    options = []
    for name, value in interaction.namespace:
        shown = "(hidden)" if name in SECRET_OPTIONS else str(getattr(value, "mention", getattr(value, "name", value)))
        options.append(f"**{name}:** {discord.utils.escape_mentions(shown)[:200]}")
    where = getattr(interaction.channel, "mention", "unknown channel")
    return "\n".join([f"**Command:** /{command.qualified_name}", f"**By:** {interaction.user.mention}",
                      f"**In:** {where}", *options])


def describe_change(entry) -> str:
    target = entry.target
    shown = getattr(target, "mention", None) or getattr(target, "name", None) or str(getattr(target, "id", "unknown"))
    lines = [f"**Action:** {entry.action.name.replace('_', ' ')}", f"**Target:** {shown}"]
    if entry.reason:
        lines.append(f"**Reason:** {entry.reason[:500]}")
    return "\n".join(lines)


async def record(management, guild, title: str, description: str) -> None:
    """Never lets a logging failure break the action being logged."""
    if guild is None:
        return
    try:
        await management.send_mod_log(guild, title, description, discord.Color.from_str("#376794"))
    except (discord.HTTPException, RuntimeError):
        log.warning("Could not write to the log channel in guild %s", guild.id, exc_info=True)


def install(client, management) -> None:
    async def on_app_command_completion(interaction, command):
        # Commands that already wrote a detailed entry don't get a second one.
        if command.qualified_name.split()[0] in UNLOGGED_COMMANDS or management.logged_this_task.get():
            return
        await record(management, interaction.guild, "Command used", describe_command(interaction, command))

    async def on_audit_log_entry_create(entry):
        # Channels, roles, bans, permissions and so on that NEXUS itself changed (needs View Audit Log).
        if client.user is None or entry.user_id != client.user.id or entry.action.name.startswith("webhook"):
            return
        await record(management, entry.guild, "NEXUS changed the server", describe_change(entry))

    client.add_listener(on_app_command_completion, "on_app_command_completion")
    client.add_listener(on_audit_log_entry_create, "on_audit_log_entry_create")
