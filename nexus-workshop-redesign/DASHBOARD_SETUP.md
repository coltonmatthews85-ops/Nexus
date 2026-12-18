# NEXUS dashboard setup

## Current production arrangement

- Public website: `https://nexus.nexus-bot.workers.dev`
- Bot and FastAPI backend: `https://nexusbothub.wispbyte.app`
- Cloudflare serves the static dashboard pages and forwards `/api/*`, `/auth/*`, and `/health` requests to Wispbyte.

This redesign folder is nested inside the repository and is not automatically deployed. Keep the current production root and deployment settings unchanged while integrating and testing it.

## Discord OAuth

Set these on the existing Wispbyte bot service:

- `DISCORD_OAUTH_CLIENT_ID`
- `DISCORD_OAUTH_CLIENT_SECRET`
- `DISCORD_OAUTH_REDIRECT_URI`
- `NEXUS_SESSION_ENCRYPTION_KEY`
- `SITE_URL=https://nexus.nexus-bot.workers.dev`

Register this exact callback URI in the Discord Developer Portal:

`https://nexus.nexus-bot.workers.dev/auth/discord/callback`

Keep the bot token and all OAuth/session/Firebase credentials private. Do not paste secrets into GitHub.

## Important

Do not create a second Render service for this package. Wispbyte remains the bot/backend host and Cloudflare remains the website host. Do not replace existing environment variables or configuration data as part of a dashboard-only integration.
