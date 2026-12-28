"""Website switches, one per feature. To add a feature, add one row here."""
from __future__ import annotations

from discord import app_commands

# key: (module, command it publishes or None, label, help, on by default)
FEATURES = {
    "raid_channels": ("games", None, "Raid channels", "Each raid gets its own channel that closes afterwards. Needs Manage Channels.", True),
    "raid_finder": ("games", "raid-finder", "Raid Finder", "Party posts, boss schedule and raid pings.", True),
    "roadmap": ("community", "roadmap", "Roadmap Board", "Members suggest and vote on ideas.", False),
    "intros": ("community", "intro", "Intro Cards", "Member introduction cards.", False),
    "wrapped": ("community", "wrapped", "Server Wrapped", "Monthly and yearly recaps.", False),
    "message_counting": ("community", None, "Message counting", "Counts messages per channel for Wrapped. Never stores text.", False),
    "chat_levels": ("community", "level", "Chat levels", "XP for chatting, role rewards and a level card.", False),
    "calendar": ("server_management", "calendar", "Calendar RSVP", "RSVP buttons and reminders for events.", False),
    "custom": ("server_management", "custom", "Custom Commands", "Your own text replies.", False),
    "forms": ("server_management", "form", "Forms", "Applications, reports and signups.", False),
    "lockdown": ("server_management", "lockdown", "Lockdown", "Lock several channels at once.", False),
}


def on(config: dict, key: str) -> bool:
    return bool(config.get("features", {}).get(key, FEATURES[key][4]))


def command_on(config: dict, command_name: str) -> bool:
    """Commands with no switch of their own follow their module only."""
    return all(on(config, key) for key, row in FEATURES.items() if row[1] == command_name)


def check(config: dict, interaction) -> None:
    command = interaction.command
    if command is None:
        return
    root = getattr(command, "root_parent", None) or command
    if not command_on(config, root.name):
        raise app_commands.CheckFailure("This feature is switched off. A server manager can enable it on the NEXUS website.")


def listing(config: dict) -> list[dict]:
    return [{"key": key, "module": row[0], "label": row[2], "help": row[3], "on": on(config, key),
             "module_on": bool(config.get("enabled_modules", {}).get(row[0], False))} for key, row in FEATURES.items()]
