"""Community roadmap: members suggest and vote, staff move items along. Stored per server."""
from __future__ import annotations

import secrets
import time

import discord
from discord import app_commands

STATUSES = ("Suggested", "Planned", "In Progress", "Done")
MAX_ITEMS = 100
MAX_OPEN_PER_MEMBER = 3


def public_items(config: dict) -> list[dict]:
    """Website view: vote counts only, never who voted or who suggested."""
    rows = [i for i in config.get("roadmap", []) if isinstance(i, dict)]
    rows.sort(key=lambda i: (-len(i.get("votes", [])), i.get("created_at", 0)))
    return [{"id": i["id"], "title": i["title"], "description": i.get("description", ""),
             "status": i["status"], "votes": len(i.get("votes", []))} for i in rows]


def install(client, management, site_url: str):
    group = app_commands.Group(name="roadmap", description="Suggest, vote on and follow server plans.")

    async def say(interaction, text):
        await interaction.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    async def items(interaction, staff=False):
        if interaction.guild is None:
            return await say(interaction, "Use this inside a server.")
        config = management.gcfg(interaction.guild.id)
        if not config.get("enabled_modules", {}).get("community", False):
            return await say(interaction, "The Community module is disabled in this server.")
        if staff and not interaction.user.guild_permissions.manage_guild:
            return await say(interaction, "You need Manage Server to do that.")
        return config.setdefault("roadmap", [])

    async def save(interaction, text):
        future = management.save_config(management.config)
        await interaction.response.defer(ephemeral=True)
        if future is not None:
            import asyncio
            await asyncio.wrap_future(future)
        await interaction.followup.send(text, ephemeral=True)

    def find(rows, item_id):
        return next((i for i in rows if i["id"] == item_id), None)

    async def choose(interaction, current: str):
        rows = management.gcfg(interaction.guild_id).get("roadmap", []) if interaction.guild_id else []
        return [app_commands.Choice(name=f"[{i['status']}] {i['title']}"[:100], value=i["id"])
                for i in rows if current.casefold() in i["title"].casefold()][:25]

    @group.command(name="suggest", description="Suggest an idea for the roadmap.")
    async def suggest(interaction: discord.Interaction, title: app_commands.Range[str, 3, 80],
                      description: app_commands.Range[str, 1, 400] = ""):
        rows = await items(interaction)
        if rows is None:
            return
        uid = str(interaction.user.id)
        if len(rows) >= MAX_ITEMS:
            return await say(interaction, "The roadmap is full. Ask staff to remove old items.")
        if sum(i.get("author_id") == uid and i["status"] != "Done" for i in rows) >= MAX_OPEN_PER_MEMBER:
            return await say(interaction, "You already have 3 open suggestions.")
        if any(i["title"].casefold() == title.strip().casefold() for i in rows):
            return await say(interaction, "That idea is already on the roadmap. Vote for it instead.")
        rows.append({"id": secrets.token_urlsafe(6), "title": title.strip(), "description": description.strip(),
                     "status": "Suggested", "votes": [uid], "author_id": uid, "created_at": time.time()})
        await save(interaction, "Added to the roadmap with your vote.")

    @group.command(name="vote", description="Add or remove your vote.")
    @app_commands.autocomplete(item=choose)
    async def vote(interaction: discord.Interaction, item: str):
        rows = await items(interaction)
        if rows is None:
            return
        row = find(rows, item)
        if row is None or row["status"] == "Done":
            return await say(interaction, "That item is not open for voting.")
        votes, uid = row.setdefault("votes", []), str(interaction.user.id)
        if uid in votes:
            votes.remove(uid)
            return await save(interaction, "Vote removed.")
        votes.append(uid)
        await save(interaction, "Vote added.")

    @group.command(name="status", description="Staff: move a roadmap item.")
    @app_commands.autocomplete(item=choose)
    @app_commands.choices(status=[app_commands.Choice(name=s, value=s) for s in STATUSES])
    async def status(interaction: discord.Interaction, item: str, status: str, announce: bool = False):
        rows = await items(interaction, staff=True)
        if rows is None:
            return
        row = find(rows, item)
        if row is None or status not in STATUSES:
            return await say(interaction, "Choose an item and status from the list.")
        row["status"] = status
        note = ""
        if announce and status == "Done":
            try:
                await interaction.channel.send(f"Shipped: **{discord.utils.escape_markdown(row['title'])}**",
                                               allowed_mentions=discord.AllowedMentions.none())
            except (discord.Forbidden, discord.HTTPException):
                note = " I couldn't post the announcement here."
        await save(interaction, f"Moved to {status}.{note}")

    @group.command(name="remove", description="Staff: delete a roadmap item.")
    @app_commands.autocomplete(item=choose)
    async def remove(interaction: discord.Interaction, item: str):
        rows = await items(interaction, staff=True)
        if rows is None:
            return
        row = find(rows, item)
        if row is None:
            return await say(interaction, "That item no longer exists.")
        rows.remove(row)
        await save(interaction, "Removed.")

    @group.command(name="board", description="Open the roadmap board.")
    async def board(interaction: discord.Interaction):
        if await items(interaction) is not None:
            await say(interaction, f"{site_url}/roadmap?guild_id={interaction.guild.id}")

    return group
