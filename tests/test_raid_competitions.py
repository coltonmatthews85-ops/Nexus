from bot.raid_competitions import period_keys, public_competitions, record_victory
from bot.games import resolve_unlocked_technique
from bot.public_api import PublicRateLimiter, public_battle_report, public_raid_finder_posts


def test_period_keys_use_utc_quarter_and_iso_week():
    assert period_keys(1767225600) == ("2026-Q1", "2026-W01")


def test_victory_updates_season_and_weekly_records_without_ids():
    config = {}
    report = {
        "id": "report-1", "result": "victory", "ended_at": 1767225600,
        "duration_seconds": 95, "boss_name": "Guardian",
        "players": [{"name": "Aster", "damage": 250}, {"name": "Bram", "damage": 100}],
    }
    record_victory(config, report)
    public = public_competitions(config, timestamp=1767225600)
    assert public["season"]["id"] == "2026-Q1"
    assert public["season"]["rankings"][0]["name"] == "Aster"
    assert public["season"]["rankings"][0]["points"] == 350
    assert public["weekly_gauntlet"]["records"][0]["duration_seconds"] == 95
    assert "discord_id" not in str(public)


def test_defeats_do_not_change_competition_records():
    config = {}
    record_victory(config, {"result": "defeat", "ended_at": 1767225600, "players": []})
    assert public_competitions(config, timestamp=1767225600)["season"]["id"] == "2026-Q1"


def test_season_rollover_archives_previous_top_ten():
    config = {}
    record_victory(config, {"result": "victory", "ended_at": 1767225600, "duration_seconds": 60,
                            "players": [{"name": "Aster", "damage": 250}]})
    record_victory(config, {"result": "victory", "ended_at": 1775001600, "duration_seconds": 55,
                            "players": [{"name": "Bram", "damage": 300}]})
    public = public_competitions(config, timestamp=1775001600)
    assert public["hall_of_fame"][0]["id"] == "2026-Q1"
    assert public["season"]["id"] == "2026-Q2"




def test_gauntlet_duration_excludes_lobby_wait():
    from bot.raid_competitions import raid_elapsed_seconds

    raid = {"created_at": 100, "started_at": 500}
    assert raid_elapsed_seconds(raid, 575) == 75


def test_legacy_raid_duration_falls_back_to_creation_time():
    from bot.raid_competitions import raid_elapsed_seconds

    assert raid_elapsed_seconds({"created_at": 100}, 160) == 60


def test_same_display_name_players_keep_separate_private_season_identity():
    config = {}
    record_victory(config, {
        "result": "victory", "ended_at": 1767225600, "duration_seconds": 60,
        "players": [
            {"name": "Alex", "player_id": "111111111111111111", "damage": 100},
            {"name": "Alex", "player_id": "222222222222222222", "damage": 200},
        ],
    })

    stored = config["raid_competitions"]["current_season"]["rankings"]
    public = public_competitions(config, timestamp=1767225600)

    assert len(stored) == 2
    assert len(public["season"]["rankings"]) == 2
    assert "111111111111111111" not in str(public)
    assert "222222222222222222" not in str(public)


def test_public_season_rolls_forward_without_mutating_persistent_config():
    config = {"raid_competitions": {
        "current_season": {
            "id": "2026-Q1",
            "rankings": {"legacy": {"name": "Aster", "points": 200, "wins": 2, "damage": 100}},
        },
        "hall_of_fame": [],
    }}

    public = public_competitions(config, timestamp=1775001600)

    assert public["season"]["id"] == "2026-Q2"
    assert public["season"]["rankings"] == []
    assert public["hall_of_fame"][0]["id"] == "2026-Q1"
    assert config["raid_competitions"]["current_season"]["id"] == "2026-Q1"

def test_default_attack_does_not_require_a_technique_unlock():
    assert resolve_unlocked_technique({"Flame": {"damage": 50}}, [], None) == (None, None, "default")


def test_locked_technique_cannot_be_selected():
    assert resolve_unlocked_technique({"Flame": {"damage": 50}}, [], "Flame") == ("Flame", None, "locked")


def test_unlocked_technique_is_case_insensitive():
    assert resolve_unlocked_technique({"Flame": {"damage": 50}}, ["flame"], "FLAME") == (
        "Flame", {"damage": 50}, "ok"
    )


def test_unknown_technique_is_rejected():
    assert resolve_unlocked_technique({"Flame": {"damage": 50}}, ["Flame"], "Ice") == (None, None, "missing")


def test_public_raid_finder_serializer_never_exposes_member_ids():
    now = 1_800_000_000
    result = public_raid_finder_posts([{
        "id": "post-12345678", "status": "open", "created_at": now - 60,
        "max_players": 5, "players": ["123456789012345678", "234567890123456789"],
        "leader_id": "123456789012345678", "boss_name": "Guardian",
    }], now=now)
    assert result[0]["player_count"] == 2
    assert "players" not in result[0] and "leader_id" not in result[0]
    assert "123456789012345678" not in str(result)


def test_public_raid_finder_filters_closed_expired_and_future_posts():
    now = 1_800_000_000
    result = public_raid_finder_posts([
        {"id": "open-12345678", "created_at": now - 1, "status": "open", "players": []},
        {"id": "closed-12345678", "created_at": now - 1, "status": "closed", "players": []},
        {"id": "expired-12345678", "created_at": now - 86401, "status": "open", "players": []},
        {"id": "future-12345678", "created_at": now + 600, "status": "open", "players": []},
    ], now=now)
    assert [item["id"] for item in result] == ["open-12345678"]


def test_public_report_strips_private_player_identifiers():
    result = public_battle_report({
        "id": "report", "guild_id": "guild", "private_config": {"secret": True},
        "players": [{"name": "Aster", "player_id": "123456789012345678", "damage": 99}],
    })
    assert result["players"] == [{"name": "Aster", "damage": 99}]
    assert "player_id" not in str(result)
    assert "private_config" not in result


def test_public_rate_limiter_enforces_and_resets_fixed_window():
    limiter = PublicRateLimiter(limit=2, window_seconds=60)
    assert limiter.allow("client", now=100) == (True, 0)
    assert limiter.allow("client", now=101) == (True, 0)
    allowed, retry_after = limiter.allow("client", now=102)
    assert allowed is False and retry_after == 58
    assert limiter.allow("client", now=160) == (True, 0)
