"""Recipes combine items (crafting or fusion). craft() never awaits, so it is all-or-nothing."""
from __future__ import annotations

import asyncio

from fastapi import Request, Response
from fastapi.responses import JSONResponse

MAX = 100000


def recipe(body: dict) -> tuple[str, dict]:
    """Check a new recipe from the website."""
    def text(value):
        value = " ".join(str(value).split())[:80]
        if not value:
            raise ValueError("Every name is required.")
        return value

    def number(value, low=1):
        value = int(value)
        if not low <= value <= MAX:
            raise ValueError(f"Numbers must be from {low} to {MAX}.")
        return value

    needs = {text(k): number(v) for k, v in body["needs"].items()}
    if not 1 <= len(needs) <= 8:
        raise ValueError("Use 1 to 8 ingredients.")
    return text(body["name"]), {"needs": needs, "coins": number(body.get("coins", 0), 0),
                                "result": text(body["result"]), "quantity": number(body.get("quantity", 1))}


def craft(record: dict, made: dict, operation: str) -> None:
    """operation is a one-off ID from the page: repeating a request does not craft twice."""
    done = record.setdefault("craft_ops", [])
    if not operation or len(operation) > 64:
        raise ValueError("Bad request.")
    if operation in done:
        return
    items = dict(record.get("items") or {})
    for item, amount in made["needs"].items():
        if items.get(item, 0) < amount:
            raise ValueError(f"You need {amount}× {item}.")
        items[item] -= amount
    coins = int(record.get("coins", 0)) - made["coins"]
    if coins < 0:
        raise ValueError(f"You need {made['coins']} coins.")
    result = made["result"]
    if items.get(result, 0) + made["quantity"] > MAX:
        raise ValueError("You can't carry any more of that item.")
    items[result] = items.get(result, 0) + made["quantity"]
    record["items"] = {k: v for k, v in items.items() if v > 0}
    record["coins"] = coins
    record["craft_ops"] = [*done, operation][-50:]


def install(app, client, management, session, same_origin, is_admin):
    def fail(text, status=400):
        return JSONResponse({"detail": text}, status_code=status)

    @app.api_route("/api/crafting/{guild_id}", methods=["GET", "POST"], include_in_schema=False)
    async def crafting(guild_id: str, request: Request, response: Response):
        if request.method == "POST" and not same_origin(request):
            return fail("Request blocked.", 403)
        data = await session(request, response)
        if not data:
            return fail("Sign in with Discord first.", 401)
        uid = str(data["user"]["id"])
        guild = client.get_guild(int(guild_id)) if guild_id.isdecimal() and len(guild_id) <= 25 else None
        if guild is None or guild.get_member(int(uid)) is None:
            return fail("You're not in that server.", 403)
        admin = await is_admin(data, guild_id)
        config = management.gcfg(guild.id)
        if request.method == "POST":
            try:
                body = await request.json()
                action = body["action"]
                recipes = config.setdefault("custom_recipes", {})
                if action == "craft":
                    record = config.setdefault("raid_player_stats", {}).setdefault(uid, {})
                    craft(record, recipes[str(body["name"])], str(body["operation"]))
                elif not admin:
                    return fail("Only an Administrator can change recipes.", 403)
                elif action == "save":
                    name, made = recipe(body)
                    if name not in recipes and len(recipes) >= 100:
                        raise ValueError("This server has the most recipes allowed.")
                    recipes[name] = made
                elif action == "delete":
                    recipes.pop(str(body["name"]), None)
                else:
                    raise ValueError("Unknown action.")
            except KeyError:
                return fail("That recipe or field is missing.")
            except (ValueError, TypeError, AttributeError) as problem:
                return fail(str(problem))
            future = management.save_config(management.config)
            if future is not None:
                await asyncio.wrap_future(future)
        record = config.get("raid_player_stats", {}).get(uid, {})
        return {"admin": admin, "recipes": config.get("custom_recipes", {}),
                "items": record.get("items", {}), "coins": record.get("coins", 0)}
