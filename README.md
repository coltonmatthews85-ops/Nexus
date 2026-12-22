# NEXUS

NEXUS is the public directory and the single Discord application for the NEXUS ecosystem. SERVER MANAGEMENT is an internal module in the same bot process; it is not a second bot or a separate Render service.

## What's included

- **Public website:** directory and service information in `website/`.
- **Discord directory:** global `/nexus` opens the Control Center and `/help` gives the quick guide.
- **SERVER MANAGEMENT:** per-server slash-command groups, moderation, AutoMod, tickets, welcome cards, logging, roles, voice tools, events, and security.
- **Dashboard:** Discord OAuth sign-in and per-server settings at `/server-management`.
- **One-service deployment:** FastAPI serves the website while the Discord client and internal module API run in the same Render web service.

## Run locally

Python 3.11+ is recommended.

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Set the environment variables before starting:

- `NEXUS_TOKEN` — the single NEXUS Discord bot token.
- `SITE_URL` — public website URL (optional locally).
- `DISCORD_OAUTH_CLIENT_ID` and `DISCORD_OAUTH_CLIENT_SECRET` — Discord OAuth application credentials.
- `DISCORD_OAUTH_REDIRECT_URI` — exact callback URL registered in the Discord Developer Portal; defaults to `SITE_URL/auth/discord/callback`.
- `NEXUS_SESSION_ENCRYPTION_KEY` — Fernet-compatible key used to encrypt the browser session cookie.
- `FIREBASE_URL` — recommended persistent configuration store. Without it, local JSON is used; Render's free filesystem is not durable across all restarts/redeploys.
- `BOT_OWNER_IDS` — optional comma-separated Discord user IDs with owner-level access.

Never commit tokens, OAuth secrets, encryption keys, or Firebase credentials.

Start the app:

```bash
python -m bot.main
```

Open `http://localhost:10000`.

## Deploy on Render

1. Create a Blueprint from this repository. Render reads `render.yaml` and creates one free web service.
2. Set the environment variables listed above in the Render service.
3. In the Discord Developer Portal, enable Guild Install and the `bot` plus `applications.commands` scopes. Enable the Server Members and Message Content privileged intents for the server-management features that need them.
4. Give the bot only the permissions its enabled features need. Typical features require Manage Channels, Manage Roles, Manage Webhooks, Manage Messages, Moderate Members, View Audit Log, and the relevant voice permissions. Keep the bot role above roles it must manage.
5. Set the exact OAuth redirect URI to `https://YOUR-SERVICE.onrender.com/auth/discord/callback`.
6. Deploy and check `/health`.

The free Render service can spin down after inactivity. When it sleeps, the website and bot are both temporarily unavailable. This single-service design avoids paying for a second host, but does not promise 24/7 uptime.

## Discord command behavior

NEXUS keeps the Discord command list short. Instead of dozens of top-level commands, it publishes native UI panels that launch from a handful of entry points:

Global (always available):
- `/nexus` — the Control Center: server-aware status plus a menu for every enabled module.
- `/help` — quick guide to the modules and their Discord panels.

Per server, published only while that server's module is enabled in the dashboard:
- **Server Management:** `/mod` (Moderation Console UI + optional one-shot action options), `/server` (Server Toolkit: member, role, channel lookups, server overview, AFK), `/community` (Community Studio: suggestions, polls, announcements, suggestion review), `/setup` (Setup Console launching the AutoMod, Roles, Welcome, Tickets, Events and Logging panels).
- **Games:** `/raid` (Raid Console UI + optional action options). Raid posts carry persistent **Join / Attack / Status / Leave / Start / Close / Inventory / Leaderboard** buttons so players can play without typing commands. Raid content creation stays in the Raid Workshop on the website.
- **Archive:** `/archive` (save, browse, search, view, recall and delete books/quotes), `/quote`, and the **Quote message** context menu. `/archive list` opens the browsable Archive Library in Discord.

Deep configuration — module switches, appearance, welcome card design, AutoMod tuning, ticket topics, Raid Workshop builders — stays on the NEXUS website dashboard. Turning a module off removes its server-specific commands; it does not uninstall NEXUS from the server.

## Webhook identity

SERVER MANAGEMENT can send public channel messages through per-server webhooks. Configure its display name and direct image URL in the dashboard's SERVER MANAGEMENT profile settings. The bot needs **Manage Webhooks** in each channel where it must create or edit its webhook. Slash-command interaction replies still use the NEXUS Discord application identity; Discord does not let one application change its native avatar per server.

## Security and privacy

- Keep Discord tokens, OAuth secrets, Firebase URLs with credentials, and the session encryption key private.
- Rotate a token immediately if it is exposed.
- Dashboard writes require a valid encrypted Discord session and a fresh check that the signed-in user owns the server or has Manage Server/Administrator permission.
- NEXUS uses Discord OAuth for identity and server-list access. It is an independent third-party service and is not affiliated with Discord.
