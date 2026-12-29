import re
import time
from pathlib import Path

import pytest

from bot import forge
from bot.forge_script import ScriptError, analyze, parse


def fight(script, **player):
    me = {"hp": 100, "max_hp": 100, "damage": 0, **player}
    raid = {"round": 1, "boss_hp": 10000, "boss_max_hp": 10000, "players": {"9": me}}
    return raid, me, {"kit": {"script": script}}


def test_stun_holds_the_boss_then_it_resists():
    raid, me, technique = fight("on use { stun 1 }")
    forge.use(raid, me, technique, "t")
    assert forge.boss_stunned(raid) and not forge.boss_stunned(raid)
    assert "resists" in forge.use(raid, me, technique, "t")[1]


def test_damage_over_time_stacks_ticks_once_a_round_and_expires():
    raid, me, technique = fight('on use { apply boss "bleed" damage 5 max 3 for 2 }')
    forge.use(raid, me, technique, "t")
    forge.use(raid, me, technique, "t")
    assert forge.end_round(raid)[0] == 10 and forge.end_round(raid)[0] == 0
    raid["round"] = 2
    assert forge.end_round(raid)[0] == 10 and not raid["forge"]["boss"]
    assert me["damage"] == 20


def test_domain_and_clones_act_each_round():
    raid, me, technique = fight('on use { expand apply self "clone" damage 7 for 2 }\n'
                                'domain "Shrine" rounds 2 { on round { hit 10 } }')
    forge.use(raid, me, technique, "t")
    assert forge.end_round(raid)[0] == 17
    raid["round"] = 2
    assert forge.end_round(raid)[0] == 17 and "domain" not in raid["forge"]


def test_vows_restrict_and_reward():
    raid, me, technique = fight("vow once\nvow desperate\non use { hit 100 }")
    with pytest.raises(ValueError, match="below 40%"):
        forge.use(raid, me, technique, "t")
    me["hp"] = 30
    assert forge.use(raid, me, technique, "t")[0] == 210
    with pytest.raises(ValueError, match="only once"):
        forge.use(raid, me, technique, "t")


def test_counter_block_and_shield():
    raid, me, technique = fight("on use { shield self 10 }\non hurt { block 50 hit 12 }")
    forge.use(raid, me, technique, "t")
    assert forge.hurt(raid, me, 40)[:2] == (10, 12)


def test_variables_and_cooldown():
    raid, me, technique = fight("cooldown 1\non use { set n = n + 1  hit n * 10 }")
    assert forge.use(raid, me, technique, "t")[0] == 10
    with pytest.raises(ValueError, match="recharging"):
        forge.use(raid, me, technique, "t")
    raid["round"] = 3
    assert forge.use(raid, me, technique, "t")[0] == 20


def test_admin_limit():
    raid, me, technique = fight("on use { hit 999999 }")
    assert forge.use(raid, me, technique, "t")[0] == 2000
    assert forge.use(raid, me, technique, "t", limit=forge.limit_of({"forge_limit": 0}))[0] >= 999999


def test_rank_rewards_depth():
    assert analyze(parse("on use { hit 1 }"))["rank"] == "Apprentice"
    deep = parse('vow once\nvow blood\nvow slow\non use { if chance(5) { stun 1 } set a = 1 repeat 2 { hit 1 }'
                 ' apply boss "x" damage 1 for 1 heal self 1 shield self 1 expand }\non hurt { block 5 }\n'
                 'domain "d" rounds 1 { on round { hit 1 } }')
    assert analyze(deep)["rank"] == "Grandmaster"


@pytest.mark.parametrize("script", [
    "on use { import os }", "on use { hit __import__('os') }", "on use { open(1) }", "x" * 7000,
    "on use { hit " + "(" * 500 + "1" + ")" * 500 + " }", "on use {" + " if 1 {" * 40 + "}" * 41,
    "on use { hit " + "1+" * 200 + "1 }", "on use { hit 1", "", "on round { hit 1 }"])
def test_bad_scripts_are_refused(script):
    with pytest.raises(ScriptError):
        parse(script)


def test_runaway_loops_and_numbers_are_cut_off():
    raid, me, technique = fight("on use { " + "repeat 20 {" * 6 + "}" * 6 +
                                " set a = 999999999 repeat 20 { set a = a * a } hit a hit 1/0 }")
    started = time.time()
    forge.use(raid, me, technique, "t")
    assert time.time() - started < 1


def test_shouted_lines_cannot_ping():
    raid, me, technique = fight('on use { say "@everyone <@1>" }')
    note = forge.use(raid, me, technique, "t")[1]
    assert "@everyone" not in note and "<@" not in note


def test_page_is_routed():
    root = Path(__file__).resolve().parents[1]
    for name in ("website/worker.js", "website/wrangler.jsonc", "website/wrangler-preview.jsonc", "bot/main.py"):
        assert re.search(r'"/?forge', (root / name).read_text(encoding="utf-8")), name
