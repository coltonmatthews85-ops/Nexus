"""Chat levels with role rewards. Separate from raid levels. Counts messages, never stores text."""
from __future__ import annotations

import asyncio
import random
import time

import discord
from discord import app_commands

from . import features
from .raid_party import raid_level

COOLDOWN = 60


def needed(level: int) -> int:
    return 100 * level * level


def level_of(xp: int) -> int:
    return int((max(0, xp) / 100) ** 0.5)


def safe_role(role) -> bool:
    staff = ("administrator", "manage_guild", "manage_roles", "manage_channels", "manage_messages",
             "manage_webhooks", "kick_members", "ban_members", "moderate_members")
    return not role.managed and not role.is_default() and not any(getattr(role.permissions, n) is True for n in staff)


def install(client, management):
    group = app_commands.Group(name="level", description="Your levels and rewards.", guild_only=True)
    last: dict[tuple[int, int], float] = {}
    dirty = False

    def active(guild_id):
        config = management.gcfg(guild_id)
        on = config.get("enabled_modules", {}).get("community", False) and features.on(config, "chat_levels")
        return config if on else None

    async def save():
        future = management.save_config(management.config)
        if future is not None:
            await asyncio.wrap_future(future)

    async def on_message(message):
        nonlocal dirty
        if message.guild is None or message.author.bot:
            return
        config, key = active(message.guild.id), (message.guild.id, message.author.id)
        if config is None or time.time() - last.get(key, 0) < COOLDOWN:
            return
        last[key] = time.time()
        rows = config.setdefault("chat_xp", {})
        uid = str(message.author.id)
        rows[uid] = rows.get(uid, 0) + random.randint(15, 25)
        dirty = True
        for level, role_id in config.get("level_roles", {}).items():
            role = message.guild.get_role(int(role_id))
            if role and level_of(rows[uid]) >= int(level) and role not in message.author.roles and safe_role(role):
                try:
                    await message.author.add_roles(role, reason=f"Chat level {level}")
                except (discord.Forbidden, discord.HTTPException):
                    pass

    async def flush_loop():
        nonlocal dirty
        while not client.is_closed():
            await asyncio.sleep(120)
            if dirty:
                dirty = False
                try:
                    await save()
                except Exception:
                    dirty = True

    task = None

    async def on_ready():
        nonlocal task
        if task is None:
            task = asyncio.create_task(flush_loop())

    client.add_listener(on_message, "on_message")
    client.add_listener(on_ready, "on_ready")

    @group.command(name="show", description="Your XP, next level and every reward.")
    async def show(it: discord.Interaction):
        config = active(it.guild.id)
        if config is None:
            return await it.response.send_message("Chat levels are switched off here.", ephemeral=True)
        uid = str(it.user.id)
        xp = config.get("chat_xp", {}).get(uid, 0)
        level = level_of(xp)
        embed = discord.Embed(title="Your levels", color=discord.Color.from_str("#9d8cff"))
        done = (xp - needed(level)) / (needed(level + 1) - needed(level))
        embed.add_field(name=f"💬 Chat level {level}",
                        value=f"{'▰' * int(done * 10)}{'▱' * (10 - int(done * 10))}\n{xp:,} XP · {needed(level + 1) - xp:,} to go")
        record = config.get("raid_player_stats", {}).get(uid, {})
        embed.add_field(name=f"⚔️ Raid level {raid_level(record)}", value=f"{record.get('xp', 0):,} raid XP\nEarned by winning raids")
        rewards = sorted(config.get("level_roles", {}).items(), key=lambda r: int(r[0]))[:25]
        embed.add_field(name="Role rewards", inline=False, value="\n".join(
            f"{'✅' if level >= int(n) else '🔒'} Level {n} ({needed(int(n)):,} XP) · <@&{role}>" for n, role in rewards) or "No rewards set yet.")
        await it.response.send_message(embed=embed, ephemeral=True)

    @group.command(name="reward", description="Staff: give a role at a chat level (no role removes it).")
    async def reward(it: discord.Interaction, level: app_commands.Range[int, 1, 200], role: discord.Role | None = None):
        config = active(it.guild.id)
        if config is None or not it.user.guild_permissions.manage_roles:
            return await it.response.send_message("You need Manage Roles and chat levels switched on.", ephemeral=True)
        if role and (not safe_role(role) or role >= it.user.top_role and it.user.id != it.guild.owner_id):
            return await it.response.send_message("Pick an ordinary role below your own.", ephemeral=True)
        rows = config.setdefault("level_roles", {})
        if role:
            rows[str(level)] = str(role.id)
        else:
            rows.pop(str(level), None)
        await it.response.defer(ephemeral=True)
        await save()
        await it.followup.send("Rewards updated.", ephemeral=True)

    return group
