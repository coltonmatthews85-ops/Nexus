import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from bot import raid_battle
from tests.test_audit import GA, active_raid, command, games_on, interaction, isolated, m  # noqa: F401


def fighter(hp=50):
    return {"hp": hp, "max_hp": 100, "damage": 0, "acted_round": -1}


def test_potions_run_out_and_heavy_recharges():
    raid = {"round": 1, "players": {}}
    player = fighter(10)
    for _ in range(2):
        raid_battle.apply_action(raid, player, "potion", 30, 0)
    assert player["hp"] == 90
    with pytest.raises(ValueError):
        raid_battle.apply_action(raid, player, "potion", 30, 0)
    assert raid_battle.apply_action(raid, player, "heavy", 30, 0)[0] == 54
    with pytest.raises(ValueError):
        raid_battle.apply_action(raid, player, "heavy", 30, 0)


def test_hotbar_turns_update_one_screen_and_reward_support():
    cfg = games_on()
    raid = cfg["active_raid"] = active_raid(hp=20)
    raid["players"] = {"5": fighter(), "6": fighter()}
    handlers = {}

    async def run():
        from bot import main
        for listener in main.client.extra_events["on_ready"]:
            if listener.__name__ == "register_battle_view":
                with patch.object(main.client, "add_view", lambda view: handlers.update(view={b.custom_id: b for b in view.children})):
                    await listener()
        horn = interaction(uid=6)
        horn.channel.fetch_message = AsyncMock()
        await handlers["view"]["nexus:battle:horn"].callback(horn)
        finisher = interaction(uid=5)
        finisher.channel.fetch_message = AsyncMock()
        await command("raid:attack")(finisher, None)

    with patch.object(m, "send_module_message", AsyncMock()):
        asyncio.run(run())
    assert cfg["raid_player_stats"]["6"]["raids_won"] == 1
    assert not cfg.get("active_raid") and cfg["raid_player_stats"]["5"]["raids_won"] == 1
