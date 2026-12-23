"""Server Wrapped: monthly and yearly recaps. Only counts are stored, never message text."""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import datetime, timezone

import discord
from discord import app_commands

log = logging.getLogger("nexus.wrapped")
FLUSH_SECONDS = 300


def month_of(timestamp=None) -> str:
    moment = datetime.fromtimestamp(timestamp, timezone.utc) if timestamp else datetime.now(timezone.utc)
    return f"{moment:%Y-%m}"


def tally_raid(config: dict, report: dict) -> None:
    """Called when a raid ends; reports themselves are trimmed to the latest 50."""
    row = config.setdefault("raid_tally", {}).setdefault(month_of(report.get("ended_at")), {})
    key = "wins" if report.get("result") == "victory" else "losses"
    row[key] = row.get(key, 0) + 1
    row["damage"] = row.get("damage", 0) + sum(int(p.get("damage", 0)) for p in report.get("players", []))


def recap(config: dict, prefix: str) -> dict:
    """prefix is 'YYYY-MM' for a month or 'YYYY' for a year."""
    def total(store):
        result = Counter()
        for month, row in config.get(store, {}).items():
            if month.startswith(prefix):
                result.update(row)
        return result

    raids, channels = total("raid_tally"), total("activity")
    quotes = config.get("archive_library", {}).get("quotes", [])
    events = [e for e in config.get("past_events", []) if month_of(e.get("timestamp")).startswith(prefix)]
    return {
        "period": prefix,
        "raid_wins": raids["wins"], "raid_losses": raids["losses"], "raid_damage": raids["damage"],
        "messages": sum(channels.values()), "channels": dict(channels.most_common()),
        "quotes": sum(str(q.get("created_at", "")).startswith(prefix) for q in quotes),
        "events": len(events), "rsvps": sum(len(e.get("rsvps", [])) for e in events),
    }


def public_recaps(config: dict) -> list[dict]:
    """Website view: totals only, so private channel names are never published."""
    if not config.get("enabled_modules", {}).get("community", False):
        return []
    month = month_of()
    return [{k: v for k, v in recap(config, p).items() if k != "channels"} for p in (month, month[:4])]


def install(client, management):
    group = app_commands.Group(name="wrapped", description="Server recaps.", guild_only=True)
    pending: Counter = Counter()

    def community(guild_id) -> dict | None:
        config = management.gcfg(guild_id)
        return config if config.get("enabled_modules", {}).get("community", False) else None

    async def save():
        future = management.save_config(management.config)
        if future is not None:
            await asyncio.wrap_future(future)

    def flush() -> bool:
        changed = bool(pending)
        for (guild_id, month, channel_id), count in pending.items():
            row = management.gcfg(guild_id).setdefault("activity", {}).setdefault(month, {})
            row[channel_id] = row.get(channel_id, 0) + count
        pending.clear()
        return changed

    async def on_message(message):
        if message.guild is None or message.author.bot:
            return
        config = community(message.guild.id)
        if config and config.get("count_activity"):
            pending[(message.guild.id, month_of(), str(message.channel.id))] += 1

    async def loop():
        while not client.is_closed():
            await asyncio.sleep(FLUSH_SECONDS)
            try:
                if flush():
                    await save()
            except Exception:
                log.exception("Could not save activity counts")

    task = None

    async def on_ready():
        nonlocal task
        if task is None:
            task = asyncio.create_task(loop())

    client.add_listener(on_message, "on_message")
    client.add_listener(on_ready, "on_ready")

    @group.command(name="counting", description="Staff: count messages per channel (never their text).")
    async def counting(it: discord.Interaction, on: bool):
        config = community(it.guild.id)
        if config is None or not it.user.guild_permissions.manage_guild:
            return await it.response.send_message("You need Manage Server and the Community module on.", ephemeral=True)
        config["count_activity"] = on
        await it.response.defer(ephemeral=True)
        await save()
        await it.followup.send(f"Message counting is {'on' if on else 'off'}.", ephemeral=True)

    @group.command(name="show", description="Show this month's or this year's recap.")
    @app_commands.choices(period=[app_commands.Choice(name=n, value=n) for n in ("month", "year")])
    async def show(it: discord.Interaction, period: str = "month"):
        config = community(it.guild.id)
        if config is None:
            return await it.response.send_message("The Community module is disabled here.", ephemeral=True)
        flush()
        data = recap(config, month_of() if period == "month" else month_of()[:4])
        visible = []
        for channel_id, count in data["channels"].items():
            channel = it.guild.get_channel(int(channel_id))
            if channel and channel.permissions_for(it.user).view_channel:
                visible.append(f"<#{channel_id}> · {count:,}")
        embed = discord.Embed(title=f"Server Wrapped · {data['period']}", color=discord.Color.from_str("#376794"))
        embed.add_field(name="Raids", value=f"{data['raid_wins']} won, {data['raid_losses']} lost")
        embed.add_field(name="Events", value=f"{data['events']} held, {data['rsvps']} RSVPs")
        embed.add_field(name="Quotes saved", value=str(data["quotes"]))
        embed.add_field(name="Busiest channels you can see", value="\n".join(visible[:5]) or "No counts yet.", inline=False)
        await it.response.send_message(embed=embed, ephemeral=True)

    return group
