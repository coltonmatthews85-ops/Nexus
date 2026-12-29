"""Black Market auctions. Items are held when listed and coins when bid. Nothing here awaits."""
from __future__ import annotations

import asyncio
import time

from fastapi import Request, Response
from fastapi.responses import JSONResponse

MAX = 100_000_000
MAX_OPEN_PER_SELLER, MAX_LISTINGS, MAX_HOURS = 5, 200, 72


def _record(config, uid):
    return config.setdefault("raid_player_stats", {}).setdefault(uid, {})


def _coins(config, uid, amount):
    record = _record(config, uid)
    record["coins"] = int(record.get("coins", 0)) + amount


def _items(config, uid, item, amount):
    items = _record(config, uid).setdefault("items", {})
    items[item] = items.get(item, 0) + amount
    if items[item] <= 0:
        del items[item]


def _number(value, high=MAX):
    value = int(value)
    if not 1 <= value <= high:
        raise ValueError(f"Use a number from 1 to {high}.")
    return value


def settle(config: dict, now: float) -> bool:
    """Close finished auctions. A listing is removed as it pays out, so it can't pay twice."""
    market = config.setdefault("black_market", {})
    done = [key for key, row in market.items() if row["ends"] <= now]
    for key in done:
        row = market.pop(key)
        if row["bidder"]:
            _items(config, row["bidder"], row["item"], row["quantity"])
            _coins(config, row["seller"], row["bid"])
        else:
            _items(config, row["seller"], row["item"], row["quantity"])
    return bool(done)


def sell(config, uid, key, item, quantity, start, step, hours, now):
    market = config.setdefault("black_market", {})
    if not key or len(key) > 64:
        raise ValueError("Bad request.")
    if key in market:
        return  # the same request sent again
    quantity, start, step = _number(quantity), _number(start), _number(step)
    hours = _number(hours, MAX_HOURS)
    if _record(config, uid).get("items", {}).get(item, 0) < quantity:
        raise ValueError("You don't have that many.")
    if len(market) >= MAX_LISTINGS or sum(r["seller"] == uid for r in market.values()) >= MAX_OPEN_PER_SELLER:
        raise ValueError("Too many open listings. Wait for one to finish.")
    _items(config, uid, item, -quantity)
    market[key] = {"seller": uid, "item": item, "quantity": quantity, "start": start, "step": step,
                   "bid": 0, "bidder": "", "ends": now + hours * 3600}


def bid(config, uid, key, amount, now):
    settle(config, now)
    row = config["black_market"].get(key)
    if not row:
        raise ValueError("That auction has ended.")
    if row["seller"] == uid:
        raise ValueError("You can't bid on your own listing.")
    amount = _number(amount)
    least = row["bid"] + row["step"] if row["bidder"] else row["start"]
    if amount < least:
        raise ValueError(f"Bid at least {least} coins.")
    held = row["bid"] if row["bidder"] == uid else 0
    if int(_record(config, uid).get("coins", 0)) + held < amount:
        raise ValueError("You don't have enough coins.")
    if row["bidder"]:
        _coins(config, row["bidder"], row["bid"])  # release the previous reservation
    _coins(config, uid, -amount)
    row["bid"], row["bidder"] = amount, uid


def cancel(config, uid, key, admin):
    row = config.setdefault("black_market", {}).get(key)
    if not row or not (admin or row["seller"] == uid):
        raise ValueError("You can't cancel that listing.")
    if row["bidder"] and not admin:
        raise ValueError("It already has a bid, so only an Administrator can cancel it.")
    del config["black_market"][key]
    if row["bidder"]:
        _coins(config, row["bidder"], row["bid"])
    _items(config, row["seller"], row["item"], row["quantity"])


def install(app, client, management, session, same_origin, is_admin):
    def fail(text, status=400):
        return JSONResponse({"detail": text}, status_code=status)

    async def persist():
        future = management.save_config(management.config)
        if future is not None:
            await asyncio.wrap_future(future)

    @app.api_route("/api/market/{guild_id}", methods=["GET", "POST"], include_in_schema=False)
    async def market(guild_id: str, request: Request, response: Response):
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
        body = None
        if request.method == "POST":
            try:
                body = await request.json()
            except ValueError:
                return fail("Bad request.")
        # No await from here until the changes are made.
        config = management.gcfg(guild.id)
        now, problem = time.time(), None
        changed = settle(config, now)
        if body is not None:
            try:
                action, key = body["action"], str(body["id"])
                if action == "sell":
                    sell(config, uid, key, str(body["item"]), body["quantity"], body["start"],
                         body["step"], body["hours"], now)
                elif action == "bid":
                    bid(config, uid, key, body["amount"], now)
                elif action == "cancel":
                    cancel(config, uid, key, admin)
                else:
                    raise ValueError("Unknown action.")
                changed = True
            except (KeyError, TypeError):
                problem = "Bad request."
            except ValueError as error:
                problem = str(error)
        if changed:
            await persist()
        if problem:
            return fail(problem)
        record = config.get("raid_player_stats", {}).get(uid, {})
        return {"coins": record.get("coins", 0), "items": record.get("items", {}), "listings": [
            {"id": k, "item": r["item"], "quantity": r["quantity"], "bid": r["bid"], "ends": r["ends"],
             "least": r["bid"] + r["step"] if r["bidder"] else r["start"], "mine": r["seller"] == uid,
             "winning": r["bidder"] == uid,
             "cancel": admin or (r["seller"] == uid and not r["bidder"])}
            for k, r in config.get("black_market", {}).items()]}
