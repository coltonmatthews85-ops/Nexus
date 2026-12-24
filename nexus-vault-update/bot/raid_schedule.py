"""Weekly boss schedule, start-time parsing and raid pings."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import discord

from . import features

ZONES = {"Eastern": "America/New_York", "Central": "America/Chicago", "Mountain": "America/Denver",
         "Pacific": "America/Los_Angeles", "UK": "Europe/London", "Central Europe": "Europe/Berlin",
         "UTC": "UTC", "Sydney": "Australia/Sydney"}
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
POST_AHEAD, REMIND_AHEAD = 3600, 900  # seconds before start
log = logging.getLogger("nexus.schedule")


def parse_start(date: str, clock: str, zone: str, now: float | None = None) -> int:
    """'2026-12-24' + '19:30' or '7:30 PM' in a named zone. Raises ValueError if unusable."""
    clock = clock.strip().upper()
    fmt = "%I:%M %p" if clock.endswith(("AM", "PM")) else "%H:%M"
    moment = datetime.strptime(f"{date.strip()} {clock}", f"%Y-%m-%d {fmt}").replace(tzinfo=ZoneInfo(ZONES[zone]))
    start, now = int(moment.timestamp()), now or time.time()
    if not now < start < now + 60 * 86400:
        raise ValueError("Pick a time in the next 60 days.")
    return start


def next_start(entry: dict, now: float) -> int:
    zone = ZoneInfo(ZONES[entry["zone"]])
    today = datetime.fromtimestamp(now, zone)
    hour, minute = map(int, entry["time"].split(":"))
    day = today.date() + timedelta(days=(entry["weekday"] - today.weekday()) % 7)
    moment = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
    if moment.timestamp() <= now:
        later = day + timedelta(days=7)
        moment = datetime(later.year, later.month, later.day, hour, minute, tzinfo=zone)
    return int(moment.timestamp())


def public_schedule(config: dict, now: float | None = None) -> list[dict]:
    now = now or time.time()
    rows = [{"boss_name": e["boss"], "starts_at": next_start(e, now)} for e in config.get("boss_schedule", [])]
    return sorted(rows, key=lambda row: row["starts_at"])


def ping(config: dict) -> tuple[str, discord.AllowedMentions]:
    role = str(config.get("raid_ping_role") or "")
    allowed = discord.AllowedMentions(everyone=False, users=True, roles=[discord.Object(int(role))] if role else False)
    return (f"<@&{role}>" if role else ""), allowed


async def run_pass(client, management, publish, now: float | None = None) -> None:
    """Post scheduled listings an hour ahead and remind parties 15 minutes ahead, once each."""
    now = now or time.time()
    for guild in list(client.guilds):
        config = management.gcfg(guild.id)
        if not config.get("enabled_modules", {}).get("games", False) or not features.on(config, "raid_finder"):
            continue
        due = []
        for entry in config.get("boss_schedule", []):
            start = next_start(entry, now)
            if start - now <= POST_AHEAD and entry.get("last_post") != start:
                entry["last_post"] = start  # mark before sending so restarts never double ping
                due.append((entry, start))
        reminders = []
        for post in config.get("raid_finder_posts", []):
            start = post.get("starts_at")
            if start and post.get("players") and not post.get("reminded") and 0 < start - now <= REMIND_AHEAD:
                post["reminded"] = True
                reminders.append(post)
        if not due and not reminders:
            continue
        future = management.save_config(management.config)
        if future is not None:
            await asyncio.wrap_future(future)
        for entry, start in due:
            await publish(guild, entry, start)
        for post in reminders:
            channel = guild.get_channel(int(post.get("channel_id") or 0))
            if channel:
                try:
                    await channel.send(
                        f"⏰ **{post['boss_name']}** starts <t:{post['starts_at']}:R>. "
                        + " ".join(f"<@{u}>" for u in post["players"]),
                        allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True))
                except (discord.Forbidden, discord.HTTPException):
                    log.info("Raid reminder could not be sent.")
