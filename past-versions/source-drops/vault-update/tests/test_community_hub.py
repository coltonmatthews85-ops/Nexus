import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

from bot import community_hub as hub


def test_rsvp_capacity_and_leave():
    event = {"capacity": 1}
    assert hub.toggle_rsvp(event, "1") == "You're going."
    assert hub.toggle_rsvp(event, "2") == "That event is full."
    hub.toggle_rsvp(event, "1")
    assert event["rsvps"] == []


def test_public_view_hides_ids_and_private_cards():
    config = {"enabled_modules": {"server_management": True, "community": True},
              "scheduled_events": [{"title": "T", "timestamp": 5, "rsvps": ["123456"], "host_id": 987654}],
              "intro_cards": {"555555": {"name": "Shown", "answers": [], "public": True},
                              "666666": {"name": "Hidden", "answers": [], "public": False}}}
    text = str(hub.public_hub(config))
    assert "Shown" in text and "Hidden" not in text
    assert not any(secret in text for secret in ("123456", "987654", "555555"))


def test_reminder_is_sent_once():
    config = {"enabled_modules": {"server_management": True},
              "scheduled_events": [{"title": "T", "timestamp": time.time() + 600, "rsvps": ["1"], "channel_id": 2}]}
    channel = MagicMock(send=AsyncMock())
    client = MagicMock(guilds=[MagicMock(id=1, get_channel=lambda _: channel)])
    management = MagicMock()
    management.gcfg.return_value = config
    management.save_config.return_value = None
    _, send_reminders = hub.install(client, management, "https://x")
    asyncio.run(send_reminders())
    asyncio.run(send_reminders())
    assert channel.send.await_count == 1


def test_each_module_switches_on_separately():
    config = {"enabled_modules": {"community": True},
              "scheduled_events": [{"title": "T", "timestamp": 5}],
              "intro_cards": {"1": {"name": "Sam", "answers": [], "public": True}}}
    view = hub.public_hub(config)
    assert view["upcoming"] == [] and view["intros"]
    config["enabled_modules"] = {"server_management": True}
    view = hub.public_hub(config)
    assert view["upcoming"] and view["intros"] == []
