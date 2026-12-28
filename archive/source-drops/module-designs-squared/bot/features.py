"""Per-feature switches were removed. A module's features are on whenever the module is on."""
from __future__ import annotations


def on(config: dict, key: str) -> bool:
    return True


def command_on(config: dict, command_name: str) -> bool:
    return True


def check(config: dict, interaction) -> None:
    return None
