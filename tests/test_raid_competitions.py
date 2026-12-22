from bot.raid_competitions import period_keys, public_competitions, record_victory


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
    public = public_competitions(config)
    assert public["season"]["id"] == "2026-Q1"
    assert public["season"]["rankings"][0]["name"] == "Aster"
    assert public["season"]["rankings"][0]["points"] == 350
    assert public["weekly_gauntlet"]["records"][0]["duration_seconds"] == 95
    assert "discord_id" not in str(public)


def test_defeats_do_not_change_competition_records():
    config = {}
    record_victory(config, {"result": "defeat", "ended_at": 1767225600, "players": []})
    assert public_competitions(config)["season"]["id"] == ""


def test_season_rollover_archives_previous_top_ten():
    config = {}
    record_victory(config, {"result": "victory", "ended_at": 1767225600, "duration_seconds": 60,
                            "players": [{"name": "Aster", "damage": 250}]})
    record_victory(config, {"result": "victory", "ended_at": 1775001600, "duration_seconds": 55,
                            "players": [{"name": "Bram", "damage": 300}]})
    public = public_competitions(config)
    assert public["hall_of_fame"][0]["id"] == "2026-Q1"
    assert public["season"]["id"] == "2026-Q2"




def test_gauntlet_duration_excludes_lobby_wait():
    from bot.raid_competitions import raid_elapsed_seconds

    raid = {"created_at": 100, "started_at": 500}
    assert raid_elapsed_seconds(raid, 575) == 75


def test_legacy_raid_duration_falls_back_to_creation_time():
    from bot.raid_competitions import raid_elapsed_seconds

    assert raid_elapsed_seconds({"created_at": 100}, 160) == 60
