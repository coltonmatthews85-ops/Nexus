"""Move Set ownership and equipping. Definitions stay in custom_techniques; players only hold names."""
from __future__ import annotations

import asyncio
import hashlib

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from .raid_party import raid_level


def moveset_id(name: str) -> str:
    return "ms_" + hashlib.sha256(name.encode()).hexdigest()[:10]


def owned(record: dict) -> list[str]:
    """New field plus the legacy unlocked_techniques list, without duplicates."""
    return list(dict.fromkeys([*record.get("owned_movesets", []), *record.get("unlocked_techniques", [])]))


def usable(record: dict, fighter: dict | None = None) -> list[str]:
    """What a player may use. With nothing equipped, everything owned (the old behaviour).
    The first look during a fight locks the choice, so it can't be swapped mid-raid."""
    equipped = record.get("equipped_moveset")
    if fighter is not None:
        equipped = fighter.setdefault("moveset", equipped)
    mine = owned(record)
    return [equipped] if equipped in mine else mine


def equip(record: dict, library: dict, wanted: str, replacing: str) -> None:
    """replacing is the ID the player saw as equipped ('' for none); a stale value is refused."""
    names = {moveset_id(n): n for n in owned(record) if n in library}
    current = record.get("equipped_moveset")
    if (moveset_id(current) if current else "") != replacing:
        raise RuntimeError("Your equipped Move Set changed. Reload and try again.")
    if wanted not in names:
        raise ValueError("You don't own that Move Set.")
    record["equipped_moveset"] = names[wanted]


SLOT_IDS = ("1", "2")
# The active slot's values live on the record itself, so raid code reads and rewards them unchanged.
SLOT_FIELDS = ("class", "xp", "equipped_moveset", "mode")
MODES = ("never_die", "permadeath")


def slots(record: dict) -> dict:
    """Two slots. Existing progress becomes slot 1."""
    saved = record.setdefault("slots", {})
    for number in SLOT_IDS:
        saved.setdefault(number, {"name": f"Character {number}"})
    record.setdefault("active_slot", "1")
    return saved


def switch(record: dict, number: str, raid: dict | None, uid: str) -> None:
    saved = slots(record)
    if number not in saved:
        raise ValueError("That character slot doesn't exist.")
    if number == record["active_slot"]:
        return
    if raid and raid.get("status") in ("lobby", "active") and uid in raid.get("players", {}):
        raise ValueError("You can't switch characters while you're in a raid.")
    old, new = saved[record["active_slot"]], saved[number]
    for field in SLOT_FIELDS:
        if field in record:
            old[field] = record.pop(field)
        if field in new:
            record[field] = new.pop(field)
    record["active_slot"] = number


def choose_mode(record: dict, number: str, mode: str, raid: dict | None, uid: str) -> None:
    """Chosen once per character, so it can't be switched off just before a death."""
    saved = slots(record)
    if number not in saved or mode not in MODES:
        raise ValueError("Choose Never Die or Permadeath.")
    if raid and raid.get("status") in ("lobby", "active") and uid in raid.get("players", {}):
        raise ValueError("You can't choose this while you're in a raid.")
    live = record if number == record["active_slot"] else saved[number]
    if live.get("mode"):
        raise ValueError("That character's mode is already locked in.")
    live["mode"] = mode


def die(config: dict, uid: str, fighter: dict, when: int) -> str:
    """Wipe a Permadeath character. Returns its name, or '' if nothing was wiped."""
    record = config.get("raid_player_stats", {}).get(uid)
    if fighter.get("dead") or not record or record.get("mode") != "permadeath":
        return ""
    number = record.get("active_slot", "1")
    saved = slots(record)
    name = saved[number]["name"]
    lost = fighter.get("moveset") or record.get("equipped_moveset")
    config.setdefault("memorials", []).insert(0, {"user": uid, "name": name, "level": raid_level(record),
                                                  "moveset": lost or "", "died": when})
    del config["memorials"][200:]
    for field in SLOT_FIELDS:
        record.pop(field, None)
    saved[number] = {"name": f"Character {number}"}
    if lost:
        for key in ("owned_movesets", "unlocked_techniques"):
            record[key] = [n for n in record.get(key, []) if n != lost]
        for holder in (record, *saved.values()):
            if holder.get("equipped_moveset") == lost:
                del holder["equipped_moveset"]
    fighter["dead"] = True
    return name


def character(record: dict, number: str) -> dict:
    saved = slots(record)[number]
    live = record if number == record["active_slot"] else saved
    return {"id": number, "name": saved["name"], "class": live.get("class", "damage"),
            "xp": live.get("xp", 0), "level": raid_level(live), "mode": live.get("mode", ""), "active": number == record["active_slot"]}


def install(app, client, management, session, same_origin):
    def fail(text, status=400):
        return JSONResponse({"detail": text}, status_code=status)

    def member(guild, uid):
        return guild is not None and guild.get_member(int(uid)) is not None

    def view(config, uid):
        record = dict(config.get("raid_player_stats", {}).get(uid, {}))
        record["slots"] = {k: dict(v) for k, v in record.get("slots", {}).items()}
        library = config.get("custom_techniques", {})
        current = record.get("equipped_moveset")
        return {"memorials": [m for m in config.get("memorials", []) if m["user"] == uid][:10],
                "slots": [character(record, n) for n in SLOT_IDS],
                "equipped": {"id": moveset_id(current), "name": current} if current else None,
                "owned": [{"id": moveset_id(n), "name": n, "statement": library[n].get("statement", "")}
                          for n in owned(record) if n in library]}

    @app.get("/api/movesets", include_in_schema=False)
    async def servers(request: Request, response: Response):
        data = await session(request, response)
        if not data:
            return fail("Sign in with Discord first.", 401)
        uid = data["user"]["id"]
        return {"guilds": [{"id": str(g.id), "name": g.name} for g in client.guilds if member(g, uid)]}

    @app.api_route("/api/movesets/{guild_id}", methods=["GET", "POST"], include_in_schema=False)
    async def mine(guild_id: str, request: Request, response: Response):
        if request.method == "POST" and not same_origin(request):
            return fail("Request blocked.", 403)
        data = await session(request, response)
        if not data:
            return fail("Sign in with Discord first.", 401)
        uid = str(data["user"]["id"])
        guild = client.get_guild(int(guild_id)) if guild_id.isdecimal() and len(guild_id) <= 25 else None
        if not member(guild, uid):
            return fail("You're not in that server.", 403)
        config = management.gcfg(guild.id)
        if request.method == "POST":
            try:
                body = await request.json()
                record = config.setdefault("raid_player_stats", {}).setdefault(uid, {})
                # No await between the check and the write, so two requests can't interleave.
                slots(record)
                action, number = body.get("action", "equip"), str(body["slot"])
                if action == "switch":
                    switch(record, number, config.get("active_raid"), uid)
                elif action == "mode":
                    choose_mode(record, number, str(body["mode"]), config.get("active_raid"), uid)
                elif action == "rename":
                    name = " ".join(str(body["name"]).split())[:32]
                    if not name or number not in SLOT_IDS:
                        raise ValueError("Give the character a name.")
                    record["slots"][number]["name"] = name
                elif number != record["active_slot"]:
                    raise RuntimeError("You switched characters. Reload and try again.")
                else:
                    equip(record, config.get("custom_techniques", {}), str(body["id"]), str(body.get("replacing") or ""))
            except RuntimeError as problem:
                return fail(str(problem), 409)
            except (ValueError, KeyError, TypeError) as problem:
                return fail(str(problem) if isinstance(problem, ValueError) else "Bad request.")
            future = management.save_config(management.config)
            if future is not None:
                await asyncio.wrap_future(future)
        return view(config, uid)
