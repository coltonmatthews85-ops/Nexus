import asyncio
from unittest.mock import AsyncMock, MagicMock

from bot import roadmap


def setup():
    config = {"enabled_modules": {"community": True}}
    management = MagicMock()
    management.gcfg.return_value = config
    management.save_config.return_value = None
    group = roadmap.install(MagicMock(), management, "https://x")

    def run(name, *args, uid=1, staff=False):
        it = MagicMock()
        it.user.id = uid
        it.user.guild_permissions.manage_guild = staff
        it.response.send_message = AsyncMock()
        it.response.defer = AsyncMock()
        it.followup.send = AsyncMock()
        asyncio.run(group.get_command(name).callback(it, *args))

    return config, run


def test_suggest_vote_and_public_view_hides_members():
    config, run = setup()
    run("suggest", "Dark mode", "please", uid=123456)
    item = config["roadmap"][0]["id"]
    run("vote", item, uid=2)
    public = roadmap.public_items(config)
    assert public[0]["votes"] == 2 and "123456" not in str(public)
    run("vote", item, uid=2)
    assert roadmap.public_items(config)[0]["votes"] == 1


def test_only_staff_move_or_remove():
    config, run = setup()
    run("suggest", "Idea one", "")
    item = config["roadmap"][0]["id"]
    run("status", item, "Done")
    run("remove", item)
    assert config["roadmap"][0]["status"] == "Suggested"
    run("status", item, "Planned", staff=True)
    assert config["roadmap"][0]["status"] == "Planned"


def test_disabled_duplicate_and_limit():
    config, run = setup()
    for title in ("Aaa", "aaa", "Bbb", "Ccc", "Ddd"):
        run("suggest", title, "")
    assert [i["title"] for i in config["roadmap"]] == ["Aaa", "Bbb", "Ccc"]
    config["enabled_modules"]["community"] = False
    run("suggest", "Eee", "", uid=9)
    assert len(config["roadmap"]) == 3
