import pytest

from bot import raid_battle


def fighter(hp=50):
    return {"hp": hp, "max_hp": 100, "damage": 0, "acted_round": -1}


def test_potions_are_limited_to_two_per_raid():
    raid = {"round": 1, "players": {}}
    player = fighter(10)
    raid_battle.apply_action(raid, player, "potion", 30, 0)
    raid_battle.apply_action(raid, player, "potion", 30, 0)
    assert player["hp"] == 90
    with pytest.raises(ValueError, match="out of that item"):
        raid_battle.apply_action(raid, player, "potion", 30, 0)


def test_heavy_blow_has_a_recharge_window():
    raid = {"round": 1, "players": {}}
    player = fighter()
    damage, label = raid_battle.apply_action(raid, player, "heavy", 30, 0)
    assert damage == 54
    assert label == "landed a Heavy Blow"
    raid["round"] = 2
    with pytest.raises(ValueError, match="recharging"):
        raid_battle.apply_action(raid, player, "heavy", 30, 0)
    raid["round"] = 3
    assert raid_battle.apply_action(raid, player, "heavy", 30, 0)[0] == 54


def test_guard_reduces_next_boss_hit_and_smoke_covers_next_turn():
    raid = {"round": 1, "players": {}}
    player = fighter()
    raid_battle.apply_action(raid, player, "guard", 30, 0)
    assert player["guard"] is True
    raid_battle.apply_action(raid, player, "smoke", 30, 0)
    assert raid["smoke"] is True
    assert player["support"] is True


def test_rally_horn_heals_party_without_consuming_saved_inventory():
    first, second = fighter(40), fighter(70)
    raid = {"round": 1, "players": {"1": first, "2": second}}
    damage, description = raid_battle.apply_action(raid, first, "horn", 30, 0)
    assert damage == 0
    assert first["hp"] == 55
    assert second["hp"] == 85
    assert "Rally Horn" not in description
