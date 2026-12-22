import time

from bot.raid_finder import POST_TTL_SECONDS, _open_posts_by_leader, _posts


def test_posts_discards_expired_and_malformed_records():
    now = time.time()
    config = {
        "raid_finder_posts": [
            {"id": "fresh", "created_at": now, "status": "open"},
            {"id": "expired", "created_at": now - POST_TTL_SECONDS - 1, "status": "open"},
            {"id": "broken", "created_at": "not-a-time", "status": "open"},
            {"id": "closed", "created_at": now, "status": "closed"},
            "not-a-record",
        ]
    }

    result = _posts(config)

    assert [item["id"] for item in result] == ["fresh"]
    assert config["raid_finder_posts"] == result


def test_posts_initializes_missing_storage():
    config = {}

    assert _posts(config) == []
    assert config["raid_finder_posts"] == []


def test_member_listing_limit_counts_only_their_open_posts():
    posts = [
        {"leader_id": "42", "status": "open"},
        {"leader_id": 42, "status": "open"},
        {"leader_id": "42", "status": "closed"},
        {"leader_id": "99", "status": "open"},
    ]

    assert _open_posts_by_leader(posts, 42) == 2
    assert _open_posts_by_leader(posts, 99) == 1
