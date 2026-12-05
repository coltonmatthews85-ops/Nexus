# SERVER MANAGEMENT deployment setup

The NEXUS website hosts the dashboard. The SERVER MANAGEMENT Discord bot runs as a separate Render web service and exposes a private API that NEXUS calls server-to-server.

## 1. Deploy the SERVER MANAGEMENT service

Deploy the `server-management-rebuild` branch of `coltonmatthews85-ops/mahoraga-bot` using its `render.yaml` manifest.

Set these environment variables on the SERVER MANAGEMENT Render service:

- `DISCORD_TOKEN` — SERVER MANAGEMENT bot token.
- `FIREBASE_URL` — the existing Firebase Realtime Database URL used by the current bot data.
- `SERVER_MANAGEMENT_API_SECRET` — a long random secret. Use the exact same value on NEXUS.
- `BOT_OWNER_IDS` — comma-separated Discord user IDs for bot owners.
- `PROTECTED_MEMBER_IDS` — optional comma-separated protected member IDs.
- `GOOGLE_DRIVE_TOKEN_JSON_B64` — optional, for the existing Google Drive backup/restore integration.

The service URL will look like `https://<your-server-management-service>.onrender.com`. Keep it for the NEXUS configuration.

## 2. Configure NEXUS

Set these environment variables on the NEXUS Render service:

- `NEXUS_TOKEN` — NEXUS directory bot token.
- `SITE_URL` — the public NEXUS website URL.
- `DISCORD_OAUTH_CLIENT_ID` and `DISCORD_OAUTH_CLIENT_SECRET` — the Discord OAuth application used for website sign-in.
- `DISCORD_OAUTH_REDIRECT_URI` — `<SITE_URL>/auth/discord/callback`.
- `SERVER_MANAGEMENT_API_URL` — the SERVER MANAGEMENT Render service URL, without a trailing slash.
- `SERVER_MANAGEMENT_API_SECRET` — the same random secret configured on SERVER MANAGEMENT.
- `SERVER_MANAGEMENT_CLIENT_ID` — the application ID of the SERVER MANAGEMENT bot, not necessarily the NEXUS bot.

Register the exact OAuth redirect URI in the Discord Developer Portal. Website sign-in requests the `identify` and `guilds` scopes. The dashboard only lists servers where the signed-in user owns the server or has Manage Server/Administrator permission.

## 3. Create the shared API secret locally

Generate a value locally and privately; do not put it in source code or send it in chat:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Copy that value into `SERVER_MANAGEMENT_API_SECRET` on both Render services.

## 4. Discord bot configuration

Enable the SERVER MANAGEMENT bot's required privileged intents in the Discord Developer Portal:

- Server Members Intent
- Message Content Intent

The bot also uses guild, voice-state, and moderation events. Give it the permissions requested by its Add to Server flow, and keep its role above any roles it must assign or manage.

## Notes

- The dashboard's service-to-service API key is never sent to the browser.
- Dashboard writes re-check the user's Discord server permissions.
- Existing server settings are loaded from the existing Firebase configuration; game-only fields are excluded from SERVER MANAGEMENT.
- Render free services may sleep or restart. OAuth sessions are currently held in memory, so a service restart requires signing in again.
