"""Temporary builder access: one-use invite links, expiry and revoke. Only token hashes are stored."""
from __future__ import annotations

import asyncio
import hashlib
import secrets
import time

from fastapi import Request, Response
from fastapi.responses import JSONResponse

NEW_WORKSPACES = ("movesets", "abilities", "crates", "bosses", "recipes", "weapons", "accessories_titles", "affixes")
LEGACY_WORKSPACES = ("combat", "loot", "encounters", "progression")
WORKSPACES = (*NEW_WORKSPACES, *LEGACY_WORKSPACES)
LEGACY_EXPANSIONS = {
    "combat": ("movesets", "abilities"),
    "loot": ("crates", "recipes", "weapons", "accessories_titles"),
    "encounters": ("bosses",),
    "progression": ("accessories_titles", "affixes"),
}
MAX_HOURS = 72


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _live(config: dict, now: float) -> dict:
    sessions = config.setdefault("builder_sessions", {})
    for key in [k for k, s in sessions.items() if s["expires"] <= now]:
        del sessions[key]
    return sessions


def invite(config, user, workspaces, hours, granted_by, now, allow_code=False) -> str:
    chosen = [w for w in WORKSPACES if w in workspaces]
    hours = int(hours)
    if not (user.isdecimal() and 15 <= len(user) <= 25):
        raise ValueError("Enter the person's Discord user ID.")
    if not chosen or not 1 <= hours <= MAX_HOURS:
        raise ValueError(f"Choose at least one category and 1 to {MAX_HOURS} hours.")
    sessions = _live(config, now)
    if len(sessions) >= 100:
        raise ValueError("Too many open sessions. Revoke one first.")
    token = secrets.token_urlsafe(32)
    sessions[secrets.token_hex(8)] = {"user": user, "workspaces": chosen, "token": _hash(token), "active": False,
                                      "expires": now + hours * 3600, "by": granted_by, "granted": now,
                                      "allow_code": allow_code is True}
    return token


def redeem(config, user, token, now):
    wanted = _hash(token)
    for session in _live(config, now).values():
        if session["user"] == user and session["token"] == wanted and not session["active"]:
            session["active"], session["token"] = True, ""
            # Return only destination metadata; never expose the stored token hash.
            return {"workspaces": list(session["workspaces"]), "expires": session["expires"],
                    "allow_code": session.get("allow_code") is True}
    raise ValueError("That invite has expired, was already used, or is for someone else.")


def revoke(config, user, key, admin):
    session = config.get("builder_sessions", {}).get(key)
    if not session or not (admin or session["user"] == user):
        raise ValueError("Session not found.")
    del config["builder_sessions"][key]


def granted(config, user, builder, workspace_of, now) -> list[str]:
    """Workspaces from active sessions, if one of them covers this builder. Checked on every request."""
    mine = {w for s in config.get("builder_sessions", {}).values()
            if s["user"] == user and s["active"] and s["expires"] > now for w in s["workspaces"]}
    required = workspace_of.get(builder, builder)
    if required in mine:
        return [required]
    # Old combined grants continue to authorize their corresponding new workspaces.
    if required in NEW_WORKSPACES:
        legacy = {old for old, expanded in LEGACY_EXPANSIONS.items() if required in expanded}
        if legacy & mine:
            return [required]
    # Keep the old return contract for callers that still use a legacy workspace map.
    return [required] if required in LEGACY_WORKSPACES and required in mine else []


def code_allowed(config, user, builder, workspace_of, now) -> bool:
    """True if a live session that covers this builder was invited with Advanced Coding."""
    coding = {"builder_sessions": {k: s for k, s in config.get("builder_sessions", {}).items()
                                   if s.get("allow_code") is True}}
    return bool(granted(coding, user, builder, workspace_of, now))


def install(app, client, management, session, same_origin, is_admin):
    def fail(text, status=400):
        return JSONResponse({"detail": text}, status_code=status)

    @app.api_route("/api/builder-sessions/{guild_id}", methods=["GET", "POST"], include_in_schema=False)
    async def sessions(guild_id: str, request: Request, response: Response):
        if request.method == "POST" and not same_origin(request):
            return fail("Request blocked.", 403)
        data = await session(request, response)
        if not data:
            return fail("Sign in with Discord, then open your link again.", 401)
        uid = str(data["user"]["id"])
        guild = client.get_guild(int(guild_id)) if guild_id.isdecimal() and len(guild_id) <= 25 else None
        if guild is None or guild.get_member(int(uid)) is None:
            return fail("You're not in that server.", 403)
        admin = await is_admin(data, guild_id)
        config, token = management.gcfg(guild.id), None
        if request.method == "POST":
            try:
                body = await request.json()
                action = body["action"]
                if action == "invite":
                    if not admin:
                        return fail("Only an Administrator can invite builders.", 403)
                    token = invite(config, str(body["user"]), list(body["workspaces"]), body["hours"], uid, time.time(),
                                   body.get("allow_code") is True)
                elif action == "redeem":
                    redeem(config, uid, str(body["token"]), time.time())
                elif action == "revoke":
                    revoke(config, uid, str(body["id"]), admin)
                else:
                    raise ValueError("Unknown action.")
            except (KeyError, TypeError):
                return fail("Bad request.")
            except ValueError as problem:
                return fail(str(problem))
            future = management.save_config(management.config)
            if future is not None:
                await asyncio.wrap_future(future)
        rows = [{"id": k, "user": s["user"], "workspaces": s["workspaces"], "active": s["active"],
                 "expires": s["expires"], "allow_code": s.get("allow_code") is True} for k, s in _live(config, time.time()).items() if admin or s["user"] == uid]
        return {"admin": admin, "token": token, "sessions": rows}
