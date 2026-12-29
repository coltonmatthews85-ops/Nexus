import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bot import move_history, owner

OWNER, ADMIN = "1457242725400444988", "222222222222222222"
GOOD = "on use { hit 10 }"


def make_store():
    return {"guilds": {
        "1": {"custom_techniques": {"Slash": {"kit": {"script": GOOD}}, "Broken": {"kit": {"script": "on use {"}}},
              "raid_player_stats": {"9": {"unlocked_techniques": ["Slash"], "equipped_moveset": "Slash", "coins": 5}},
              "custom_bosses": [{"name": "Ogre", "unlock_technique": "Slash"}],
              "enabled_modules": {"games": True},
              "builder_sessions": {"abc": {"user": "9", "workspaces": ["combat"], "active": True, "expires": 9e12}}},
        "2": {"custom_techniques": {"Slash": {"damage": 40}}}},
        "vault": {"9": {"Secret": {"damage": 1}}}}


@pytest.fixture(autouse=True)
def _owner_env(monkeypatch):
    monkeypatch.setenv("BOT_OWNER_IDS", OWNER)
    monkeypatch.delenv("BOT_OWNER_ID", raising=False)


def test_owner_id_is_exact_and_environment_cannot_override(monkeypatch):
    monkeypatch.setenv("BOT_OWNER_IDS", ADMIN)
    monkeypatch.setenv("BOT_OWNER_ID", ADMIN)
    assert owner.is_owner(OWNER)
    assert not owner.is_owner(ADMIN)


def test_directory_covers_every_server_and_vault():
    found = owner.search(make_store())
    assert found["total"] == 4
    assert {(r["name"], r["guild_id"], r["status"]) for r in found["rows"]} == {
        ("Slash", "1", "active"), ("Slash", "2", "active"), ("Broken", "1", "invalid"), ("Secret", "", "private")}
    assert owner.search(make_store(), owner="9", guild="1")["rows"][0]["equipped"] == 1
    info = owner.detail(make_store(), "1", "Slash")
    assert info["dependencies"] == ["Ogre"] and info["triggers"] == ["on use"] and info["validation"] == "OK"
    assert owner.detail(make_store(), "", "Secret", "vault", "9")["definition"] == {"damage": 1}


def test_disable_blocks_use_keeps_ownership_and_is_audited():
    store = make_store()
    args = {"guild": "1", "name": "Slash"}
    with pytest.raises(PermissionError):
        owner.act(store, ADMIN, "moveset_disable", {**args, "confirm": True})
    with pytest.raises(ValueError):
        owner.act(store, OWNER, "moveset_disable", args)
    owner.act(store, OWNER, "moveset_disable", {**args, "confirm": True})
    config = store["guilds"]["1"]
    assert "Slash" not in move_history.available(config)
    assert config["raid_player_stats"]["9"]["unlocked_techniques"] == ["Slash"]
    assert "Slash" in move_history.available(store["guilds"]["2"])
    assert store["owner_audit"][0]["action"] == "moveset_disable"
    owner.act(store, OWNER, "moveset_restore", args)
    assert "Slash" in move_history.available(config)


def test_rollback_restores_deleted_and_rejects_stale():
    store = make_store()
    config = store["guilds"]["1"]
    move_history.record(config)
    config["custom_techniques"]["Slash"] = {"kit": {"script": "on use { hit 99 }"}}
    move_history.record(config, "9")
    args = {"guild": "1", "name": "Slash", "version": 1, "confirm": True}
    with pytest.raises(ValueError, match="changed"):
        owner.act(store, OWNER, "moveset_rollback", {**args, "revision": "old"})
    owner.act(store, OWNER, "moveset_rollback", args)
    assert config["custom_techniques"]["Slash"]["kit"]["script"] == GOOD
    del config["custom_techniques"]["Slash"]
    assert owner.detail(store, "1", "Slash")["status"] == "deleted"
    owner.act(store, OWNER, "moveset_rollback", args)
    assert "Slash" in config["custom_techniques"]


def test_history_is_capped_with_stable_numbers():
    config = {}
    for damage in range(8):
        config["custom_techniques"] = {"A": {"damage": damage}}
        move_history.record(config)
        move_history.record(config)
    assert [v["version"] for v in config["moveset_history"]["A"]] == [4, 5, 6, 7, 8]


def test_module_disable_and_enable_restore_previous_state():
    store = make_store()
    args = {"guild": "1", "module": "games"}
    owner.act(store, OWNER, "guild_disable", {**args, "confirm": True})
    assert store["guilds"]["1"]["enabled_modules"]["games"] is False
    assert store["guilds"]["1"]["custom_techniques"]
    owner.act(store, OWNER, "guild_enable", args)
    assert store["guilds"]["1"]["enabled_modules"]["games"] is True


def test_saving_settings_cannot_lift_an_owner_block():
    from bot import server_management as management
    bucket = management.gcfg(4242)
    try:
        bucket["owner_blocked_modules"] = ["games"]
        bucket["enabled_modules"]["games"] = True
        assert management.gcfg(4242)["enabled_modules"]["games"] is False
    finally:
        management.config["guilds"].pop("4242")


def web(user):
    store = make_store()
    saved = []
    management = SimpleNamespace(config=store, save_config=lambda data: saved.append(1))
    client = SimpleNamespace(guilds=[], latency=0.1, is_ready=lambda: True, get_guild=lambda i: None)

    async def session(request, response):
        return {"user": {"id": user}} if user else None

    app = FastAPI()
    owner.install_web(app, client, management, session, lambda r: r.headers.get("origin") == "http://testserver", None)
    return TestClient(app), store, saved


@pytest.mark.parametrize("user,status", [(None, 401), (ADMIN, 403)])
def test_every_owner_endpoint_refuses_others(user, status):
    http, store, saved = web(user)
    for kind in ("overview", "guilds", "guild", "player", "movesets", "moveset", "sessions", "market", "audit"):
        assert http.get(f"/api/owner/{kind}").status_code == status
    body = {"action": "moveset_disable", "guild": "1", "name": "Slash", "confirm": True, "actor": OWNER}
    assert http.post("/api/owner/action", json=body, headers={"origin": "http://testserver"}).status_code == status
    assert not saved and "owner_audit" not in store



def test_guild_info_fetches_uncached_owner_bot_join_date_and_member_count():
    from datetime import datetime, timezone

    joined = datetime(2025, 4, 3, 12, 30, tzinfo=timezone.utc)

    class FakeGuild:
        id = 123
        name = "Metadata Test"
        owner_id = 456
        owner = None
        icon = None
        member_count = None
        me = None
        text_channels = []

        async def fetch_member(self, user_id):
            assert user_id == 789
            return SimpleNamespace(joined_at=joined)

    class FakeClient:
        user = SimpleNamespace(id=789)

        def get_guild(self, guild_id):
            return FakeGuild()

        def get_user(self, user_id):
            return None

        async def fetch_user(self, user_id):
            assert user_id == 456
            return SimpleNamespace(global_name="Actual Server Owner", name="owner")

        async def fetch_guild(self, guild_id, with_counts=True):
            assert guild_id == 123 and with_counts is True
            return SimpleNamespace(approximate_member_count=47)

    result = asyncio.run(owner.guild_info({"guilds": {}}, FakeClient(), "123"))
    assert result["owner_id"] == "456"
    assert result["owner_name"] == "Actual Server Owner"
    assert result["members"] == 47
    assert result["joined_at"] == joined.isoformat()
    assert result["bot_present"] is True

def test_owner_web_reads_and_writes():
    http, store, saved = web(OWNER)
    for kind in ("overview", "guilds", "sessions", "market", "audit"):
        assert http.get(f"/api/owner/{kind}").status_code == 200
    assert http.get("/api/owner/moveset?guild=2&name=Slash").json()["definition"] == {"damage": 40}
    body = {"action": "session_revoke", "guild": "1", "id": "abc", "confirm": True}
    assert http.post("/api/owner/action", json=body).status_code == 403  # cross-site
    assert http.post("/api/owner/action", json=body, headers={"origin": "http://testserver"}).status_code == 200
    assert saved and not store["guilds"]["1"]["builder_sessions"]


def test_discord_commands_check_owner_and_share_the_service():
    store = make_store()
    added = []
    management = SimpleNamespace(config=store, save_config=lambda data: None)
    client = SimpleNamespace(tree=SimpleNamespace(add_command=added.append), get_guild=lambda i: None)
    group = owner.install_commands(client, management)

    def interaction(uid):
        sent = []

        async def send(content=None, **kwargs):
            sent.append(content)

        async def defer(**kwargs):
            pass

        return SimpleNamespace(user=SimpleNamespace(id=int(uid)), followup=SimpleNamespace(send=send),
                               response=SimpleNamespace(send_message=send, defer=defer)), sent

    assert group.name == "owner"
    assert added == [group]
    run = group.callback
    selected = SimpleNamespace(value="moveset_disable")
    other, replies = interaction(ADMIN)
    asyncio.run(run(other, selected, guild_id="1", name="Slash", confirm=True))
    assert "Only the NEXUS bot owner" in replies[0] and "owner_audit" not in store
    mine, replies = interaction(OWNER)
    asyncio.run(run(mine, selected, guild_id="1", name="Slash", confirm=True))
    assert replies == ["Completed: moveset disable."] and "Slash" not in move_history.available(store["guilds"]["1"])


def test_app_serves_the_panel_and_protects_the_api():
    from bot import main
    http = TestClient(main.app)
    assert http.get("/owner").status_code == 200 and http.get("/owner.js").status_code == 200
    assert http.get("/api/owner/movesets").status_code == 401
    assert main.tree.get_command("owner") is not None



def test_owner_can_set_module_state_explicitly_in_both_directions():
    store = make_store()
    args = {"guild": "1", "module": "games", "confirm": True}
    owner.act(store, OWNER, "guild_module_set", {**args, "enabled": False})
    assert store["guilds"]["1"]["enabled_modules"]["games"] is False
    owner.act(store, OWNER, "guild_module_set", {**args, "enabled": True})
    assert store["guilds"]["1"]["enabled_modules"]["games"] is True
    assert "games" not in store["guilds"]["1"].get("owner_blocked_modules", [])
    assert [r["action"] for r in store["owner_audit"][:2]] == ["guild_module_set", "guild_module_set"]


def test_owner_cannot_set_module_state_as_another_user():
    store = make_store()
    with pytest.raises(PermissionError):
        owner.act(store, ADMIN, "guild_module_set", {"guild": "1", "module": "games", "enabled": False, "confirm": True})
    assert store["guilds"]["1"]["enabled_modules"]["games"] is True


def test_owner_slash_action_can_set_module_off_and_on():
    store = make_store()
    management = SimpleNamespace(config=store, save_config=lambda data: None)
    client = SimpleNamespace(tree=SimpleNamespace(add_command=lambda command: None), get_guild=lambda guild_id: None)
    command = owner.install_commands(client, management)

    async def invoke(enabled):
        sent = []

        async def send(content=None, **kwargs):
            sent.append(content)

        async def defer(**kwargs):
            return None

        interaction = SimpleNamespace(
            user=SimpleNamespace(id=int(OWNER)),
            response=SimpleNamespace(send_message=send, defer=defer),
            followup=SimpleNamespace(send=send),
        )
        await command.callback(
            interaction, SimpleNamespace(value="guild_module_set"),
            guild_id="1", module="games", module_enabled=enabled, confirm=True,
        )
        return sent

    assert asyncio.run(invoke(False)) == ["Completed: guild module set."]
    assert store["guilds"]["1"]["enabled_modules"]["games"] is False
    assert asyncio.run(invoke(True)) == ["Completed: guild module set."]
    assert store["guilds"]["1"]["enabled_modules"]["games"] is True
