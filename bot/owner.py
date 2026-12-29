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
CONFIRM = {"moveset_disable", "moveset_archive", "moveset_rollback", "guild_disable", "session_revoke"}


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


def guild_info(store: dict, client, gid) -> dict:
    config = _find_guild(store, gid)
    live = client.get_guild(int(gid))
    raid = config.get("active_raid") or {}
    return {"id": str(gid), "name": live.name if live else "(bot not in server)",
            "members": live.member_count if live else None,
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


def query(store: dict, client, kind: str, args: dict):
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
        return {"rows": [guild_info(store, client, i) for i in ids if i in _guilds(store)]}
    if kind == "guild":
        return guild_info(store, client, args["guild"])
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
                return query(management.config, client, kind, dict(request.query_params))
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


def install_commands(client, management) -> app_commands.Group:
    group = app_commands.Group(name="owner", description="NEXUS bot owner tools.")

    async def allowed(interaction) -> bool:
        if is_owner(interaction.user.id):
            return True
        await interaction.response.send_message("Only the NEXUS bot owner can use this.", ephemeral=True)
        return False

    async def show(interaction, kind, args):
        if not await allowed(interaction):
            return
        try:
            result = query(management.config, client, kind, args)
        except (ValueError, KeyError) as problem:
            await interaction.response.send_message(str(problem)[:1900], ephemeral=True)
            return
        text = json.dumps(result, indent=2, default=str, ensure_ascii=False)
        if len(text) <= 1900 and "```" not in text:
            await interaction.response.send_message(f"```json\n{text}\n```", ephemeral=True)
        else:
            file = discord.File(io.BytesIO(text.encode()), filename=f"{kind}.json")
            await interaction.response.send_message(file=file, ephemeral=True)

    async def change(interaction, action, args):
        if not await allowed(interaction):
            return
        if action in CONFIRM and args.get("confirm") is not True:
            await interaction.response.send_message("Nothing changed. Run it again with confirm set to True.",
                                                    ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await apply(client, management, str(interaction.user.id), action, args)
            text = f"Done: {action.replace('_', ' ')}."
        except (ValueError, KeyError, PermissionError) as problem:
            text = str(problem)
        await interaction.followup.send(text[:1900], ephemeral=True)

    @group.command(name="status", description="Bot, server, raid and Move Set totals.")
    async def status(interaction: discord.Interaction):
        await show(interaction, "overview", {})

    @group.command(name="guilds", description="All servers NEXUS holds data for.")
    async def guilds(interaction: discord.Interaction):
        await show(interaction, "guilds", {})

    @group.command(name="guild-info", description="One server's modules and raid configuration.")
    async def guild_info_command(interaction: discord.Interaction, guild_id: str):
        await show(interaction, "guild", {"guild": guild_id})

    @group.command(name="guild-disable", description="Disable a module for a server. No data is deleted.")
    async def guild_disable(interaction: discord.Interaction, guild_id: str, module: str, confirm: bool = False):
        await change(interaction, "guild_disable", {"guild": guild_id, "module": module, "confirm": confirm})

    @group.command(name="guild-enable", description="Lift a module you disabled.")
    async def guild_enable(interaction: discord.Interaction, guild_id: str, module: str):
        await change(interaction, "guild_enable", {"guild": guild_id, "module": module})

    @group.command(name="player-info", description="A player's characters, items, coins and Move Sets.")
    async def player(interaction: discord.Interaction, guild_id: str, user_id: str):
        await show(interaction, "player", {"guild": guild_id, "user": user_id})

    @group.command(name="movesets", description="Search Move Sets across every server.")
    async def movesets_command(interaction: discord.Interaction, search_text: str = "", guild_id: str = "",
                               creator_id: str = "", owner_id: str = "", status: str = "",
                               version: str = "", page: int = 1):
        await show(interaction, "movesets", {"q": search_text, "guild": guild_id, "creator": creator_id,
                                             "owner": owner_id, "status": status, "version": version,
                                             "page": page})

    @group.command(name="moveset", description="Source, parsed form, checks, history and owners of a Move Set.")
    async def moveset(interaction: discord.Interaction, guild_id: str, name: str):
        await show(interaction, "moveset", {"guild": guild_id, "name": name})

    @group.command(name="vault-moveset", description="Inspect a Move Set in someone's personal vault.")
    async def vault_moveset(interaction: discord.Interaction, user_id: str, name: str):
        await show(interaction, "moveset", {"scope": "vault", "owner": user_id, "name": name})

    @group.command(name="moveset-disable", description="Stop a Move Set being used. Ownership is unchanged.")
    async def moveset_disable(interaction: discord.Interaction, guild_id: str, name: str,
                              reason: str = "", confirm: bool = False):
        await change(interaction, "moveset_disable",
                     {"guild": guild_id, "name": name, "reason": reason, "confirm": confirm})

    @group.command(name="moveset-archive", description="Archive a Move Set.")
    async def moveset_archive(interaction: discord.Interaction, guild_id: str, name: str,
                              reason: str = "", confirm: bool = False):
        await change(interaction, "moveset_archive",
                     {"guild": guild_id, "name": name, "reason": reason, "confirm": confirm})

    @group.command(name="moveset-restore", description="Re-enable a disabled or archived Move Set.")
    async def moveset_restore(interaction: discord.Interaction, guild_id: str, name: str):
        await change(interaction, "moveset_restore", {"guild": guild_id, "name": name})

    @group.command(name="moveset-rollback", description="Restore an earlier version of a Move Set.")
    async def moveset_rollback(interaction: discord.Interaction, guild_id: str, name: str,
                               version: int, confirm: bool = False):
        await change(interaction, "moveset_rollback",
                     {"guild": guild_id, "name": name, "version": version, "confirm": confirm})

    @group.command(name="sessions", description="Builder sessions across servers.")
    async def sessions(interaction: discord.Interaction):
        await show(interaction, "sessions", {})

    @group.command(name="session-revoke", description="Revoke a builder session.")
    async def session_revoke(interaction: discord.Interaction, guild_id: str, session_id: str,
                             confirm: bool = False):
        await change(interaction, "session_revoke", {"guild": guild_id, "id": session_id, "confirm": confirm})

    @group.command(name="audit", description="Recent owner actions.")
    async def audit_command(interaction: discord.Interaction, search_text: str = ""):
        await show(interaction, "audit", {"q": search_text})

    client.tree.add_command(group)
    return group
