import asyncio
import contextvars
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bot import action_log


def _setup(already_logged=False):
    listeners = {}
    client = SimpleNamespace(user=SimpleNamespace(id=1), add_listener=lambda fn, name: listeners.__setitem__(name, fn))
    flag = contextvars.ContextVar("flag", default=already_logged)
    management = SimpleNamespace(send_mod_log=AsyncMock(), logged_this_task=flag)
    action_log.install(client, management)
    return listeners, management


def _interaction():
    return SimpleNamespace(namespace=[("token", "s3cret"), ("name", "@everyone")], guild=SimpleNamespace(id=5),
                           user=SimpleNamespace(mention="<@9>"), channel=SimpleNamespace(mention="<#2>"))


def test_commands_are_logged_without_secrets_or_pings():
    listeners, management = _setup()
    asyncio.run(listeners["on_app_command_completion"](_interaction(), SimpleNamespace(qualified_name="builder redeem")))
    text = management.send_mod_log.await_args.args[2]
    assert "/builder redeem" in text and "s3cret" not in text and "@everyone" not in text


def test_no_duplicate_and_owner_commands_stay_private():
    for already, name in ((True, "moderation ban"), (False, "owner")):
        listeners, management = _setup(already)
        asyncio.run(listeners["on_app_command_completion"](_interaction(), SimpleNamespace(qualified_name=name)))
        management.send_mod_log.assert_not_awaited()


def test_only_the_bots_own_server_changes_are_recorded():
    listeners, management = _setup()
    entry = SimpleNamespace(user_id=2, guild=SimpleNamespace(id=5), reason=None, target=SimpleNamespace(name="x"),
                            action=SimpleNamespace(name="channel_create"))
    asyncio.run(listeners["on_audit_log_entry_create"](entry))
    management.send_mod_log.assert_not_awaited()
    entry.user_id = 1
    asyncio.run(listeners["on_audit_log_entry_create"](entry))
    assert "channel create" in management.send_mod_log.await_args.args[2]
