import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord

from bot import staff_tools


def setup(value=None):
    config = {"enabled_modules": {"server_management": True}, "lockdown_presets": {"raid": ["2"]}}
    management = MagicMock()
    management.gcfg.return_value = config
    management.save_config.return_value = None
    state = {"overwrite": discord.PermissionOverwrite(send_messages=value, add_reactions=True)}

    async def set_permissions(_, *, overwrite, reason):
        state["overwrite"] = overwrite or discord.PermissionOverwrite()

    channel = MagicMock(id=2, mention="#c", set_permissions=set_permissions, send=AsyncMock())
    channel.overwrites_for = lambda _: discord.PermissionOverwrite(**dict(state["overwrite"]))
    guild = MagicMock(id=1)
    guild.get_channel.return_value = channel
    client = MagicMock(guilds=[guild])
    groups, expire = staff_tools.install(client, management)

    def run(group, name, *args, staff=True, uid=5):
        it = MagicMock(guild=guild)
        it.user.id = uid
        it.user.guild_permissions.manage_channels = it.user.guild_permissions.manage_guild = staff
        done = []
        it.response.is_done = lambda: bool(done)
        it.response.defer = AsyncMock(side_effect=lambda **_: done.append(1))
        it.response.send_message, it.followup.send, it.response.send_modal = AsyncMock(), AsyncMock(), AsyncMock()
        asyncio.run(groups[group].get_command(name).callback(it, *args))
        return it

    return config, state, run, expire


def test_lockdown_needs_staff_and_confirmation_then_restores_on_timer():
    config, state, run, expire = setup(value=True)
    run(1, "start", "raid", 5, True, staff=False)
    run(1, "start", "raid", 5, False)
    assert state["overwrite"].send_messages is True
    run(1, "start", "raid", 5, True)
    assert state["overwrite"].send_messages is False
    asyncio.run(expire(now=9e12))
    assert state["overwrite"].send_messages is True and state["overwrite"].add_reactions is True
    assert "lockdown_active" not in config


def test_restore_keeps_a_change_staff_made_during_lockdown():
    config, state, run, _ = setup()
    run(1, "start", "raid", 5, True)
    state["overwrite"].send_messages = True
    run(1, "end")
    assert state["overwrite"].send_messages is True


def test_form_rules_and_duplicate_submissions():
    config, _, run, _ = setup()
    inbox = MagicMock(id=2)
    run(0, "create", "apply", inbox, "Why?", "Age (optional)", staff=False)
    assert "forms" not in config
    run(0, "create", "apply", inbox, "Why?", "Age (optional)")
    assert [q["required"] for q in config["forms"]["apply"]["questions"]] == [True, False]
    for _ in range(2):
        modal = run(0, "open", "apply").response.send_modal.await_args.args[0]
        it = MagicMock(guild=MagicMock(id=1))
        it.user.id = 7
        it.response.is_done.return_value = False
        it.response.defer, it.response.send_message, it.followup.send = AsyncMock(), AsyncMock(), AsyncMock()
        it.guild.get_channel.return_value = MagicMock(send=AsyncMock())
        asyncio.run(modal.on_submit(it))
    assert len(config["form_entries"]) == 1
