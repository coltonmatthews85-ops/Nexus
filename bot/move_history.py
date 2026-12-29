"""Move Set versions, owner disable/archive state, and the owner identity check. No Discord imports."""
from __future__ import annotations

import copy
import hashlib
import json
import time

MAX_VERSIONS = 5


OWNER_USER_ID = "1457242725400444988"


def is_owner(uid) -> bool:
    return str(uid) == OWNER_USER_ID


def revision(definition) -> str:
    if definition is None:
        return ""
    return hashlib.sha256(json.dumps(definition, sort_keys=True, default=str).encode()).hexdigest()[:16]


def record(config: dict, by: str = "") -> None:
    """Keep a copy of every definition that differs from its newest saved version.
    Call before and after anything that writes custom_techniques."""
    history = config.setdefault("moveset_history", {})
    for name, definition in (config.get("custom_techniques") or {}).items():
        versions = history.setdefault(name, [])
        if versions and revision(versions[-1]["definition"]) == revision(definition):
            continue
        number = versions[-1]["version"] + 1 if versions else 1
        versions.append({"version": number, "at": int(time.time()), "by": str(by),
                         "definition": copy.deepcopy(definition)})
        del versions[:-MAX_VERSIONS]


def current_status(config: dict, name: str) -> str:
    state = (config.get("moveset_states") or {}).get(name)
    return state["status"] if state else "active"


def available(config: dict) -> dict:
    """The library players can use: everything the bot owner hasn't disabled or archived."""
    states = config.get("moveset_states") or {}
    return {k: v for k, v in (config.get("custom_techniques") or {}).items() if k not in states}
