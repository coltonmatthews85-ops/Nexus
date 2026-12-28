import asyncio
from unittest.mock import AsyncMock, MagicMock

from bot import custom_commands, wrapped


def test_recap_adds_up_month_and_year_and_hides_channels():
    config = {"enabled_modules": {"community": True},
              "activity": {wrapped.month_of(): {"11": 4, "22": 6}}}
    wrapped.tally_raid(config, {"result": "victory", "players": [{"damage": 30}]})
    data = wrapped.recap(config, wrapped.month_of()[:4])
    assert (data["raid_wins"], data["raid_damage"], data["messages"]) == (1, 30, 10)
    assert all("channels" not in r for r in wrapped.public_recaps(config))
    config["enabled_modules"] = {}
    assert wrapped.public_recaps(config) == []


def test_template_variables_are_not_code():
    values = {"user": "{server}", "server": "S", "members": 3, "channel": "#c"}
    assert custom_commands.render("{user} {server} {0.__class__}", values) == "{server} S {0.__class__}"


def test_only_staff_edit_and_role_limit_applies():
    config = {"enabled_modules": {"server_management": True}}
    management = MagicMock()
    management.gcfg.return_value = config
    management.save_config.return_value = None
    group = custom_commands.install(MagicMock(), management)

    def run(name, *args, staff=False):
        it = MagicMock()
        it.user.guild_permissions.manage_guild = staff
        it.user.roles = []
        it.user.mention, it.guild.name, it.guild.member_count = "@u", "S", 2
        it.response.send_message = AsyncMock()
        it.response.defer = AsyncMock()
        it.followup.send = AsyncMock()
        asyncio.run(group.get_command(name).callback(it, *args))
        return it.response.send_message

    run("set", "hi", "Hello {user}")
    assert not config.get("custom_commands")
    run("set", "hi", "Hello {user}", "", MagicMock(id=7), staff=True)
    assert "role" in run("run", "hi").await_args.args[0]
    assert run("run", "hi", staff=True).await_args.args[0] == "Hello @u"
