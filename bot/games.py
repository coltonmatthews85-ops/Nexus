from __future__ import annotations

import os
import discord
from discord import app_commands


def install(client: discord.Client, management):
    """Register the /raid builder hub; configuration lives in /games."""
    base_url = os.getenv("SITE_URL", "https://nexus-ddby.onrender.com").rstrip("/")
    raid_group = app_commands.Group(name="raid", description="Open a NEXUS raid content builder.")

    def allowed(interaction: discord.Interaction, key: str) -> bool:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return False
        if interaction.user.guild_permissions.administrator or interaction.user.id == interaction.guild.owner_id:
            return True
        if key in {"rewards", "manage"}:
            return False
        cfg = management.gcfg(interaction.guild.id)
        raid_cfg = (cfg.get("games") or {}).get("raid_config", {})
        fallback = raid_cfg.get("raid_manager_role_ids", []) if key == "manage" else []
        rule = raid_cfg.get("builder_access", {}).get(key, {"mode": "roles", "role_ids": fallback})
        if not isinstance(rule, dict):
            return False
        if rule.get("mode") == "open":
            return True
        if rule.get("mode") != "roles":
            return False
        ids = {str(x) for x in rule.get("role_ids", []) if str(x).isdigit()}
        return any(str(role.id) in ids for role in interaction.user.roles)

    async def open_builder(interaction: discord.Interaction, section: str, key: str):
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
        url = f"{base_url}/games?guild_id={guild.id}&builder={key}&section={section}"
        await interaction.response.send_message(f"Open the **NEXUS Games dashboard**: {url}\nThis builder is locked to the server where you ran the command.", ephemeral=True)

    @raid_group.command(name="boss", description="Open the Boss Builder.")
    async def boss(interaction: discord.Interaction):
        await open_builder(interaction, "bosses", "bosses")

    @raid_group.command(name="technique", description="Open the Technique Builder.")
    async def technique(interaction: discord.Interaction):
        await open_builder(interaction, "techniques", "techniques")

    @raid_group.command(name="crate", description="Open the Crate Builder.")
    async def crate(interaction: discord.Interaction):
        await open_builder(interaction, "crates", "crates")

    @raid_group.command(name="accessory", description="Open the Accessory Builder.")
    async def accessory(interaction: discord.Interaction):
        await open_builder(interaction, "accessories", "accessories")

    @raid_group.command(name="ability", description="Open the Ability Builder.")
    async def ability(interaction: discord.Interaction):
        await open_builder(interaction, "abilities", "abilities")

    @raid_group.command(name="synergy", description="Open the Synergy Builder.")
    async def synergy(interaction: discord.Interaction):
        await open_builder(interaction, "synergies", "synergies")

    @raid_group.command(name="item", description="Open the Item Builder.")
    async def item(interaction: discord.Interaction):
        await open_builder(interaction, "items", "items")

    @raid_group.command(name="enemy", description="Open the Enemy Builder.")
    async def enemy(interaction: discord.Interaction):
        await open_builder(interaction, "enemies", "enemies")

    @raid_group.command(name="progression", description="Open the Progression Builder.")
    async def progression(interaction: discord.Interaction):
        await open_builder(interaction, "progression", "progression")

    @raid_group.command(name="rewards", description="Open the Boss Rewards Builder.")
    async def rewards(interaction: discord.Interaction):
        await open_builder(interaction, "rewards", "rewards")

    client.tree.add_command(raid_group)
    return [raid_group]