"""Web fight screen. Turns go through the same resolver as the Discord hotbar, so rules cannot differ."""
from __future__ import annotations

import time
from types import SimpleNamespace

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from .move_history import available
from .movesets import usable
from .raid_battle import MOVES, kit, phase


class _Reply:
    """Stands in for a Discord interaction response and keeps the text for the browser."""

    def __init__(self):
        self.text = ""

    async def send_message(self, content="", **_):
        self.text = content

    async def defer(self, **_):
        pass


def clean(line: str) -> str:
    return line.replace("**", "").replace("\\", "")


def install(app, client, management, session, same_origin):
    def fail(text, status):
        return JSONResponse({"detail": text}, status_code=status)

    def server(guild_id: str):
        guild = client.get_guild(int(guild_id)) if guild_id.isdecimal() and len(guild_id) <= 25 else None
        if guild is None:
            return None, None
        config = management.gcfg(guild.id)
        return (guild, config) if config.get("enabled_modules", {}).get("games", False) else (None, None)

    async def member_of(guild, request, response):
        data = await session(request, response)
        return guild.get_member(int(data["user"]["id"])) if data else None

    @app.get("/api/arena/{guild_id}", include_in_schema=False)
    async def arena_state(guild_id: str, request: Request, response: Response):
        guild, config = server(guild_id)
        if guild is None:
            return fail("No arena for this server.", 404)
        raid = config.get("active_raid")
        member = await member_of(guild, request, response)
        if not isinstance(raid, dict) or raid.get("status") not in {"lobby", "active"} or time.time() > raid.get("expires_at", 9e12):
            reports = config.get("raid_battle_reports") or [{}]
            return {"status": "none", "report_id": reports[0].get("id")}
        party, you = [], None
        for uid, row in raid.get("players", {}).items():
            found = guild.get_member(int(uid))
            name = found.display_name[:40] if found else "Fighter"
            party.append({"name": name, "hp": row["hp"], "max": row.get("max_hp", 100), "damage": row.get("damage", 0),
                          "acted": row.get("acted_round") == raid.get("round"), "you": bool(member and str(member.id) == uid)})
            if member and str(member.id) == uid:
                unlocked = usable(config.get("raid_player_stats", {}).get(uid, {}), dict(row))
                library = available(config)
                you = {"kit": dict(kit(row)), "surge_ready": row.get("surge_ready", 0),
                       "techniques": [n for n in unlocked if n in library][:25]}
        return {"status": raid["status"], "boss": raid.get("boss_name", "Boss"), "hp": raid.get("boss_hp", 0),
                "max_hp": raid.get("boss_max_hp", 1), "round": raid.get("round", 0), "phase": phase(raid),
                "party": party, "you": you, "signed_in": member is not None,
                "log": [clean(x) for x in raid.get("log", [])[-8:]],
                "moves": [{"key": k, "label": v[0], "icon": v[1]} for k, v in MOVES.items()]}

    @app.post("/api/arena/{guild_id}", include_in_schema=False)
    async def arena_turn(guild_id: str, request: Request, response: Response):
        if not same_origin(request):
            return fail("Request blocked.", 403)
        guild, config = server(guild_id)
        if guild is None:
            return fail("No arena for this server.", 404)
        member = await member_of(guild, request, response)
        if member is None:
            return fail("Sign in with Discord to fight.", 401)
        try:
            body = await request.json()
            action, technique = body["action"], body.get("technique")
            assert action in MOVES and (technique is None or isinstance(technique, str))
        except Exception:
            return fail("Unknown move.", 400)
        raid = config.get("active_raid") or {}
        channel = guild.get_channel(int(raid.get("channel_id") or 0))
        if channel is None or not channel.permissions_for(member).view_channel:
            return fail("You can't access this raid.", 403)
        reply = _Reply()

        async def edit(content="", **_):
            reply.text = content

        fake = SimpleNamespace(guild=guild, user=member, channel=channel, channel_id=channel.id,
                               response=reply, edit_original_response=edit)
        await management.raid_turn(fake, action, technique)
        return {"message": clean(reply.text or "")}
