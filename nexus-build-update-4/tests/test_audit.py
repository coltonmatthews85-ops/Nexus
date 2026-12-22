"""Regression tests from the audit. See AUDIT-REPORT.md."""
import asyncio, copy, json, os
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest
from fastapi.testclient import TestClient

from bot import main, raid_competitions

m = main.management
GA, GB = 111111111111111111, 222222222222222222

@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "CONFIG_FILE", str(tmp_path / "config.json"))
    monkeypatch.setattr(m, "FIREBASE_URL", "")
    saved = copy.deepcopy(m.config)
    m.config.clear(); m.config.update({"guilds": {}, "templates": {}})
    yield
    m.config.clear(); m.config.update(saved)

def games_on(gid=GA):
    cfg = m.gcfg(gid); cfg["enabled_modules"]["games"] = True
    return cfg

def interaction(uid=5, gid=GA):
    it = MagicMock()
    it.guild.id = gid; it.guild.name = "Test"; it.guild.owner_id = 1; it.channel_id = 9
    member = MagicMock(spec=discord.Member)
    member.id = uid; member.roles = []; member.mention = f"<@{uid}>"
    member.guild_permissions.administrator = False
    it.user = member
    it.guild.get_member.return_value = None
    for name in ("response.send_message", "response.defer", "followup.send", "edit_original_response"):
        target = it
        *path, leaf = name.split(".")
        for part in path: target = getattr(target, part)
        setattr(target, leaf, AsyncMock())
    it.channel.send = AsyncMock(return_value=MagicMock(id=1234, jump_url="x"))
    return it

def command(path):
    return main.hub.index[path].callback

def public(guild_known=True):
    guild = MagicMock(id=GA); guild.name = "Test"
    return patch.object(main.client, "get_guild", return_value=guild if guild_known else None)

# ---------- persistence ----------
def test_raid_libraries_survive_restart():
    cfg = games_on()
    cfg["custom_bosses"] = [{"name": "Boss"}]; cfg["custom_techniques"] = {"Slash": {"damage": 9}}
    m.save_config(m.config)
    with patch.object(m, "_cloud_load", return_value=None):
        reloaded = m.load_config()["guilds"][str(GA)]
    assert reloaded.get("custom_bosses") and reloaded.get("custom_techniques")

def test_finder_posts_survive_restart():
    games_on()["raid_finder_posts"] = [{"id": "abc"}]
    m.save_config(m.config)
    with patch.object(m, "_cloud_load", return_value=None):
        assert m.load_config()["guilds"][str(GA)]["raid_finder_posts"] == [{"id": "abc"}]

def victory(*names, at=1_800_000_000, damage=None):
    return {"id": "r", "result": "victory", "ended_at": at, "duration_seconds": 60, "boss_name": "B",
            "players": [{"name": n, "damage": (damage or {}).get(n, 10)} for n in names]}

def all_keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k; yield from all_keys(v)
    elif isinstance(value, list):
        for v in value: yield from all_keys(v)

def test_cloud_payload_keys_are_firebase_safe_and_reversible(monkeypatch):
    data = {"guilds": {"1": {"custom_techniques": {"Mr. Bite/2": {"damage": 1}}}}}
    raid_competitions.record_victory(data["guilds"]["1"], victory("mr.smith", "a~b"))
    sent = []
    monkeypatch.setattr(m, "FIREBASE_URL", "https://example.invalid")
    monkeypatch.setattr(m, "_firebase_authorization_header", lambda: "x")
    monkeypatch.setattr(m, "_CLOUD_COMMITTED_SNAPSHOT", None)
    class Reply:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def read(self): return sent[-1]
    def urlopen(request, timeout):
        if request.data: sent.append(request.data)
        return Reply()
    monkeypatch.setattr(m.urllib.request, "urlopen", urlopen)
    m._cloud_push(data)
    assert not [k for k in all_keys(json.loads(sent[0])) if set(k) & set(".$#[]/")]
    assert m._cloud_load() == data

def test_verification_and_auto_roles_refuse_staff_permissions():
    role = MagicMock(); role.permissions = discord.Permissions(manage_guild=True)
    assert m._is_privileged_role(role)
    role.permissions = discord.Permissions(send_messages=True)
    assert not m._is_privileged_role(role)

def test_ranking_order_survives_key_reordering():
    cfg = {}; raid_competitions.record_victory(cfg, victory("aaa", "zzz", damage={"aaa": 1, "zzz": 500}))
    reloaded = json.loads(json.dumps(cfg, sort_keys=True))
    assert raid_competitions.public_competitions(reloaded)["season"]["rankings"][0]["name"] == "zzz"

# ---------- Discord commands ----------
def test_raid_finder_is_published_with_games():
    assert "raid-finder" in [c.name for c in main.hub.templates_for("games")]

def test_post_survives_concurrent_list():
    games_on(); it = interaction()
    async def send(**_):
        await command("raid-finder:list")(interaction(uid=6))
        return MagicMock(id=1, jump_url="x")
    it.channel.send = send
    asyncio.run(command("raid-finder:post")(it, "Boss", "Tonight", 5, "Any"))
    assert len(m.gcfg(GA)["raid_finder_posts"]) == 1

def listing():
    import time
    return {"id": "abcdefgh12", "leader_id": "1", "players": ["1"], "max_players": 5,
            "created_at": time.time(), "status": "open"}

def test_join_refused_when_games_disabled():
    m.gcfg(GA)["raid_finder_posts"] = [listing()]
    asyncio.run(command("raid-finder:join")(interaction(), "abcdefgh12"))
    assert m.gcfg(GA)["raid_finder_posts"][0]["players"] == ["1"]

def test_listing_from_other_server_cannot_be_joined():
    games_on(GA)["raid_finder_posts"] = [listing()]; games_on(GB)
    asyncio.run(command("raid-finder:join")(interaction(gid=GB), "abcdefgh12"))
    assert m.gcfg(GA)["raid_finder_posts"][0]["players"] == ["1"]

def active_raid(hp=1000):
    import time
    return {"status": "active", "boss_name": "B", "boss_hp": hp, "boss_max_hp": hp, "round": 1,
            "created_at": time.time(), "players": {"5": {"hp": 100, "max_hp": 100, "damage": 0, "acted_round": -1}}}

def test_attack_refused_when_games_disabled():
    m.gcfg(GA)["active_raid"] = active_raid()
    with patch.object(m, "send_module_message", AsyncMock()):
        asyncio.run(command("raid:attack")(interaction(), None))
    assert m.gcfg(GA)["active_raid"]["boss_hp"] == 1000

def test_final_blow_rewards_once():
    cfg = games_on(); cfg["active_raid"] = active_raid(hp=1)
    async def both():
        gate = asyncio.Event()
        async def slow(**_): await gate.wait()
        calls = []
        for _ in range(2):
            it = interaction(); it.response.defer = slow
            calls.append(asyncio.create_task(command("raid:attack")(it, None)))
        await asyncio.sleep(0); gate.set(); await asyncio.gather(*calls)
    with patch.object(m, "send_module_message", AsyncMock()):
        asyncio.run(both())
    assert cfg["raid_player_stats"]["5"]["raids_won"] == 1

# ---------- web API ----------
api = TestClient(main.app)

def test_report_is_scoped_to_its_server():
    m.gcfg(GA)["raid_battle_reports"] = [{"id": "secret", "guild_id": str(GA)}]
    assert api.get(f"/api/public/raid-reports/{GA}/secret").status_code == 200
    assert api.get(f"/api/public/raid-reports/{GB}/secret").status_code == 404

def test_unknown_server_report_does_not_write_config():
    api.get("/api/public/raid-reports/999999999999999999/x")
    assert "999999999999999999" not in m.config["guilds"]

def test_public_finder_has_no_user_ids():
    games_on()["raid_finder_posts"] = [listing() | {"leader_id": "123456789012345678", "players": ["123456789012345678"]}]
    with public():
        response = api.get(f"/api/public/raid-finder/{GA}")
    assert response.status_code == 200 and "123456789012345678" not in response.text

def test_dashboard_requires_sign_in():
    assert api.get(f"/api/dashboard/guilds/{GA}/config").status_code == 401
    assert api.patch(f"/api/dashboard/guilds/{GA}/config", json={}).status_code == 401

def test_builder_cannot_delete_or_reward():
    old = [{"name": "A", "coin_reward": 5}]
    assert main._protect_builder_write("custom_bosses", old, [])[0]
    assert main._protect_builder_write("custom_bosses", old, [{"name": "A", "coin_reward": 9}])[0]
    assert main._protect_builder_write("custom_techniques", {"x": {}}, {})[0]

def test_internal_api_rejects_remote_without_secret(monkeypatch):
    monkeypatch.delenv("SERVER_MANAGEMENT_API_SECRET", raising=False)
    assert not asyncio.run(m._api_authorized(MagicMock(remote="8.8.8.8", headers={})))

@pytest.mark.parametrize("path", [
    "/", "/games", "/raids", "/echo", "/archives", "/server-management",
    "/raid-report", "/raid-finder", "/build-simulator", "/raid-competitions"])
def test_backend_serves_page(path):
    assert api.get(path).status_code == 200

def test_auto_role_rejects_administrator_role():
    role = MagicMock(id=7, managed=False, position=1)
    role.is_default.return_value = False; role.is_assignable.return_value = True
    role.permissions = discord.Permissions(administrator=True)
    guild = MagicMock(); guild.get_role.return_value = role; guild.me.top_role.position = 10
    request = MagicMock(); request.json = AsyncMock(return_value={"auto_role_ids": ["7"]})
    async def run():
        with patch.object(m, "_api_guild", AsyncMock(return_value=(guild, m.gcfg(GA)))):
            try: await m.api_update_roles_settings(request)
            except Exception: pass
    asyncio.run(run())
    assert 7 not in m.gcfg(GA).get("auto_role_ids", [])

def test_victory_report_records_key_moments():
    cfg = games_on(); cfg["active_raid"] = active_raid(hp=1)
    with patch.object(m, "send_module_message", AsyncMock()):
        asyncio.run(command("raid:attack")(interaction(), None))
    moments = cfg["raid_battle_reports"][0]["moments"]
    assert any("final blow" in x for x in moments) and any("Biggest hit" in x for x in moments)
