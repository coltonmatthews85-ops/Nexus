"""Staff-written text replies, run with /custom run. Plain text substitution only, no code."""
from __future__ import annotations

import asyncio
import re

import discord
from discord import app_commands

LIMIT = 50
TEMPLATES = {
    "welcome": "Welcome to {server}, {user}! We're now {members} strong.",
    "rules": "{user}, please read the rules before posting in {channel}.",
    "help": "Need a hand, {user}? Open a ticket and the {server} team will help.",
}


def render(text: str, values: dict) -> str:
    """One pass, so a value containing {braces} is never expanded again."""
    return re.sub(r"\{(user|server|members|channel)\}", lambda m: str(values[m.group(1)]), text)[:2000]


def install(client, management):
    group = app_commands.Group(name="custom", description="This server's own commands.", guild_only=True)

    async def say(it, text):
        await it.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    async def library(it, staff=False):
        config = management.gcfg(it.guild.id)
        if not config.get("enabled_modules", {}).get("server_management", False):
            return await say(it, "Server Management is disabled in this server.")
        if staff and not it.user.guild_permissions.manage_guild:
            return await say(it, "You need Manage Server to do that.")
        return config.setdefault("custom_commands", {})

    async def save(it, text):
        future = management.save_config(management.config)
        await it.response.defer(ephemeral=True)
        if future is not None:
            await asyncio.wrap_future(future)
        await it.followup.send(text, ephemeral=True)

    async def names(it, current: str):
        rows = management.gcfg(it.guild_id).get("custom_commands", {})
        return [app_commands.Choice(name=n, value=n) for n in sorted(rows) if current.lower() in n][:25]

    def values(it):
        return {"user": it.user.mention, "server": it.guild.name, "members": it.guild.member_count,
                "channel": f"<#{it.channel_id}>"}

    @group.command(name="set", description="Staff: create or edit a command. Shows you a preview.")
    @app_commands.describe(response="Use {user} {server} {members} {channel}", role="Only this role may run it",
                           template="Start from a ready-made reply")
    @app_commands.choices(template=[app_commands.Choice(name=n, value=n) for n in TEMPLATES])
    async def set_command(it: discord.Interaction, name: str, response: app_commands.Range[str, 1, 1500] = "",
                          template: str = "", role: discord.Role | None = None):
        rows = await library(it, staff=True)
        if rows is None:
            return
        name, text = name.strip().lower(), response or TEMPLATES.get(template, "")
        if not re.fullmatch(r"[a-z0-9_-]{2,32}", name):
            return await say(it, "Use 2-32 letters, numbers, hyphens or underscores for the name.")
        if not text:
            return await say(it, "Write a response or pick a template.")
        if name not in rows and len(rows) >= LIMIT:
            return await say(it, f"This server already has {LIMIT} commands.")
        rows[name] = {"response": text, "role_id": str(role.id) if role else ""}
        await save(it, f"Saved `{name}`. Preview:\n{render(text, values(it))}"[:2000])

    @group.command(name="run", description="Run one of this server's commands.")
    @app_commands.autocomplete(name=names)
    async def run(it: discord.Interaction, name: str):
        rows = await library(it)
        if rows is None:
            return
        row = rows.get(name.lower())
        if row is None:
            return await say(it, "There is no command with that name.")
        needed = row.get("role_id")
        if needed and not it.user.guild_permissions.manage_guild and all(str(r.id) != needed for r in it.user.roles):
            return await say(it, "You don't have the role needed for that command.")
        await it.response.send_message(render(row["response"], values(it)),
                                       allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True))

    @group.command(name="delete", description="Staff: delete a command.")
    @app_commands.autocomplete(name=names)
    async def delete(it: discord.Interaction, name: str):
        rows = await library(it, staff=True)
        if rows is None:
            return
        if rows.pop(name.lower(), None) is None:
            return await say(it, "There is no command with that name.")
        await save(it, "Deleted.")

    return group
