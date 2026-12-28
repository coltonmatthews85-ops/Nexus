import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from bot import community_hub, features, main


@pytest.fixture(autouse=True)
def real_defaults(monkeypatch, all_features_on):
    monkeypatch.undo()


def test_new_features_start_off_and_raid_finder_stays_on():
    assert features.on({}, "raid_finder") and not features.on({}, "forms")
    assert features.command_on({}, "mod") and not features.command_on({}, "lockdown")
    with pytest.raises(app_commands.CheckFailure):
        features.check({}, MagicMock(command=type("C", (), {"name": "form", "root_parent": None})()))


def test_only_switched_on_commands_are_published(monkeypatch):
    m = main.management
    saved = m.config
    monkeypatch.setattr(m, "config", {"guilds": {}})
    monkeypatch.setattr(m.bot.tree, "sync", AsyncMock(return_value=[]))
    cfg = m.gcfg(5)
    cfg["enabled_modules"] = {"server_management": True, "community": True}
    cfg["features"] = {"forms": True}
    asyncio.run(m.sync_guild_module_commands(MagicMock(id=5)))
    names = {c.name for c in m.bot.tree.get_commands(guild=discord.Object(5))}
    assert "form" in names and not names & {"lockdown", "custom", "calendar", "roadmap", "intro", "wrapped"}
    m.bot.tree.clear_commands(guild=discord.Object(5))
    assert saved is not None


def test_switched_off_feature_hides_public_content():
    config = {"enabled_modules": {"server_management": True, "community": True},
              "scheduled_events": [{"title": "T", "timestamp": 5}], "intro_cards": {"1": {"name": "S", "answers": [], "public": True}}}
    view = community_hub.public_hub(config)
    assert view["upcoming"] == [] and view["intros"] == []
    config["features"] = {"calendar": True, "intros": True}
    view = community_hub.public_hub(config)
    assert view["upcoming"] and view["intros"]
