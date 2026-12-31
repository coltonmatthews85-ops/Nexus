import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bot import builder_sessions, channel_privacy, forge, forge_api, forge_blocks, main, owner

UID = "22222222222222222"
BLOCKS = {"cost": 5, "rules": [{"on": "use", "when": "always", "actions": [{"do": "hit", "amount": 30}]}]}


def _forge(code, library=None):
    config = {"custom_techniques": library or {}}
    management = SimpleNamespace(config={}, gcfg=lambda _id: config, save_config=lambda _c: None)

    async def session(*_):
        return {"user": {"id": UID}}

    async def yes(*_):
        return True

    async def no(*_):
        return False

    async def can_code(*_):
        return code

    app = FastAPI()
    forge_api.install(app, SimpleNamespace(get_guild=lambda i: SimpleNamespace(id=i)), management,
                      session, lambda _r: True, yes, no, can_code)
    return TestClient(app), config


def test_without_code_access_scripts_and_nxl_are_rejected():
    client, config = _forge(False)
    for body in ({"action": "save", "name": "x", "script": "on use { hit 9 }"},
                 {"action": "test", "script": "on use { hit 9 }"},
                 {"action": "nxl_check", "script": "anything"}):
        assert client.post("/api/forge/1", json=body).status_code == 403
    assert config["custom_techniques"] == {}


def test_simple_editor_saves_and_cannot_smuggle_code():
    client, config = _forge(False)
    blocks = {"rules": [{"actions": [{"do": "say", "tag": 'hi" } << !H {'},
                                     {"do": "hit", "amount": "9\n<< !H"}]}]}
    result = client.post("/api/forge/1", json={"action": "save", "name": "Safe", "blocks": blocks})
    assert result.status_code == 200
    script = config["custom_techniques"]["Safe"]["kit"]["script"]
    assert not forge.is_nxl(script) and "hit 0" in script
    assert result.json()["techniques"]["Safe"]["script"] == ""


def test_simple_editor_cannot_overwrite_hand_written_code():
    library = {"Old": {"kit": {"script": "on use { hit 1 }"}}}
    client, config = _forge(False, library)
    revision = forge_api.revision(library["Old"])
    result = client.post("/api/forge/1", json={"action": "save", "name": "Old", "blocks": BLOCKS, "revision": revision})
    assert result.status_code == 403
    assert config["custom_techniques"]["Old"]["kit"]["script"] == "on use { hit 1 }"


def test_code_access_still_saves_scripts():
    client, config = _forge(True)
    body = {"action": "save", "name": "Mine", "script": "on use { hit 9 }"}
    assert client.post("/api/forge/1", json=body).status_code == 200


def test_every_compiled_condition_and_effect_parses():
    actions = [{"do": name, "amount": 5, "turns": 2, "stacks": 2, "tag": "m"}
               for name in forge_blocks.ACTIONS if name not in ("block", "expand")]
    rules = [{"when": when, "value": 2, "actions": actions[:3]} for when in ("always", *forge_blocks.CONDITIONS)]
    rules += [{"actions": [a]} for a in actions]
    forge.parse(forge_blocks.compile_script(forge_blocks.clean({"rules": rules})))


def test_allow_code_is_stored_per_invite_and_off_by_default():
    for allow in (False, True):
        config, now = {}, time.time()
        token = builder_sessions.invite(config, UID, ["movesets"], 1, "admin", now, allow)
        builder_sessions.redeem(config, UID, token, now)
        assert builder_sessions.code_allowed(config, UID, "techniques", main.RAID_BUILDER_WORKSPACE, now) is allow
        assert not builder_sessions.code_allowed(config, UID, "techniques", main.RAID_BUILDER_WORKSPACE, now + 4000)


@pytest.mark.parametrize("builder", ["bosses", "crates", "items", "accessories", "enemies", "abilities",
                                     "synergies", "recipes", "titles", "affixes"])
def test_forge_content_keys_are_accepted_by_the_save_api(builder):
    assert builder in main.RAID_BUILDER_FIELDS and builder in main.RAID_BUILDER_KEYS
    assert f"custom_{builder}" in main.RAID_BUILDER_FIELDS[builder]


def test_old_category_keys_were_not_savable():
    assert not {"loot", "combat", "encounters"} & set(main.RAID_BUILDER_FIELDS)


def test_invited_builder_only_receives_their_library_and_cannot_change_code():
    library = {"techniques": {}, "crates": {}, "bosses": []}
    assert set(main._library_for(library, ["crates"])) == {"crates"}
    old = {"a": {"kit": {"script": "x"}}}
    assert not main._changes_code(old, {"a": {"kit": {"script": "x"}, "statement": "new"}})
    assert main._changes_code(old, {"a": {"kit": {"script": "y"}}})
    assert main._changes_code(old, {"a": {}})
    assert main._changes_code({}, {"b": {"kit": {"script": "y"}}})


def test_log_channels_deny_everyone_and_public_ones_allow():
    guild = SimpleNamespace(default_role=discord.Object(1), me=discord.Object(2))
    staff = discord.Object(3)
    for name in ("mod-logs", "logs", "automod-logs", "ticket-logs", "security-logs", "jail-cell"):
        rules = channel_privacy.overwrites_for(guild, name, [staff])
        assert rules[guild.default_role].view_channel is False, name
        assert rules[staff].view_channel and rules[guild.me].view_channel
    assert channel_privacy.overwrites_for(guild, "welcome")[guild.default_role].view_channel is True
    assert channel_privacy.overwrites_for(guild, "suggestions") == {}


def test_reused_log_channel_is_locked_and_failure_is_not_hidden():
    guild = SimpleNamespace(default_role=discord.Object(1), me=discord.Object(2))
    channel = MagicMock(guild=guild)
    channel.overwrites_for.side_effect = lambda _t: discord.PermissionOverwrite()
    channel.set_permissions = AsyncMock()
    asyncio.run(channel_privacy.lock_existing(channel, "mod-logs"))
    assert channel.set_permissions.await_args.kwargs["overwrite"].view_channel is False
    channel.set_permissions = AsyncMock(side_effect=discord.Forbidden(MagicMock(), "no"))
    with pytest.raises(discord.Forbidden):
        asyncio.run(channel_privacy.lock_existing(channel, "mod-logs"))


def test_owner_crates_are_owner_only_validated_and_granted_once(monkeypatch):
    monkeypatch.setattr(owner, "is_owner", lambda uid: str(uid) == "1")
    store = {"guilds": {"5": {}}}
    save = {"guild": "5", "crate": "gold", "drops": [{"name": "Ore", "weight": 2}]}
    with pytest.raises(PermissionError):
        owner.act(store, "2", "crate_save", save)
    owner.act(store, "1", "crate_save", save)
    grant = {"guild": "5", "crate": "gold", "user": UID, "quantity": 2, "operation": "abcdefgh", "confirm": True}
    with pytest.raises(ValueError):
        owner.act(store, "1", "crate_grant", {**grant, "confirm": False})
    owner.act(store, "1", "crate_grant", grant)
    owner.act(store, "1", "crate_grant", grant)
    assert store["guilds"]["5"]["raid_player_stats"][UID]["crates"] == {"gold": 2}
    with pytest.raises(ValueError):
        owner.act(store, "1", "crate_delete", {"guild": "5", "crate": "gold", "confirm": True})


def test_owner_grant_requires_a_member_of_that_server():
    client = SimpleNamespace(get_guild=lambda _i: SimpleNamespace(get_member=lambda _u: None))
    with pytest.raises(ValueError):
        asyncio.run(owner.apply(client, None, "1", "crate_grant", {"guild": "5", "user": UID}))
