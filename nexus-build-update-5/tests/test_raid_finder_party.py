import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord

from bot import raid_finder


def setup():
    config = {"enabled_modules": {"games": True}}
    management = MagicMock()
    management.gcfg.return_value = config
    management.save_config.return_value = None
    group = raid_finder.install(MagicMock(), management)
    guild = MagicMock(id=1, owner_id=999)
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock(return_value=MagicMock(id=50, jump_url="x"))
    channel.fetch_message = AsyncMock(return_value=MagicMock(edit=AsyncMock()))
    leader = MagicMock(send=AsyncMock())
    guild.get_channel.return_value = channel
    guild.get_member.return_value = leader

    def person(uid):
        it = MagicMock(guild=guild, channel=channel, channel_id=2)
        it.user = MagicMock(spec=discord.Member, id=uid, display_name=f"u{uid}")
        done = []
        it.response.is_done = lambda: bool(done)
        it.response.defer = AsyncMock(side_effect=lambda **_: done.append(1))
        it.response.send_message = AsyncMock()
        it.followup.send = AsyncMock()
        return it

    def run(name, it, *args):
        asyncio.run(group.get_command(name).callback(it, *args))

    return config, run, person, channel, leader


def test_join_notifies_leader_then_announces_full_once():
    config, run, person, channel, leader = setup()
    run("post", person(1), "Boss", "Tonight", 3, "Any")
    post = config["raid_finder_posts"][0]
    run("join", person(2), post["id"])
    assert leader.send.await_count == 1
    run("join", person(3), post["id"])
    run("leave", person(3), post["id"])
    run("join", person(3), post["id"])
    full = [c for c in channel.send.await_args_list if c.args and "Party full" in c.args[0]]
    assert len(full) == 1 and post["players"] == ["1", "2", "3"]


def test_leader_leaving_closes_listing_and_removes_buttons():
    config, run, person, channel, _ = setup()
    run("post", person(1), "Boss", "Tonight", 3, "Any")
    run("leave", person(1), config["raid_finder_posts"][0]["id"])
    assert config["raid_finder_posts"] == []
    assert channel.fetch_message.return_value.edit.await_args.kwargs["view"] is None


def test_member_listing_limit_and_failed_post_frees_slot():
    config, run, person, channel, _ = setup()
    channel.send.side_effect = discord.HTTPException(MagicMock(status=500, reason="x"), "x")
    run("post", person(1), "Boss", "Tonight", 3, "Any")
    assert config["raid_finder_posts"] == []
    channel.send.side_effect = None
    for _ in range(3):
        run("post", person(1), "Boss", "Tonight", 3, "Any")
    assert len(config["raid_finder_posts"]) == 2
