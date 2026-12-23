from __future__ import annotations

import logging
import os
import secrets
import time

import discord
from discord import app_commands

log = logging.getLogger("nexus.raid_finder")
MAX_OPEN_POSTS = 10
MAX_OPEN_POSTS_PER_MEMBER = 2
MAX_PARTY_SIZE = 25
POST_TTL_SECONDS = 24 * 60 * 60
SITE_URL = os.getenv("SITE_URL", "https://nexus.nexus-bot.workers.dev").rstrip("/")
base_site_url = SITE_URL


def _open_posts_by_leader(posts: list[dict], leader_id: str | int) -> int:
    """Count a member's active listings without counting expired/closed posts."""
    target = str(leader_id)
    return sum(
        1 for item in posts
        if isinstance(item, dict)
        and item.get("status", "open") == "open"
        and str(item.get("leader_id", "")) == target
    )

def _posts(config: dict) -> list[dict]:
    value = config.get("raid_finder_posts", [])
    if not isinstance(value, list):
        value = []
    now = time.time()
    cleaned = []
    for item in value:
        if not isinstance(item, dict) or item.get("status", "open") != "open":
            continue
        try:
            created_at = float(item.get("created_at", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if created_at > now - POST_TTL_SECONDS:
            cleaned.append(item)
    config["raid_finder_posts"] = cleaned
    return cleaned


async def _save_async(management) -> None:
    import asyncio
    result = management.save_config(management.config)
    if result is not None and hasattr(result, "add_done_callback"):
        await asyncio.wrap_future(result)


def install(client: discord.Client, management):
    """Install the server-scoped Raid Finder commands as part of Games."""
    group = app_commands.Group(
        name="raid-finder",
        description="Find a party or fill open NEXUS raid slots.",
    )

    def enabled(guild: discord.Guild) -> bool:
        return bool(management.gcfg(guild.id).get("enabled_modules", {}).get("games", False))

    def is_manager(member: discord.Member, guild: discord.Guild) -> bool:
        if member.id == guild.owner_id or member.guild_permissions.administrator:
            return True
        raid_cfg = ((management.gcfg(guild.id).get("games") or {}).get("raid_config") or {})
        role_ids = {str(value) for value in raid_cfg.get("raid_manager_role_ids", [])}
        return any(str(role.id) in role_ids for role in member.roles)

    def make_embed(post: dict, guild: discord.Guild) -> discord.Embed:
        players = post.get("players", [])
        capacity = int(post.get("max_players", 5))
        closed = post.get("status") != "open"
        embed = discord.Embed(
            title=f"{'🔒 CLOSED · ' if closed else ''}Raid Finder · {post.get('boss_name', 'Open raid')}",
            description=(
                f"**Status:** {'Closed' if closed else 'Open'}\n"
                f"**When:** {post.get('when', 'Time not specified')}\n"
                f"**Looking for:** {post.get('roles_needed') or 'Any role'}\n"
                f"**Party:** {len(players)}/{capacity}\n"
                f"**Posted by:** <@{post.get('leader_id')}>"
            ),
            color=discord.Color.dark_grey() if closed else discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(
            name="Party members",
            value="\n".join(f"• <@{uid}>" for uid in players) or "No one has joined yet.",
            inline=False,
        )
        embed.set_footer(text=f"NEXUS Games · Post {post['id']} · {'Closed' if closed else 'Expires after 24 hours'}")
        return embed

    async def refresh_post(guild: discord.Guild, post: dict) -> None:
        channel_id, message_id = post.get("channel_id"), post.get("message_id")
        channel = guild.get_channel(int(channel_id)) if str(channel_id or "").isdigit() else None
        if not isinstance(channel, discord.TextChannel) or not str(message_id or "").isdigit():
            return
        try:
            message = await channel.fetch_message(int(message_id))
            await message.edit(embed=make_embed(post, guild))
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.info("Raid Finder post %s could not be refreshed.", post.get("id"))

    @group.command(name="post", description="Post a raid party listing in this channel.")
    @app_commands.describe(
        boss="Encounter or activity your party is running",
        when="Start time, timezone, or availability (for example: Tonight, 8 PM ET)",
        max_players="Total party size, including you",
        roles_needed="Roles or experience you still need",
    )
    async def post(
        interaction: discord.Interaction,
        boss: app_commands.Range[str, 2, 80],
        when: app_commands.Range[str, 2, 80],
        max_players: app_commands.Range[int, 2, MAX_PARTY_SIZE] = 5,
        roles_needed: app_commands.Range[str, 1, 100] = "Any role",
    ):
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            await interaction.response.send_message("Use Raid Finder inside a server.", ephemeral=True)
            return
        if not enabled(guild):
            await interaction.response.send_message("Enable Games in this server before using Raid Finder.", ephemeral=True)
            return
        config = management.gcfg(guild.id)
        listings = _posts(config)
        if _open_posts_by_leader(listings, member.id) >= MAX_OPEN_POSTS_PER_MEMBER:
            await interaction.response.send_message(
                f"You can have at most {MAX_OPEN_POSTS_PER_MEMBER} open Raid Finder listings at once. Close one before posting another.",
                ephemeral=True,
            )
            return
        if len(listings) >= MAX_OPEN_POSTS:
            await interaction.response.send_message(
                "This server already has 10 open Raid Finder listings. Close or wait for one to expire.",
                ephemeral=True,
            )
            return
        post_data = {
            "id": secrets.token_urlsafe(9),
            "guild_id": str(guild.id),
            "leader_id": str(member.id),
            "channel_id": str(interaction.channel_id),
            "message_id": None,
            "boss_name": str(boss).strip()[:80],
            "when": str(when).strip()[:80],
            "roles_needed": str(roles_needed).strip()[:100],
            "max_players": int(max_players),
            "players": [str(member.id)],
            "created_at": time.time(),
            "status": "open",
        }
        if not post_data["boss_name"] or not post_data["when"]:
            await interaction.response.send_message("Add an encounter and an availability time.", ephemeral=True)
            return
        await interaction.response.defer()
        try:
            message = await interaction.channel.send(embed=make_embed(post_data, guild))
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send("I couldn't post the listing here. Check my channel permissions.", ephemeral=True)
            return
        post_data["message_id"] = str(message.id)
        listings.append(post_data)
        await _save_async(management)
        await interaction.followup.send(f"Your party listing is live: {message.jump_url}\nView the server board: {base_site_url}/raid-finder?guild_id={guild.id}", ephemeral=True)

    @group.command(name="join", description="Join an open Raid Finder party.")
    @app_commands.describe(post_id="The post ID shown in the listing footer.")
    async def join(interaction: discord.Interaction, post_id: app_commands.Range[str, 8, 40]):
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            await interaction.response.send_message("Use Raid Finder inside a server.", ephemeral=True)
            return
        if not enabled(guild):
            await interaction.response.send_message("Enable Games in this server before using Raid Finder.", ephemeral=True)
            return
        config = management.gcfg(guild.id)
        listings = _posts(config)
        listing = next((item for item in listings if secrets.compare_digest(str(item.get("id", "")), str(post_id))), None)
        if listing is None:
            await interaction.response.send_message("That listing is closed or has expired.", ephemeral=True)
            return
        players = listing.setdefault("players", [])
        user_id = str(member.id)
        if user_id in players:
            await interaction.response.send_message("You're already in this party.", ephemeral=True)
            return
        if len(players) >= int(listing.get("max_players", 5)):
            await interaction.response.send_message("That party is full.", ephemeral=True)
            return
        players.append(user_id)
        await _save_async(management)
        await refresh_post(guild, listing)
        await interaction.response.send_message("You've joined the raid party.", ephemeral=True)

    @group.command(name="leave", description="Leave an open Raid Finder party.")
    @app_commands.describe(post_id="The post ID shown in the listing footer.")
    async def leave(interaction: discord.Interaction, post_id: app_commands.Range[str, 8, 40]):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Use Raid Finder inside a server.", ephemeral=True)
            return
        if not enabled(guild):
            await interaction.response.send_message("Enable Games in this server before using Raid Finder.", ephemeral=True)
            return
        config = management.gcfg(guild.id)
        listings = _posts(config)
        listing = next((item for item in listings if secrets.compare_digest(str(item.get("id", "")), str(post_id))), None)
        if listing is None:
            await interaction.response.send_message("That listing is closed or has expired.", ephemeral=True)
            return
        user_id = str(interaction.user.id)
        if user_id not in listing.get("players", []):
            await interaction.response.send_message("You're not in that party.", ephemeral=True)
            return
        if user_id == str(listing.get("leader_id")):
            listing["status"] = "closed"
            listings.remove(listing)
            await _save_async(management)
            await refresh_post(guild, {**listing, "status": "closed"})
            await interaction.response.send_message("You closed your party listing.", ephemeral=True)
            return
        listing["players"].remove(user_id)
        await _save_async(management)
        await refresh_post(guild, listing)
        await interaction.response.send_message("You've left the raid party.", ephemeral=True)

    @group.command(name="list", description="Show open raid parties in this server.")
    async def list_parties(interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Use Raid Finder inside a server.", ephemeral=True)
            return
        if not enabled(guild):
            await interaction.response.send_message("Enable Games in this server before using Raid Finder.", ephemeral=True)
            return
        listings = _posts(management.gcfg(guild.id))
        if not listings:
            await interaction.response.send_message(f"No open parties right now. Create one with /raid-finder post.\nBrowse the board: {base_site_url}/raid-finder?guild_id={guild.id}", ephemeral=True)
            return
        embed = discord.Embed(title=f"Raid Finder · {guild.name}", color=discord.Color.blurple())
        for item in listings[:10]:
            embed.add_field(
                name=f"{item.get('boss_name', 'Raid')} · {len(item.get('players', []))}/{item.get('max_players', 5)}",
                value=(
                    f"When: {item.get('when', 'Not specified')}\n"
                    f"Needs: {item.get('roles_needed') or 'Any role'}\n"
                    f"ID: `{item.get('id')}` · Leader: <@{item.get('leader_id')}>"
                ),
                inline=False,
            )
        await interaction.response.send_message(content=f"Browse the board: {base_site_url}/raid-finder?guild_id={guild.id}", embed=embed, ephemeral=True)

    @group.command(name="close", description="Close your own party listing.")
    @app_commands.describe(post_id="The post ID shown in the listing footer.")
    async def close(interaction: discord.Interaction, post_id: app_commands.Range[str, 8, 40]):
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use Raid Finder inside a server.", ephemeral=True)
            return
        if not enabled(guild):
            await interaction.response.send_message("Enable Games in this server before using Raid Finder.", ephemeral=True)
            return
        config = management.gcfg(guild.id)
        listings = _posts(config)
        listing = next((item for item in listings if secrets.compare_digest(str(item.get("id", "")), str(post_id))), None)
        if listing is None:
            await interaction.response.send_message("That listing is closed or has expired.", ephemeral=True)
            return
        if str(listing.get("leader_id")) != str(interaction.user.id) and not is_manager(interaction.user, guild):
            await interaction.response.send_message("Only the party leader or a Raid Manager can close this listing.", ephemeral=True)
            return
        listings.remove(listing)
        await _save_async(management)
        await refresh_post(guild, {**listing, "status": "closed"})
        await interaction.response.send_message("Party listing closed.", ephemeral=True)

    return group
