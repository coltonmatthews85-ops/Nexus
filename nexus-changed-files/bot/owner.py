"""NEXUS bot-owner tools. The website Owner Panel and the /owner commands both call query() and act().

Owner identity is restricted to Discord user ID 1457242725400444988 and checked on the server on every request.
Changes here never await, so each one is applied whole before anything else runs.
"""
from __future__ import annotations

import asyncio
import copy
import io
import json
import time

import discord
from discord import app_commands
from fastapi import Request, Response
from fastapi.responses import FileResponse, JSONResponse

from . import forge
from .movesets import moveset_id, owned
from .move_history import current_status, is_owner, record, revision

PAGE = 50
MAX_AUDIT = 1000
MODULES = ("server_management", "echo", "archives", "games", "community")
CONFIRM = {"crate_grant", "crate_delete", "moveset_disable", "moveset_archive", "moveset_rollback", "guild_disable", "guild_module_set", "session_revoke"}


def audit(store: dict, actor: str, action: str, target: str, detail: str = "") -> None:
    rows = store.setdefault("owner_audit", [])
    rows.insert(0, {"at": int(time.time()), "actor": str(actor), "action": action,
                    "target": target, "detail": detail[:200]})
    del rows[MAX_AUDIT:]


def _guilds(store: dict) -> dict:
    return {k: v for k, v in store.get("guilds", {}).items() if isinstance(v, dict)}


def _equipped(row: dict) -> set[str]:
    holders = [row, *(row.get("slots") or {}).values()]
    return {h["equipped_moveset"] for h in holders if isinstance(h, dict) and h.get("equipped_moveset")}


def _usage(config: dict) -> tuple[dict, dict]:
    """name -> user IDs who own it, and who have it equipped on either character."""
    have, using = {}, {}
    for uid, row in (config.get("raid_player_stats") or {}).items():
        if not isinstance(row, dict):
            continue
        for name in owned(row):
            have.setdefault(name, []).append(uid)
        for name in _equipped(row):
            using.setdefault(name, []).append(uid)
    return have, using


def validation(definition) -> str:
    """'' when the script is fine (or there is no script), otherwise what is wrong."""
    if not isinstance(definition, dict):
        return "The definition is not an object."
    script = forge.script_of(definition)
    if not script:
        return ""
    try:
        forge.inspect(script)
    except ValueError as problem:
        return str(problem)
    return ""


def directory(store: dict) -> list[dict]:
    """Every Move Set NEXUS holds: each server's library, deleted ones with history, and personal vaults."""
    rows = []
    for gid, config in _guilds(store).items():
        library = config.get("custom_techniques") or {}
        history = config.get("moveset_history") or {}
        have, using = _usage(config)
        for name in dict.fromkeys([*library, *history, *have]):
            versions = history.get(name) or []
            definition = library.get(name)
            status = current_status(config, name)
            if definition is None:
                status = "deleted" if versions else "missing"
            elif status == "active" and validation(definition):
                status = "invalid"
            rows.append({"scope": "server", "guild_id": gid, "name": name, "id": moveset_id(name),
                         "status": status, "versions": versions[-1]["version"] if versions else 0,
                         "creator": next((v["by"] for v in reversed(versions) if v.get("by")), ""),
                         "owners": have.get(name, []), "equipped": using.get(name, [])})
    for uid, saved in (store.get("vault") or {}).items():
        for name, definition in (saved or {}).items():
            rows.append({"scope": "vault", "guild_id": "", "name": name, "id": moveset_id(name),
                         "status": "invalid" if validation(definition) else "private", "versions": 0,
                         "creator": "", "owners": [uid], "equipped": []})
    return rows


def search(store: dict, q="", guild="", status="", creator="", owner="", version="", page=1) -> dict:
    needle = str(q).casefold()
    rows = [r for r in directory(store)
            if (not needle or needle in r["name"].casefold() or needle == r["id"])
            and (not guild or r["guild_id"] == str(guild))
            and (not status or r["status"] == status)
            and (not creator or r["creator"] == str(creator))
            and (not owner or str(owner) in r["owners"])
            and (not str(version) or str(r["versions"]) == str(version))]
    rows.sort(key=lambda r: (r["name"].casefold(), r["guild_id"]))
    page = max(1, int(page or 1))
    return {"total": len(rows), "page": page, "pages": max(1, -(-len(rows) // PAGE)),
            "rows": [{**r, "owners": len(r["owners"]), "equipped": len(r["equipped"]),
                      "owner_id": r["owners"][0] if r["scope"] == "vault" else ""}
                     for r in rows[(page - 1) * PAGE:page * PAGE]]}


def _find_guild(store: dict, gid) -> dict:
    config = _guilds(store).get(str(gid))
    if config is None:
        raise ValueError("Server not found.")
    return config


def detail(store: dict, gid, name: str, scope="server", owner="") -> dict:
    row = next((r for r in directory(store) if r["scope"] == scope and r["name"] == name
                and (r["guild_id"] == str(gid) if scope == "server" else str(owner) in r["owners"])), None)
    if row is None:
        raise ValueError("Move Set not found.")
    config = _find_guild(store, gid) if scope == "server" else {}
    if scope == "server":
        definition = (config.get("custom_techniques") or {}).get(name)
    else:
        definition = store["vault"][str(owner)][name]
    history = (config.get("moveset_history") or {}).get(name) or []
    script = forge.script_of(definition)
    problem = validation(definition) if definition is not None else ""
    parsed = None
    if script and not problem:
        parsed = forge.nxl.parse(script) if forge.is_nxl(script) else forge.parse(script)
    language = "nxl" if script and forge.is_nxl(script) else "forge" if script else "none"
    headers, triggers, opcodes = {}, [], []
    if parsed and language == "nxl":
        headers = parsed["headers"]
        triggers = sorted({r["trigger"] for r in parsed["rules"]})
        opcodes = sorted({a["op"] for r in parsed["rules"] for a in r["actions"]})
    elif parsed:
        headers = {k: parsed[k] for k in ("cost", "cooldown", "vows")}
        triggers = [f"on {event}" for event in parsed["on"]]
    return {**row, "definition": definition, "script": script, "language": language,
            "revision": revision(definition), "parsed": parsed, "headers": headers, "triggers": triggers,
            "opcodes": opcodes, "validation": problem or "OK",
            "state": (config.get("moveset_states") or {}).get(name),
            "dependencies": [b.get("name") for b in config.get("custom_bosses") or []
                             if isinstance(b, dict) and b.get("unlock_technique") == name],
            "history": history}


async def guild_info(store: dict, client, gid) -> dict:
    """Return server metadata, fetching uncached Discord members/counts when possible."""
    config = _guilds(store).get(str(gid), {})
    live = client.get_guild(int(gid))
    raid = config.get("active_raid") or {}

    owner_id = getattr(live, "owner_id", None) if live else None
    cached_owner = getattr(live, "owner", None) if live else None
    if owner_id is None and cached_owner is not None:
        owner_id = cached_owner.id
    owner_name = None
    if owner_id is not None:
        owner_user = client.get_user(owner_id) if hasattr(client, "get_user") else None
        if owner_user is None and hasattr(client, "fetch_user"):
            try:
                owner_user = await client.fetch_user(owner_id)
            except (discord.HTTPException, discord.NotFound, discord.Forbidden):
                owner_user = None
        if owner_user is not None:
            owner_name = getattr(owner_user, "global_name", None) or getattr(owner_user, "name", None) or str(owner_user)

    members = getattr(live, "member_count", None) if live else None
    joined_at = None
    if live is not None:
        bot_member = getattr(live, "me", None)
        joined_at = getattr(bot_member, "joined_at", None) if bot_member else None
        if joined_at is None and getattr(client, "user", None) is not None and hasattr(live, "fetch_member"):
            try:
                bot_member = await live.fetch_member(client.user.id)
                joined_at = getattr(bot_member, "joined_at", None)
            except (discord.HTTPException, discord.NotFound, discord.Forbidden):
                pass
        if members is None and hasattr(client, "fetch_guild"):
            try:
                try:
                    fetched_guild = await client.fetch_guild(int(gid), with_counts=True)
                except TypeError:
                    fetched_guild = await client.fetch_guild(int(gid))
                members = (getattr(fetched_guild, "approximate_member_count", None)
                           or getattr(fetched_guild, "member_count", None))
            except (discord.HTTPException, discord.NotFound, discord.Forbidden):
                pass

    return {"id": str(gid), "name": live.name if live else "(bot not in server)",
            "icon": str(live.icon.url) if live and live.icon else None,
            "members": members if members is not None else "Unavailable",
            "owner_id": str(owner_id) if owner_id is not None else "Unavailable",
            "owner_name": owner_name or "Unavailable",
            "joined_at": joined_at.isoformat() if joined_at else "Unavailable",
            "bot_present": live is not None,
            "modules": {m: bool((config.get("enabled_modules") or {}).get(m)) for m in MODULES},
            "owner_disabled": config.get("owner_blocked_modules") or [],
            "players": len(config.get("raid_player_stats") or {}),
            "movesets": len(config.get("custom_techniques") or {}),
            "raid": {"status": raid.get("status", "none"), "boss": raid.get("boss_name"),
                     "players": len(raid.get("players") or {}), "round": raid.get("round")},
            "raid_config": (config.get("games") or {}).get("raid_config") or {}}


def player_info(store: dict, gid, uid) -> dict:
    config = _find_guild(store, gid)
    row = (config.get("raid_player_stats") or {}).get(str(uid))
    if row is None:
        raise ValueError("That player has no record in this server.")
    library = config.get("custom_techniques") or {}
    issues = [f"Owns a Move Set that is not in the library: {n}" for n in owned(row) if n not in library]
    issues += [f"Has equipped a Move Set they don't own: {n}" for n in _equipped(row) if n not in owned(row)]
    if int(row.get("coins", 0)) < 0:
        issues.append("Currency is negative.")
    return {"guild_id": str(gid), "user_id": str(uid), "record": row, "owned_movesets": owned(row),
            "memorials": [m for m in config.get("memorials") or [] if m.get("user") == str(uid)],
            "issues": issues}


async def query(store: dict, client, kind: str, args: dict):
    now = time.time()
    if kind == "overview":
        guilds = _guilds(store)
        ready = client.is_ready()
        return {"bot_ready": ready, "latency_ms": round(client.latency * 1000) if ready else None,
                "guilds": len(client.guilds), "stored_guilds": len(guilds),
                "active_raids": sum((g.get("active_raid") or {}).get("status") in ("lobby", "active")
                                    for g in guilds.values()),
                "builder_sessions": sum(s["expires"] > now for g in guilds.values()
                                        for s in (g.get("builder_sessions") or {}).values()),
                "movesets": len(directory(store)), "recent_actions": (store.get("owner_audit") or [])[:10]}
    if kind == "guilds":
        ids = dict.fromkeys([*(str(g.id) for g in client.guilds), *_guilds(store)])
        return {"rows": [await guild_info(store, client, i) for i in ids]}
    if kind == "crates":
        config = _find_guild(store, args.get("guild", ""))
        guild = client.get_guild(int(args["guild"]))
        return {"crates": [{"id": key, "name": crate.get("name", key), "description": crate.get("description", ""),
                            "drops": crate.get("drops") or []}
                           for key, crate in (config.get("custom_crates") or {}).items() if isinstance(crate, dict)],
                "players": [{"id": str(m.id), "name": m.display_name}
                            for m in (guild.members if guild else []) if not m.bot]}
    if kind == "guild":
        return await guild_info(store, client, args["guild"])
    if kind == "player":
        return player_info(store, args["guild"], args["user"])
    if kind == "movesets":
        keys = ("q", "guild", "status", "creator", "owner", "version", "page")
        return search(store, **{k: args[k] for k in keys if args.get(k) not in (None, "")})
    if kind == "moveset":
        return detail(store, args.get("guild", ""), str(args["name"]), args.get("scope") or "server",
                      args.get("owner", ""))
    if kind == "sessions":
        return {"rows": [{"guild_id": gid, "id": key, "user": s["user"], "workspaces": s["workspaces"],
                          "state": "expired" if s["expires"] <= now else "active" if s["active"] else "pending",
                          "expires": s["expires"], "by": s.get("by", "")}
                         for gid, g in _guilds(store).items()
                         for key, s in (g.get("builder_sessions") or {}).items()]}
    if kind == "market":
        return {"rows": [{"guild_id": gid, "id": key, **row, "overdue": row["ends"] <= now}
                         for gid, g in _guilds(store).items()
                         for key, row in (g.get("black_market") or {}).items()]}
    if kind == "audit":
        needle = str(args.get("q", "")).casefold()
        return {"rows": [r for r in store.get("owner_audit") or []
                         if needle in json.dumps(r).casefold()][:200]}
    raise ValueError("Unknown view.")


def act(store: dict, actor: str, action: str, args: dict) -> str:
    """Apply one owner change. Returns the guild ID that changed."""
    if not is_owner(actor):
        raise PermissionError("Only the NEXUS bot owner can do that.")
    if action in CONFIRM and args.get("confirm") is not True:
        raise ValueError("Confirm this action first.")
    gid = str(args.get("guild", ""))
    config = _find_guild(store, gid)
    reason = str(args.get("reason") or "")[:200]

    if action.startswith("moveset_"):
        name = str(args["name"])
        library = config.get("custom_techniques") or {}
        states = config.setdefault("moveset_states", {})
        record(config)  # keep whatever is there now before changing anything
        if action in ("moveset_disable", "moveset_archive"):
            if name not in library:
                raise ValueError("Move Set not found.")
            states[name] = {"status": "disabled" if action == "moveset_disable" else "archived",
                            "by": str(actor), "at": int(time.time()), "reason": reason}
        elif action == "moveset_restore":
            if name not in states:
                raise ValueError("That Move Set isn't disabled or archived.")
            del states[name]
        elif action == "moveset_rollback":
            versions = (config.get("moveset_history") or {}).get(name) or []
            number = int(args.get("version", 0))
            found = next((v for v in versions if v["version"] == number), None)
            if found is None:
                raise ValueError("That version doesn't exist.")
            if args.get("revision") is not None and args["revision"] != revision(library.get(name)):
                raise ValueError("This Move Set changed since you opened it. Reload and try again.")
            chosen = copy.deepcopy(found["definition"])
            problem = validation(chosen)
            if problem:
                raise ValueError(f"That version is not valid: {problem}")
            config.setdefault("custom_techniques", {})[name] = chosen
            record(config, actor)
            reason = f"version {number} {reason}".strip()
        else:
            raise ValueError("Unknown action.")
        audit(store, actor, action, f"{gid}/{name}", reason)
    elif action in ("crate_save", "crate_delete", "crate_grant"):
        crate_id = str(args.get("crate", "")).strip()
        if not crate_id or len(crate_id) > 80 or crate_id.startswith("__"):
            raise ValueError("Enter a crate ID of up to 80 characters.")
        library = config.get("custom_crates") or {}
        if action == "crate_save":
            drops = args.get("drops")
            if not isinstance(drops, list) or not 1 <= len(drops) <= 100:
                raise ValueError("A crate needs 1 to 100 drops.")
            old = library.get(crate_id) or {}
            previous = {str(d.get("name")): d for d in old.get("drops") or [] if isinstance(d, dict)}
            clean = []
            for drop in drops:
                item, weight = str(drop.get("name", "")).strip()[:80], float(drop.get("weight", 0))
                if not item or not 0 < weight <= 1_000_000:
                    raise ValueError("Every drop needs an item name and a weight above 0.")
                clean.append({**previous.get(item, {}), "name": item, "weight": weight})
            config.setdefault("custom_crates", {})[crate_id] = {
                **old, "name": str(args.get("name") or crate_id)[:80],
                "description": str(args.get("description") or "")[:200], "drops": clean}
            audit(store, actor, action, f"{gid}/{crate_id}", reason)
        elif crate_id not in library:
            raise ValueError("Crate not found.")
        elif action == "crate_delete":
            if any((row.get("crates") or {}).get(crate_id) for row in (config.get("raid_player_stats") or {}).values()
                   if isinstance(row, dict)):
                raise ValueError("Players still hold this crate, so it can't be deleted.")
            del library[crate_id]
            audit(store, actor, action, f"{gid}/{crate_id}", reason)
        else:
            user, operation = str(args.get("user", "")), str(args.get("operation", ""))
            quantity = int(args.get("quantity", 0))
            if not (user.isdecimal() and 15 <= len(user) <= 25):
                raise ValueError("Choose a player.")
            if not 1 <= quantity <= 100 or not 8 <= len(operation) <= 64:
                raise ValueError("Grant 1 to 100 crates.")
            done = config.get("owner_grant_ops") or []
            if operation not in done:  # a repeated request grants nothing
                row = config.setdefault("raid_player_stats", {}).setdefault(user, {})
                held = row.setdefault("crates", {})
                held[crate_id] = int(held.get(crate_id, 0)) + quantity
                config["owner_grant_ops"] = [*done, operation][-500:]
                audit(store, actor, action, f"{gid}/{user}", f"{quantity}x {crate_id} {reason}".strip())
    elif action in ("guild_disable", "guild_enable"):
        module = str(args["module"])
        if module not in MODULES:
            raise ValueError("Unknown module.")
        modules = config.setdefault("enabled_modules", {})
        blocked = list(config.get("owner_blocked_modules") or [])
        restore = config.setdefault("owner_restore_modules", {})
        if action == "guild_disable" and module not in blocked:
            restore[module] = bool(modules.get(module))
            blocked.append(module)
            modules[module] = False
        elif action == "guild_enable":
            if module not in blocked:
                raise ValueError("You haven't disabled that module.")
            blocked.remove(module)
            modules[module] = bool(restore.pop(module, False))
        config["owner_blocked_modules"] = blocked
        audit(store, actor, action, f"{gid}/{module}", reason)
    elif action == "guild_module_set":
        module = str(args.get("module", ""))
        enabled = args.get("enabled")
        if module not in MODULES or not isinstance(enabled, bool):
            raise ValueError("Choose a valid module and an explicit enabled true/false value.")
        modules = config.setdefault("enabled_modules", {})
        modules[module] = enabled
        blocked = list(config.get("owner_blocked_modules") or [])
        if module in blocked:
            blocked.remove(module)
        config["owner_blocked_modules"] = blocked
        config.setdefault("owner_restore_modules", {}).pop(module, None)
        audit(store, actor, action, f"{gid}/{module}", f"enabled={enabled}; {reason}".strip())
    elif action == "session_revoke":
        sessions = config.get("builder_sessions") or {}
        if str(args["id"]) not in sessions:
            raise ValueError("Session not found.")
        user = sessions.pop(str(args["id"]))["user"]
        audit(store, actor, action, f"{gid}/{user}", reason)
    else:
        raise ValueError("Unknown action.")
    return gid


async def apply(client, management, actor: str, action: str, args: dict) -> None:
    if action == "crate_grant":
        gid, user = str(args.get("guild", "")), str(args.get("user", ""))
        server = client.get_guild(int(gid)) if gid.isdecimal() else None
        if server is None or not user.isdecimal() or server.get_member(int(user)) is None:
            raise ValueError("That player isn't in the selected server.")
    gid = act(management.config, actor, action, args)
    future = management.save_config(management.config)
    if future is not None:
        await asyncio.wrap_future(future)
    guild = client.get_guild(int(gid))
    if action.startswith("guild_") and guild is not None:
        await management.sync_guild_module_commands(guild)


def install_web(app, client, management, session, same_origin, website):
    def fail(text, status=400):
        return JSONResponse({"detail": text}, status_code=status)

    app.add_api_route("/owner", lambda: FileResponse(website / "owner.html"), include_in_schema=False)

    @app.post("/api/owner/invite/{guild_id}", include_in_schema=False)
    async def owner_invite(guild_id: str, request: Request, response: Response):
        if not same_origin(request):
            return fail("Request blocked.", 403)
        data = await session(request, response)
        if not data:
            return fail("Sign in with Discord first.", 401)
        uid = str(data["user"]["id"])
        if not is_owner(uid):
            return fail("Only the NEXUS bot owner can create server invites.", 403)
        response.headers["Cache-Control"] = "no-store"
        guild = client.get_guild(int(guild_id))
        if guild is None:
            return fail("NEXUS is no longer in that server.", 404)
        me = guild.me
        if me is None:
            return fail("NEXUS could not verify its permissions in that server.", 403)
        candidates = sorted(guild.text_channels, key=lambda c: (not c.permissions_for(me).create_instant_invite, c.position))
        for channel in candidates:
            if channel.permissions_for(me).create_instant_invite:
                try:
                    invite = await channel.create_invite(max_age=86400, max_uses=1, unique=True,
                                                         reason="NEXUS bot owner requested a server inspection invite")
                    return {"url": invite.url, "channel": channel.name, "expires_in": 86400}
                except discord.HTTPException:
                    continue
        return fail("NEXUS has no text channel where it can create an invite. Grant Create Invite permission in a suitable channel.", 403)

    @app.api_route("/api/owner/{kind}", methods=["GET", "POST"], include_in_schema=False)
    async def owner_api(kind: str, request: Request, response: Response):
        if request.method == "POST" and not same_origin(request):
            return fail("Request blocked.", 403)
        data = await session(request, response)
        if not data:
            return fail("Sign in with Discord first.", 401)
        uid = str(data["user"]["id"])
        if not is_owner(uid):
            return fail("Only the NEXUS bot owner can see this.", 403)
        response.headers["Cache-Control"] = "no-store"
        try:
            if request.method == "GET":
                return await query(management.config, client, kind, dict(request.query_params))
            if kind != "action":
                return fail("Unknown view.", 404)
            body = await request.json()
            await apply(client, management, uid, str(body["action"]), body)
            return {"ok": True}
        except PermissionError as problem:
            return fail(str(problem), 403)
        except ValueError as problem:
            return fail(str(problem))
        except (KeyError, TypeError):
            return fail("Bad request.")


def install_commands(client, management) -> app_commands.Command:
    """Publish one /owner command that opens a private, server-style action panel."""
    ACTIONS = [
        ("status", "System status", "Bot health and current totals"),
        ("guilds", "All servers", "Directory of every server NEXUS knows"),
        ("guild_info", "Server details", "Inspect one server by ID"),
        ("player_info", "Player details", "Inspect a player's server record"),
        ("movesets", "Search Move Sets", "Search the global Move Set directory"),
        ("moveset", "Inspect server Move Set", "Inspect one server Move Set"),
        ("vault_moveset", "Inspect personal vault Move Set", "Inspect a user's private Move Set"),
        ("moveset_disable", "Disable Move Set", "Temporarily disable a server Move Set"),
        ("moveset_archive", "Archive Move Set", "Archive a server Move Set"),
        ("moveset_restore", "Restore Move Set", "Restore a disabled or archived Move Set"),
        ("moveset_rollback", "Roll back Move Set", "Restore a previous version"),
        ("sessions", "Builder sessions", "Review temporary builder access"),
        ("session_revoke", "Revoke builder session", "Revoke one builder session"),
        ("market", "Black Market listings", "Inspect market listings"),
        ("audit", "Owner audit history", "Review owner actions"),
        ("guild_module_set", "Set module state", "Explicitly turn a module ON or OFF"),
        ("guild_disable", "Disable module override", "Force a module OFF for a server"),
        ("guild_enable", "Restore module override", "Remove a forced-off module state"),
    ]

    async def allowed(interaction: discord.Interaction) -> bool:
        if is_owner(interaction.user.id):
            return True
        await interaction.response.send_message("Only the NEXUS bot owner can use this.", ephemeral=True)
        return False

    async def send_result(interaction, kind, args):
        try:
            result = await query(management.config, client, kind, args)
        except (ValueError, KeyError) as problem:
            return await interaction.followup.send(str(problem)[:1900], ephemeral=True)
        payload = json.dumps(result, indent=2, default=str, ensure_ascii=False)
        if len(payload) <= 1900:
            await interaction.followup.send(payload, ephemeral=True)
        else:
            file = discord.File(io.BytesIO(payload.encode()), filename=f"{kind}.json")
            await interaction.followup.send(file=file, ephemeral=True)

    async def run_action(interaction, selected, values):
        if not is_owner(interaction.user.id):
            return await interaction.response.send_message("Only the NEXUS bot owner can use this.", ephemeral=True)
        guild_id = values.get("guild_id", "").strip()
        user_id = values.get("user_id", "").strip()
        name = values.get("name", "").strip()
        search_text = values.get("search_text", "").strip()
        module = values.get("module", "").strip()
        extra = values.get("extra", "").strip()
        args = {
            "guild": guild_id, "user": user_id, "name": name, "q": search_text,
            "module": module, "enabled": None, "status": "", "creator": "",
            "owner": user_id if selected == "vault_moveset" else "", "version": "",
            "page": 1, "id": "", "reason": "", "confirm": False,
        }
        if selected in {"status", "guilds", "sessions", "market", "audit"}:
            kind = {"status": "overview", "guilds": "guilds"}.get(selected, selected)
            await interaction.response.defer(ephemeral=True, thinking=True)
            return await send_result(interaction, kind, args)
        if selected == "guild_info":
            if not guild_id:
                return await interaction.response.send_message("Enter the server ID.", ephemeral=True)
            await interaction.response.defer(ephemeral=True, thinking=True)
            return await send_result(interaction, "guild", args)
        if selected == "player_info":
            if not guild_id or not user_id:
                return await interaction.response.send_message("Enter both the server ID and player user ID.", ephemeral=True)
            await interaction.response.defer(ephemeral=True, thinking=True)
            return await send_result(interaction, "player", args)
        if selected == "movesets":
            args["q"] = search_text or name
            await interaction.response.defer(ephemeral=True, thinking=True)
            return await send_result(interaction, "movesets", args)
        if selected in {"moveset", "vault_moveset"}:
            if not name or (selected == "moveset" and not guild_id) or (selected == "vault_moveset" and not user_id):
                return await interaction.response.send_message("Enter the required server/user ID and exact Move Set name.", ephemeral=True)
            if selected == "vault_moveset":
                args.update({"scope": "vault", "owner": user_id})
            await interaction.response.defer(ephemeral=True, thinking=True)
            return await send_result(interaction, "moveset", args)
        if selected.startswith("moveset_"):
            if not guild_id or not name:
                return await interaction.response.send_message("Enter the server ID and exact Move Set name.", ephemeral=True)
            if selected == "moveset_rollback":
                parts = extra.split()
                if len(parts) != 2 or parts[1].upper() != "YES":
                    return await interaction.response.send_message("Enter the version followed by YES in the final field (for example: 3 YES).", ephemeral=True)
                try:
                    args["version"] = int(parts[0])
                except ValueError:
                    return await interaction.response.send_message("The first value in the final field must be a version number.", ephemeral=True)
                args["confirm"] = True
            elif selected in CONFIRM:
                if extra.upper() != "YES":
                    return await interaction.response.send_message("Nothing changed. Type YES in the final field to confirm this action.", ephemeral=True)
                args["confirm"] = True
            args["reason"] = "Requested from Discord owner panel"
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                await apply(client, management, str(interaction.user.id), selected, args)
                await interaction.followup.send(f"Completed: {selected.replace('_', ' ')}.", ephemeral=True)
            except (ValueError, KeyError, PermissionError) as problem:
                await interaction.followup.send(str(problem)[:1900], ephemeral=True)
            return
        if selected in {"guild_disable", "guild_enable", "guild_module_set"}:
            if not guild_id or module not in MODULES:
                return await interaction.response.send_message("Enter a server ID and a valid module key.", ephemeral=True)
            if selected == "guild_module_set":
                parts = extra.split()
                if len(parts) != 2 or parts[0].casefold() not in {"on", "off", "true", "false"} or parts[1].upper() != "YES":
                    return await interaction.response.send_message("Enter ON YES or OFF YES in the final field.", ephemeral=True)
                args["enabled"] = parts[0].casefold() in {"on", "true"}
                args["confirm"] = True
            elif selected in CONFIRM:
                if extra.upper() != "YES":
                    return await interaction.response.send_message("Nothing changed. Type YES in the final field to confirm this action.", ephemeral=True)
                args["confirm"] = True
            args["reason"] = "Requested from Discord owner panel"
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                await apply(client, management, str(interaction.user.id), selected, args)
                await interaction.followup.send(f"Completed: {selected.replace('_', ' ')}.", ephemeral=True)
            except (ValueError, KeyError, PermissionError) as problem:
                await interaction.followup.send(str(problem)[:1900], ephemeral=True)
            return
        if selected == "session_revoke":
            if not guild_id or not extra:
                return await interaction.response.send_message("Enter the server ID and session ID in the final field.", ephemeral=True)
            parts = extra.split()
            if len(parts) != 2 or parts[1].upper() != "YES":
                return await interaction.response.send_message("Enter the session ID followed by YES in the final field.", ephemeral=True)
            args["id"] = parts[0]
            args["confirm"] = True
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                await apply(client, management, str(interaction.user.id), selected, args)
                await interaction.followup.send("Builder session revoked.", ephemeral=True)
            except (ValueError, KeyError, PermissionError) as problem:
                await interaction.followup.send(str(problem)[:1900], ephemeral=True)

    class OwnerActionModal(discord.ui.Modal):
        def __init__(self, selected):
            label = dict((value, name) for value, name, _ in ACTIONS).get(selected, selected)
            super().__init__(title=f"{label} · NEXUS"[:45], timeout=300)
            self.selected = selected
            self.guild_id = discord.ui.TextInput(label="Server ID", required=selected not in {"vault_moveset", "movesets"})
            self.user_id = discord.ui.TextInput(label="User ID (if needed)", required=selected in {"player_info", "vault_moveset"})
            self.name = discord.ui.TextInput(label="Move Set name", required=selected in {"moveset", "vault_moveset"} or selected.startswith("moveset_"))
            self.search_text = discord.ui.TextInput(label="Search text or module key", required=False)
            extra_label = "Version / session ID / confirmation"
            self.extra = discord.ui.TextInput(label=extra_label, required=selected in {"moveset_rollback", "session_revoke", "guild_module_set", "guild_disable", "guild_enable", "moveset_disable", "moveset_archive"})
            for item in (self.guild_id, self.user_id, self.name, self.search_text, self.extra):
                self.add_item(item)

        async def on_submit(self, interaction: discord.Interaction):
            values = {
                "guild_id": self.guild_id.value, "user_id": self.user_id.value,
                "name": self.name.value, "search_text": self.search_text.value,
                "module": self.search_text.value, "extra": self.extra.value,
            }
            # Module actions use the search field as the module key.
            await run_action(interaction, self.selected, values)

    class OwnerActionSelect(discord.ui.Select):
        def __init__(self):
            super().__init__(
                placeholder="Choose an owner tool…", min_values=1, max_values=1,
                options=[discord.SelectOption(label=name, value=value, description=desc[:100]) for value, name, desc in ACTIONS],
            )

        async def callback(self, interaction: discord.Interaction):
            if not await allowed(interaction):
                return
            selected = self.values[0]
            if selected in {"status", "guilds", "sessions", "market", "audit"}:
                return await run_action(interaction, selected, {})
            await interaction.response.send_modal(OwnerActionModal(selected))

    class OwnerPanelView(discord.ui.View):
        def __init__(self, owner_id):
            super().__init__(timeout=600)
            self.owner_id = owner_id
            self.add_item(OwnerActionSelect())

        async def interaction_check(self, interaction: discord.Interaction) -> bool:
            if interaction.user.id != self.owner_id or not is_owner(interaction.user.id):
                if not interaction.response.is_done():
                    await interaction.response.send_message("This owner panel is restricted to the NEXUS bot owner.", ephemeral=True)
                return False
            return True

    @app_commands.command(name="owner", description="Open the private NEXUS global Owner Panel.")
    async def owner_command(interaction: discord.Interaction):
        if not await allowed(interaction):
            return
        embed = discord.Embed(
            title="NEXUS Owner Panel",
            description="Choose a global owner tool below. Server changes remain restricted to the NEXUS bot owner.",
            color=discord.Color.from_str("#376794"),
        )
        embed.set_footer(text="Private owner controls · all actions are permission checked")
        await interaction.response.send_message(embed=embed, view=OwnerPanelView(interaction.user.id), ephemeral=True)

    client.tree.add_command(owner_command)
    return owner_command
