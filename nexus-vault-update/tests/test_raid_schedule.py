import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from bot import raid_schedule as rs

NOW = 1_800_000_000


def test_times_respect_zone_and_reject_past():
    start = rs.parse_start("2027-01-16", "7:30 PM", "Eastern", now=NOW)
    assert start == rs.parse_start("2027-01-17", "00:30", "UTC", now=NOW)
    with pytest.raises(ValueError):
        rs.parse_start("2020-01-01", "10:00", "UTC", now=NOW)


def test_scheduled_boss_posts_once_and_reminds_once():
    entry = {"boss": "Titan", "weekday": 0, "time": "20:00", "zone": "UTC"}
    start = rs.next_start(entry, NOW)
    post = {"starts_at": start, "players": ["1"], "channel_id": "2", "boss_name": "Titan"}
    config = {"enabled_modules": {"games": True}, "boss_schedule": [entry], "raid_finder_posts": [post]}
    management = MagicMock()
    management.gcfg.return_value = config
    management.save_config.return_value = None
    channel = MagicMock(send=AsyncMock())
    client = MagicMock(guilds=[MagicMock(id=1, get_channel=lambda _: channel)])
    publish = AsyncMock()
    for moment in (start - 3000, start - 2900, start - 600, start - 500):
        asyncio.run(rs.run_pass(client, management, publish, now=moment))
    assert publish.await_count == 1 and channel.send.await_count == 1


def test_post_needs_a_real_boss_and_time_then_join_works():
    import discord
    from datetime import date, timedelta
    from bot import raid_finder

    config = {"enabled_modules": {"games": True}, "custom_bosses": [{"name": "Titan"}], "raid_ping_role": "77"}
    management = MagicMock()
    management.gcfg.return_value = config
    management.save_config.return_value = None
    group = raid_finder.install(MagicMock(), management)
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock(return_value=MagicMock(id=50, jump_url="x"))
    channel.fetch_message = AsyncMock(return_value=MagicMock(edit=AsyncMock()))
    guild = MagicMock(id=1, owner_id=9)
    guild.get_member.return_value = MagicMock(send=AsyncMock())
    guild.get_channel.return_value = channel

    def run(name, uid, *args):
        it = MagicMock(guild=guild, channel=channel, channel_id=2)
        it.user = MagicMock(spec=discord.Member, id=uid, display_name="u")
        done = []
        it.response.is_done = lambda: bool(done)
        it.response.defer = AsyncMock(side_effect=lambda **_: done.append(1))
        it.response.send_message, it.followup.send = AsyncMock(), AsyncMock()
        asyncio.run(group.get_command(name).callback(it, *args))

    day = str(date.today() + timedelta(days=3))
    run("post", 1, "Nobody", day, "19:00", "UTC", 4, "Any")
    assert not config.get("raid_finder_posts")
    run("post", 1, "Titan", day, "19:00", "UTC", 4, "Any")
    post = config["raid_finder_posts"][0]
    assert post["starts_at"] and channel.send.await_args.args[0] == "<@&77>"
    run("join", 2, post["id"])
    assert post["players"] == ["1", "2"]
