from unittest.mock import AsyncMock, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from bot import arena, games, raid_battle


def setup(user="5", origin_ok=True):
    config = {"enabled_modules": {"games": True}, "active_raid": {
        "status": "active", "boss_name": "B", "created_at": __import__("time").time(), "boss_hp": 500, "boss_max_hp": 500, "round": 1, "channel_id": 9,
        "players": {"5": {"hp": 100, "max_hp": 100, "damage": 0, "acted_round": -1},
                    "6": {"hp": 100, "max_hp": 100, "damage": 0, "acted_round": -1}}}}
    management = MagicMock()
    management.gcfg.return_value = config
    management.save_config.return_value = None
    management.send_module_message = AsyncMock()
    games.install(MagicMock(), management)
    guild = MagicMock(id=123456)
    guild.get_member.side_effect = lambda uid: MagicMock(id=uid, display_name=f"u{uid}", mention="@u")
    channel = MagicMock(id=9, send=AsyncMock(return_value=MagicMock(id=1)), fetch_message=AsyncMock(return_value=MagicMock(edit=AsyncMock())))
    guild.get_channel.return_value = channel
    client = MagicMock()
    client.get_guild.return_value = guild

    async def session(*_):
        return {"user": {"id": user}} if user else None

    app = FastAPI()
    arena.install(app, client, management, session, lambda _: origin_ok)
    return config, TestClient(app)


def test_web_move_uses_the_real_combat_rules():
    config, web = setup()
    reply = web.post("/api/arena/123456", json={"action": "pulse"})
    assert reply.status_code == 200 and "HP" in reply.json()["message"]
    assert config["active_raid"]["boss_hp"] < 500
    again = web.post("/api/arena/123456", json={"action": "pulse"})
    assert "already" in again.json()["message"]


def test_sign_in_origin_and_move_are_checked():
    assert setup(user=None)[1].post("/api/arena/123456", json={"action": "pulse"}).status_code == 401
    assert setup(origin_ok=False)[1].post("/api/arena/123456", json={"action": "pulse"}).status_code == 403
    assert setup()[1].post("/api/arena/123456", json={"action": "nuke"}).status_code == 400


def test_spectators_see_no_ids_and_no_hotbar():
    _, web = setup(user=None)
    state = web.get("/api/arena/123456").json()
    assert state["you"] is None and state["party"][0]["name"] == "u5" and "players" not in state


def test_phases_follow_boss_health():
    assert [raid_battle.phase({"boss_hp": hp, "boss_max_hp": 90}) for hp in (90, 50, 10)] == [1, 2, 3]
