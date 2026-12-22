from bot.public_api import PublicRateLimiter, public_battle_report, public_raid_finder_posts


def test_public_raid_finder_serializer_never_exposes_member_ids():
    now = 1_800_000_000
    result = public_raid_finder_posts([{
        "id": "post-12345678",
        "status": "open",
        "created_at": now - 60,
        "max_players": 5,
        "players": ["123456789012345678", "234567890123456789"],
        "leader_id": "123456789012345678",
        "boss_name": "Guardian",
    }], now=now)

    assert result[0]["player_count"] == 2
    assert "players" not in result[0]
    assert "leader_id" not in result[0]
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
        "id": "report",
        "guild_id": "guild",
        "private_config": {"secret": True},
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
    assert allowed is False
    assert retry_after == 58
    assert limiter.allow("client", now=160) == (True, 0)
