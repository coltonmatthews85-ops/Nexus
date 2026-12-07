from __future__ import annotations

import os
import discord
from discord import app_commands


def install(client: discord.Client, management):
    """Register Games command entry points; all builder data is managed in the NEXUS console."""
    base_url = os.getenv("SITE_URL", "https://nexus-ddby.onrender.com").rstrip("/")

    def allowed(interaction: discord.Interaction, key: str) -> bool:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return False
        if interaction.user.guild_permissions.administrator or interaction.user.id == interaction.guild.owner_id:
            return True
        cfg = management.gcfg(interaction.guild.id)
        access = (cfg.get("games") or {}).get("raid_config", {}).get("builder_access", {})
        rule = access.get(key, {"mode": "roles", "role_ids": (cfg.get("games") or {}).get("raid_config", {}).get("raid_manager_role_ids", []) if key == "manage" else []})
        if rule.get("mode") == "open":
            return True
        ids = {str(x) for x in rule.get("role_ids", [])}
        return any(str(role.id) in ids for role in interaction.user.roles)

    async def open_console(interaction: discord.Interaction, section: str, access_key: str):
        if not interaction.guild:
            await interaction.response.send_message("Use this command in a server.", ephemeral=True)
            return
        if not management.gcfg(interaction.guild.id).get("enabled_modules", {}).get("games", False):
            await interaction.response.send_message("Games is disabled. Enable it in the NEXUS dashboard first.", ephemeral=True)
            return
        if not allowed(interaction, access_key):
            await interaction.response.send_message("You don't have permission to use this Games builder. Ask a server administrator to update its access setting in the NEXUS Raid Workshop.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"Open the **NEXUS Raid Workshop**: {base_url}/raids?section={section}\n"
            "Sign in with Discord, select this server, and your changes will be saved to its Games configuration.",
            ephemeral=True,
        )

    @client.tree.command(name="raids", description="Open the NEXUS Raid Workshop and raid controls.")
    async def raids_command(interaction: discord.Interaction):
        await open_console(interaction, "overview", "manage")

    @client.tree.command(name="technique_builder", description="Open the raid technique builder.")
    async def technique_builder(interaction: discord.Interaction):
        await open_console(interaction, "techniques", "techniques")

    @client.tree.command(name="crate_builder", description="Open the reward crate builder.")
    async def crate_builder(interaction: discord.Interaction):
        await open_console(interaction, "crates", "crates")

    @client.tree.command(name="create_boss", description="Open the boss builder.")
    async def create_boss(interaction: discord.Interaction):
        await open_console(interaction, "bosses", "bosses")

    @client.tree.command(name="boss_rewards", description="Open boss reward settings.")
    async def boss_rewards(interaction: discord.Interaction):
        await open_console(interaction, "rewards", "rewards")

    @client.tree.command(name="raid_spawn", description="Open raid launch controls.")
    async def raid_spawn(interaction: discord.Interaction):
        await open_console(interaction, "launch", "manage")

    @client.tree.command(name="builder_clone", description="Open the Raid Workshop advanced content editor to duplicate builder data.")\n    async def builder_clone(interaction: discord.Interaction):\n        await open_console(interaction, "advanced", "manage")\n\n    @client.tree.command(name="builder_audit", description="Open the Raid Workshop to review and validate raid content.")\n    async def builder_audit(interaction: discord.Interaction):\n        await open_console(interaction, "advanced", "manage")\n\n    @client.tree.command(name="raid_close", description="Open active raid controls.")
    async def raid_close(interaction: discord.Interaction):
        await open_console(interaction, "active", "manage")

    return [
        client.tree.get_command("raids"),
        client.tree.get_command("technique_builder"),
        client.tree.get_command("crate_builder"),
        client.tree.get_command("create_boss"),
        client.tree.get_command("boss_rewards"),
        client.tree.get_command("raid_spawn"),
        client.tree.get_command("raid_close"),\n        client.tree.get_command("builder_clone"),\n        client.tree.get_command("builder_audit"),
    ]
