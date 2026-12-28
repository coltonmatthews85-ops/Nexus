import asyncio
from unittest.mock import AsyncMock, MagicMock

from bot import raid_channels, technique_fx


def test_effects_change_the_fight():
    raid = {"boss_hp": 100, "boss_max_hp": 1000, "players": {}}
    player = {"hp": 50, "max_hp": 100}
    assert technique_fx.apply(raid, player, {"effect": "execute"}, 30)[0] == 54
    technique_fx.apply(raid, player, {"effect": "lifesteal"}, 50)
    assert player["hp"] == 70
    technique_fx.apply(raid, player, {"effect": "burn"}, 20)
    assert technique_fx.apply(raid, player, None, 20)[0] == 30 and raid["burn"] == 2


def test_channel_closes_only_after_its_raid_ends():
    channel = MagicMock(send=AsyncMock(), delete=AsyncMock())
    config = {"temp_raid_channels": [{"id": "5", "home": "6", "close_at": 0}],
              "active_raid": {"status": "active", "channel_id": 5, "created_at": 1000}}
    management = MagicMock()
    management.gcfg.return_value = config
    management.save_config.return_value = None
    client = MagicMock(guilds=[MagicMock(id=1, get_channel=lambda _: channel)])
    asyncio.run(raid_channels.sweep(client, management, "x", now=1100))
    assert not channel.send.await_count
    del config["active_raid"]
    asyncio.run(raid_channels.sweep(client, management, "x", now=1200))
    asyncio.run(raid_channels.sweep(client, management, "x", now=1400))
    assert channel.delete.await_count == 1 and config["temp_raid_channels"] == []


def test_opening_a_raid_makes_its_own_channel():
    import discord

    home = MagicMock(id=6, overwrites={}, category=None)
    home.name = "raids"
    made = MagicMock(id=77)
    guild = MagicMock(me=MagicMock(), create_text_channel=AsyncMock(return_value=made))
    config = {}
    assert asyncio.run(raid_channels.open_channel(guild, config, home, "Cursed Titan!")) is made
    assert guild.create_text_channel.await_args.args[0] == "raid-cursed-titan"
    assert config["temp_raid_channels"][0]["id"] == "77"
    guild.create_text_channel.side_effect = discord.Forbidden(MagicMock(status=403, reason="x"), "x")
    assert asyncio.run(raid_channels.open_channel(guild, {}, home, "B")) is None


def test_builder_rules_and_domain_work_and_stay_bounded():
    technique = {"statement": "@everyone rise", "rules": [{"when": "always", "then": "damage", "amount": 100},
                 {"when": "every", "value": 2, "then": "heal_self", "amount": 10, "say": "Second wind"}],
                 "domain": {"name": "Garden", "charge": 2, "hits": 1, "power": 9999}}
    raid, player = {"boss_hp": 500, "boss_max_hp": 500, "players": {}}, {"hp": 50, "max_hp": 100}
    damage, text = technique_fx.apply(raid, player, technique, 20, "T")
    assert damage == 40 and "@everyone" not in text and "domain" not in raid
    _, text = technique_fx.apply(raid, player, technique, 20, "T")
    assert "DOMAIN EXPANSION" in text and "Second wind" in text and raid["domain"]["power"] == 300 and player["hp"] == 60
    assert technique_fx.apply(raid, player, None, 10)[0] == 40 and "domain" not in raid
    assert technique_fx.apply(raid, player, {"rules": ["bad", {"when": "always", "then": "damage", "amount": "x"}]}, 10)[0] == 12
