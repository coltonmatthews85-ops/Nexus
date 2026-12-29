"""Web endpoints for the Technique Forge."""
from __future__ import annotations

import asyncio
import hashlib
import json

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from . import forge, move_history, nxl
from .forge_script import VOWS, ScriptError

MAX_LIBRARY_BYTES = 900_000


def revision(record) -> str:
    if record is None:
        return ""
    return hashlib.sha256(json.dumps(record, sort_keys=True, default=str).encode()).hexdigest()[:16]


def install(app, client, management, session, same_origin, can_build, is_admin):
    def fail(text, status=400):
        return JSONResponse({"detail": text}, status_code=status)

    async def context(guild_id, request, response):
        data = await session(request, response)
        if not data:
            return fail("Sign in with Discord first.", 401)
        guild = client.get_guild(int(guild_id)) if guild_id.isdecimal() and len(guild_id) <= 25 else None
        if guild is None or not await can_build(data, guild_id):
            return fail("You need a raid role that can edit techniques in that server.", 403)
        return data, management.gcfg(guild.id)

    def view(config, admin):
        library = config.get("custom_techniques", {})
        return {"admin": admin, "limit": config.get("forge_limit", forge.DEFAULT_LIMIT),
                "vows": {k: {"bonus": round(v[0] * 100), "cost": v[1]} for k, v in VOWS.items()},
                "techniques": {name: {"revision": revision(t), "script": forge.script_of(t),
                                      "blocks": (t.get("kit") or {}).get("blocks"),
                                      "statement": t.get("statement", "")}
                               for name, t in library.items() if isinstance(t, dict)}}

    async def persist():
        future = management.save_config(management.config)
        if future is not None:
            await asyncio.wrap_future(future)

    @app.get("/api/forge/{guild_id}", include_in_schema=False)
    async def read(guild_id: str, request: Request, response: Response):
        found = await context(guild_id, request, response)
        if not isinstance(found, tuple):
            return found
        return view(found[1], await is_admin(found[0], guild_id))

    @app.post("/api/forge/{guild_id}", include_in_schema=False)
    async def change(guild_id: str, request: Request, response: Response):
        if not same_origin(request):
            return fail("Request blocked.", 403)
        found = await context(guild_id, request, response)
        if not isinstance(found, tuple):
            return found
        data, config = found
        try:
            body = await request.json()
            action = body["action"]
            if action == "limit":
                if not await is_admin(data, guild_id):
                    return fail("Only an Administrator can change the power limit.", 403)
                value = int(body["limit"])
                if not 0 <= value <= forge.NO_LIMIT:
                    return fail("Use 0 for no limit, or a positive number.")
                config["forge_limit"] = value
                await persist()
                return view(config, True)
            if action == "nxl_check":
                return nxl.parse(str(body["script"]))
            script = str(body["script"])
            limit = forge.limit_of(config)
            if action == "check":
                return forge.inspect(script)
            if action == "test":
                return forge.test_fight(script, int(body.get("turns", 6)), limit)
            if action != "save":
                return fail("Unknown action.")
            name = " ".join(str(body["name"]).split())
            statement = " ".join(str(body.get("statement") or "").split())[:120]
            blocks = body.get("blocks")
            forge.test_fight(script, 3, limit)  # refuse anything that cannot run
            library = config.setdefault("custom_techniques", {})
            old = library.get(name)
            if not name or len(name) > 50 or name.startswith("__"):
                return fail("Give the technique a name of up to 50 characters.")
            if old is None and len(library) >= 500:
                return fail("This server's technique library is full.")
            if revision(old) != str(body.get("revision") or ""):
                return fail("Someone else saved a technique with this name since you opened it. "
                            "Copy your work, reload and try again.", 409)
            record = {**(old or {"rarity": "Forged", "weight": 15, "damage": 30}), "statement": statement,
                      "kit": {"script": script}}
            if isinstance(blocks, dict) and len(json.dumps(blocks)) <= 20_000:
                record["kit"]["blocks"] = blocks
            if len(json.dumps({**library, name: record})) > MAX_LIBRARY_BYTES:
                return fail("This server's technique library is out of space.")
            move_history.record(config)
            library[name] = record
            move_history.record(config, data["user"]["id"])
            await persist()
            return view(config, await is_admin(data, guild_id))
        except ScriptError as problem:
            return fail(str(problem))
        except (KeyError, TypeError, ValueError, OverflowError):
            return fail("That request was not understood.")
