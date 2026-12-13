import asyncio
import datetime
import copy
import logging
import os
import secrets
import json
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode

import aiohttp
import discord
from discord import app_commands
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
import uvicorn
from dotenv import load_dotenv
from cryptography.fernet import Fernet, InvalidToken

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
WEBSITE = ROOT / "website"
TOKEN = os.getenv("NEXUS_TOKEN")
PORT = int(os.getenv("PORT", "10000"))
SITE_URL = os.getenv("SITE_URL", "https://nexus.nexus-bot.workers.dev").strip().rstrip("/")
OAUTH_CLIENT_ID = os.getenv("DISCORD_OAUTH_CLIENT_ID", "").strip()
OAUTH_CLIENT_SECRET = os.getenv("DISCORD_OAUTH_CLIENT_SECRET", "").strip()
OAUTH_REDIRECT_URI = os.getenv("DISCORD_OAUTH_REDIRECT_URI", f"{SITE_URL}/auth/discord/callback").strip()
SESSION_ENCRYPTION_KEY = os.getenv("NEXUS_SESSION_ENCRYPTION_KEY", "").strip()
SESSION_MAX_AGE = 30 * 24 * 60 * 60
MANAGEMENT_API_URL = "http://127.0.0.1:10001"
MANAGEMENT_API_SECRET = os.getenv("SERVER_MANAGEMENT_API_SECRET", "").strip()
MANAGEMENT_CLIENT_ID = os.getenv("SERVER_MANAGEMENT_CLIENT_ID", "").strip()

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nexus")
oauth_states: dict[str, float] = {}
oauth_return_paths: dict[str, str] = {}
oauth_redirect_uris: dict[str, str] = {}

from . import server_management as management
from . import echo
from . import archives as archives_code
from . import games as games_code
from . import community_modules as community_code

client = management.bot
tree = client.tree
echo_module = echo.install(client, management)
archives_module = archives_code.install(client, management)
games_commands = games_code.install(client, management)
community_commands = community_code.install(client, management)
management.configure_module_commands(
    management._module_command_templates + [
        copy.deepcopy(archives_module.group),
        copy.deepcopy(archives_module.quote_command),
        copy.deepcopy(archives_module.quote_context),
        *[copy.deepcopy(command) for command in games_commands if command is not None],
        *[copy.deepcopy(command) for command in community_commands if command is not None],
    ]
)


def directory_embed(guild: discord.Guild | None = None) -> discord.Embed:
    """Build the central NEXUS directory for /nexus."""
    enabled = management.gcfg(guild.id).get("enabled_modules", {}) if guild else {}
    rows = [
        ("Server Management", "Moderation, automation, welcome cards, tickets, logging, and server tools.", "server_management"),
        ("Echo", "Conversational help and configurable answers.", "echo"),
        ("Archives", "Books, notes, pages, and saved knowledge.", "archives"),
        ("Music", "Voice playback, queues, skip, pause, resume, and playback controls.", "music"),
        ("Memes, Stickers & Emojis", "Safe memes, image posts, and server emoji/sticker directories.", "memes_media"),
        ("Levels & Social", "Chat XP, levels, leaderboards, member profiles, badges, achievements, and reputation.", "levels_social"),
        ("Games", "Playable boss raids, scheduled lobbies, builders, crates, rewards, and progression.", "games"),
    ]
    lines = []
    for title, description, key in rows:
        state = "Available" if guild is None else ("Enabled" if enabled.get(key, False) else "Not enabled")
        lines.append(f"**{title}** · {state}\n{description}")
    embed = discord.Embed(
        title="NEXUS | Your server ecosystem",
        description="\n\n".join(lines) + f"\n\n🌐 [Open the NEXUS dashboard]({SITE_URL}/)",
        color=discord.Color.from_rgb(105, 125, 255),
    )
    embed.set_footer(text="Use /help for a quick guide to an individual module.")
    return embed


_existing_help = tree.get_command("help")
if _existing_help is not None:
    tree.remove_command("help")
_existing_nexus = tree.get_command("nexus")
if _existing_nexus is not None:
    tree.remove_command("nexus")


@tree.command(name="nexus", description="Explore NEXUS and see the modules available in this server.")
async def nexus_command(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(embed=directory_embed(interaction.guild), ephemeral=True)


@tree.command(name="help", description="Get a quick guide to NEXUS modules.")
@app_commands.describe(module="The module you want help with (leave blank for an overview).")
async def help_command(interaction: discord.Interaction, module: str | None = None) -> None:
    enabled = management.gcfg(interaction.guild.id).get("enabled_modules", {}) if interaction.guild else {}
    guides = {
        "server management": ("Server Management", "Moderation, AutoMod, welcome cards, tickets, logging, roles, voice, and server utilities. Configure it on the NEXUS website; use its published slash commands for everyday actions."),
        "echo": ("Echo", "Address Echo by its configured name in chat, then ask about commands, rules, tickets, staff, links, or other configured information. Owners customize its starters and responses on the website."),
        "archives": ("Archives", "Use /archive conversation with first and last message links to save a named conversation book. Add its cover in the Archives dashboard, then recall it by page name with /archive unshelve. Use /quote or the Quote message context menu to save quotes. Search, view, list, and delete saved records with /archive."),
        "music": ("Music", "Use /music play to search for a track or paste a supported URL. Use /music queue, /music skip, /music pause, /music resume, and /music stop to control playback. Save, list, play, and delete server playlists with /music playlist_save, /music playlist_list, /music playlist_play, and /music playlist_delete. The bot needs voice permissions, FFmpeg, and voice dependencies on its host."),
        "memes, stickers & emojis": ("Memes, Stickers & Emojis", "Use /media meme for a family-friendly meme and /media post to publish an uploaded image. Use /media emojis and /media stickers to browse server media. Members with Manage Emojis and Stickers can use /media emoji_add, /media emoji_remove, /media sticker_add, and /media sticker_remove."),
        "levels & social": ("Levels & Social", "Chat earns XP once per minute. Enable Message Content Intent in the Discord Developer Portal. Use /social rank, /social leaderboard, /social profile, /social rep, and /social achievements for progress, badges, and milestones."),
        "games": ("Games", "Use /raid open to create a lobby, /raid join to enter, /raid start to begin, and /raid attack [technique] to fight. Use /raid status, /raid stats, /raid inventory, /raid open_crate, and /raid leaderboard for progress and rewards. Raid Managers and administrators control lobbies; configured Builder roles create new raid content."),
    }
    if module:
        key = module.strip().casefold()
        if key not in guides:
            await interaction.response.send_message("I don't recognize that module. Run /nexus to see the module directory.", ephemeral=True)
            return
        title, description = guides[key]
        enabled_key = {
            "memes, stickers & emojis": "memes_media",
            "levels & social": "levels_social",
        }.get(key, key.replace(" ", "_"))
        status = "Enabled in this server" if enabled.get(enabled_key, False) else "Not enabled in this server"
        embed = discord.Embed(title=f"{title} | Quick guide", description=description, color=discord.Color.blurple())
        embed.add_field(name="Module status", value=status, inline=False)
        embed.add_field(name="Configuration", value=f"[Open the NEXUS dashboard]({SITE_URL}/)", inline=False)
    else:
        active = [
            guides[key][0] for key in guides
            if enabled.get({
                "memes, stickers & emojis": "memes_media",
                "levels & social": "levels_social",
            }.get(key, key.replace(" ", "_")), False)
        ]
        embed = discord.Embed(
            title="NEXUS | Quick help",
            description=("Enabled modules: " + ", ".join(active) if active else "No modules are enabled in this server yet.") +
                        "\n\nUse `/help module:<name>` for a quick guide, or `/nexus` for the full directory.",
            color=discord.Color.blurple(),
        )
        for key, (title, description) in guides.items():
            if enabled.get(key.replace(" ", "_"), False):
                embed.add_field(name=title, value=description, inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


# Core moderation commands are always globally available, independent of optional modules.
# server_management registers legacy moderation commands during import; remove those
# root commands first so the always-available NEXUS versions below can replace them.
for _core_name in ("ban", "kick", "mute"):
    if tree.get_command(_core_name) is not None:
        tree.remove_command(_core_name)

def _core_mod_check():
    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            raise app_commands.CheckFailure("This command can only be used inside a server.")
        return True
    return app_commands.check(predicate)


@tree.command(name="ban", description="Ban a member from this server.")
@app_commands.describe(member="The member to ban", reason="Why this member is being banned")
@app_commands.default_permissions(ban_members=True)
@_core_mod_check()
async def core_ban(interaction: discord.Interaction, member: discord.Member, reason: str = "No reason provided") -> None:
    guild = interaction.guild
    actor = interaction.user
    if guild.owner_id != actor.id and not actor.guild_permissions.ban_members:
        await interaction.response.send_message("You need the Ban Members permission to use this command.", ephemeral=True)
        return
    if member.id == actor.id or member.id == client.user.id:
        await interaction.response.send_message("You cannot ban yourself or NEXUS.", ephemeral=True)
        return
    if member.top_role >= actor.top_role and guild.owner_id != actor.id:
        await interaction.response.send_message("You cannot ban a member with an equal or higher role.", ephemeral=True)
        return
    if member.top_role >= guild.me.top_role:
        await interaction.response.send_message("Move the NEXUS bot role above this member before banning them.", ephemeral=True)
        return
    cfg = management.gcfg(guild.id)
    moderation = cfg.get("core_moderation", {}) if isinstance(cfg.get("core_moderation"), dict) else {}
    template = str(moderation.get("ban_message") or "You have been banned from {server}.\nReason: {reason}")
    try:
        dm_text = template.format(server=guild.name, reason=reason, moderator=actor.display_name)
    except (KeyError, ValueError):
        dm_text = f"You have been banned from {guild.name}.\nReason: {reason}"
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        await member.send(dm_text[:1900])
    except (discord.Forbidden, discord.HTTPException):
        pass
    try:
        await guild.ban(member, reason=f"{reason} | Moderator: {actor} ({actor.id})", delete_message_seconds=0)
        await interaction.followup.send(f"🔨 Banned **{discord.utils.escape_markdown(member.display_name)}**.", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("I do not have permission to ban that member.", ephemeral=True)
    except discord.HTTPException:
        await interaction.followup.send("Discord could not complete the ban. Please try again.", ephemeral=True)


@tree.command(name="kick", description="Kick a member from this server.")
@app_commands.describe(member="The member to kick", reason="Why this member is being kicked")
@app_commands.default_permissions(kick_members=True)
@_core_mod_check()
async def core_kick(interaction: discord.Interaction, member: discord.Member, reason: str = "No reason provided") -> None:
    guild = interaction.guild
    actor = interaction.user
    if guild.owner_id != actor.id and not actor.guild_permissions.kick_members:
        await interaction.response.send_message("You need the Kick Members permission to use this command.", ephemeral=True)
        return
    if member.id == actor.id or member.id == client.user.id:
        await interaction.response.send_message("You cannot kick yourself or NEXUS.", ephemeral=True)
        return
    if member.top_role >= actor.top_role and guild.owner_id != actor.id:
        await interaction.response.send_message("You cannot kick a member with an equal or higher role.", ephemeral=True)
        return
    if member.top_role >= guild.me.top_role:
        await interaction.response.send_message("Move the NEXUS bot role above this member before kicking them.", ephemeral=True)
        return
    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await member.kick(reason=f"{reason} | Moderator: {actor} ({actor.id})")
        await interaction.followup.send(f"👢 Kicked **{discord.utils.escape_markdown(member.display_name)}**.", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("I do not have permission to kick that member.", ephemeral=True)
    except discord.HTTPException:
        await interaction.followup.send("Discord could not complete the kick. Please try again.", ephemeral=True)


@tree.command(name="mute", description="Temporarily timeout a member.")
@app_commands.describe(member="The member to mute", minutes="Timeout duration in minutes (1–40320)", reason="Why this member is being muted")
@app_commands.default_permissions(moderate_members=True)
@_core_mod_check()
async def core_mute(interaction: discord.Interaction, member: discord.Member, minutes: app_commands.Range[int, 1, 40320], reason: str = "No reason provided") -> None:
    guild = interaction.guild
    actor = interaction.user
    if guild.owner_id != actor.id and not actor.guild_permissions.moderate_members:
        await interaction.response.send_message("You need the Moderate Members permission to use this command.", ephemeral=True)
        return
    if member.id == actor.id or member.id == client.user.id:
        await interaction.response.send_message("You cannot mute yourself or NEXUS.", ephemeral=True)
        return
    if member.top_role >= actor.top_role and guild.owner_id != actor.id:
        await interaction.response.send_message("You cannot mute a member with an equal or higher role.", ephemeral=True)
        return
    if member.top_role >= guild.me.top_role:
        await interaction.response.send_message("Move the NEXUS bot role above this member before muting them.", ephemeral=True)
        return
    try:
        await member.timeout(datetime.timedelta(minutes=int(minutes)), reason=f"{reason} | Moderator: {actor} ({actor.id})")
        await interaction.response.send_message(f"🔇 Timed out **{discord.utils.escape_markdown(member.display_name)}** for **{minutes} minute(s)**.", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message("I need the Moderate Members permission to mute that member.", ephemeral=True)
    except discord.HTTPException:
        await interaction.response.send_message("Discord could not apply the timeout. Please try again.", ephemeral=True)


# SERVER MANAGEMENT commands are registered only in guilds where the module is enabled.
# Keep /nexus and /help as the only global commands; modules publish their own commands per guild.
# SERVER MANAGEMENT keeps its own import-time command snapshot. Remove those
# commands from the global tree so only NEXUS /help is globally published.
for _command in list(tree.get_commands()):
    if _command.name not in {"help", "nexus", "ban", "kick", "mute"}:
        tree.remove_command(_command.name)


@client.event
async def on_ready() -> None:
    try:
        synced = await tree.sync()
        log.info("Synced %s global command(s) (NEXUS directory, help, and core moderation).", len(synced))
    except Exception:
        log.exception("Could not sync the global NEXUS directory and help commands.")
    try:
        await management.sync_all_guild_module_commands()
    except Exception:
        log.exception("Could not sync per-server module commands.")
    log.info("NEXUS logged in as %s", client.user)


@client.event
async def on_guild_join(guild: discord.Guild) -> None:
    try:
        await management.sync_guild_module_commands(guild)
    except Exception:
        log.exception("Could not initialize commands for guild %s.", guild.id)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not TOKEN:
        raise RuntimeError("Missing NEXUS_TOKEN environment variable.")
    await management.start_internal_api()
    bot_task = asyncio.create_task(client.start(TOKEN))
    await asyncio.sleep(0)
    yield
    await client.close()
    bot_task.cancel()
    try:
        await bot_task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="NEXUS", docs_url=None, redoc_url=None, lifespan=lifespan)


def _session_cipher():
    if not SESSION_ENCRYPTION_KEY:
        return None
    try:
        return Fernet(SESSION_ENCRYPTION_KEY.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError):
        log.error("NEXUS_SESSION_ENCRYPTION_KEY is not a valid Fernet key.")
        return None


def _cookie_secure(request: Request) -> bool:
    forwarded = request.headers.get('x-forwarded-proto', '').split(',', 1)[0].strip().lower()
    return request.url.scheme == 'https' or forwarded == 'https'


def _seal_session(session_data: dict) -> str:
    cipher = _session_cipher()
    if cipher is None:
        raise RuntimeError("Persistent sign-in is not configured. Set NEXUS_SESSION_ENCRYPTION_KEY.")
    return cipher.encrypt(json.dumps(session_data, separators=(",", ":")).encode("utf-8")).decode("ascii")


async def _session(request: Request, response: Response) -> dict | None:
    token = request.cookies.get("nexus_session", "")
    cipher = _session_cipher()
    if not token or cipher is None:
        return None
    try:
        session_data = json.loads(cipher.decrypt(token.encode("ascii"), ttl=SESSION_MAX_AGE).decode("utf-8"))
    except (InvalidToken, ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
        response.delete_cookie("nexus_session", path="/")
        return None
    if not isinstance(session_data, dict) or not session_data.get("refresh_token"):
        response.delete_cookie("nexus_session", path="/")
        return None
    if float(session_data.get("expires_at", 0)) <= time.time() + 60:
        try:
            async with aiohttp.ClientSession() as client_session:
                async with client_session.post(
                    "https://discord.com/api/v10/oauth2/token",
                    data={
                        "client_id": OAUTH_CLIENT_ID,
                        "client_secret": OAUTH_CLIENT_SECRET,
                        "grant_type": "refresh_token",
                        "refresh_token": session_data["refresh_token"],
                    },
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as refresh_response:
                    refreshed = await refresh_response.json(content_type=None)
                    if refresh_response.status != 200:
                        log.warning("Discord refresh token was rejected (HTTP %s).", refresh_response.status)
                        response.delete_cookie("nexus_session", path="/")
                        return None
            session_data["access_token"] = refreshed["access_token"]
            session_data["refresh_token"] = refreshed.get("refresh_token", session_data["refresh_token"])
            session_data["expires_at"] = time.time() + int(refreshed.get("expires_in", 3600))
            response.set_cookie(
                "nexus_session", _seal_session(session_data), httponly=True, secure=_cookie_secure(request),
                samesite="lax", max_age=SESSION_MAX_AGE, path="/"
            )
        except Exception:
            log.exception("Could not refresh the remembered Discord session.")
            response.delete_cookie("nexus_session", path="/")
            return None
    return session_data


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return False
    forwarded_host = request.headers.get("x-forwarded-host", "").split(",", 1)[0].strip()
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
    if forwarded_host and forwarded_proto in {"http", "https"}:
        expected_origin = f"{forwarded_proto}://{forwarded_host}"
        return origin.rstrip("/") == expected_origin.rstrip("/")
    return origin.rstrip("/") == str(request.base_url).rstrip("/")


# Discord OAuth guild data is requested once by the server picker and again
# immediately by the selected-server settings route. Cache the permission
# snapshot briefly so that normal navigation does not issue duplicate API calls.
_guild_list_cache: dict[str, tuple[float, list[dict]]] = {}
_GUILD_LIST_CACHE_SECONDS = 20


async def _discord_api(path: str, access_token: str, params: dict | None = None):
    # Discord may briefly rate-limit the OAuth guild endpoint. Retry only 429s,
    # honoring retry_after, and never log or expose the bearer token.
    for attempt in range(3):
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"https://discord.com/api/v10{path}",
                params=params,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as response:
                payload = await response.json(content_type=None)
                if response.status != 429 or attempt == 2:
                    return response.status, payload
                retry_after = payload.get("retry_after", 1) if isinstance(payload, dict) else 1
                try:
                    delay = min(max(float(retry_after), 0.25), 5.0)
                except (TypeError, ValueError):
                    delay = 1.0
        await asyncio.sleep(delay)


async def _managed_guilds(session_data: dict) -> list[dict]:
    user_id = str(session_data.get("user", {}).get("id", ""))
    cached = _guild_list_cache.get(user_id)
    if cached and cached[0] > time.monotonic():
        guilds = copy.deepcopy(cached[1])
    else:
        # Discord returns at most 200 guilds per request. Follow the snowflake
        # cursor so users with larger server lists do not silently lose entries.
        guilds = []
        before = None
        while True:
            params = {"limit": 200}
            if before:
                params["before"] = before
            status, page = await _discord_api(
                "/users/@me/guilds", session_data["access_token"], params=params
            )
            if status != 200 or not isinstance(page, list):
                detail = page.get("message", "unexpected response") if isinstance(page, dict) else "unexpected response"
                log.warning(
                    "Discord OAuth guild lookup failed: user_id=%s status=%s detail=%s",
                    user_id or "unknown", status, str(detail)[:160],
                )
                if status == 401:
                    raise RuntimeError("Your Discord sign-in has expired. Please sign out and sign in again.")
                if status == 429:
                    raise RuntimeError("Discord is rate-limiting the server list. Please retry in a few seconds.")
                raise RuntimeError(f"Discord server-list lookup failed (HTTP {status}). Please retry.")
            if not page:
                break
            guilds.extend(page)
            next_before = str(page[-1].get("id", ""))
            if len(page) < 200 or not next_before or next_before == before:
                break
            before = next_before
        if user_id:
            _guild_list_cache[user_id] = (
                time.monotonic() + _GUILD_LIST_CACHE_SECONDS,
                copy.deepcopy(guilds),
            )

    manageable = []
    for guild in guilds:
        try:
            permissions = int(guild.get("permissions", "0"))
        except (TypeError, ValueError):
            permissions = 0
        if guild.get("owner") or permissions & (8 | 32):
            guild_id = str(guild.get("id", ""))
            if guild_id:
                manageable.append(guild)

    manageable = [guild for guild in manageable if client.get_guild(int(guild["id"])) is not None]
    return [
        {
            "id": str(guild["id"]),
            "name": guild.get("name", "Unknown server"),
            "icon": guild.get("icon"),
        }
        for guild in manageable
    ]


async def _verify_guild_access(session_data: dict, guild_id: str) -> bool:
    guilds = await _managed_guilds(session_data)
    return any(g["id"] == str(guild_id) for g in guilds)


_management_api_metrics = {
    "total": 0, "success": 0, "client_errors": 0, "server_errors": 0,
    "rate_limited": 0, "last_status": None, "last_at": None,
    "active": 0, "waiting": 0, "max_active": 0, "latency_ms": 0,
    "recent": deque(maxlen=20),
}

_management_request_slots = asyncio.Semaphore(3)

async def _management_request(method: str, path: str, *, params=None, payload=None):
    if not MANAGEMENT_API_URL:
        return 503, {"detail": "NEXUS internal module API is not available."}
    metrics = _management_api_metrics
    queued_at = time.monotonic()
    metrics["waiting"] += 1
    acquired = False
    try:
        async with _management_request_slots:
            acquired = True
            metrics["waiting"] = max(0, metrics["waiting"] - 1)
            metrics["active"] += 1
            metrics["max_active"] = max(metrics["max_active"], metrics["active"])
            started = time.monotonic()
            async with aiohttp.ClientSession() as session:
                # Retry only idempotent reads. Never replay writes whose outcome
                # may already have been applied by the module API.
                attempts = 2 if method.upper() in {"GET", "HEAD"} else 1
                for attempt in range(attempts):
                    async with session.request(
                        method, f"{MANAGEMENT_API_URL}{path}", params=params, json=payload,
                        headers={"X-Server-Management-Key": MANAGEMENT_API_SECRET},
                        timeout=aiohttp.ClientTimeout(total=60),
                    ) as response:
                        raw_body = await response.text()
                        if not raw_body.strip():
                            data = {}
                        else:
                            try:
                                data = json.loads(raw_body)
                            except (json.JSONDecodeError, TypeError):
                                data = {"detail": raw_body.strip()[:500]}
                        if not isinstance(data, (dict, list)):
                            data = {"detail": str(data)[:500]}
                        status = response.status
                        if attempt + 1 < attempts and status in {429, 502, 503, 504}:
                            try:
                                delay = min(3.0, max(0.25, float(response.headers.get("Retry-After", ""))))
                            except (TypeError, ValueError):
                                delay = 0.75
                            await asyncio.sleep(delay)
                            continue
                        break
            elapsed_ms = round((time.monotonic() - started) * 1000)
            metrics["latency_ms"] = elapsed_ms
            metrics["total"] += 1
            metrics["last_status"] = status
            metrics["last_at"] = int(time.time())
            if 200 <= status < 400:
                metrics["success"] += 1
            elif status == 429:
                metrics["rate_limited"] += 1
            elif status >= 500:
                metrics["server_errors"] += 1
            else:
                metrics["client_errors"] += 1
            metrics["recent"].appendleft({
                "method": method.upper(), "route": path.split("?", 1)[0],
                "status": status, "at": int(time.time()), "latency_ms": elapsed_ms,
            })
            return status, data
    except asyncio.TimeoutError:
        metrics["server_errors"] += 1
        metrics["total"] += 1
        metrics["last_status"] = 504
        metrics["last_at"] = int(time.time())
        metrics["recent"].appendleft({
            "method": method.upper(), "route": path.split("?", 1)[0],
            "status": 504, "at": int(time.time()), "latency_ms": round((time.monotonic() - queued_at) * 1000),
        })
        return 504, {"detail": "The module API request timed out while waiting or processing."}
    except aiohttp.ClientError as exc:
        metrics["server_errors"] += 1
        metrics["total"] += 1
        metrics["last_status"] = 502
        metrics["last_at"] = int(time.time())
        metrics["recent"].appendleft({
            "method": method.upper(), "route": path.split("?", 1)[0],
            "status": 502, "at": int(time.time()), "latency_ms": round((time.monotonic() - queued_at) * 1000),
        })
        return 502, {"detail": f"Could not reach the module API: {str(exc)[:240]}"}
    finally:
        if acquired:
            metrics["active"] = max(0, metrics["active"] - 1)
        else:
            metrics["waiting"] = max(0, metrics["waiting"] - 1)


@app.get("/", include_in_schema=False)
async def homepage():
    return FileResponse(WEBSITE / "index.html")


@app.get("/server-management", include_in_schema=False)
async def server_management_page():
    return FileResponse(WEBSITE / "server-management.html")


@app.get("/echo", include_in_schema=False)
async def echo_page():
    return FileResponse(WEBSITE / "echo.html")


@app.get("/archives", include_in_schema=False)
async def archives_page():
    return FileResponse(WEBSITE / "archives.html")

@app.get("/games", include_in_schema=False)
async def games_page():
    return FileResponse(WEBSITE / "games.html")


@app.get("/raids", include_in_schema=False)
async def raids_page():
    return FileResponse(WEBSITE / "raids.html")


@app.get("/community", include_in_schema=False)
async def community_page():
    return FileResponse(WEBSITE / "community.html")


@app.get("/music", include_in_schema=False)
async def music_page():
    return FileResponse(WEBSITE / "music.html")


@app.get("/media", include_in_schema=False)
async def media_page():
    return FileResponse(WEBSITE / "media.html")


@app.get("/levels-social", include_in_schema=False)
async def levels_social_page():
    return FileResponse(WEBSITE / "levels-social.html")


@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    return {"status": "ok", "service": "nexus"}


@app.get("/auth/discord/login", include_in_schema=False)
async def discord_login(request: Request):
    if not OAUTH_CLIENT_ID or not OAUTH_CLIENT_SECRET or _session_cipher() is None:
        return JSONResponse({"detail": "Discord sign-in is not fully configured. Check DISCORD_OAUTH_CLIENT_ID, DISCORD_OAUTH_CLIENT_SECRET, and NEXUS_SESSION_ENCRYPTION_KEY in the Wispbyte service environment."}, status_code=503)
    state = secrets.token_urlsafe(32)
    return_path = request.query_params.get("next", "/server-management")
    if not return_path.startswith("/") or return_path.startswith("//") or "\\" in return_path:
        return_path = "/server-management"
    forwarded_host = request.headers.get("x-forwarded-host", "").split(",", 1)[0].strip()
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
    if forwarded_host and forwarded_proto in {"http", "https"}:
        redirect_uri = f"{forwarded_proto}://{forwarded_host}/auth/discord/callback"
    else:
        redirect_uri = OAUTH_REDIRECT_URI
    state_payload = _session_cipher().encrypt(json.dumps({
        "state": state,
        "return_path": return_path,
        "redirect_uri": redirect_uri,
    }, separators=(",", ":")).encode("utf-8")).decode("ascii")
    url = "https://discord.com/oauth2/authorize?" + urlencode({
        "client_id": OAUTH_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "identify guilds",
        "state": state,
        "prompt": "consent",
    })
    response = RedirectResponse(url, status_code=302)
    response.set_cookie("nexus_oauth_state", state_payload, httponly=True, secure=_cookie_secure(request), samesite="lax", max_age=600, path="/")
    return response


@app.get("/auth/discord/callback", name="discord_callback", include_in_schema=False)
async def discord_callback(request: Request):
    code = request.query_params.get("code")
    state = request.query_params.get("state")
    state_cookie = request.cookies.get("nexus_oauth_state", "")
    try:
        state_data = json.loads(_session_cipher().decrypt(state_cookie.encode("ascii"), ttl=600).decode("utf-8"))
    except (InvalidToken, ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        state_data = {}
    saved_state = str(state_data.get("state", ""))
    return_path = str(state_data.get("return_path", "/server-management"))
    redirect_uri = str(state_data.get("redirect_uri", OAUTH_REDIRECT_URI))
    if not return_path.startswith("/") or return_path.startswith("//") or "\\" in return_path:
        return_path = "/server-management"
    if not code or not state or not saved_state or not secrets.compare_digest(state, saved_state):
        response = JSONResponse({"detail": "Discord sign-in expired or could not be verified. Please start sign-in again."}, status_code=400)
        response.delete_cookie("nexus_oauth_state", path="/", secure=_cookie_secure(request), httponly=True, samesite="lax")
        return response
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                "https://discord.com/api/v10/oauth2/token",
                data={
                    "client_id": OAUTH_CLIENT_ID,
                    "client_secret": OAUTH_CLIENT_SECRET,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as response:
                token_data = await response.json(content_type=None)
            if response.status != 200:
                oauth_error = str(token_data.get("error", "unknown_error"))[:80]
                oauth_description = str(token_data.get("error_description", ""))[:240]
                log.error("Discord OAuth token exchange rejected: status=%s error=%s description=%s", response.status, oauth_error, oauth_description)
                if oauth_error in {"invalid_client", "unauthorized_client"}:
                    detail = "Discord rejected the NEXUS OAuth client credentials. Check DISCORD_OAUTH_CLIENT_ID and DISCORD_OAUTH_CLIENT_SECRET in Wispbyte."
                elif oauth_error in {"invalid_grant", "invalid_request"}:
                    detail = "Discord rejected the sign-in code. Check that the redirect URI exactly matches the Discord Developer Portal and start a fresh sign-in."
                else:
                    detail = "Discord rejected the OAuth token exchange. Check the NEXUS Wispbyte logs for the safe OAuth error code."
                return JSONResponse({"detail": detail}, status_code=502)
            access_token = token_data["access_token"]
            async with session.get(
                "https://discord.com/api/v10/users/@me",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as response:
                user = await response.json(content_type=None)
            if response.status != 200:
                return JSONResponse({"detail": "Could not read your Discord profile."}, status_code=502)
        if not token_data.get("refresh_token"):
            return JSONResponse({"detail": "Discord did not provide a refresh token. Please check the OAuth configuration and try again."}, status_code=502)
        session_data = {
            "access_token": access_token,
            "refresh_token": token_data["refresh_token"],
            "user": user,
            "expires_at": time.time() + int(token_data.get("expires_in", 3600)),
        }
        response = RedirectResponse(return_path, status_code=303)
        response.delete_cookie("nexus_oauth_state", path="/", secure=_cookie_secure(request), httponly=True, samesite="lax")
        response.set_cookie(
            "nexus_session", _seal_session(session_data), httponly=True, secure=_cookie_secure(request),
            samesite="lax", max_age=SESSION_MAX_AGE, path="/"
        )
        return response
    except Exception:
        log.exception("Discord OAuth callback failed")
        return JSONResponse({"detail": "Discord sign-in failed. Please try again."}, status_code=502)


@app.post("/auth/discord/logout", include_in_schema=False)
async def discord_logout(request: Request):
    if not _same_origin(request):
        return JSONResponse({"detail": "Request origin could not be verified."}, status_code=403)
    response = JSONResponse({"ok": True})
    response.delete_cookie("nexus_session", path="/")
    return response


@app.get("/api/dashboard/system-status", include_in_schema=False)
async def dashboard_system_status(request: Request, response: Response, guild_id: str):
    session_data = await _session(request, response)
    if not session_data:
        return JSONResponse({"detail": "Sign in required."}, status_code=401)
    try:
        if not await _verify_guild_access(session_data, guild_id):
            return JSONResponse({"detail": "You do not have Manage Server permission in this server."}, status_code=403)
    except Exception:
        return JSONResponse({"detail": "Could not verify server access."}, status_code=502)
    metrics = _management_api_metrics
    return {
        "scope": "NEXUS dashboard-to-module API",
        "total": metrics["total"], "success": metrics["success"],
        "client_errors": metrics["client_errors"], "server_errors": metrics["server_errors"],
        "rate_limited": metrics["rate_limited"], "last_status": metrics["last_status"],
        "last_at": metrics["last_at"], "recent": list(metrics["recent"]),
        "active": metrics["active"], "waiting": metrics["waiting"],
        "max_active": metrics["max_active"], "latency_ms": metrics["latency_ms"],
        "queue_limit": 3,
    }


@app.get("/api/dashboard/me", include_in_schema=False)
async def dashboard_me(request: Request, response: Response):
    session_data = await _session(request, response)
    if not session_data:
        return JSONResponse({"detail": "Sign in required."}, status_code=401)
    user = session_data["user"]
    avatar = user.get("avatar")
    avatar_url = f"https://cdn.discordapp.com/avatars/{user['id']}/{avatar}.png?size=96" if avatar else f"https://cdn.discordapp.com/embed/avatars/{int(user.get('discriminator', '0')) % 5}.png"
    return {"user": {"id": user["id"], "username": user.get("username"), "global_name": user.get("global_name"), "avatar_url": avatar_url}}


@app.get("/api/dashboard/guilds", include_in_schema=False)
async def dashboard_guilds(request: Request, response: Response):
    session_data = await _session(request, response)
    if not session_data:
        return JSONResponse({"detail": "Sign in required."}, status_code=401)
    try:
        return {"guilds": await _managed_guilds(session_data)}
    except Exception as exc:
        return JSONResponse({"detail": str(exc)}, status_code=502)


@app.get("/api/dashboard/guilds/{guild_id}/config", include_in_schema=False)
async def dashboard_guild_config(request: Request, guild_id: str, response: Response):
    session_data = await _session(request, response)
    if not session_data:
        return JSONResponse({"detail": "Sign in required."}, status_code=401)
    try:
        builder = request.query_params.get("builder", "")
        if builder:
            if builder not in {"techniques", "crates", "bosses", "accessories", "abilities", "synergies", "items", "enemies", "progression", "rewards", "manage"}:
                return JSONResponse({"detail": "Invalid builder context."}, status_code=400)
            auth_status, auth_data = await _management_request("POST", f"/api/guilds/{guild_id}/builder-access", payload={"user_id": session_data["user"]["id"], "builder": builder})
            if auth_status != 200 or not auth_data.get("allowed"):
                return JSONResponse({"detail": "You do not have permission to open this builder in this server."}, status_code=403)
        elif request.query_params.get("admin") == "games":
            auth_status, auth_data = await _management_request("POST", f"/api/guilds/{guild_id}/builder-access", payload={"user_id": session_data["user"]["id"], "builder": "manage"})
            if auth_status != 200 or not auth_data.get("allowed"):
                return JSONResponse({"detail": "Only this server's owner or an Administrator can access Games setup."}, status_code=403)
        elif not await _verify_guild_access(session_data, guild_id):
            return JSONResponse({"detail": "You do not have Manage Server permission in this server."}, status_code=403)
        status, payload = await _management_request(
            "GET", f"/api/guilds/{guild_id}/config", params={"user_id": session_data["user"]["id"]},
        )
        if status == 200 and builder and isinstance(payload, dict):
            library = payload.get("raid_library", {})
            payload["games"] = {"identity": {"display_name": "Games", "avatar_url": None}, "raid_config": {}}
            builder_fields = {
                "techniques": "techniques", "crates": "crates", "accessories": "accessories",
                "abilities": "abilities", "synergies": "synergies", "items": "items",
                "enemies": "enemies", "progression": "progression",
            }
            if builder in builder_fields:
                field = builder_fields[builder]
                payload["raid_library"] = {field: library.get(field, {})}
            elif builder == "bosses":
                reward_fields = {"coin_reward", "xp_reward", "reroll_chance_pct", "unlock_technique", "crate_drop", "crate_drop_chance_pct", "crate_min", "crate_max"}
                safe_bosses = [{k: v for k, v in boss.items() if k not in reward_fields} for boss in library.get("bosses", []) if isinstance(boss, dict)]
                payload["raid_library"] = {"techniques": library.get("techniques", {}), "bosses": safe_bosses}
            elif builder == "rewards":
                payload["raid_library"] = {"bosses": library.get("bosses", [])}
            else:
                payload["raid_library"] = library
        elif status == 200 and request.query_params.get("admin") != "games" and isinstance(payload, dict):
            # Other module dashboards must not expose Games setup or raid content.
            payload["games"] = {"identity": {"display_name": "Games", "avatar_url": None}, "raid_config": {}}
            payload["raid_library"] = {}
        return JSONResponse(payload, status_code=status)
    except Exception:
        log.exception("Dashboard config read failed")
        return JSONResponse({"detail": "Could not load this server's settings."}, status_code=502)


@app.post("/api/dashboard/guilds/{guild_id}/resources", include_in_schema=False)
async def dashboard_create_guild_resource(request: Request, guild_id: str, response: Response):
    session_data = await _session(request, response)
    if not session_data:
        return JSONResponse({"detail": "Sign in required."}, status_code=401)
    if not _same_origin(request):
        return JSONResponse({"detail": "Request origin could not be verified."}, status_code=403)
    try:
        if not await _verify_guild_access(session_data, guild_id):
            return JSONResponse({"detail": "You do not have Manage Server permission in this server."}, status_code=403)
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse({"detail": "Expected a resource type."}, status_code=400)
        status, payload = await _management_request(
            "POST", f"/api/guilds/{guild_id}/resources", payload=body
        )
        return JSONResponse(payload, status_code=status)
    except Exception:
        log.exception("Dashboard resource creation failed")
        return JSONResponse({"detail": "Could not create this server resource."}, status_code=502)


@app.patch("/api/dashboard/guilds/{guild_id}/config", include_in_schema=False)
async def dashboard_update_guild_config(request: Request, guild_id: str, response: Response):
    session_data = await _session(request, response)
    if not session_data:
        return JSONResponse({"detail": "Sign in required."}, status_code=401)
    if not _same_origin(request):
        return JSONResponse({"detail": "Request origin could not be verified."}, status_code=403)
    try:
        body = await request.json()
        if not isinstance(body, dict) or body.get("section") not in {"modules", "automod", "tickets", "welcome", "logs", "identity", "community", "voice", "security", "verification", "roles_settings", "general", "echo", "archives", "games", "community_modules"}:
            return JSONResponse({"detail": "Unknown dashboard section."}, status_code=400)
        builder = body.get("builder", "")
        if body.get("section") == "games" and builder:
            if builder not in {"techniques", "crates", "bosses", "accessories", "abilities", "synergies", "items", "enemies", "progression", "rewards", "manage"}:
                return JSONResponse({"detail": "Invalid builder context."}, status_code=400)
            auth_status, auth_data = await _management_request("POST", f"/api/guilds/{guild_id}/builder-access", payload={"user_id": session_data["user"]["id"], "builder": builder})
            if auth_status != 200 or not auth_data.get("allowed"):
                return JSONResponse({"detail": "You do not have permission to edit this builder in this server."}, status_code=403)
        elif body.get("section") == "games":
            auth_status, auth_data = await _management_request("POST", f"/api/guilds/{guild_id}/builder-access", payload={"user_id": session_data["user"]["id"], "builder": "manage"})
            if auth_status != 200 or not auth_data.get("allowed"):
                return JSONResponse({"detail": "Only this server's owner or an Administrator can change Games setup."}, status_code=403)
        elif not await _verify_guild_access(session_data, guild_id):
            return JSONResponse({"detail": "You do not have Manage Server permission in this server."}, status_code=403)
        values = body.get("values")
        if not isinstance(values, dict):
            return JSONResponse({"detail": "Settings payload must be an object."}, status_code=400)
        if body.get("section") == "games" and builder:
            allowed_fields = {
                "techniques": {"custom_techniques"},
                "crates": {"custom_crates"},
                "bosses": {"custom_bosses"},
                "accessories": {"custom_accessories"},
                "abilities": {"custom_abilities"},
                "synergies": {"custom_synergies"},
                "items": {"custom_items"},
                "enemies": {"custom_enemies"},
                "progression": {"custom_progression"},
                "rewards": {"custom_bosses"},
                "manage": {"display_name", "avatar_url", "announcement_channel_id", "announce_raid_openings", "raid_manager_role_ids", "builder_access", "raid_channel_id", "raid_settings", "custom_techniques", "custom_crates", "custom_bosses", "custom_accessories", "custom_abilities", "custom_synergies", "custom_items", "custom_enemies", "custom_progression"},
            }[builder]
            if set(values) - allowed_fields:
                return JSONResponse({"detail": "This builder cannot modify those settings. Only Games administrators can edit existing content or configure raids."}, status_code=403)
            generic_builder_fields = {"accessories": "custom_accessories", "abilities": "custom_abilities", "synergies": "custom_synergies", "items": "custom_items", "enemies": "custom_enemies", "progression": "custom_progression"}
            if builder in {"techniques", "crates", "bosses"} or builder in generic_builder_fields:
                current_status, current_config = await _management_request("GET", f"/api/guilds/{guild_id}/config")
                if current_status != 200:
                    return JSONResponse({"detail": "Could not verify the existing builder data before saving."}, status_code=503)
                old_library = current_config.get("raid_library", {})
                if builder in generic_builder_fields:
                    field = generic_builder_fields[builder]
                    old_items, new_items = old_library.get(field.removeprefix("custom_"), {}), values.get(field)
                    if not isinstance(old_items, dict) or not isinstance(new_items, dict) or any(k not in new_items or new_items[k] != v for k, v in old_items.items()):
                        return JSONResponse({"detail": "Builder role can only add new entries. Existing content cannot be edited or removed."}, status_code=403)
                elif builder == "techniques":
                    old_items, new_items = old_library.get("techniques", {}), values.get("custom_techniques")
                    if not isinstance(old_items, dict) or not isinstance(new_items, dict) or any(k not in new_items or new_items[k] != v for k, v in old_items.items()):
                        return JSONResponse({"detail": "Builder role can only add new techniques. Existing techniques cannot be edited or removed."}, status_code=403)
                elif builder == "crates":
                    old_items, new_items = old_library.get("crates", {}), values.get("custom_crates")
                    if not isinstance(old_items, dict) or not isinstance(new_items, dict) or any(k not in new_items or new_items[k] != v for k, v in old_items.items()):
                        return JSONResponse({"detail": "Builder role can only add new crates. Existing crates cannot be edited or removed."}, status_code=403)
                else:
                    old_items, new_items = old_library.get("bosses", []), values.get("custom_bosses")
                    if not isinstance(old_items, list) or not isinstance(new_items, list):
                        return JSONResponse({"detail": "Boss data must be a list."}, status_code=400)
                    reward_fields = {"coin_reward", "xp_reward", "reroll_chance_pct", "unlock_technique", "crate_drop", "crate_drop_chance_pct", "crate_min", "crate_max"}
                    safe_existing = [{k: v for k, v in boss.items() if k not in reward_fields} for boss in old_items if isinstance(boss, dict)]
                    if len(safe_existing) != len(old_items) or len(new_items) < len(old_items) or new_items[:len(old_items)] != safe_existing:
                        return JSONResponse({"detail": "Builder role can only add new bosses. Existing bosses cannot be edited or removed."}, status_code=403)
                    # Restore the protected reward values from the server's copy of existing bosses.
                    values["custom_bosses"] = old_items + new_items[len(old_items):]
            if builder in {"bosses", "rewards"} and "custom_bosses" in values:
                current_status, current_config = await _management_request("GET", f"/api/guilds/{guild_id}/config")
                if current_status != 200:
                    return JSONResponse({"detail": "Could not verify the existing boss data before saving."}, status_code=503)
                old_bosses = current_config.get("raid_library", {}).get("bosses", [])
                new_bosses = values["custom_bosses"]
                if not isinstance(old_bosses, list) or not isinstance(new_bosses, list):
                    return JSONResponse({"detail": "Boss data must be a list."}, status_code=400)
                reward_fields = {"coin_reward", "xp_reward", "reroll_chance_pct", "unlock_technique", "crate_drop", "crate_drop_chance_pct", "crate_min", "crate_max"}
                if builder == "rewards":
                    if len(old_bosses) != len(new_bosses):
                        return JSONResponse({"detail": "The Rewards Builder cannot add or remove bosses."}, status_code=403)
                    for old_boss, new_boss in zip(old_bosses, new_bosses):
                        if not isinstance(old_boss, dict) or not isinstance(new_boss, dict):
                            return JSONResponse({"detail": "Invalid boss entry."}, status_code=400)
                        if any(old_boss.get(k) != new_boss.get(k) for k in old_boss.keys() | new_boss.keys() if k not in reward_fields):
                            return JSONResponse({"detail": "The Rewards Builder can only change boss reward fields."}, status_code=403)
                else:
                    for old_boss, new_boss in zip(old_bosses, new_bosses):
                        if not isinstance(old_boss, dict) or not isinstance(new_boss, dict):
                            return JSONResponse({"detail": "Invalid boss entry."}, status_code=400)
                        if any(old_boss.get(k) != new_boss.get(k) for k in reward_fields):
                            return JSONResponse({"detail": "The Boss Builder cannot change reward fields; use Boss Rewards."}, status_code=403)
        section = body["section"]
        status, payload = await _management_request(
            "PUT", f"/api/guilds/{guild_id}/{section}", payload=values
        )
        return JSONResponse(payload, status_code=status)
    except Exception:
        log.exception("Dashboard config update failed")
        return JSONResponse({"detail": "Could not save these settings."}, status_code=502)


@app.get("/{asset_path:path}", include_in_schema=False)
async def assets(asset_path: str):
    candidate = (WEBSITE / asset_path).resolve()
    if not candidate.is_relative_to(WEBSITE.resolve()) or not candidate.is_file():
        return JSONResponse({"detail": "Not found"}, status_code=404)
    return FileResponse(candidate)


if __name__ == "__main__":
    uvicorn.run("bot.main:app", host="0.0.0.0", port=PORT)