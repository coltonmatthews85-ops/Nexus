import pytest

from bot import nxl


def test_rule_runs_when_gate_passes():
    program = nxl.parse("@STAT GAIN:+15/hit\n01#150|02#50 || ~t.hp+>1 << !H // note")
    effects = nxl.run(program, "H", {"t": {"hp": 10}})
    assert [e["amount"] for e in effects] == [15, 150, 50]
    assert len(nxl.run(program, "H", {"t": {"hp": 0}})) == 1


def test_percent_and_precedence():
    program = nxl.parse("04%10d || ~c.hp-<5 ^ ~c.hp+>1 & ~r.phase::2 << !H")
    assert nxl.run(program, "H", {"c": {"hp": 9}, "r": {"phase": 2}}, {"d": 200})[0]["amount"] == 20
    assert nxl.run(program, "H", {"c": {"hp": 9}, "r": {"phase": 1}}, {"d": 200}) == []


@pytest.mark.parametrize("bad", ["97#1 << !H", "04#5 << !T", "01%10 << !H", "01#1 ||| 02#1 << !H",
                                 "01#1 << !O", "01#1 << !T", "02#1@t << !H", "01#1@c << !H",
                                 "@MV1 x", "__import__('os')"])
def test_rejects(bad):
    with pytest.raises(nxl.NXLError):
        nxl.parse(bad)


def test_nxl_in_a_fight():
    from bot import forge

    move = {"damage": 100, "kit": {"script": "01#150|04%10d << !H\n02#20 << !D_PRE\n05#30 << !D"}}
    player = {"hp": 50, "max_hp": 100}
    raid = {"round": 1, "boss_hp": 900, "boss_max_hp": 900, "players": {"1": player}}
    assert forge.use(raid, player, move, "x")[0] == 150
    assert player["hp"] == 60
    taken, counter, _ = forge.hurt(raid, player, 40)
    assert (taken, counter, player["hp"] - taken) == (20, 0, 70)
    assert forge.test_fight(move["kit"]["script"], 3)["rank"] == "NXL"


def test_equip_and_lock():
    from bot import movesets

    record = {"unlocked_techniques": ["A", "B"]}
    library = {"A": {}, "B": {}}
    movesets.equip(record, library, movesets.moveset_id("A"), "")
    with pytest.raises(RuntimeError):
        movesets.equip(record, library, movesets.moveset_id("B"), "")
    fighter = {}
    assert movesets.usable(record, fighter) == ["A"]
    movesets.equip(record, library, movesets.moveset_id("B"), movesets.moveset_id("A"))
    assert movesets.usable(record, fighter) == ["A"] and movesets.usable(record) == ["B"]


def test_character_slots():
    from bot import movesets

    record = {"xp": 400, "class": "tank", "equipped_moveset": "A", "coins": 9}
    raid = {"status": "active", "players": {"1": {}}}
    with pytest.raises(ValueError):
        movesets.switch(record, "2", raid, "1")
    movesets.switch(record, "2", None, "1")
    assert "xp" not in record and "equipped_moveset" not in record and record["coins"] == 9
    assert movesets.character(record, "1")["level"] == 3
    record["xp"] = 100
    movesets.switch(record, "1", None, "1")
    assert (record["xp"], record["class"], record["slots"]["2"]["xp"]) == (400, "tank", 100)


def test_crate_pity_and_stock():
    import random

    from bot import crates

    crate = {"pity": 3, "drops": [{"name": "common", "weight": 1e9}, {"name": "rare", "weight": 1}]}
    record = {"crates": {"c": 3}}
    rng = random.Random(1)
    results = [crates.open_one(crate, record, "c", rng)[0] for _ in range(3)]
    assert results == ["common", "common", "rare"] and record["pity"]["c"] == 0
    with pytest.raises(ValueError):
        crates.open_one(crate, record, "c", rng)


def test_crafting_is_all_or_nothing_and_not_repeated():
    from bot import crafting

    _, made = crafting.recipe({"name": "Blade", "needs": {"Iron": 2}, "coins": 5, "result": "Sword"})
    record = {"items": {"Iron": 4}, "coins": 5}
    crafting.craft(record, made, "op1")
    crafting.craft(record, made, "op1")
    assert record["items"] == {"Iron": 2, "Sword": 1} and record["coins"] == 0
    with pytest.raises(ValueError):
        crafting.craft(record, made, "op2")
    assert record["items"] == {"Iron": 2, "Sword": 1}


def test_auction_refunds_and_settles_once():
    from bot import market

    config = {"raid_player_stats": {"s": {"items": {"Gem": 1}}, "a": {"coins": 50}, "b": {"coins": 80}}}
    players = config["raid_player_stats"]
    market.sell(config, "s", "x", "Gem", 1, 10, 5, 1, now=0)
    market.bid(config, "a", "x", 20, now=1)
    with pytest.raises(ValueError):
        market.bid(config, "b", "x", 24, now=2)
    market.bid(config, "b", "x", 25, now=3)
    assert (players["a"]["coins"], players["b"]["coins"]) == (50, 55)
    assert market.settle(config, 4000) and not market.settle(config, 4000)
    assert players["b"]["items"] == {"Gem": 1} and players["s"]["coins"] == 25


def test_permadeath_wipes_once():
    from bot import movesets

    record = {"xp": 400, "class": "tank", "coins": 9, "unlocked_techniques": ["A", "B"], "equipped_moveset": "A"}
    config = {"raid_player_stats": {"1": record}}
    assert movesets.die(config, "1", {}, 0) == ""
    movesets.choose_mode(record, "1", "permadeath", None, "1")
    with pytest.raises(ValueError):
        movesets.choose_mode(record, "1", "never_die", None, "1")
    fighter = {}
    assert movesets.die(config, "1", fighter, 0) == "Character 1"
    assert movesets.die(config, "1", fighter, 0) == ""
    assert "xp" not in record and movesets.owned(record) == ["B"] and record["coins"] == 9
    assert len(config["memorials"]) == 1


def test_builder_invite_is_one_use_and_revocable():
    from bot import builder_sessions as sessions

    config, user = {}, "1" * 18
    token = sessions.invite(config, user, ["loot", "manage"], 1, "admin", 0)
    assert token not in str(config) and sessions.granted(config, user, "crates", {"crates": "loot"}, 1) == []
    with pytest.raises(ValueError):
        sessions.redeem(config, "2" * 18, token, 1)
    sessions.redeem(config, user, token, 1)
    with pytest.raises(ValueError):
        sessions.redeem(config, user, token, 2)
    assert sessions.granted(config, user, "crates", {"crates": "loot"}, 2) == ["loot"]
    assert sessions.granted(config, user, "manage", {}, 2) == []
    assert sessions.granted(config, user, "loot", {}, 4000) == []
    sessions.revoke(config, user, next(iter(config["builder_sessions"])), False)
    assert sessions.granted(config, user, "loot", {}, 2) == []


def test_nxl_rejects_undispatched_triggers_and_limits_total_actions():
    from bot.nxl import MAX_TOTAL_ACTIONS

    with pytest.raises(nxl.NXLError, match="unsupported trigger"):
        nxl.parse("01#1 << !E")
    source = "\n".join("01#1|01#1|01#1|01#1|01#1|01#1|01#1|01#1 << !H" for _ in range(16))
    assert MAX_TOTAL_ACTIONS == 120
    with pytest.raises(nxl.NXLError, match="too many actions"):
        nxl.parse(source)


def test_crate_opening_is_idempotent_for_the_same_operation():
    import random
    from bot import crates

    crate = {"drops": [{"name": "Shard", "weight": 1, "quantity": 2}]}
    record = {"crates": {"starter": 2}, "items": {}}
    first = crates.open_one(crate, record, "starter", random.Random(5), operation="discord-interaction-1")
    snapshot = {"crates": dict(record["crates"]), "items": dict(record["items"])}
    retry = crates.open_one(crate, record, "starter", random.Random(999), operation="discord-interaction-1")
    assert retry == first
    assert record["crates"] == snapshot["crates"]
    assert record["items"] == snapshot["items"]
    assert len(record["crate_ops"]) == 1


def test_builder_sessions_support_eight_workspaces_and_legacy_grants():
    from bot import builder_sessions as sessions

    config, user = {}, "1" * 18
    token = sessions.invite(config, user, ["movesets", "recipes", "affixes"], 2, "admin", 0)
    sessions.redeem(config, user, token, 1)
    assert sessions.granted(config, user, "movesets", {"movesets": "movesets"}, 2) == ["movesets"]
    assert sessions.granted(config, user, "recipes", {"recipes": "recipes"}, 2) == ["recipes"]
    assert sessions.granted(config, user, "affixes", {"affixes": "affixes"}, 2) == ["affixes"]
    assert sessions.granted(config, user, "crates", {"crates": "crates"}, 2) == []

    legacy = {}
    token = sessions.invite(legacy, user, ["combat"], 2, "admin", 0)
    sessions.redeem(legacy, user, token, 1)
    assert sessions.granted(legacy, user, "movesets", {"movesets": "movesets"}, 2) == ["movesets"]
    assert sessions.granted(legacy, user, "abilities", {"abilities": "abilities"}, 2) == ["abilities"]


def test_nxl_dictionary_matches_only_executable_language():
    dictionary = nxl.dictionary()
    assert set(dictionary["triggers"]) == {"M", "H", "D_PRE", "D"}
    assert set(dictionary["opcodes"]) == {"01", "02", "04", "05", "09"}
    assert "global scopes" in " ".join(dictionary["not_yet_supported"]).lower()
    assert dictionary["limits"]["max_actions_per_script"] == 120


def test_nxl_rejects_stat_references_without_runtime_values():
    with pytest.raises(nxl.NXLError, match="unknown percentage base"):
        nxl.parse("01%10rd << !H")
