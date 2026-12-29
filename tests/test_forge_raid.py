"""A forged technique used through the real /raid turn handler."""
import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import discord

from bot import games


def test_forged_technique_in_a_raid():
    script = 'on use { hit 40 apply boss "bleed" damage 25 for 3 stun 1 }'
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = 5
    channel.send = AsyncMock(return_value=MagicMock(id=77))
    channel.fetch_message = AsyncMock(return_value=MagicMock(edit=AsyncMock()))
    raid = {"status": "active", "boss_name": "T", "boss_hp": 1000, "boss_max_hp": 1000, "boss_damage": 50,
            "boss_data": {}, "round": 1, "channel_id": 5, "panel_id": "1", "created_at": time.time(),
            "players": {"9": {"hp": 100, "max_hp": 100, "damage": 0}}}
    config = {"enabled_modules": {"games": True}, "active_raid": raid,
              "custom_techniques": {"Cut": {"damage": 30, "kit": {"script": script}}},
              "raid_player_stats": {"9": {"unlocked_techniques": ["Cut"]}}}
    guild = MagicMock(id=1)
    guild.get_channel.return_value = channel
    guild.get_member.return_value = None
    management = MagicMock()
    management.gcfg.return_value = config
    management.save_config.return_value = None
    games.install(MagicMock(guilds=[guild]), management)
    interaction = MagicMock(guild=guild, channel=channel, channel_id=5)
    interaction.user.id = 9
    interaction.user.display_name = "P"
    interaction.response.send_message = AsyncMock()
    interaction.response.defer = AsyncMock()
    interaction.edit_original_response = AsyncMock()

    async def go():
        await management.raid_turn(interaction, "pulse", "Cut")

    asyncio.run(go())
    player = raid["players"]["9"]
    assert raid["boss_hp"] == 1000 - 40 - 25
    assert (player["hp"], player["damage"], raid["round"]) == (100, 65, 2)
