import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord

from bot import levels, raid_battle, raid_channels, raid_party


def test_classes_and_raid_level_change_stats():
    record = {"xp": 900, "class": "tank"}
    player = {}
    raid_party.equip(player, record)
    assert raid_party.raid_level(record) == 4 and player["max_hp"] == 175
    healer = {"class": "healer", "hp": 100, "max_hp": 100, "level": 1}
    raid = {"round": 1, "players": {"1": player, "2": healer}}
    player["hp"] = 50
    raid_battle.apply_action(raid, healer, "skill", 30, 0)
    assert player["hp"] == 87
    raid_battle.apply_action(raid, player, "skill", 30, 0)
    assert raid["taunt"] == "1" and player["guard"]


def test_countdown_and_early_start():
    raid = {"status": "lobby", "ready_at": 100, "players": {"1": {}}}
    assert not raid_party.should_start(raid, 99) and raid_party.should_start(raid, 100)
    raid["players"]["1"]["ready"] = True
    assert raid_party.should_start(raid, 1)
    assert not raid_party.should_start(raid | {"players": {}}, 500)


def test_raid_channel_locks_and_removes_human_messages():
    everyone = MagicMock()
    home = MagicMock(id=6, overwrites={}, category=None)
    guild = MagicMock(default_role=everyone, me=MagicMock(), create_text_channel=AsyncMock(return_value=MagicMock(id=7)))
    config = {}
    asyncio.run(raid_channels.open_channel(guild, config, home, "B"))
    assert guild.create_text_channel.await_args.kwargs["overwrites"][everyone].send_messages is False
    listeners = {}
    client = MagicMock()
    client.add_listener.side_effect = lambda fn, name: listeners.__setitem__(name, fn)
    management = MagicMock()
    management.gcfg.return_value = config
    raid_channels.install(client, management, "x")
    message = MagicMock(webhook_id=None, delete=AsyncMock())
    message.author.bot, message.channel.id = False, 7
    asyncio.run(listeners["on_message"](message))
    assert message.delete.await_count == 1


def test_level_rewards_never_hand_out_staff_roles():
    role = MagicMock(managed=False, permissions=discord.Permissions(administrator=True))
    role.is_default.return_value = False
    assert not levels.safe_role(role) and levels.level_of(levels.needed(5)) == 5
