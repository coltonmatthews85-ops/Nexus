from __future__ import annotations

import logging
import os
import secrets
import time

import discord
from discord import app_commands

log = logging.getLogger("nexus.raid_finder")
MAX_OPEN_POSTS = 10
MAX_PARTY_SIZE = 25
MAX_POSTS_PER_MEMBER = 2
POST_TTL_SECONDS = 24 * 60 * 60
SITE_URL = os.getenv("SITE_URL", "https://nexus.nexus-bot.workers.dev").rstrip("/")
base_site_url = SITE_URL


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
    # Keep the same list object: a command waiting on Discord may still hold it.
    value[:] = cleaned
    config["raid_finder_posts"] = value
    return value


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
        closed = post.get("status") == "closed"
        embed = discord.Embed(
            title=f"{'[Closed] ' if closed else ''}Raid Finder · {post.get('boss_name', 'Open raid')}",
            description=(
                f"**When:** {post.get('when', 'Time not specified')}\n"
                f"**Looking for:** {post.get('roles_needed') or 'Any role'}\n"
                f"**Party:** {len(players)}/{capacity}\n"
                f"**Posted by:** <@{post.get('leader_id')}>"
            ),
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(
            name="Party members",
            value="\n".join(f"• <@{uid}>" for uid in players) or "No one has joined yet.",
            inline=False,
        )
        embed.set_footer(text=f"NEXUS Games · Post {post['id']} · Expires after 24 hours")
        return embed

    async def refresh_post(guild: discord.Guild, post: dict) -> None:
        channel_id, message_id = post.get("channel_id"), post.get("message_id")
        channel = guild.get_channel(int(channel_id)) if str(channel_id or "").isdigit() else None
        if not isinstance(channel, discord.TextChannel) or not str(message_id or "").isdigit():
            return
        try:
            message = await channel.fetch_message(int(message_id))
            changes = {"embed": make_embed(post, guild)}
            if post.get("status") == "closed":
                changes["view"] = None
            await message.edit(**changes)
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
        if len(listings) >= MAX_OPEN_POSTS:
            await interaction.response.send_message(
                "This server already has 10 open Raid Finder listings. Close or wait for one to expire.",
                ephemeral=True,
            )
            return
        if sum(str(item.get("leader_id")) == str(member.id) for item in listings) >= MAX_POSTS_PER_MEMBER:
            await interaction.response.send_message("Close one of your listings before posting another (limit 2).", ephemeral=True)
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
        listings.append(post_data)
        try:
            await interaction.response.defer()
            message = await interaction.channel.send(embed=make_embed(post_data, guild), view=PartyView())
        except (discord.Forbidden, discord.HTTPException):
            listings.remove(post_data)
            await interaction.followup.send("I couldn't post the listing here. Check my channel permissions.", ephemeral=True)
            return
        post_data["message_id"] = str(message.id)
        await _save_async(management)
        await interaction.followup.send(f"Your party listing is live: {message.jump_url}\nView the server board: {base_site_url}/raid-finder?guild_id={guild.id}", ephemeral=True)

    def find_post(guild, *, post_id=None, message_id=None):
        for item in _posts(management.gcfg(guild.id)):
            if post_id is not None and str(item.get("id")) == str(post_id):
                return item
            if message_id is not None and str(item.get("message_id")) == str(message_id):
                return item
        return None

    async def reply(interaction, text):
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)

    async def notify(target, text, **kwargs):
        """Best effort: closed DMs or missing permissions never undo a join."""
        if target is None:
            return
        try:
            await target.send(text, **kwargs)
        except (discord.Forbidden, discord.HTTPException):
            log.info("A Raid Finder notification could not be delivered.")

    async def change_party(interaction, action, **lookup):
        guild, member = interaction.guild, interaction.user
        if guild is None or not isinstance(member, discord.Member):
            return await reply(interaction, "Use Raid Finder inside a server.")
        if action == "join" and not enabled(guild):
            return await reply(interaction, "Games is disabled in this server.")
        listing = find_post(guild, **lookup)
        if listing is None:
            return await reply(interaction, "That listing is closed or has expired.")
        players = listing.setdefault("players", [])
        uid, leader = str(member.id), str(listing.get("leader_id"))
        capacity = int(listing.get("max_players", 5))
        if action == "join":
            if uid in players:
                return await reply(interaction, "You're already in this party.")
            if len(players) >= capacity:
                return await reply(interaction, "That party is full.")
        elif uid not in players:
            return await reply(interaction, "You're not in that party.")

        # Change state before the first await so two presses cannot overfill a party.
        first_join = full_now = False
        if action == "join":
            players.append(uid)
            seen = listing.setdefault("announced", [])
            first_join = uid not in seen
            if first_join:
                seen.append(uid)
            full_now = len(players) >= capacity and not listing.get("full_notified")
            if full_now:
                listing["full_notified"] = True
        elif uid == leader:
            listing["status"] = "closed"
            management.gcfg(guild.id)["raid_finder_posts"].remove(listing)
        else:
            players.remove(uid)

        await interaction.response.defer(ephemeral=True)
        await _save_async(management)
        await refresh_post(guild, listing)
        boss = discord.utils.escape_markdown(str(listing.get("boss_name", "raid")))
        if full_now:
            await notify(
                guild.get_channel(int(listing.get("channel_id") or 0)),
                f"Party full for **{boss}**: " + " ".join(f"<@{p}>" for p in players),
                allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True),
            )
        elif first_join and uid != leader:
            await notify(guild.get_member(int(leader)), f"{member.display_name} joined your **{boss}** party in {guild.name} ({len(players)}/{capacity}).")
        done = {"join": "You've joined the raid party.", "leave": "You've left the raid party."}[action]
        await reply(interaction, "You closed your party listing." if listing.get("status") == "closed" else done)

    class PartyView(discord.ui.View):
        """Join/Leave buttons. Fixed custom IDs keep them working after a restart."""

        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(label="Join", style=discord.ButtonStyle.success, custom_id="nexus:finder:join")
        async def join_button(self, interaction: discord.Interaction, _button):
            await change_party(interaction, "join", message_id=interaction.message.id)

        @discord.ui.button(label="Leave", style=discord.ButtonStyle.secondary, custom_id="nexus:finder:leave")
        async def leave_button(self, interaction: discord.Interaction, _button):
            await change_party(interaction, "leave", message_id=interaction.message.id)

    registered = False

    async def register_party_view():
        nonlocal registered
        if not registered:
            client.add_view(PartyView())
            registered = True

    client.add_listener(register_party_view, "on_ready")

    @group.command(name="join", description="Join an open Raid Finder party.")
    @app_commands.describe(post_id="The post ID shown in the listing footer.")
    async def join(interaction: discord.Interaction, post_id: app_commands.Range[str, 8, 40]):
        await change_party(interaction, "join", post_id=post_id)

    @group.command(name="leave", description="Leave an open Raid Finder party.")
    @app_commands.describe(post_id="The post ID shown in the listing footer.")
    async def leave(interaction: discord.Interaction, post_id: app_commands.Range[str, 8, 40]):
        await change_party(interaction, "leave", post_id=post_id)

    @group.command(name="list", description="Show open raid parties in this server.")
    async def list_parties(interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Use Raid Finder inside a server.", ephemeral=True)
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
