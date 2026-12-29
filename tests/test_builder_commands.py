import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from bot.nexus_hub import Hub, _make_commands


def _interaction(user, guild):
    response = SimpleNamespace(
        is_done=lambda: False,
        send_message=AsyncMock(),
    )
    return SimpleNamespace(
        user=user,
        guild=guild,
        guild_id=guild.id,
        response=response,
        followup=SimpleNamespace(send=AsyncMock()),
    )


def test_builder_invite_is_persisted_and_redeemed_by_the_named_member():
    config = {"enabled_modules": {"games": True}}
    management = SimpleNamespace(
        config={"guilds": {"12345678901234567": config}},
        gcfg=lambda guild_id: config,
        save_config=lambda _data: None,
        _module_command_templates=[],
    )
    hub = Hub(SimpleNamespace(), management)
    commands = _make_commands(hub)
    group = commands["builder"]
    assert isinstance(group, discord.app_commands.Group)
    assert {command.name for command in group.commands} == {"invite", "redeem"}

    guild = SimpleNamespace(id=12345678901234567, owner_id=111, name="Test Guild")
    admin = MagicMock(spec=discord.Member)
    admin.id = 111
    admin.guild_permissions.administrator = True
    target = MagicMock(spec=discord.Member)
    target.id = 22222222222222222
    target.mention = "<@22222222222222222>"
    target.send = AsyncMock()

    invite = group.get_command("invite")
    interaction = _interaction(admin, guild)
    asyncio.run(invite.callback(
        interaction,
        target,
        discord.app_commands.Choice(name="Crates", value="crates"),
        2,
    ))

    target.send.assert_awaited_once()
    token = target.send.await_args.args[0].splitlines()[-1]
    sessions = config["builder_sessions"]
    assert len(sessions) == 1
    saved = next(iter(sessions.values()))
    assert saved["user"] == str(target.id)
    assert saved["workspaces"] == ["crates"]
    assert saved["active"] is False
    assert token not in str(config)

    builder = MagicMock(spec=discord.Member)
    builder.id = target.id
    redeem = group.get_command("redeem")
    redeem_interaction = _interaction(builder, guild)
    asyncio.run(redeem.callback(redeem_interaction, token))

    assert next(iter(config["builder_sessions"].values()))["active"] is True
    assert next(iter(config["builder_sessions"].values()))["token"] == ""
    redeem_interaction.response.send_message.assert_awaited_once()
    response_text = redeem_interaction.response.send_message.await_args.kwargs["content"]
    assert "Crates" in response_text
    assert "[Open your Crates Builder]" in response_text
    assert "https://nexus.nexus-bot.workers.dev/raids?guild_id=12345678901234567&workspace=loot&section=crates" in response_text


def test_builder_invite_rejects_non_admin_and_does_not_create_a_session():
    config = {"enabled_modules": {"games": True}}
    management = SimpleNamespace(
        config={"guilds": {"12345678901234567": config}},
        gcfg=lambda guild_id: config,
        save_config=lambda _data: None,
        _module_command_templates=[],
    )
    commands = _make_commands(Hub(SimpleNamespace(), management))
    group = commands["builder"]
    guild = SimpleNamespace(id=12345678901234567, owner_id=111, name="Test Guild")
    actor = MagicMock(spec=discord.Member)
    actor.id = 333
    actor.guild_permissions.administrator = False
    target = MagicMock(spec=discord.Member)
    target.id = 22222222222222222

    interaction = _interaction(actor, guild)
    asyncio.run(group.get_command("invite").callback(
        interaction,
        target,
        discord.app_commands.Choice(name="Crates", value="crates"),
        2,
    ))

    assert "builder_sessions" not in config
    interaction.response.send_message.assert_awaited_once()

def test_builder_invite_never_exposes_token_when_member_dms_are_closed():
    config = {"enabled_modules": {"games": True}}
    management = SimpleNamespace(
        config={"guilds": {"12345678901234567": config}},
        gcfg=lambda guild_id: config,
        save_config=lambda _data: None,
        _module_command_templates=[],
    )
    commands = _make_commands(Hub(SimpleNamespace(), management))
    group = commands["builder"]
    guild = SimpleNamespace(id=12345678901234567, owner_id=111, name="Test Guild")
    admin = MagicMock(spec=discord.Member)
    admin.id = 111
    admin.guild_permissions.administrator = True
    target = MagicMock(spec=discord.Member)
    target.id = 22222222222222222
    target.mention = "<@22222222222222222>"
    target.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(), "DMs closed"))

    interaction = _interaction(admin, guild)
    asyncio.run(group.get_command("invite").callback(
        interaction,
        target,
        discord.app_commands.Choice(name="Crates", value="crates"),
        2,
    ))

    assert config.get("builder_sessions", {}) == {}
    response_text = str(interaction.response.send_message.await_args)
    assert "token" not in response_text.casefold()
    assert "couldn't DM" in response_text
