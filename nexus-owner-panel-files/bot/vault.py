"""Your technique vault: save from one server, add to another, and borrow moves."""
from __future__ import annotations

import asyncio
import copy

from fastapi import Request, Response
from fastapi.responses import JSONResponse

from . import move_history

MAX_SAVED, MAX_MOVES = 50, 5


def borrow_move(source: dict, index: int, target: dict, new_name: str, origin: str) -> dict:
    """Return target plus a renamed copy of one move. The first move is its signature and is never replaced."""
    moves, rules = source.get("rules") or [], list(target.get("rules") or [])
    if not 0 <= index < len(moves):
        raise ValueError("Pick a move that exists.")
    if not rules:
        raise ValueError("Give that technique its own signature move in the Forge first.")
    if len(rules) >= MAX_MOVES:
        raise ValueError("That technique already has five moves.")
    name = " ".join(new_name.split())[:60]
    if not name:
        raise ValueError("Name the move.")
    rules.append({**copy.deepcopy(moves[index]), "say": name, "from": origin[:50]})
    return {**target, "rules": rules}


def install(app, client, management, session, same_origin, can_manage):
    def fail(text, status=400):
        return JSONResponse({"detail": text}, status_code=status)

    async def context(guild_id: str, request, response):
        """Signed in, and a manager of this server. Returns (user_id, config) or an error."""
        data = await session(request, response)
        if not data:
            return fail("Sign in with Discord first.", 401)
        guild = client.get_guild(int(guild_id)) if guild_id.isdecimal() and len(guild_id) <= 25 else None
        if guild is None or not await can_manage(data, guild_id):
            return fail("You need to manage that server.", 403)
        return str(data["user"]["id"]), management.gcfg(guild.id)

    def view(user_id, config):
        def summary(library):
            return [{"name": n, "moves": [str(r.get("say") or r.get("then", "move")) for r in t.get("rules") or []]}
                    for n, t in library.items()]
        return {"vault": summary(management.config.get("vault", {}).get(user_id, {})),
                "server": summary(config.get("custom_techniques", {}))}

    @app.get("/api/vault/{guild_id}", include_in_schema=False)
    async def read(guild_id: str, request: Request, response: Response):
        found = await context(guild_id, request, response)
        return view(*found) if isinstance(found, tuple) else found

    @app.post("/api/vault/{guild_id}", include_in_schema=False)
    async def change(guild_id: str, request: Request, response: Response):
        if not same_origin(request):
            return fail("Request blocked.", 403)
        found = await context(guild_id, request, response)
        if not isinstance(found, tuple):
            return found
        user_id, config = found
        mine = management.config.setdefault("vault", {}).setdefault(user_id, {})
        library = config.setdefault("custom_techniques", {})
        move_history.record(config)
        try:
            body = await request.json()
            action, name = body["action"], str(body["name"])
            if action == "save":
                if name not in mine and len(mine) >= MAX_SAVED:
                    return fail("Your vault is full (50).")
                mine[name] = copy.deepcopy(library[name])
            elif action == "add":
                if name in library:
                    return fail("This server already has a technique with that name.", 409)
                library[name] = copy.deepcopy(mine[name])
            elif action == "remove":
                mine.pop(name, None)
            elif action == "borrow":
                source = mine[name] if name in mine else library[name]
                target = str(body["target"])
                library[target] = borrow_move(source, int(body["move"]), library[target], str(body["rename"]), name)
            else:
                return fail("Unknown action.")
        except ValueError as problem:
            return fail(str(problem))
        except (KeyError, TypeError):
            return fail("That technique was not found.", 404)
        move_history.record(config, user_id)
        future = management.save_config(management.config)
        if future is not None:
            await asyncio.wrap_future(future)
        return view(user_id, config)
