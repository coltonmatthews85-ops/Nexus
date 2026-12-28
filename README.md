# NEXUS

NEXUS is one Discord application with a public website and independent server modules. SERVER MANAGEMENT, Echo, Games, and Archive run in the same bot process. They are not separate bots.

## Current hosting

- **Discord bot + FastAPI backend:** the existing Wispbyte service. Keep the current single service; NEXUS does not require a second bot host.
- **Website + edge routing:** Cloudflare Worker using `website/wrangler.jsonc`.
- **Backend routing:** `website/worker.js` forwards authentication, dashboard API, and health requests to the configured Wispbyte backend origin.
- **Persistent configuration:** Firebase when configured; local JSON is only a fallback and should not be treated as durable hosted storage.

Do not create a second Wispbyte service or deploy this project to Render as part of normal NEXUS updates.

## What's included

- **Public website:** module directory and NEXUS dashboard in `website/`.
- **Discord directory:** global `/nexus` Control Center and `/help` guide.
- **SERVER MANAGEMENT:** moderation, AutoMod, tickets, welcome cards, logging, roles, voice tools, events, and security.
- **Echo:** configurable conversational help.
- **Games:** raid gameplay, builders, crates, rewards, inventory, and progression.
- **Archive:** conversation books, quotes, search, and browsing.
- **Dashboard:** Discord OAuth sign-in and per-server settings.

## Run locally

Python 3.11+ is recommended.

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m bot.main
```

Set the environment variables before starting:

- `NEXUS_TOKEN` — the single NEXUS Discord bot token.
- `PORT` — the port supplied by the host (defaults to 10000 locally).
- `SITE_URL` — public Cloudflare website URL.
- `DISCORD_OAUTH_CLIENT_ID` and `DISCORD_OAUTH_CLIENT_SECRET` — Discord OAuth application credentials.
- `DISCORD_OAUTH_REDIRECT_URI` — exact callback URL registered in the Discord Developer Portal; defaults to `SITE_URL/auth/discord/callback`.
- `NEXUS_SESSION_ENCRYPTION_KEY` — Fernet-compatible key used to encrypt the browser session cookie.
- `FIREBASE_URL` — persistent configuration store.
- `BOT_OWNER_IDS` — optional comma-separated Discord user IDs with NEXUS operator access.

Never commit tokens, OAuth secrets, encryption keys, or Firebase credentials.

## Wispbyte setup

Keep the existing service and its assigned port. The startup command is:

```bash
/usr/local/bin/python -m bot.main
```

Install dependencies from `requirements.txt`. Configure the environment variables above in the existing service. The app binds to `0.0.0.0` and uses the host-provided `PORT`.

## Cloudflare website

The Worker configuration is `website/wrangler.jsonc`. It serves static website assets and forwards `/api/*`, `/auth/*`, and `/health` to the Wispbyte backend origin configured in `website/worker.js`.

The Discord OAuth redirect URI must match the public website callback exactly:

```
https://nexus.nexus-bot.workers.dev/auth/discord/callback
```

After changing the backend hostname, update the Worker origin and verify `/health`, Discord sign-in, dashboard guild loading, and a harmless settings read. Do not expose secrets in source control.

## Discord command behavior

- `/nexus` opens the interactive Control Center.
- `/help` gives the quick module guide.
- Module-specific commands are published per server when the corresponding module is enabled.
- Games uses `/raid` for the Raid Console. Raid posts carry persistent Join, Leave, Start, Attack, Status, Close, Inventory, and Leaderboard controls.
- Archive uses `/archive`, `/quote`, and the Quote message context menu.
- Community tools include suggestions, polls, announcements, and suggestion review.

Deep configuration — module switches, appearance, welcome design, AutoMod tuning, ticket topics, and Raid Workshop builders — stays on the NEXUS website.

## Webhook identity

Modules can use per-server webhooks for their configured display names and avatars. The bot needs Manage Webhooks in channels where it creates or edits a webhook. Discord interaction replies still use the NEXUS application identity; a bot cannot change its native application avatar per server.

## Development and release safety

- Develop new features on a branch and validate them before merging.
- Do not push unfinished work directly to `main`.
- Do not deploy the Cloudflare Worker or change the live Wispbyte service until the release is approved.
- Keep one bot application and the existing Wispbyte service.
- Preserve per-server data and enforce permissions in the backend.

## Security and privacy

- Keep Discord tokens, OAuth secrets, Firebase credentials, and the session encryption key private.
- Rotate a token immediately if it is exposed.
- Dashboard writes require an encrypted Discord session, origin validation, and a fresh check of the user's permissions for the selected server.
- NEXUS uses Discord OAuth for identity and server-list access. It is an independent third-party service and is not affiliated with Discord.

## AI coding instructions

Start with [`AGENTS.md`](AGENTS.md), then follow [`ai-guide/README.md`](ai-guide/README.md) before changing code. The guide documents the live architecture, verification steps, and known pitfalls.

## Canonical source locations

There is exactly one live source tree. Edit these paths only:

- Discord bot and FastAPI backend: `bot/`
- Cloudflare website and Worker assets: `website/`
- Automated tests: `tests/`
- Cloudflare deployment config: `website/wrangler.jsonc`

The Cloudflare workflow deploys `website/` using `website/wrangler.jsonc`. It does not deploy files under an upload, archive, or staging folder. Do not create nested copies of the project (for example `files/website/`, `files/bot/`, `Nexus/website/`, or old project snapshots). Keep documentation and feature notes in `files/` only. Before release, validate the root `bot/` and `website/` trees, then deploy from `main`.

## Repository organization

The root contains only the canonical project, essential configuration, and contributor documentation. Incoming update packages and duplicate working snapshots are preserved under [`archive/source-drops/`](archive/source-drops/README.md). Those snapshots are historical references, not deployable source. Compare individual files against the canonical root before adopting any changes.
