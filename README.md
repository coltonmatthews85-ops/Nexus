# NEXUS

The official directory bot and website for the NEXUS Discord ecosystem.

NEXUS is intentionally simple: its Discord bot has one command, `/help`, which privately sends the public directory. The same Render web service serves the public website and runs the Discord bot.

## What's included

- **Website:** responsive public landing page and directory in `website/`.
- **Discord bot:** a single `/help` slash command in `bot/main.py`.
- **Health check:** `/health` returns a small JSON status response for hosting checks.
- **One-service deployment:** FastAPI serves the site while the Discord client runs in the same process.

## Run locally

Python 3.11+ is recommended.

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Set the environment variables before starting:

- `NEXUS_TOKEN`: your Discord bot token. Keep it secret; never commit it.
- `SITE_URL`: the public website URL (optional locally; set it after deploying).
- `PORT`: web port (defaults to `10000`).

Then run:

```bash
python -m bot.main
```

Open `http://localhost:10000`.

## Deploy on Render (free web service)

1. In Render, choose **New → Blueprint** and connect this repository.
2. Render reads `render.yaml` and creates the `nexus` web service.
3. In the service's Environment settings, add `NEXUS_TOKEN` using the bot token from Discord Developer Portal. Do not put the token in GitHub or send it in chat.
4. After Render assigns the service URL (for example, `https://your-service-name.onrender.com`), add `SITE_URL` with that exact URL.
5. Deploy. Visit the service URL and `/health` to check the website and health endpoint.

The free web service may spin down after inactivity and take a little time to wake up. When it is asleep, the bot will also be offline because the website and bot share one free service. This setup avoids a paid second service, but it does not provide 24/7 uptime.

## Discord setup

The application should have Guild Install enabled, User Install disabled, and the `bot` plus `applications.commands` scopes. NEXUS only needs the non-privileged `guilds` gateway intent; privileged intents stay off.

The bot currently lists Server Management, ECHO, GAME, and ARCHIVE as in-development services. Add their real invite URLs to the directory once those bots are ready.

## Security

- Never commit `.env` or a Discord token.
- Rotate the bot token immediately if it is accidentally exposed.
- Keep secrets in Render Environment settings.


## Discord dashboard sign-in

The SERVER MANAGEMENT dashboard redirects visitors to Discord automatically when no valid NEXUS session exists. After the first approval, NEXUS keeps an encrypted, HttpOnly, Secure browser cookie for up to 30 days and refreshes the Discord access token when needed. A revoked or expired Discord refresh token requires signing in again.

Configure these private environment variables on the NEXUS Render service:

- `DISCORD_OAUTH_CLIENT_ID`
- `DISCORD_OAUTH_CLIENT_SECRET`
- `DISCORD_OAUTH_REDIRECT_URI` (must exactly match the Discord Developer Portal redirect)
- `NEXUS_SESSION_ENCRYPTION_KEY` (Fernet-compatible 32-byte URL-safe Base64 key)

Generate the encryption key locally with Python; never commit it or share it in chat:

```powershell
python -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
```

If the key is changed, existing remembered sessions become invalid and users must sign in again. NEXUS uses Discord only for identity and server-list access; it is an independent third-party service and is not affiliated with Discord.


## Unified NEXUS architecture

NEXUS is the only Discord application installed in a server. SERVER MANAGEMENT runs as an internal module in the NEXUS process and shares the NEXUS Discord client, command tree, token, and per-server configuration store. The module API binds to loopback only; it is not a second public service. The NEXUS dashboard lists servers where the NEXUS bot is installed and the signed-in Discord user is the owner or has Manage Server/Administrator permission.

The old standalone SERVER MANAGEMENT Render service and its Discord token are not used by this unified branch. Do not deploy both bot processes with the same Discord application token. Keep the existing Firebase configuration URL so retained server-management settings can continue to load. This consolidation needs live Discord and Render testing before production use.
