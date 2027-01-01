"""A temporary channel for each raid. Tracked in saved data, so restarts cannot strand one."""
from __future__ import annotations

import asyncio
import logging
import re
import time

import discord

CLOSE_AFTER = 90  # seconds to read the result
log = logging.getLogger("nexus.raid_channels")


async def open_channel(guild, config: dict, home, boss_name: str):
    """Make the raid's channel next to the configured one. Returns None if NEXUS lacks permission."""
    name = "raid-" + (re.sub(r"[^a-z0-9]+", "-", boss_name.lower()).strip("-")[:40] or "boss")
    overwrites = dict(home.overwrites)
    for target, rule in list(overwrites.items()) + [(guild.default_role, overwrites.get(guild.default_role, discord.PermissionOverwrite()))]:
        locked = discord.PermissionOverwrite(**dict(rule))
        locked.send_messages = locked.send_messages_in_threads = locked.create_public_threads = False
        overwrites[target] = locked
    overwrites[guild.me] = discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True, manage_channels=True)
    try:
        channel = await guild.create_text_channel(name, category=home.category, overwrites=overwrites, reason="NEXUS raid")
    except (discord.Forbidden, discord.HTTPException):
        return None
    config.setdefault("temp_raid_channels", []).append({"id": str(channel.id), "home": str(home.id), "close_at": 0})
    return channel


async def sweep(client, management, site_url: str, now: float | None = None) -> None:
    now = now or time.time()
    for guild in list(client.guilds):
        config = management.gcfg(guild.id)
        rows = config.get("temp_raid_channels") or []
        raid = config.get("active_raid") or {}
        live = str(raid.get("channel_id")) if raid.get("status") in {"lobby", "active"} \
            and now < (raid.get("expires_at") or raid.get("created_at", 0) + 43200) else None
        changed = False
        for row in list(rows):
            if row["id"] == live:
                continue
            channel = guild.get_channel(int(row["id"]))
            try:
                if channel is None:
                    rows.remove(row)
                elif not row["close_at"]:
                    row["close_at"] = now + CLOSE_AFTER
                    await channel.send(f"🏁 Raid over. This channel closes <t:{int(row['close_at'])}:R>.")
                elif now >= row["close_at"]:
                    await channel.delete(reason="NEXUS raid finished")
                    rows.remove(row)
                    home = guild.get_channel(int(row["home"]))
                    report = (config.get("raid_battle_reports") or [{}])[0]
                    if home and report.get("id") and now - report.get("ended_at", 0) < 600:
                        await home.send(f"⚔️ Raid finished: {site_url}/raid-report?guild_id={guild.id}&report_id={report['id']}")
                else:
                    continue
                changed = True
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Could not close raid channel %s", row["id"])
        if changed:
            future = management.save_config(management.config)
            if future is not None:
                await asyncio.wrap_future(future)


def install(client, management, site_url: str) -> None:
    task = None

    async def loop():
        while not client.is_closed():
            try:
                await sweep(client, management, site_url)
            except Exception:
                log.exception("Raid channel sweep failed")
            await asyncio.sleep(30)

    async def on_ready():
        nonlocal task
        if task is None:
            task = asyncio.create_task(loop())

    async def on_message(message):
        """Administrators bypass channel locks, so remove anything that is not from a bot."""
        if message.guild is None or message.author.bot or message.webhook_id:
            return
        rows = management.gcfg(message.guild.id).get("temp_raid_channels", [])
        if any(row["id"] == str(message.channel.id) for row in rows):
            try:
                await message.delete()
            except (discord.Forbidden, discord.NotFound, discord.HTTPException):
                pass

    client.add_listener(on_message, "on_message")
    client.add_listener(on_ready, "on_ready")
