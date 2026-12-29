from __future__ import annotations

import asyncio
import logging
import math
import os
import random
import secrets
import time
import discord
from discord import app_commands

from bot.raid_competitions import record_victory, raid_elapsed_seconds
from bot.wrapped import tally_raid
from bot import features, forge, raid_channels, raid_party, technique_fx
from bot.raid_battle import AttackView, PHASE_POWER, phase, round_event, BattleView, apply_action, battle_embed

log = logging.getLogger('nexus.games')

def resolve_unlocked_technique(techniques, unlocked, requested):
    """Resolve a requested moveset only when the player has earned it."""
    if not requested:
        return None, None, "default"
    if not isinstance(techniques, dict):
        return None, None, "missing"
    if not isinstance(unlocked, (list, tuple, set)):
        unlocked = []
    requested_key = str(requested).strip().casefold()
    match = next(((str(key), value) for key, value in techniques.items()
                  if str(key).strip().casefold() == requested_key), None)
    if match is None or not isinstance(match[1], dict):
        return None, None, "missing"
    unlocked_keys = {str(value).strip().casefold() for value in unlocked}
    if match[0].strip().casefold() not in unlocked_keys:
        return match[0], None, "locked"
    return match[0], match[1], "ok"


def _moments(raid: dict) -> list[str]:
    """Recorded events only: the timeline plus the biggest hit."""
    best = [raid["best_hit_text"]] if raid.get("best_hit_text") else []
    return list(raid.get("moments", []))[-12:] + best


def install(client: discord.Client, management):
    """Register the /raid builder hub; configuration lives in /games."""
    base_url = os.getenv("SITE_URL", "https://nexus.nexus-bot.workers.dev").rstrip("/")
    raid_group = app_commands.Group(name="raid", description="Open a NEXUS raid content builder.")

    workspace_for = getattr(management, "RAID_BUILDER_WORKSPACE", {
        "techniques": "combat", "abilities": "combat", "synergies": "combat",
        "crates": "loot", "items": "loot", "accessories": "loot",
        "bosses": "encounters", "enemies": "encounters", "progression": "progression",
    })
    workspaces = getattr(management, "RAID_WORKSPACES", {
        "combat": ("techniques", "abilities", "synergies"),
        "loot": ("crates", "items", "accessories"),
        "encounters": ("bosses", "enemies"),
        "progression": ("progression",),
    })

    def allowed(interaction: discord.Interaction, key: str) -> bool:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return False
        if interaction.user.guild_permissions.administrator or interaction.user.id == interaction.guild.owner_id:
            return True
        if key in {"rewards", "manage", "setup"}:
            return False
        cfg = management.gcfg(interaction.guild.id)
        raid_cfg = (cfg.get("games") or {}).get("raid_config", {})
        manager_ids = {str(x) for x in raid_cfg.get("raid_manager_role_ids", []) if str(x).isdigit()}
        if any(str(role.id) in manager_ids for role in interaction.user.roles):
            return True
        workspace = workspace_for.get(key, key if key in workspaces else "")
        if not workspace:
            return False
        access = raid_cfg.get("builder_access", {})
        if not isinstance(access, dict):
            return False
        ids = set()
        rule = access.get(workspace)
        if isinstance(rule, dict) and rule.get("mode") == "roles":
            ids.update(str(x) for x in rule.get("role_ids", []) if str(x).isdigit())
        elif rule is None:
            for legacy in workspaces.get(workspace, ()):
                legacy_rule = access.get(legacy)
                if isinstance(legacy_rule, dict) and legacy_rule.get("mode") == "roles":
                    ids.update(str(x) for x in legacy_rule.get("role_ids", []) if str(x).isdigit())
        return any(str(role.id) in ids for role in interaction.user.roles)

    async def open_builder(interaction: discord.Interaction, key: str, workspace: str, section: str):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        if not management.gcfg(guild.id).get("enabled_modules", {}).get("games", False):
            await interaction.response.send_message("Games is disabled. Enable it in the NEXUS dashboard first.", ephemeral=True)
            return
        if not allowed(interaction, key):
            await interaction.response.send_message("You don't have permission to use this builder in this server. Ask an administrator to update its access setting in /games.", ephemeral=True)
            return
        url = f"{base_url}/raids?guild_id={guild.id}&workspace={workspace}&section={section}"
        await interaction.response.send_message(f"Open the **NEXUS Raid Workshop**: {url}\nThis builder is locked to the server where you ran the command.", ephemeral=True)

    @raid_group.command(name="boss", description="Open the Encounter Builder.")
    async def boss(interaction: discord.Interaction):
        await open_builder(interaction, "bosses", "encounters", "bosses")

    @raid_group.command(name="technique", description="Open the Combat Builder.")
    async def technique(interaction: discord.Interaction):
        await open_builder(interaction, "techniques", "combat", "techniques")

    @raid_group.command(name="crate", description="Open the Loot Builder.")
    async def crate(interaction: discord.Interaction):
        await open_builder(interaction, "crates", "loot", "crates")

    @raid_group.command(name="accessory", description="Open the Loot Builder.")
    async def accessory(interaction: discord.Interaction):
        await open_builder(interaction, "accessories", "loot", "accessories")

    @raid_group.command(name="ability", description="Open the Combat Builder.")
    async def ability(interaction: discord.Interaction):
        await open_builder(interaction, "abilities", "combat", "abilities")

    @raid_group.command(name="synergy", description="Open the Combat Builder.")
    async def synergy(interaction: discord.Interaction):
        await open_builder(interaction, "synergies", "combat", "synergies")

    @raid_group.command(name="item", description="Open the Loot Builder.")
    async def item(interaction: discord.Interaction):
        await open_builder(interaction, "items", "loot", "items")

    @raid_group.command(name="enemy", description="Open the Encounter Builder.")
    async def enemy(interaction: discord.Interaction):
        await open_builder(interaction, "enemies", "encounters", "enemies")

    @raid_group.command(name="progression", description="Open Progression & Rewards.")
    async def progression(interaction: discord.Interaction):
        await open_builder(interaction, "progression", "progression", "progression")

    @raid_group.command(name="rewards", description="Open Boss Rewards.")
    async def rewards(interaction: discord.Interaction):
        await open_builder(interaction, "rewards", "progression", "rewards")

    def manager_allowed(member: discord.Member, guild: discord.Guild) -> bool:
        if member.guild_permissions.administrator or member.id == guild.owner_id:
            return True
        ids = {str(x) for x in ((management.gcfg(guild.id).get("games") or {}).get("raid_config") or {}).get("raid_manager_role_ids", [])}
        return any(str(role.id) in ids for role in member.roles)

    def safe_int(value, default: int, minimum: int, maximum: int) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            number = default
        return max(minimum, min(maximum, number))

    def in_raid_channel(interaction: discord.Interaction, raid: dict) -> bool:
        channel_id = raid.get("channel_id")
        return not channel_id or str(interaction.channel_id) == str(channel_id)

    def current_raid(guild: discord.Guild) -> dict | None:
        raid = management.gcfg(guild.id).get("active_raid")
        if not isinstance(raid, dict) or raid.get("status") not in {"lobby", "active"}:
            return None
        now = time.time()
        expires_at = raid.get("expires_at")
        if now - float(raid.get("created_at", 0)) > 43200 or (expires_at and now >= float(expires_at)):
            management.gcfg(guild.id).pop("active_raid", None)
            management.save_config(management.config)
            return None
        return raid

    def activity_view(guild_id=None):
        """Persistent Join / Attack / Start buttons attached to raid posts."""
        hub = getattr(management.bot, "_nexus_hub", None)
        if hub is None:
            return None
        try:
            return hub.new_raid_activity_view(guild_id)
        except Exception:
            log.exception("Could not build raid activity view")
            return None

    async def save_raid(guild: discord.Guild, raid: dict | None) -> None:
        cfg = management.gcfg(guild.id)
        if raid is None:
            cfg.pop("active_raid", None)
        else:
            cfg["active_raid"] = raid
        future = management.save_config(management.config)
        if future is not None:
            import asyncio
            await asyncio.wrap_future(future)

    def _hp_bar(value: int, maximum: int, width: int = 16) -> str:
        maximum = max(1, int(maximum))
        filled = max(0, min(width, round(width * max(0, int(value)) / maximum)))
        return "\u2588" * filled + "\u2591" * (width - filled)

    def raid_embed(raid: dict) -> discord.Embed:
        players = raid.get("players", {})
        lines = [
            f"<@{uid}> · `{_hp_bar(int(p.get('hp', 0)), int(p.get('max_hp', 100)), 10)}` {max(0, int(p.get('hp', 0)))}/{int(p.get('max_hp', 100))} HP · {int(p.get('damage', 0))} dmg"
            for uid, p in players.items()
        ]
        status = str(raid.get("status", "lobby"))
        hp, max_hp = max(0, int(raid.get("boss_hp", 0))), max(1, int(raid.get("boss_max_hp", 1)))
        status_label = "\U0001f7e1 Lobby — waiting to start" if status == "lobby" else "\U0001f534 Battle in progress"
        description = (
            f"**Boss HP** `{_hp_bar(hp, max_hp)}` **{hp:,}/{max_hp:,}**\n"
            f"**Status:** {status_label} · **Round** {int(raid.get('round', 0)) or '—'} · **Party** {len(players)}/{int(raid.get('max_players', 5))}\n\n"
            + ("\n".join(lines) if lines else "No players have joined yet — press **Join** below.")
        )
        embed = discord.Embed(
            title=f"⚔ Raid · {raid.get('boss_name', 'Unknown Boss')}",
            description=description,
            color=discord.Color.gold() if status == "lobby" else discord.Color.blurple(),
        )
        embed.set_footer(text=f"NEXUS Raids · Round {int(raid.get('round', 0))} · use the buttons below to play")
        return embed

    @raid_group.command(name="open", description="Open a raid lobby for your server.")
    @app_commands.describe(boss_name="Name of a configured boss (optional)")
    async def raid_open(interaction: discord.Interaction, boss_name: str | None = None):
        guild = interaction.guild
        if not guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        if not management.gcfg(guild.id).get("enabled_modules", {}).get("games", False):
            await interaction.response.send_message("Games is disabled. Enable it in the NEXUS dashboard first.", ephemeral=True)
            return
        if not manager_allowed(interaction.user, guild):
            await interaction.response.send_message("Only a Raid Manager, server administrator, or server owner can open a raid.", ephemeral=True)
            return
        if current_raid(guild):
            await interaction.response.send_message("A raid is already open in this server. Use /raid status to view it.", ephemeral=True)
            return
        cfg = management.gcfg(guild.id)
        library = cfg.get("custom_bosses", [])
        bosses = [b for b in library if isinstance(b, dict) and str(b.get("name", "")).strip()]
        boss = next((b for b in bosses if b["name"].casefold() == (boss_name or "").casefold()), None) if boss_name else (random.choice(bosses) if bosses else None)
        if boss_name and boss is None:
            await interaction.response.send_message("That boss isn't in this server's Boss Library. Add it in the Boss Builder first.", ephemeral=True)
            return
        raid_config = (cfg.get("games") or {}).get("raid_config") or {}
        configured_channel = raid_config.get("raid_channel_id")
        raid_channel = guild.get_channel(int(configured_channel)) if str(configured_channel or "").isdigit() else None
        if not isinstance(raid_channel, discord.TextChannel):
            await interaction.response.send_message(
                "A raid cannot open because this server has no valid **Raid Channel** selected. "
                "A server administrator must choose one in Games → Raid Setup first.",
                ephemeral=True,
            )
            return
        bot_member = guild.me
        permissions = raid_channel.permissions_for(bot_member) if bot_member else None
        if permissions is None or not permissions.send_messages or not permissions.embed_links:
            await interaction.response.send_message(
                f"I can't post the raid in {raid_channel.mention}. Give NEXUS **Send Messages** and **Embed Links** there.",
                ephemeral=True,
            )
            return
        settings = raid_config.get("raid_settings") or {}
        hp = safe_int((boss or {}).get("hp", (boss or {}).get("health", (boss or {}).get("max_health", 1000))), 1000, 100, 1000000)
        raid = {
            "status": "lobby", "boss_name": str((boss or {}).get("name", "Cursed Guardian"))[:80],
            "boss_hp": hp, "boss_max_hp": hp,
            "boss_damage": safe_int((boss or {}).get("damage", 25), 25, 5, 500),
            "boss_data": boss or {}, "players": {}, "round": 0,
            "max_players": safe_int(settings.get("max_players", 3), 3, 1, 25),
            "duration_minutes": safe_int((boss or {}).get("duration_minutes", settings.get("duration_minutes", 30)), 30, 2, 720),
            "channel_id": raid_channel.id, "created_at": time.time(),
        }
        await interaction.response.defer(ephemeral=True, thinking=True)
        if features.on(cfg, "raid_channels"):
            temporary = await raid_channels.open_channel(guild, cfg, raid_channel, raid["boss_name"])
            if temporary is not None:
                raid_channel = temporary
                raid["channel_id"] = temporary.id
        raid_view = lobby_view()
        send_kwargs = {"embed": raid_embed(raid), "allowed_mentions": discord.AllowedMentions.none()}
        if raid_view is not None:
            send_kwargs["view"] = raid_view
        try:
            try:
                raid_message = await management.send_module_message(raid_channel, persona="games", **send_kwargs)
            except (discord.Forbidden, discord.HTTPException, RuntimeError):
                raid_message = await raid_channel.send(**send_kwargs)
        except (discord.Forbidden, discord.HTTPException):
            await interaction.edit_original_response(
                content=f"I couldn't post the raid in {raid_channel.mention}. Check NEXUS's channel permissions; no raid was opened."
            )
            return
        raid["panel_id"] = str(raid_message.id)
        raid["message_id"] = raid_message.id
        await save_raid(guild, raid)
        await interaction.edit_original_response(
            content=f"Raid lobby opened in {raid_channel.mention}. Players can press **Join** on the raid post."
        )
        announcement_id = str(raid_config.get("announcement_channel_id") or "")
        target = guild.get_channel(int(announcement_id)) if announcement_id.isdigit() else interaction.channel
        if raid_config.get("announce_raid_openings", True) and target is not None and target.id != raid_channel.id:
            role = str(cfg.get("raid_ping_role") or "")
            required = safe_int((raid.get("boss_data") or {}).get("min_level", 1), 1, 1, 100)
            try:
                kwargs = {
                    "content": f"{f'<@&{role}> ' if role else ''}⚔️ **{raid['boss_name']}** raid is open · raid level {required}+",
                    "view": raid_party.JoinView(remote_join),
                    "allowed_mentions": discord.AllowedMentions(everyone=False, users=False, roles=[discord.Object(int(role))] if role else False),
                }
                try:
                    await management.send_module_message(target, persona="games", **kwargs)
                except (discord.Forbidden, discord.HTTPException, RuntimeError):
                    await target.send(**kwargs)
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Could not announce the raid")

    async def join_party(interaction: discord.Interaction, remote: bool = False):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        if not management.gcfg(guild.id).get("enabled_modules", {}).get("games", False):
            await interaction.response.send_message("Games is disabled in this server.", ephemeral=True)
            return
        raid = current_raid(guild)
        if not raid or raid.get("status") != "lobby":
            await interaction.response.send_message("There isn't an open raid lobby right now.", ephemeral=True)
            return
        if not remote and not in_raid_channel(interaction, raid):
            await interaction.response.send_message("Join this raid from its configured activity channel.", ephemeral=True)
            return
        uid = str(interaction.user.id)
        if uid in raid["players"]:
            await interaction.response.send_message("You're already in this raid.", ephemeral=True)
            return
        if len(raid["players"]) >= int(raid.get("max_players", 5)):
            await interaction.response.send_message("This raid party is full.", ephemeral=True)
            return
        record = management.gcfg(guild.id).get("raid_player_stats", {}).get(uid, {})
        required = safe_int((raid.get("boss_data") or {}).get("min_level", 1), 1, 1, 100)
        if raid_party.raid_level(record) < required:
            await interaction.response.send_message(f"This boss needs raid level {required}. You're level {raid_party.raid_level(record)}.", ephemeral=True)
            return
        if not raid.get("ready_at"):
            wait = safe_int((raid.get("boss_data") or {}).get("ready_seconds", 60), 60, 15, 600)
            raid["ready_at"] = int(time.time()) + wait
        raid["players"][uid] = {"hp": 100, "max_hp": 100, "damage": 0, "acted_round": -1}
        await interaction.response.defer(ephemeral=True, thinking=True)
        await save_raid(guild, raid)
        channel = guild.get_channel(int(raid.get("channel_id") or 0)) or interaction.channel
        await update_lobby_panel(channel, guild, raid)
        await interaction.edit_original_response(
            content=f"You're in. Go to <#{raid['channel_id']}> to pick a class and press **Ready**. Starts <t:{raid['ready_at']}:R>.")

    @raid_group.command(name="join", description="Join the open raid lobby.")
    async def raid_join(interaction: discord.Interaction):
        await join_party(interaction)

    async def remote_join(interaction: discord.Interaction):
        await join_party(interaction, remote=True)

    async def choose_class(interaction: discord.Interaction, key: str):
        raid = current_raid(interaction.guild)
        if not raid or raid.get("status") != "lobby":
            await interaction.response.send_message("Classes are locked once the fight starts.", ephemeral=True)
            return
        stats = management.gcfg(interaction.guild.id).setdefault("raid_player_stats", {})
        stats.setdefault(str(interaction.user.id), {"coins": 0, "xp": 0, "raids_won": 0})["class"] = key
        row = raid_party.CLASSES[key]
        await interaction.response.send_message(f"{row[1]} You're a **{row[0]}**. Class Skill: {row[4]}", ephemeral=True)
        await save_raid(interaction.guild, raid)

    async def ready_up(interaction: discord.Interaction):
        raid = current_raid(interaction.guild)
        player = (raid or {}).get("players", {}).get(str(interaction.user.id))
        if not raid or raid.get("status") != "lobby" or player is None:
            await interaction.response.send_message("Join the lobby first.", ephemeral=True)
            return
        player["ready"] = True
        await interaction.response.send_message("✅ Ready.", ephemeral=True)
        if raid_party.everyone_ready(raid):
            await begin(interaction.channel, interaction.guild, raid)

    async def begin(channel, guild, raid):
        """Start the fight once: from the manager, the countdown, or everyone being ready."""
        if raid.get("status") != "lobby":
            return
        started_at = time.time()
        raid.update({"status": "active", "round": 1, "started_at": started_at,
                     "expires_at": started_at + int(raid.get("duration_minutes", 30)) * 60})
        stats = management.gcfg(guild.id).get("raid_player_stats", {})
        for uid, player in raid["players"].items():
            raid_party.equip(player, stats.get(uid, {}))
        await update_panel(channel, guild, raid)
        await save_raid(guild, raid)

    def lobby_view():
        return raid_party.LobbyView(choose_class, ready_up, remote_join)

    async def countdown_loop():
        while not client.is_closed():
            await asyncio.sleep(2)
            for guild in list(client.guilds):
                try:
                    raid = management.gcfg(guild.id).get("active_raid")
                    if raid and raid_party.should_start(raid, time.time()) and management.gcfg(guild.id).get("enabled_modules", {}).get("games"):
                        channel = guild.get_channel(int(raid.get("channel_id") or 0))
                        if channel:
                            await begin(channel, guild, raid)
                except Exception:
                    log.exception("Raid countdown failed")

    @raid_group.command(name="start", description="Start the raid battle now (Raid Manager only).")
    async def raid_start(interaction: discord.Interaction):
        guild = interaction.guild
        if not guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        if not management.gcfg(guild.id).get("enabled_modules", {}).get("games", False):
            await interaction.response.send_message("Games is disabled in this server.", ephemeral=True)
            return
        raid = current_raid(guild)
        if not raid or raid.get("status") != "lobby":
            await interaction.response.send_message("There isn't a raid lobby ready to start.", ephemeral=True)
            return
        if not in_raid_channel(interaction, raid):
            await interaction.response.send_message("Start this raid from its configured activity channel.", ephemeral=True)
            return
        if not manager_allowed(interaction.user, guild):
            await interaction.response.send_message("Only a Raid Manager, server administrator, or server owner can start a raid.", ephemeral=True)
            return
        if not raid.get("players"):
            await interaction.response.send_message("At least one player must join before the raid starts.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await begin(interaction.channel, guild, raid)
        await interaction.edit_original_response(content="The raid battle has started. Open your attack panel.")

    def panel_names(guild, raid):
        found = {uid: guild.get_member(int(uid)) for uid in raid.get("players", {}) if uid.isdigit()}
        return {uid: member.display_name for uid, member in found.items() if member}

    async def update_lobby_panel(channel, guild, raid):
        """Refresh the existing lobby post without moving it to another channel."""
        panel_id = raid.get("panel_id") or raid.get("message_id")
        if not panel_id:
            return
        try:
            message = await channel.fetch_message(int(panel_id))
            await message.edit(embed=raid_embed(raid), view=lobby_view())
        except (discord.NotFound, discord.Forbidden, discord.HTTPException, ValueError):
            log.exception("Could not refresh the raid lobby panel")

    async def update_panel(channel, guild, raid, *, done=False):
        """Edit the one battle screen in place; post it if it is missing."""
        view = None if done else AttackView(open_panel)
        embed = battle_embed(raid, panel_names(guild, raid))
        embed.url = f"{base_url}/arena?guild_id={guild.id}"  # the title opens the web arena
        try:
            if raid.get("panel_id"):
                try:
                    message = await channel.fetch_message(int(raid["panel_id"]))
                    await message.edit(embed=embed, view=view)
                    return
                except discord.NotFound:
                    pass
            if not done:
                message = await channel.send(embed=embed, view=view)
                raid["panel_id"] = str(message.id)
        except (discord.Forbidden, discord.HTTPException):
            pass

    async def open_panel(interaction: discord.Interaction):
        raid = current_raid(interaction.guild)
        player = (raid or {}).get("players", {}).get(str(interaction.user.id))
        if not raid or raid.get("status") != "active" or player is None:
            await interaction.response.send_message("Only fighters in an active raid have an attack panel.", ephemeral=True)
            return
        cfg = management.gcfg(interaction.guild.id)
        library = cfg.get("custom_techniques", {})
        unlocked = cfg.get("raid_player_stats", {}).get(str(interaction.user.id), {}).get("unlocked_techniques", [])
        mine = {name: library[name] for name in unlocked if name in library}
        lines = [f"**{discord.utils.escape_markdown(n)}** · {technique_fx.describe(t)}" for n, t in list(mine.items())[:10]]
        await interaction.response.send_message(
            (f"**{player.get('class', 'damage').title()}** · Raid level {player.get('level', 1)}\n❤️ {player['hp']}/{player.get('max_hp', 100)} HP · 💥 {player.get('power', 1):.0%} damage · 📊 {player.get('damage', 0):,} dealt\n👹 Boss {raid['boss_hp']:,}/{raid['boss_max_hp']:,} HP · Round {raid['round']}\n{raid_party.CLASSES[player.get('class', 'damage')][4]}\n" + "\n".join(lines))[:2000],
            view=BattleView(resolve_turn, mine), ephemeral=True)

    async def resolve_turn(interaction: discord.Interaction, action: str = "pulse", technique: str | None = None):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        if not management.gcfg(guild.id).get("enabled_modules", {}).get("games", False):
            await interaction.response.send_message("Games is disabled in this server.", ephemeral=True)
            return
        raid = current_raid(guild)
        if not raid:
            await interaction.response.send_message("There isn't an open raid right now.", ephemeral=True)
            return
        if raid.get("status") != "active":
            await interaction.response.send_message(
                "The raid lobby is open, but the battle hasn't started yet. A Raid Manager must press **Start** first.",
                ephemeral=True,
            )
            return
        if not in_raid_channel(interaction, raid):
            await interaction.response.send_message("Use the raid's configured activity channel for battle commands.", ephemeral=True)
            return
        uid = str(interaction.user.id)
        player = raid.get("players", {}).get(uid)
        if not player or int(player.get("hp", 0)) <= 0:
            await interaction.response.send_message("Join the raid while its lobby is open to participate.", ephemeral=True)
            return
        round_no = int(raid.get("round", 1))
        if int(player.get("acted_round", -1)) == round_no:
            await interaction.response.send_message("You've already taken your action this round. Wait for the next round.", ephemeral=True)
            return
        techniques = management.gcfg(guild.id).get("custom_techniques", {})
        player_stats = management.gcfg(guild.id).get("raid_player_stats", {})
        player_record = player_stats.get(uid, {}) if isinstance(player_stats, dict) else {}
        technique_name, selected, technique_status = resolve_unlocked_technique(
            techniques, player_record.get("unlocked_techniques", []), technique
        )
        if technique_status == "missing":
            await interaction.response.send_message("That technique isn't in this server's Technique Library.", ephemeral=True)
            return
        if technique_status == "locked":
            await interaction.response.send_message("You haven't unlocked that technique yet. Use /raid inventory to view your unlocked techniques.", ephemeral=True)
            return
        base_damage = safe_int((selected or {}).get("damage", (selected or {}).get("base_damage", 30)), 30, 5, 500)
        await interaction.response.defer(ephemeral=True, thinking=True)
        # Another press may have resolved this turn while Discord was acknowledging this one.
        if raid.get("status") != "active" or int(player.get("acted_round", -1)) == int(raid.get("round", 1)):
            await interaction.edit_original_response(content="That turn has already been resolved.")
            return
        forged = selected if action in ("pulse", "surge") and forge.script_of(selected) else None
        limit = forge.limit_of(management.gcfg(guild.id))
        try:
            if forged:
                forge.check(raid, player, forged, technique_name)  # before anything is spent
            damage, did = apply_action(raid, player, action, base_damage, random.randint(-5, 10))
        except ValueError as problem:
            await interaction.edit_original_response(content=str(problem))
            return
        if forged:
            # Class, level and Focused Surge scale the script's own numbers.
            scale = float(player.get("power", 1)) * (1.8 if action == "surge" else 1)
            try:
                damage, effect_note = forge.use(raid, player, forged, technique_name, scale, limit)
            except ValueError as problem:
                await interaction.edit_original_response(content=str(problem))
                return
            if forged.get("statement"):
                effect_note = f"“{technique_fx._say(forged['statement'])}” {effect_note}".strip()
            did = "attacked"
        else:
            damage, effect_note = technique_fx.apply(raid, player, selected if technique else None, damage, technique_name or "")
            if damage:
                damage = min(limit, round(damage * forge._exposed(raid)))
        if effect_note:
            did += f" ({effect_note})"
        raid["boss_hp"] = max(0, int(raid["boss_hp"]) - damage)
        player["damage"] = int(player.get("damage", 0)) + damage
        player["acted_round"] = round_no
        moments = raid.setdefault("moments", [])
        who = str(getattr(interaction.user, "display_name", "A player"))[:80]
        if damage and player["damage"] == damage and len(raid["players"]) > 1 and not moments:
            moments.append(f"Round {round_no}: {who} struck first.")
        if damage > int(raid.get("best_hit", 0)):
            raid["best_hit"], raid["best_hit_text"] = damage, f"Biggest hit: {who}, {damage} damage in round {round_no}."
        # Over-time effects land when the last fighter acts, so they can finish the boss.
        everyone_acted = all(int(p.get("acted_round", -1)) == round_no or int(p.get("hp", 0)) <= 0
                             for p in raid["players"].values())
        ticks, tick_lines = forge.end_round(raid, limit) if everyone_acted and raid["boss_hp"] > 0 else (0, [])
        raid["boss_hp"] = max(0, raid["boss_hp"] - ticks)
        raid.setdefault("log", []).extend(tick_lines[-4:])
        half = int(raid.get("boss_max_hp", 0)) / 2
        if raid["boss_hp"] <= half < raid["boss_hp"] + damage:
            moments.append(f"Round {round_no}: {who} brought the boss to half health.")
        if raid["boss_hp"] <= 0:
            moments.append(f"Round {round_no}: {who} landed the final blow.")
        result = f"{interaction.user.mention} {did}" + (f" for **{damage}** damage" if damage else "")
        if technique:
            result += f" with **{discord.utils.escape_markdown(technique_name or technique)}**"
        if raid["boss_hp"] <= 0:
            raid["status"] = "complete"
            boss_data = raid.get("boss_data") or {}
            coins = safe_int(boss_data.get("coin_reward", 100), 100, 0, 1000000)
            xp = safe_int(boss_data.get("xp_reward", 75), 75, 0, 1000000)
            stats = management.gcfg(guild.id).setdefault("raid_player_stats", {})
            crates = management.gcfg(guild.id).get("custom_crates", {})
            techniques_library = management.gcfg(guild.id).get("custom_techniques", {})
            crate_id = str(boss_data.get("crate_drop") or "")
            crate_chance = safe_int(boss_data.get("crate_drop_chance_pct", 0), 0, 0, 100)
            crate_min = safe_int(boss_data.get("crate_min", 1), 1, 1, 100)
            crate_max = safe_int(boss_data.get("crate_max", crate_min), crate_min, crate_min, 100)
            unlock_technique = str(boss_data.get("unlock_technique") or "")
            reroll_chance = safe_int(boss_data.get("reroll_chance_pct", 0), 0, 0, 100)
            reward_lines = []
            report_players = []
            for player_id, player_data in raid["players"].items():
                if int(player_data.get("damage", 0)) <= 0 and not player_data.get("support"):
                    continue
                record = stats.setdefault(player_id, {"coins": 0, "xp": 0, "raids_won": 0})
                record["coins"] = min(100000000, int(record.get("coins", 0)) + coins)
                record["xp"] = min(100000000, int(record.get("xp", 0)) + xp)
                record["raids_won"] = int(record.get("raids_won", 0)) + 1
                extras = []
                if crate_id and crate_id in crates and random.randint(1, 100) <= crate_chance:
                    quantity = random.randint(crate_min, crate_max)
                    inventory = record.setdefault("crates", {})
                    inventory[crate_id] = min(100000, int(inventory.get(crate_id, 0)) + quantity)
                    extras.append(f"{quantity}× {crates[crate_id].get('name', crate_id)}")
                if unlock_technique and unlock_technique in techniques_library:
                    unlocked = record.setdefault("unlocked_techniques", [])
                    if unlock_technique not in unlocked:
                        unlocked.append(unlock_technique)
                        extras.append(f"unlocked {unlock_technique}")
                if reroll_chance and random.randint(1, 100) <= reroll_chance:
                    record["reroll_tokens"] = min(100000, int(record.get("reroll_tokens", 0)) + 1)
                    extras.append("1 reroll token")
                reward_lines.append(f"<@{player_id}> · {coins} coins · {xp} XP" + (f" · {', '.join(extras)}" if extras else ""))
                member = guild.get_member(int(player_id)) if str(player_id).isdigit() else None
                report_players.append({
                    "name": (member.display_name if member else "Former member")[:80],
                    "damage": max(0, int(player_data.get("damage", 0))),
                    "coins": coins, "xp": xp, "loot": [str(item)[:120] for item in extras[:8]],
                })
            report_id = secrets.token_urlsafe(12)
            ended_at = time.time()
            report_players.sort(key=lambda item: item["damage"], reverse=True)
            report = {
                "id": report_id, "guild_id": str(guild.id), "guild_name": guild.name[:100],
                "boss_name": str(raid.get("boss_name", "Unknown Boss"))[:100],
                "result": "victory", "started_at": int(raid.get("started_at") or raid.get("created_at") or ended_at),
                "ended_at": int(ended_at), "duration_seconds": raid_elapsed_seconds(raid, ended_at),
                "rounds": max(1, int(raid.get("round", 1))), "players": report_players[:25],
                "mvp": report_players[0]["name"] if report_players else "—", "moments": _moments(raid),
            }
            reports = management.gcfg(guild.id).setdefault("raid_battle_reports", [])
            if not isinstance(reports, list):
                reports = []
                management.gcfg(guild.id)["raid_battle_reports"] = reports
            reports.insert(0, report)
            tally_raid(management.gcfg(guild.id), report)
            del reports[50:]
            record_victory(management.gcfg(guild.id), report)
            raid.setdefault("log", []).append(f"🏆 {who} landed the final blow!")
            await update_panel(interaction.channel, guild, raid, done=True)
            await save_raid(guild, None)
            report_url = f"{base_url}/raid-report?guild_id={guild.id}&report_id={report_id}"
            embed = discord.Embed(
                title="Raid Victory!",
                description=f"{result}\n**{raid['boss_name']}** has been defeated!\n\n" + "\n".join(reward_lines),
                color=discord.Color.gold(),
            )
            embed.add_field(name="Battle report", value=f"[View the shareable report]({report_url})", inline=False)
            try:
                await management.send_module_message(interaction.channel, persona="games", embed=embed, allowed_mentions=discord.AllowedMentions.none())
            except (discord.Forbidden, discord.HTTPException, RuntimeError):
                pass
            await interaction.edit_original_response(content="Raid victory! Rewards have been recorded.")
            future = management.save_config(management.config)
            if future is not None:
                import asyncio
                await asyncio.wrap_future(future)
            return
        living = [p for p in raid["players"].values() if int(p.get("hp", 0)) > 0]
        log = raid.setdefault("log", [])
        log.append(f"• {discord.utils.escape_markdown(who)} {did}" + (f": **{damage}**" if damage else ""))
        if living and raid.pop("veil", False):
            log.append("🌫️ The boss swung blindly and missed.")
            result += "\nThe boss missed through the mist."
        elif living and forge.boss_stunned(raid):
            log.append("💫 The boss is stunned.")
            result += "\nThe boss is stunned."
        elif living:
            taunter = raid["players"].get(raid.pop("taunt", ""))
            target = taunter if taunter in living else random.choice(living)
            boss_damage = safe_int(raid.get("boss_damage", 25), 25, 5, 500)
            incoming = random.randint(max(5, boss_damage - 5), min(500, boss_damage + 10))
            incoming = round(incoming * PHASE_POWER[phase(raid)])
            blocked = bool(target.pop("guard", False))
            if blocked:
                incoming //= 2
            incoming, counter, hurt_note = forge.hurt(raid, target, forge.weaken(raid, incoming), limit)
            target["hp"] = max(0, int(target["hp"]) - incoming)
            if counter:
                # A counter can't land the killing blow: victory is decided by a fighter's turn.
                counter = min(counter, max(0, raid["boss_hp"] - 1))
                raid["boss_hp"] -= counter
                target["damage"] = int(target.get("damage", 0)) + counter
                hurt_note = f"{hurt_note} · countered for {counter}".strip(" ·")
            if hurt_note:
                log.append(discord.utils.escape_markdown(hurt_note))
            struck = next((panel_names(guild, raid).get(uid, "a fighter") for uid, p in raid["players"].items() if p is target), "a fighter")
            log.append(f"👹 Boss hit {discord.utils.escape_markdown(struck)} for {incoming}" + (" (guarded)" if blocked else ""))
            if target["hp"] == 0:
                fallen = next((uid for uid, p in raid["players"].items() if p is target), "")
                member = guild.get_member(int(fallen)) if fallen.isdigit() else None
                raid["moments"].append(f"Round {round_no}: {member.display_name if member else 'A player'} was knocked out.")
            boss_technique = str((raid.get("boss_data") or {}).get("technique") or "").strip()
            attack_label = f" using **{discord.utils.escape_markdown(boss_technique)}**" if boss_technique else ""
            result += f"\nThe boss counterattacked{attack_label} for **{incoming}** damage."
        if not any(int(p.get("hp", 0)) > 0 for p in raid["players"].values()):
            defeated_at = time.time()
            defeated_players = []
            for player_id, player_data in raid.get("players", {}).items():
                member = guild.get_member(int(player_id)) if str(player_id).isdigit() else None
                defeated_players.append({
                    "name": (member.display_name if member else "Former member")[:80],
                    "damage": max(0, int(player_data.get("damage", 0))),
                    "coins": 0, "xp": 0, "loot": [],
                })
            defeated_players.sort(key=lambda item: item["damage"], reverse=True)
            report_id = secrets.token_urlsafe(12)
            report = {
                "id": report_id, "guild_id": str(guild.id), "guild_name": guild.name[:100],
                "boss_name": str(raid.get("boss_name", "Unknown Boss"))[:100],
                "result": "defeat", "started_at": int(raid.get("started_at") or raid.get("created_at") or defeated_at),
                "ended_at": int(defeated_at), "duration_seconds": raid_elapsed_seconds(raid, defeated_at),
                "rounds": max(1, int(raid.get("round", 1))), "players": defeated_players[:25],
                "mvp": defeated_players[0]["name"] if defeated_players else "—", "moments": _moments(raid),
            }
            reports = management.gcfg(guild.id).setdefault("raid_battle_reports", [])
            if not isinstance(reports, list):
                reports = []
                management.gcfg(guild.id)["raid_battle_reports"] = reports
            reports.insert(0, report)
            tally_raid(management.gcfg(guild.id), report)
            del reports[50:]
            report_url = f"{base_url}/raid-report?guild_id={guild.id}&report_id={report_id}"
            await update_panel(interaction.channel, guild, raid, done=True)
            await save_raid(guild, None)
            failure = discord.Embed(
                title="Raid Defeat",
                description=f"**{raid['boss_name']}** overwhelmed the party.",
                color=discord.Color.dark_red(),
            )
            failure.add_field(name="Battle report", value=f"[View the shareable report]({report_url})", inline=False)
            try:
                await management.send_module_message(interaction.channel, persona="games", embed=failure, allowed_mentions=discord.AllowedMentions.none())
            except (discord.Forbidden, discord.HTTPException, RuntimeError):
                pass
            await interaction.edit_original_response(content="The raid has ended in defeat. The battle report has been saved.")
            return
        if all(int(p.get("acted_round", -1)) == round_no or int(p.get("hp", 0)) <= 0 for p in raid["players"].values()):
            raid["round"] = round_no + 1
            ticks, tick_lines = forge.end_round({**raid, "round": round_no, "forge": raid.setdefault("forge", {})}, limit)
            raid["boss_hp"] = max(1, raid["boss_hp"] - ticks)
            log.extend(tick_lines[-4:])
            event = round_event(raid)
            if event:
                log.append(event)
        await update_panel(interaction.channel, guild, raid)
        await save_raid(guild, raid)
        items = player.get("kit", {"mend": 2, "veil": 1, "rally": 1})
        await interaction.edit_original_response(
            content=f"{result}\n❤️ {player['hp']} HP · 💚 {items['mend']} · 🌫️ {items['veil']} · 📯 {items['rally']}")

    @raid_group.command(name="attack", description="Attack the raid boss.")
    @app_commands.describe(technique="Optional technique name from the server's Technique Library")
    async def raid_attack(interaction: discord.Interaction, technique: str | None = None):
        await resolve_turn(interaction, "pulse", technique)

    registered = False

    async def register_battle_view():
        nonlocal registered
        if not registered:
            client.add_view(AttackView(open_panel))
            client.add_view(BattleView(resolve_turn))
            client.add_view(lobby_view())
            client.add_view(raid_party.JoinView(remote_join))
            asyncio.create_task(countdown_loop())
            registered = True

    client.add_listener(register_battle_view, "on_ready")
    management.raid_turn = resolve_turn

    @raid_group.command(name="status", description="View the current raid party and boss health.")
    async def raid_status(interaction: discord.Interaction):
        raid = current_raid(interaction.guild) if interaction.guild else None
        if not raid:
            await interaction.response.send_message("There is no active raid in this server.", ephemeral=True)
            return
        if not in_raid_channel(interaction, raid):
            await interaction.response.send_message("View this raid from its configured activity channel.", ephemeral=True)
            return
        await interaction.response.send_message(embed=raid_embed(raid), ephemeral=True)

    @raid_group.command(name="leave", description="Leave the current raid lobby.")
    async def raid_leave(interaction: discord.Interaction):
        guild = interaction.guild
        raid = current_raid(guild) if guild else None
        if not raid or raid.get("status") != "lobby":
            await interaction.response.send_message("You can only leave before the raid starts.", ephemeral=True)
            return
        if not in_raid_channel(interaction, raid):
            await interaction.response.send_message("Leave this raid from its configured activity channel.", ephemeral=True)
            return
        if raid.get("players", {}).pop(str(interaction.user.id), None) is None:
            await interaction.response.send_message("You're not in this raid.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await save_raid(guild, raid)
        await interaction.edit_original_response(content="You left the raid lobby.")

    @raid_group.command(name="close", description="Close the current raid (Raid Manager only).")
    async def raid_close(interaction: discord.Interaction):
        guild = interaction.guild
        if not guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        if not manager_allowed(interaction.user, guild):
            await interaction.response.send_message("Only a Raid Manager, server administrator, or server owner can close a raid.", ephemeral=True)
            return
        if not current_raid(guild):
            await interaction.response.send_message("There isn't a raid to close.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await save_raid(guild, None)
        await interaction.edit_original_response(content="The raid has been closed.")

    auto_task = None

    async def auto_raid_scheduler():
        while not client.is_closed():
            now = time.time()
            for guild in list(client.guilds):
                try:
                    cfg = management.gcfg(guild.id)
                    if not cfg.get("enabled_modules", {}).get("games", False):
                        continue
                    raid_config = (cfg.get("games") or {}).get("raid_config") or {}
                    settings = raid_config.get("raid_settings") or {}
                    existing_raid = current_raid(guild)
                    if existing_raid:
                        if existing_raid.get("status") == "lobby" and existing_raid.get("automatic") and now >= float(existing_raid.get("auto_start_at", now + 1)):
                            channel = guild.get_channel(int(existing_raid.get("channel_id", 0)))
                            if existing_raid.get("players"):
                                existing_raid["status"] = "active"
                                existing_raid["round"] = 1
                                existing_raid["expires_at"] = now + int(existing_raid.get("duration_minutes", 30)) * 60
                                await save_raid(guild, existing_raid)
                                if isinstance(channel, discord.TextChannel):
                                    await management.send_module_message(
                                        channel, persona="games",
                                        content=f"**{existing_raid['boss_name']}** raid has started automatically! Use /raid attack to take your turn.",
                                        allowed_mentions=discord.AllowedMentions.none(),
                                    )
                            else:
                                await save_raid(guild, None)
                                if isinstance(channel, discord.TextChannel):
                                    await management.send_module_message(
                                        channel, persona="games",
                                        content="The automatic raid lobby closed because nobody joined.",
                                        allowed_mentions=discord.AllowedMentions.none(),
                                    )
                        continue
                    if not settings.get("auto_enabled", False):
                        continue
                    interval = safe_int(settings.get("interval_minutes", 120), 120, 5, 10080)
                    if now - float(cfg.get("last_auto_raid_ts", 0) or 0) < interval * 60:
                        continue
                    target_id = raid_config.get("raid_channel_id") or raid_config.get("announcement_channel_id")
                    channel = guild.get_channel(int(target_id)) if str(target_id or "").isdigit() else None
                    if not isinstance(channel, discord.TextChannel):
                        continue
                    library = cfg.get("custom_bosses", [])
                    bosses = [
                        boss for boss in library
                        if isinstance(boss, dict) and boss.get("name") and not boss.get("manual_only", False)
                    ]
                    boss = random.choice(bosses) if bosses else None
                    hp = safe_int((boss or {}).get("hp", (boss or {}).get("health", 1000)), 1000, 100, 1000000)
                    raid = {
                        "status": "lobby",
                        "boss_name": str((boss or {}).get("name", "Cursed Guardian"))[:80],
                        "boss_hp": hp, "boss_max_hp": hp,
                        "boss_damage": safe_int((boss or {}).get("damage", 25), 25, 5, 500),
                        "boss_data": boss or {}, "players": {}, "round": 0,
                        "max_players": safe_int(settings.get("max_players", 5), 5, 1, 25),
                        "duration_minutes": safe_int((boss or {}).get("duration_minutes", settings.get("duration_minutes", 30)), 30, 2, 720),
                        "channel_id": channel.id, "created_at": now,
                        "auto_start_at": now + safe_int(settings.get("lobby_seconds", 60), 60, 15, 3600),
                        "automatic": True,
                    }
                    cfg["last_auto_raid_ts"] = now
                    await save_raid(guild, raid)
                    try:
                        auto_view = activity_view(guild.id)
                        auto_kwargs = {"embed": raid_embed(raid), "allowed_mentions": discord.AllowedMentions.none()}
                        if auto_view is not None:
                            auto_kwargs["view"] = auto_view
                        await management.send_module_message(channel, persona="games", **auto_kwargs)
                        await management.send_module_message(
                            channel, persona="games",
                            content="An automatic raid lobby has opened! Press **Join** on the raid post before the lobby timer ends. The battle will start automatically.",
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                    except (discord.Forbidden, discord.HTTPException, RuntimeError):
                        log.warning("Automatic raid announcement failed in guild %s", guild.id)
                    announcement_id = raid_config.get("announcement_channel_id")
                    announcement_channel = guild.get_channel(int(announcement_id)) if str(announcement_id or "").isdigit() else None
                    if raid_config.get("announce_raid_openings", True) and isinstance(announcement_channel, discord.TextChannel) and announcement_channel.id != channel.id:
                        await management.send_module_message(
                            announcement_channel, persona="games",
                            content=f"A scheduled raid for **{raid['boss_name']}** has opened in <#{channel.id}>.",
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                except Exception:
                    log.exception("Automatic raid scheduler failed in guild %s", guild.id)
            await asyncio.sleep(60)

    async def start_auto_raid_scheduler():
        nonlocal auto_task
        if auto_task is None or auto_task.done():
            auto_task = asyncio.create_task(auto_raid_scheduler())

    client.add_listener(start_auto_raid_scheduler, "on_ready")

    @raid_group.command(name="stats", description="View your raid coins, XP, and victories.")
    async def raid_stats(interaction: discord.Interaction):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        stats = management.gcfg(guild.id).get("raid_player_stats", {})
        record = stats.get(str(interaction.user.id), {}) if isinstance(stats, dict) else {}
        embed = discord.Embed(title=f"{interaction.user.display_name} · Raid Stats", color=discord.Color.blurple())
        embed.add_field(name="Coins", value=f"{int(record.get('coins', 0)):,}")
        embed.add_field(name="Raid XP", value=f"{int(record.get('xp', 0)):,}")
        embed.add_field(name="Victories", value=str(int(record.get("raids_won", 0))))
        embed.add_field(name="Reroll Tokens", value=str(int(record.get("reroll_tokens", 0))))
        crate_items = record.get("crates", {})
        embed.add_field(name="Crates", value=", ".join(f"{name} ×{count}" for name, count in crate_items.items())[:1024] or "None", inline=False)
        unlocked = record.get("unlocked_techniques", [])
        embed.add_field(name="Unlocked Techniques", value=", ".join(unlocked)[:1024] or "None", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @raid_group.command(name="inventory", description="View your raid coins, crates, items, and unlocks.")
    async def raid_inventory(interaction: discord.Interaction):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        stats = management.gcfg(guild.id).get("raid_player_stats", {})
        record = stats.get(str(interaction.user.id), {}) if isinstance(stats, dict) else {}
        crates = record.get("crates", {}) if isinstance(record.get("crates", {}), dict) else {}
        items = record.get("items", {}) if isinstance(record.get("items", {}), dict) else {}
        unlocked = record.get("unlocked_techniques", []) if isinstance(record.get("unlocked_techniques", []), list) else []
        embed = discord.Embed(title=f"{interaction.user.display_name} · Raid Inventory", color=discord.Color.blurple())
        embed.add_field(name="Coins", value=f"{int(record.get('coins', 0)):,}")
        embed.add_field(name="Reroll Tokens", value=str(int(record.get("reroll_tokens", 0))))
        embed.add_field(name="Crates", value=", ".join(f"{key} ×{count}" for key, count in crates.items())[:1024] or "None", inline=False)
        embed.add_field(name="Items", value=", ".join(f"{key} ×{count}" for key, count in items.items())[:1024] or "None", inline=False)
        embed.add_field(name="Unlocked Techniques", value=", ".join(unlocked)[:1024] or "None", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @raid_group.command(name="open_crate", description="Open one of your earned raid crates.")
    @app_commands.describe(crate_id="The crate ID shown in /raid inventory")
    async def raid_open_crate(interaction: discord.Interaction, crate_id: str):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        if not management.gcfg(guild.id).get("enabled_modules", {}).get("games", False):
            await interaction.response.send_message("Games is disabled in this server.", ephemeral=True)
            return
        cfg = management.gcfg(guild.id)
        crate = cfg.get("custom_crates", {}).get(crate_id)
        if not isinstance(crate, dict):
            await interaction.response.send_message("That crate doesn't exist in this server's Crate Library.", ephemeral=True)
            return
        stats = cfg.setdefault("raid_player_stats", {})
        record = stats.setdefault(str(interaction.user.id), {"coins": 0, "xp": 0, "raids_won": 0})
        inventory = record.setdefault("crates", {})
        if not isinstance(inventory, dict) or safe_int(inventory.get(crate_id, 0), 0, 0, 100000) <= 0:
            await interaction.response.send_message("You don't have that crate. Earn crates by defeating raid bosses.", ephemeral=True)
            return
        drops = crate.get("drops", [])
        valid_drops = []
        weights = []
        if isinstance(drops, list):
            for drop in drops:
                if not isinstance(drop, dict):
                    continue
                try:
                    weight = float(drop.get("weight", drop.get("chance", 1)))
                except (TypeError, ValueError):
                    weight = 0
                if math.isfinite(weight) and weight > 0 and (drop.get("name") or drop.get("item") or drop.get("item_id") or drop.get("id")):
                    valid_drops.append(drop)
                    weights.append(weight)
        if not valid_drops:
            await interaction.response.send_message("This crate has no valid drops configured. Ask an administrator to update its drop table.", ephemeral=True)
            return
        selected = random.choices(valid_drops, weights=weights, k=1)[0]
        item_name = str(selected.get("name") or selected.get("item") or selected.get("item_id") or selected.get("id"))[:80]
        quantity_min = safe_int(selected.get("min_quantity", selected.get("min", selected.get("quantity", 1))), 1, 1, 100)
        quantity_max = safe_int(selected.get("max_quantity", selected.get("max", selected.get("quantity", quantity_min))), quantity_min, quantity_min, 100)
        quantity = random.randint(quantity_min, quantity_max)
        await interaction.response.defer(ephemeral=True, thinking=True)
        inventory[crate_id] = safe_int(inventory.get(crate_id, 0), 0, 0, 100000) - 1
        if inventory[crate_id] <= 0:
            inventory.pop(crate_id, None)
        items = record.setdefault("items", {})
        if not isinstance(items, dict):
            items = {}
            record["items"] = items
        items[item_name] = min(100000, safe_int(items.get(item_name, 0), 0, 0, 100000) + quantity)
        future = management.save_config(management.config)
        if future is not None:
            await asyncio.wrap_future(future)
        embed = discord.Embed(
            title=f"{crate.get('name', crate_id)} opened!",
            description=f"You received **{quantity}× {discord.utils.escape_markdown(item_name)}**.",
            color=discord.Color.gold(),
        )
        try:
            await management.send_module_message(interaction.channel, persona="games", embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException, RuntimeError):
            pass
        await interaction.edit_original_response(content=f"Crate opened. You received {quantity}× {item_name}.")

    @raid_group.command(name="leaderboard", description="Show the top raid contributors in this server.")
    async def raid_leaderboard(interaction: discord.Interaction):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        stats = management.gcfg(guild.id).get("raid_player_stats", {})
        ranked = sorted(
            ((int(value.get("xp", 0)), uid, value) for uid, value in stats.items() if isinstance(value, dict)),
            reverse=True,
        )[:10] if isinstance(stats, dict) else []
        if not ranked:
            await interaction.response.send_message("No raid victories have been recorded yet.", ephemeral=True)
            return
        lines = []
        for index, (xp, uid, value) in enumerate(ranked, 1):
            member = guild.get_member(int(uid))
            name = member.display_name if member else f"Former member ({uid})"
            lines.append(f"**{index}.** {discord.utils.escape_markdown(name)} · {xp:,} XP · {int(value.get('raids_won', 0))} wins")
        embed = discord.Embed(title="Raid Leaderboard", description="\n".join(lines), color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed, ephemeral=True)

    client.tree.add_command(raid_group)
    return [raid_group]