# SERVER MANAGEMENT module setup

SERVER MANAGEMENT is built into the NEXUS bot in this repository. **Do not deploy the old standalone SERVER MANAGEMENT / Mahoraga bot service or a second Discord bot token.**

## One Render service

Deploy this repository using `render.yaml`. The same Render service runs:

- The NEXUS Discord bot
- The public NEXUS website
- The Discord OAuth dashboard
- The private loopback-only SERVER MANAGEMENT API

Set the following Render environment variables:

- `NEXUS_TOKEN`
- `SITE_URL`
- `DISCORD_OAUTH_CLIENT_ID`
- `DISCORD_OAUTH_CLIENT_SECRET`
- `DISCORD_OAUTH_REDIRECT_URI`
- `NEXUS_SESSION_ENCRYPTION_KEY`
- `FIREBASE_URL` (recommended so server settings survive Render restarts)

Optional: `BOT_OWNER_IDS` for comma-separated owner IDs.

The dashboard callback must exactly match:

`https://YOUR-SERVICE.onrender.com/auth/discord/callback`

## Discord application

Use one Discord application and one bot token. Enable Guild Install, the `bot` and `applications.commands` scopes, and the Server Members and Message Content privileged intents for the features that need them.

The bot should have the permissions required by the enabled features. Manage Webhooks is required for the per-server SERVER MANAGEMENT message identity. Manage Roles and Manage Channels are needed for role/channel setup and ticket workflows. View Audit Log is needed for moderator attribution and anti-nuke checks.

## Important

- Do not set the old `SERVER_MANAGEMENT_API_URL`, `SERVER_MANAGEMENT_API_SECRET`, or `SERVER_MANAGEMENT_CLIENT_ID` variables. The module API is private to the same process and listens only on loopback.
- Do not deploy a second bot with the NEXUS token.
- Render's free filesystem is not a durable database. Keep `FIREBASE_URL` configured if existing server settings are stored in Firebase.
- Free Render services may sleep. The website and bot share that availability.
