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

from . import server_management as management
from . import echo
from . import archives as archives_code
from . import games as games_code
from . import arena
from . import vault
from . import forge_api
from . import movesets
from . import crafting
from . import market
from . import dev
from . import action_log, builder_sessions
from . import roadmap
from . import community_hub
from . import wrapped
from . import custom_commands
from . import staff_tools
from . import features
from . import raid_channels
from . import owner as owner_code
from .raid_schedule import public_schedule
from . import raid_finder as raid_finder_code
from . import nexus_hub
from .raid_competitions import public_competitions
from .public_api import PublicRateLimiter, public_battle_report, public_raid_finder_posts

client = management.bot
tree = client.tree
echo_module = echo.install(client, management)
archives_module = archives_code.install(client, management)
games_commands = games_code.install(client, management)
raid_finder_group = raid_finder_code.install(client, management)
SITE = os.getenv("SITE_URL", "https://nexus.nexus-bot.workers.dev").rstrip("/")
hub_groups, _send_reminders = community_hub.install(client, management, SITE)
extra_groups = [roadmap.install(client, management, SITE), wrapped.install(client, management),
                custom_commands.install(client, management), *hub_groups]
staff_groups, _expire_lockdowns = staff_tools.install(client, management)
raid_channels.install(client, management, SITE)
management.configure_module_commands(
    management._module_command_templates + [
        copy.deepcopy(archives_module.group),
        copy.deepcopy(archives_module.quote_command),
        copy.deepcopy(archives_module.quote_context),
        *[copy.deepcopy(command) for command in games_commands if command is not None],
        copy.deepcopy(raid_finder_group),
        *[copy.deepcopy(group) for group in [*extra_groups, *staff_groups]],
    ]
)

# The hub decides what Discord actually sees: one compact surface of native UI
# commands (Control Center, Moderation Console, Server Toolkit, Community
# Studio, Setup Console, Raid Console, Archive Library) while the legacy
# command objects above stay available as permission-checked callbacks.
hub = nexus_hub.install(client, management)


def directory_embed(guild: discord.Guild | None = None) -> discord.Embed:
    """Build the central NEXUS directory for /nexus."""
    enabled = management.gcfg(guild.id).get("enabled_modules", {}) if guild else {}
    rows = [
        ("Server Management", "Moderation, automation, welcome cards, tickets, logging, and server tools.", "server_management"),
        ("Echo", "Conversational help and configurable answers.", "echo"),
        ("Games", "Playable boss raids, scheduled lobbies, builders, crates, rewards, and progression.", "games"),
        ("Archive", "Books, notes, pages, and saved knowledge.", "archives"),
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
    embed.set_footer(text="Use /nexus to open the Control Center, or /help for a quick guide to an individual module.")
    return embed


_existing_help = tree.get_command("help")
if _existing_help is not None:
    tree.remove_command("help")
_existing_nexus = tree.get_command("nexus")
if _existing_nexus is not None:
    tree.remove_command("nexus")


@tree.command(name="nexus", description="Open the NEXUS Control Center for this server.")
async def nexus_command(interaction: discord.Interaction) -> None:
    await hub.open_hub(interaction)


@tree.command(name="help", description="Get a quick guide to NEXUS modules.")
@app_commands.describe(module="The module you want help with (leave blank for an overview).")
async def help_command(interaction: discord.Interaction, module: str | None = None) -> None:
    enabled = management.gcfg(interaction.guild.id).get("enabled_modules", {}) if interaction.guild else {}
    guides = {
        "server management": ("Server Management", "Everyday moderation and community tools live in Discord panels: /nexus opens the Control Center, /mod opens the Moderation Console, /server opens lookups and AFK, /community handles suggestions, polls and announcements, and /setup launches AutoMod, Roles, Welcome, Tickets, Events and Logging panels. Deep configuration (module switches, appearance, welcome design, AutoMod tuning) stays on the web dashboard."),
        "echo": ("Echo", "Address Echo by its configured name in chat, then ask about commands, rules, tickets, staff, links, or other configured information. Owners customize its starters and responses on the website."),
        "archives": ("Archive", "/archive list opens the interactive Archive Library where you can read books and quotes in Discord. Use /archive conversation with first and last message links to save a book (Managers can add a cover on the dashboard), /archive search to find records, /archive unshelve to recall a book by name, and /quote or the Quote message app to save quotes."),
        "games": ("Games", "`/raid` opens a lobby in the configured Raid Channel. Players join from the raid post; Raid Managers start the battle, and players use the attack controls. For other actions, run `/raid` and choose an action such as Raid status, Inventory, or Leaderboard. Builder roles create raid content in the Raid Workshop on the NEXUS dashboard."),
    }
    if module:
        key = module.strip().casefold()
        if key not in guides:
            await interaction.response.send_message("I don't recognize that module. Run /nexus to see the module directory.", ephemeral=True)
            return
        title, description = guides[key]
        enabled_key = key.replace(" ", "_")
        status = "Enabled in this server" if enabled.get(enabled_key, False) else "Not enabled in this server"
        embed = discord.Embed(title=f"{title} | Quick guide", description=description, color=discord.Color.blurple())
        embed.add_field(name="Module status", value=status, inline=False)
        embed.add_field(name="Configuration", value=f"[Open the NEXUS dashboard]({SITE_URL}/)", inline=False)
    else:
        active = [
            guides[key][0] for key in guides
            if enabled.get(key.replace(" ", "_"), False)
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
    if isinstance(_command, app_commands.ContextMenu):
        # Context menus live in a separate tree bucket; the hub publishes
        # "Quote message" per guild when Archive is enabled.
        tree.remove_command(_command.name, type=_command.type)
        continue
    if _command.name not in {"help", "nexus"}:
        tree.remove_command(_command.name)

# Global so the owner can use it anywhere; every subcommand checks the owner ID itself.
owner_code.install_commands(client, management)


async def _settle_markets() -> None:
    """Pay out finished auctions even if nobody opens the Black Market page."""
    while True:
        await asyncio.sleep(30)
        try:
            now = time.time()
            changed = False
            for config in list(management.config.get("guilds", {}).values()):
                if isinstance(config, dict) and config.get("black_market"):
                    changed = market.settle(config, now) or changed
            if changed:
                future = management.save_config(management.config)
                if future is not None:
                    await asyncio.wrap_future(future)
        except Exception:
            log.exception("Black Market settlement failed; it will be retried.")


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
    market_task = asyncio.create_task(_settle_markets())
    await asyncio.sleep(0)
    yield
    market_task.cancel()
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
            "is_owner": bool(guild.get("owner")),
            "is_administrator": bool(int(guild.get("permissions", "0") or 0) & 8),
        }
        for guild in manageable
    ]


async def _verify_guild_access(session_data: dict, guild_id: str) -> bool:
    guilds = await _managed_guilds(session_data)
    return any(g["id"] == str(guild_id) for g in guilds)


async def _verify_guild_admin_access(session_data: dict, guild_id: str) -> bool:
    """Verify Games setup access from Discord OAuth permissions, without a bot member lookup."""
    guilds = await _managed_guilds(session_data)
    return any(
        g["id"] == str(guild_id) and (g.get("is_owner") or g.get("is_administrator"))
        for g in guilds
    )


_public_api_limiter = PublicRateLimiter(limit=60, window_seconds=60, max_keys=5000)


def _allow_public_api(request: Request, endpoint: str):
    forwarded = (request.headers.get("cf-connecting-ip") or "").strip()
    remote = request.client.host if request.client else "unknown"
    client_key = (forwarded or remote or "unknown")[:128]
    allowed, retry_after = _public_api_limiter.allow(f"{endpoint}:{client_key}")
    if allowed:
        return None
    return JSONResponse(
        {"detail": "Too many requests. Please wait before trying again."},
        status_code=429,
        headers={"Retry-After": str(retry_after), "Cache-Control": "no-store"},
    )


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


@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    return {"status": "ok", "service": "nexus"}


for _page in ("hub", "roadmap", "community", "guide", "vault", "forge"):
    app.add_api_route(f"/{_page}", lambda page=_page: FileResponse(WEBSITE / f"{page}.html"), include_in_schema=False)


@app.get("/api/public/hub/{guild_id}", include_in_schema=False)
async def public_server_hub(guild_id: str):
    guild = client.get_guild(int(guild_id)) if guild_id.isdecimal() and len(guild_id) <= 25 else None
    config = management.gcfg(guild.id) if guild else {}
    if not any(community_hub.module_on(config, name) for name in ("server_management", "community")):
        return JSONResponse({"detail": "No public page for this server."}, status_code=404)
    return {"guild_name": guild.name, **community_hub.public_hub(config), "recaps": wrapped.public_recaps(config)}


@app.get("/api/public/roadmap/{guild_id}", include_in_schema=False)
async def public_roadmap(guild_id: str):
    guild = client.get_guild(int(guild_id)) if guild_id.isdecimal() and len(guild_id) <= 25 else None
    config = management.gcfg(guild.id) if guild else {}
    if not community_hub.module_on(config, "community") or not features.on(config, "roadmap"):
        return JSONResponse({"detail": "No public roadmap for this server."}, status_code=404)
    return {"guild_name": guild.name, "items": roadmap.public_items(config)}


action_log.install(client, management)
vault.install(app, client, management, _session, _same_origin, _verify_guild_access)


async def _can_forge(session_data: dict, guild_id: str) -> bool:
    config = management.gcfg(int(guild_id))
    if not config.get("enabled_modules", {}).get("games", False):
        return False
    allowed, *_ = await _raid_permission(session_data, guild_id, "techniques", "")
    return allowed


async def _can_code(session_data: dict, guild_id: str) -> bool:
    """Advanced Coding: admins and configured roles keep it; invited builders need allow_code."""
    role = await _role_permission(session_data, guild_id, "techniques", "")
    if role[0]:
        return True
    return builder_sessions.code_allowed(management.gcfg(int(guild_id)), str(session_data["user"]["id"]),
                                         "techniques", RAID_BUILDER_WORKSPACE, time.time())


forge_api.install(app, client, management, _session, _same_origin, _can_forge,
                  lambda data, guild_id: _verify_guild_admin_access(data, guild_id), _can_code)


@app.get("/api/builder-access/{guild_id}", include_in_schema=False)
async def builder_access_summary(guild_id: str, request: Request, response: Response):
    """Which builder destinations this person may open. Every save is still checked on its own."""
    session_data = await _session(request, response)
    if not session_data:
        return JSONResponse({"detail": "Sign in required."}, status_code=401)
    if not (guild_id.isdecimal() and len(guild_id) <= 25) or client.get_guild(int(guild_id)) is None:
        return JSONResponse({"detail": "NEXUS isn't in that server."}, status_code=404)
    allowed = [workspace for workspace in RAID_WORKSPACES
               if (await _raid_permission(session_data, guild_id, workspace, ""))[0]]
    return {"workspaces": allowed, "allow_code": "movesets" in allowed and await _can_code(session_data, guild_id)}
movesets.install(app, client, management, _session, _same_origin)
crafting.install(app, client, management, _session, _same_origin, _verify_guild_admin_access)
market.install(app, client, management, _session, _same_origin, _verify_guild_admin_access)
builder_sessions.install(app, client, management, _session, _same_origin, _verify_guild_admin_access)
dev.install(app, client, management, _session)
owner_code.install_web(app, client, management, _session, _same_origin, WEBSITE)
arena.install(app, client, management, _session, _same_origin)
app.add_api_route("/arena", lambda: FileResponse(WEBSITE / "arena.html"), include_in_schema=False)


@app.get("/auth/discord/login", include_in_schema=False)
async def discord_login(request: Request):
    if not OAUTH_CLIENT_ID or not OAUTH_CLIENT_SECRET or _session_cipher() is None:
        return JSONResponse({"detail": "Discord sign-in is not fully configured. Check the OAuth credentials and NEXUS_SESSION_ENCRYPTION_KEY in the NEXUS service environment."}, status_code=503)
    now = time.time()
    for expired_state, expiry in list(oauth_states.items()):
        if expiry < now:
            oauth_states.pop(expired_state, None)
    state = secrets.token_urlsafe(32)
    oauth_states[state] = now + 600
    return_path = request.query_params.get("next", "/server-management")
    if not return_path.startswith("/") or return_path.startswith("//") or "\\" in return_path:
        return_path = "/server-management"
    oauth_return_paths[state] = return_path
    url = "https://discord.com/oauth2/authorize?" + urlencode({
        "client_id": OAUTH_CLIENT_ID,
        "redirect_uri": OAUTH_REDIRECT_URI,
        "response_type": "code",
        "scope": "identify guilds",
        "state": state,
        "prompt": "consent",
    })
    response = RedirectResponse(url, status_code=302)
    response.set_cookie("nexus_oauth_state", state, httponly=True, secure=_cookie_secure(request), samesite="lax", max_age=600, path="/")
    return response


@app.get("/auth/discord/callback", name="discord_callback", include_in_schema=False)
async def discord_callback(request: Request):
    code = request.query_params.get("code")
    state = request.query_params.get("state")
    saved_state = request.cookies.get("nexus_oauth_state")
    expiry = oauth_states.pop(state or "", 0)
    return_path = oauth_return_paths.pop(state or "", "/server-management")
    if not code or not state or not saved_state or not secrets.compare_digest(state, saved_state) or expiry < time.time():
        return JSONResponse({"detail": "Discord sign-in expired or could not be verified. Please try again."}, status_code=400)
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                "https://discord.com/api/v10/oauth2/token",
                data={
                    "client_id": OAUTH_CLIENT_ID,
                    "client_secret": OAUTH_CLIENT_SECRET,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": OAUTH_REDIRECT_URI,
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
                    detail = "Discord rejected the NEXUS OAuth client credentials. Check the Client ID and Client Secret in Render."
                elif oauth_error in {"invalid_grant", "invalid_request"}:
                    detail = "Discord rejected the sign-in code. Check that the redirect URI exactly matches the Discord Developer Portal and start a fresh sign-in."
                else:
                    detail = "Discord rejected the OAuth token exchange. Check the NEXUS server console logs for the safe OAuth error code."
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



# Raid Workshop permission model.
# NEXUS Bot Owner controls are restricted to Discord user ID 1457242725400444988.
# For each Discord server: the server owner/Administrator has full access,
# Raid Managers manage raid content, and Raid Builder roles create and edit
# content in their assigned workspaces. Only Administrators can delete content,
# edit boss rewards, or change server-wide Raid Setup.
RAID_WORKSPACES = {
    "movesets": ("custom_techniques",),
    "abilities": ("custom_abilities", "custom_synergies"),
    "crates": ("custom_crates",),
    "bosses": ("custom_bosses", "custom_enemies"),
    "recipes": ("custom_recipes",),
    "weapons": ("custom_items",),
    "accessories_titles": ("custom_accessories", "custom_titles", "custom_progression"),
    "affixes": ("custom_affixes",),
}
RAID_BUILDER_WORKSPACE = {
    "movesets": "movesets", "techniques": "movesets",
    "abilities": "abilities", "synergies": "abilities",
    "crates": "crates", "bosses": "bosses", "enemies": "bosses",
    "recipes": "recipes", "items": "weapons", "weapons": "weapons",
    "accessories": "accessories_titles", "titles": "accessories_titles",
    "progression": "accessories_titles", "affixes": "affixes",
    # Old combined workspace URLs remain valid during the transition.
    "combat": "movesets", "loot": "crates", "encounters": "bosses",
}
RAID_ADMIN_BUILDERS = {"rewards", "manage", "setup"}
RAID_BUILDER_KEYS = set(RAID_BUILDER_WORKSPACE) | set(RAID_WORKSPACES) | RAID_ADMIN_BUILDERS | {"simulator"}
RAID_BUILDER_FIELDS = {
    "movesets": {"custom_techniques"},
    "techniques": {"custom_techniques"},  # legacy builder key
    "crates": {"custom_crates"},
    "bosses": {"custom_bosses"},
    "accessories": {"custom_accessories"},
    "abilities": {"custom_abilities", "custom_synergies"},
    "synergies": {"custom_synergies"},
    "items": {"custom_items"},
    "weapons": {"custom_items"},
    "enemies": {"custom_enemies"},
    "recipes": {"custom_recipes"},
    "titles": {"custom_titles"},
    "affixes": {"custom_affixes"},
    "progression": {"custom_progression"},
    "rewards": {"custom_bosses"},
    "manage": {
        "enabled", "display_name", "avatar_url", "announcement_channel_id", "announce_raid_openings",
        "raid_manager_role_ids", "builder_access", "raid_channel_id", "raid_settings",
        "custom_techniques", "custom_crates", "custom_bosses", "custom_accessories",
        "custom_abilities", "custom_synergies", "custom_items", "custom_enemies", "custom_progression",
        "custom_recipes", "custom_titles", "custom_affixes",
    },
}
for _workspace, _fields in RAID_WORKSPACES.items():
    RAID_BUILDER_FIELDS.setdefault(_workspace, set(_fields))
BOSS_REWARD_FIELDS = {
    "coin_reward", "xp_reward", "reroll_chance_pct", "unlock_technique",
    "crate_drop", "crate_drop_chance_pct", "crate_min", "crate_max",
}
BOSS_REWARD_DEFAULTS = {
    "coin_reward": 500, "xp_reward": 350, "reroll_chance_pct": 35, "unlock_technique": "",
    "crate_drop": "", "crate_drop_chance_pct": 0, "crate_min": 1, "crate_max": 2,
}


def _games_access_error(auth_status: int, auth_data, default: str) -> str:
    """Explain why Games access was refused instead of always blaming permissions."""
    if auth_status >= 500:
        return "NEXUS could not verify your server permissions right now. Please try again in a moment."
    detail = auth_data.get("detail") if isinstance(auth_data, dict) else None
    if isinstance(detail, str) and detail.strip():
        return detail.strip()
    return default


async def _raid_permission(session_data: dict, guild_id: str, builder: str, default_message: str):
    """Role-based access first, then a live temporary builder session."""
    result = await _role_permission(session_data, guild_id, builder, default_message)
    if result[0] or not str(guild_id).isdecimal():
        return result
    guild = client.get_guild(int(guild_id))
    uid = str(session_data["user"]["id"])
    if guild is None or guild.get_member(int(uid)) is None:
        return result
    workspaces = builder_sessions.granted(management.gcfg(guild.id), uid, builder, RAID_BUILDER_WORKSPACE, time.time())
    return (True, "builder", workspaces, None, 200) if workspaces else result


async def _role_permission(session_data: dict, guild_id: str, builder: str, default_message: str):
    """Resolve a user's Raid Workshop role for one server.

    Returns (allowed, role, workspaces, message, status_code).
    """
    if await _verify_guild_admin_access(session_data, guild_id):
        return True, "admin", list(RAID_WORKSPACES), None, 200
    key = "manage" if builder == "setup" else builder
    auth_status, auth_data = await _management_request(
        "POST", f"/api/guilds/{guild_id}/builder-access",
        payload={"user_id": session_data["user"]["id"], "builder": key},
    )
    if auth_status != 200:
        return False, None, [], _games_access_error(auth_status, auth_data, default_message), 503 if auth_status >= 500 else 403
    if not isinstance(auth_data, dict) or not auth_data.get("allowed"):
        return False, None, [], _games_access_error(auth_status, auth_data, default_message), 403
    role = auth_data.get("role") if auth_data.get("role") in {"admin", "manager", "builder"} else "builder"
    workspaces = auth_data.get("workspaces") if isinstance(auth_data.get("workspaces"), list) else []
    return True, role, workspaces, None, 200


def _raid_permissions_payload(role: str, workspaces) -> dict:
    is_admin = role == "admin"
    ordered = [ws for ws in ("movesets", "abilities", "crates", "bosses", "recipes", "weapons", "accessories_titles", "affixes") if ws in (workspaces or [])]
    if is_admin:
        ordered = list(RAID_WORKSPACES)
    return {
        "role": role,
        "workspaces": ordered,
        "can_delete": is_admin,
        "can_setup": is_admin,
        "can_edit_rewards": is_admin,
        "can_create_resources": is_admin,
    }


def _library_for(library: dict, workspaces) -> dict:
    keys = {field.removeprefix("custom_") for ws in workspaces for field in RAID_WORKSPACES.get(ws, ())}
    return {key: value for key, value in library.items() if key in keys}


def _changes_code(old_library, new_library) -> bool:
    """True if a save would add, alter or remove any technique's kit (where scripts live)."""
    return any(isinstance(entry, dict) and entry.get("kit") != (old_library.get(name) or {}).get("kit")
               for name, entry in new_library.items())


def _protect_builder_write(field: str, old_value, new_value):
    """Validate a non-administrator content write. Returns (error_message, cleaned_value).

    Raid Builders and Raid Managers can add and edit content, but cannot delete
    or rename existing entries, and cannot change boss rewards.
    """
    if field == "custom_bosses":
        if not isinstance(old_value, list) or not isinstance(new_value, list):
            return "Boss data must be a list.", None
        if any(not isinstance(boss, dict) for boss in new_value):
            return "Every boss entry must be an object.", None
        old_by_name = {}
        for old_boss in old_value:
            if isinstance(old_boss, dict):
                old_by_name.setdefault(str(old_boss.get("name", "")), old_boss)
        new_names = {str(boss.get("name", "")) for boss in new_value}
        for old_name in old_by_name:
            if old_name not in new_names:
                return "Only a server administrator can rename or delete an existing boss. You can edit its settings or add new bosses.", None
        cleaned_list = []
        matched_old = set()
        for boss in new_value:
            name = str(boss.get("name", ""))
            old_boss = old_by_name.get(name)
            if old_boss is not None and name not in matched_old:
                matched_old.add(name)
                if any(old_boss.get(key) != boss.get(key) for key in BOSS_REWARD_FIELDS):
                    return "Only a server administrator can change boss rewards. Ask an administrator to update them in Progression & Rewards.", None
                cleaned = dict(boss)
                for key in BOSS_REWARD_FIELDS:
                    if key in old_boss:
                        cleaned[key] = copy.deepcopy(old_boss[key])
                cleaned_list.append(cleaned)
            else:
                cleaned = dict(boss)
                # New bosses created by builders start with the standard reward defaults.
                for key, value in BOSS_REWARD_DEFAULTS.items():
                    cleaned[key] = value
                cleaned_list.append(cleaned)
        return None, cleaned_list
    if not isinstance(old_value, dict) or not isinstance(new_value, dict):
        return "That library must be an object keyed by an ID.", None
    if any(key not in new_value for key in old_value):
        return "Only a server administrator can delete or rename existing content. You can edit its details instead.", None
    return None, new_value


@app.get("/api/dashboard/guilds/{guild_id}/config", include_in_schema=False)
async def dashboard_guild_config(request: Request, guild_id: str, response: Response):
    session_data = await _session(request, response)
    if not session_data:
        return JSONResponse({"detail": "Sign in required."}, status_code=401)
    try:
        builder = (request.query_params.get("workspace") or request.query_params.get("builder") or "").strip()
        admin_games = request.query_params.get("admin") == "games"
        role = None
        permissions = None
        if builder:
            if builder == "simulator":
                allowed, role, workspaces, message, error_status = await _raid_permission(
                    session_data, guild_id, builder,
                    "You must be a member of this server to use its raid simulator.",
                )
                if not allowed:
                    return JSONResponse({"detail": message}, status_code=error_status)
            else:
                if builder not in RAID_BUILDER_KEYS:
                    return JSONResponse({"detail": "Invalid builder context."}, status_code=400)
                allowed, role, workspaces, message, error_status = await _raid_permission(
                    session_data, guild_id, builder,
                    "You do not have permission to open this builder in this server.",
                )
                if not allowed:
                    return JSONResponse({"detail": message}, status_code=error_status)
            permissions = _raid_permissions_payload(role, workspaces)
        elif admin_games:
            if not await _verify_guild_admin_access(session_data, guild_id):
                return JSONResponse({"detail": "Only this server's owner or an Administrator can access Games setup."}, status_code=403)
            role = "admin"
            permissions = _raid_permissions_payload("admin", list(RAID_WORKSPACES))
        elif not await _verify_guild_access(session_data, guild_id):
            return JSONResponse({"detail": "You do not have Manage Server permission in this server."}, status_code=403)
        status, payload = await _management_request(
            "GET", f"/api/guilds/{guild_id}/config", params={"user_id": session_data["user"]["id"]},
        )
        if status == 200 and isinstance(payload, dict):
            if builder == "simulator":
                # The simulator is read-only and available to verified server members.
                # Return only the server label, Games-enabled flag, and raid library.
                payload = {
                    "guild": payload.get("guild"),
                    "modules": {"games": bool((payload.get("modules") or {}).get("games", False))},
                    "raid_library": payload.get("raid_library", {}),
                    "permissions": permissions,
                }
            elif builder and role != "admin":
                # Builders and Raid Managers only receive what the Raid Workshop
                # needs: raid content, this server's channels/roles, and their
                # permission summary. Other module settings and archives stay private.
                identity = ((payload.get("games") or {}).get("identity")) or {"display_name": "Games", "avatar_url": None}
                payload = {
                    "guild": payload.get("guild"),
                    "bot_permissions": payload.get("bot_permissions"),
                    "modules": {"games": bool((payload.get("modules") or {}).get("games", False))},
                    "channels": payload.get("channels", []),
                    "roles": payload.get("roles", []),
                    "raid_library": _library_for(payload.get("raid_library", {}), permissions["workspaces"]),
                    "games": {"identity": identity, "raid_config": {}},
                    "permissions": permissions,
                }
            elif builder or admin_games:
                payload["permissions"] = permissions
            elif request.query_params.get("admin") != "games":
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
        if not isinstance(body, dict) or body.get("section") not in {"modules", "automod", "tickets", "welcome", "logs", "identity", "community", "voice", "security", "verification", "roles_settings", "general", "echo", "archives", "games"}:
            return JSONResponse({"detail": "Unknown dashboard section."}, status_code=400)
        section = body["section"]
        values = body.get("values")
        if not isinstance(values, dict):
            return JSONResponse({"detail": "Settings payload must be an object."}, status_code=400)
        builder = str(body.get("builder") or "")
        if section == "games":
            if builder == "simulator":
                return JSONResponse({"detail": "The raid simulator is read-only."}, status_code=403)
            if builder:
                if builder not in RAID_BUILDER_KEYS:
                    return JSONResponse({"detail": "Invalid builder context."}, status_code=400)
                allowed, role, _workspaces, message, error_status = await _raid_permission(
                    session_data, guild_id, builder,
                    "You do not have permission to edit this builder in this server.",
                )
                if not allowed:
                    return JSONResponse({"detail": message}, status_code=error_status)
            else:
                allowed, role, _workspaces, message, error_status = await _raid_permission(
                    session_data, guild_id, "manage",
                    "Only this server's owner or an Administrator can change Games setup.",
                )
                if not allowed:
                    return JSONResponse({"detail": message}, status_code=error_status)
            key = "manage" if builder in {"setup", ""} else builder
            if set(values) - RAID_BUILDER_FIELDS[key]:
                return JSONResponse({"detail": "This builder cannot modify those settings. Only Games administrators can edit existing content or configure raids."}, status_code=403)
            if builder and role != "admin":
                # Builders and Raid Managers may add and edit content, but deletion,
                # renaming, rewards, and setup remain administrator-only.
                current_status, current_config = await _management_request("GET", f"/api/guilds/{guild_id}/config")
                if current_status != 200:
                    return JSONResponse({"detail": "Could not verify the existing builder data before saving."}, status_code=503)
                old_library = current_config.get("raid_library", {}) if isinstance(current_config, dict) else {}
                values = dict(values)
                for field in list(values):
                    if not field.startswith("custom_"):
                        continue
                    library_key = field.removeprefix("custom_")
                    old_value = old_library.get(library_key, [] if field == "custom_bosses" else {})
                    error, cleaned_value = _protect_builder_write(field, old_value, values[field])
                    if error:
                        return JSONResponse({"detail": error}, status_code=403)
                    if field == "custom_techniques" and _changes_code(old_value, cleaned_value) \
                            and not await _can_code(session_data, guild_id):
                        return JSONResponse({"detail": "Your invitation doesn't include Advanced Coding."}, status_code=403)
                    if field == "custom_recipes":
                        try:
                            for name, made in cleaned_value.items():
                                if made != old_value.get(name):
                                    crafting.recipe({**made, "name": name})
                        except (KeyError, TypeError, ValueError, AttributeError):
                            return JSONResponse({"detail": "A recipe needs ingredients, quantities and a result."}, status_code=400)
                    values[field] = cleaned_value
            elif builder == "rewards" and "custom_bosses" in values:
                current_status, current_config = await _management_request("GET", f"/api/guilds/{guild_id}/config")
                if current_status != 200:
                    return JSONResponse({"detail": "Could not verify the existing boss data before saving."}, status_code=503)
                old_bosses = current_config.get("raid_library", {}).get("bosses", [])
                new_bosses = values["custom_bosses"]
                if not isinstance(old_bosses, list) or not isinstance(new_bosses, list):
                    return JSONResponse({"detail": "Boss data must be a list."}, status_code=400)
                if len(old_bosses) != len(new_bosses):
                    return JSONResponse({"detail": "The Rewards panel cannot add or remove bosses."}, status_code=403)
                for old_boss, new_boss in zip(old_bosses, new_bosses):
                    if not isinstance(old_boss, dict) or not isinstance(new_boss, dict):
                        return JSONResponse({"detail": "Invalid boss entry."}, status_code=400)
                    if any(old_boss.get(k) != new_boss.get(k) for k in old_boss.keys() | new_boss.keys() if k not in BOSS_REWARD_FIELDS):
                        return JSONResponse({"detail": "The Rewards panel can only change boss reward fields."}, status_code=403)
        elif not await _verify_guild_access(session_data, guild_id):
            return JSONResponse({"detail": "You do not have Manage Server permission in this server."}, status_code=403)
        status, payload = await _management_request(
            "PUT", f"/api/guilds/{guild_id}/{section}", payload=values
        )
        if status == 200:
            await action_log.record(management, client.get_guild(int(guild_id)), "Website settings saved",
                                    f"**Section:** {section}\n**Changed:** {', '.join(sorted(values))[:1500]}\n"
                                    f"**By:** <@{session_data['user']['id']}>")
        return JSONResponse(payload, status_code=status)
    except Exception:
        log.exception("Dashboard config update failed")
        return JSONResponse({"detail": "Could not save these settings."}, status_code=502)


@app.get("/api/public/raid-finder/{guild_id}", include_in_schema=False)
async def public_raid_finder(guild_id: str, request: Request):
    """Return a privacy-safe snapshot of open, server-scoped LFG posts."""
    limited = _allow_public_api(request, "raid-finder")
    if limited:
        return limited
    if not guild_id.isdigit() or len(guild_id) > 25:
        return JSONResponse({"detail": "Server not found."}, status_code=404)
    try:
        guild = client.get_guild(int(guild_id))
        if guild is None:
            return JSONResponse({"detail": "Server not found."}, status_code=404)
        config = management.gcfg(int(guild_id))
        if not config.get("enabled_modules", {}).get("games", False) or not features.on(config, "raid_finder"):
            return JSONResponse({"detail": "Raid Finder is not enabled in this server."}, status_code=404)
        public_posts = public_raid_finder_posts(config.get("raid_finder_posts", []), now=time.time())
        return {"guild_id": str(guild.id), "guild_name": guild.name, "schedule": public_schedule(config),
            "posts": public_posts[:10]}
    except Exception:
        log.exception("Public Raid Finder board could not be loaded")
        return JSONResponse({"detail": "Raid Finder is temporarily unavailable."}, status_code=503)


@app.get("/api/public/raid-competitions/{guild_id}", include_in_schema=False)
async def public_raid_competitions(guild_id: str, request: Request):
    limited = _allow_public_api(request, "raid-competitions")
    if limited:
        return limited
    if not guild_id.isdigit() or len(guild_id) > 25:
        return JSONResponse({"detail": "Server not found."}, status_code=404)
    guild = client.get_guild(int(guild_id))
    if guild is None:
        return JSONResponse({"detail": "Server not found."}, status_code=404)
    config = management.gcfg(int(guild_id))
    if not config.get("enabled_modules", {}).get("games", False):
        return JSONResponse({"detail": "Games is not enabled in this server."}, status_code=404)
    return JSONResponse({"guild_id": str(guild.id), "guild_name": guild.name, **public_competitions(config)})


@app.get("/api/public/raid-reports/{guild_id}/{report_id}", include_in_schema=False)
async def public_raid_battle_report(guild_id: str, report_id: str, request: Request):
    limited = _allow_public_api(request, "raid-reports")
    if limited:
        return limited
    if not guild_id.isdigit() or not report_id or len(report_id) > 80:
        return JSONResponse({"detail": "Report not found."}, status_code=404)
    guild = client.get_guild(int(guild_id))
    if guild is None:
        return JSONResponse({"detail": "Report not found."}, status_code=404)
    guild_config = management.gcfg(int(guild_id))
    if not guild_config.get("enabled_modules", {}).get("games", False):
        return JSONResponse({"detail": "Report not found."}, status_code=404)
    reports = guild_config.get("raid_battle_reports", [])
    if not isinstance(reports, list):
        return JSONResponse({"detail": "Report not found."}, status_code=404)
    report = next((item for item in reports if isinstance(item, dict) and secrets.compare_digest(str(item.get("id", "")), report_id)), None)
    if report is None:
        return JSONResponse({"detail": "Report not found."}, status_code=404)
    # Return only deliberately public report fields, never raw player IDs or guild config.
    public_fields = ("id", "guild_id", "guild_name", "boss_name", "result", "started_at", "ended_at", "duration_seconds", "rounds", "players", "mvp")
    return JSONResponse(public_battle_report(report))


@app.get("/{asset_path:path}", include_in_schema=False)
async def assets(asset_path: str):
    candidate = (WEBSITE / asset_path).resolve()
    if not candidate.is_relative_to(WEBSITE.resolve()) or not candidate.is_file():
        return JSONResponse({"detail": "Not found"}, status_code=404)
    return FileResponse(candidate)


if __name__ == "__main__":
    uvicorn.run("bot.main:app", host="0.0.0.0", port=PORT)