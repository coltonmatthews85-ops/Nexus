from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bot import vault


def setup(allowed=("111111", "222222")):
    servers = {111111: {"custom_techniques": {"Flame": {"rules": [{"then": "burn", "say": "Ignite"}]}}},
               222222: {"custom_techniques": {"Tide": {"rules": [{"then": "heal_self", "say": "Flow"}]}}}}
    management = MagicMock(config={})
    management.gcfg.side_effect = servers.__getitem__
    management.save_config.return_value = None
    client = MagicMock()
    client.get_guild.side_effect = lambda gid: MagicMock(id=gid)

    async def session(*_):
        return {"user": {"id": "9"}}

    async def can_manage(_, guild_id):
        return guild_id in allowed

    app = FastAPI()
    vault.install(app, client, management, session, lambda _: True, can_manage)
    return servers, TestClient(app)


def test_save_in_one_server_add_to_another_and_borrow():
    servers, web = setup()
    assert web.post("/api/vault/111111", json={"action": "save", "name": "Flame"}).status_code == 200
    assert web.post("/api/vault/222222", json={"action": "add", "name": "Flame"}).status_code == 200
    reply = web.post("/api/vault/222222", json={"action": "borrow", "name": "Flame", "move": 0, "target": "Tide", "rename": "Steam"})
    assert reply.status_code == 200
    assert [r["say"] for r in servers[222222]["custom_techniques"]["Tide"]["rules"]] == ["Flow", "Steam"]
    assert servers[111111]["custom_techniques"]["Flame"]["rules"][0]["say"] == "Ignite"


def test_other_peoples_servers_are_refused():
    _, web = setup(allowed=("111111",))
    assert web.get("/api/vault/222222").status_code == 403
    assert web.post("/api/vault/222222", json={"action": "save", "name": "Tide"}).status_code == 403


def test_signature_move_is_required_before_borrowing():
    with pytest.raises(ValueError):
        vault.borrow_move({"rules": [{}]}, 0, {}, "x", "y")


def test_vault_survives_a_restart(tmp_path, monkeypatch):
    from unittest.mock import patch
    from bot import server_management as m

    monkeypatch.setattr(m, "CONFIG_FILE", str(tmp_path / "c.json"))
    monkeypatch.setattr(m, "FIREBASE_URL", "")
    saved = {"guilds": {}, "templates": {}, "vault": {"9": {"Flame": {"damage": 3}}}}
    m.save_config(saved)
    with patch.object(m, "_cloud_load", return_value=None):
        assert m.load_config()["vault"] == saved["vault"]
