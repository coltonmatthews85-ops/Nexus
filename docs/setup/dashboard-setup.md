# NEXUS dashboard setup

The SERVER MANAGEMENT dashboard is served by the NEXUS application at `/server-management`.

Configure Discord OAuth2 with the redirect URI:

`https://YOUR-SERVICE.onrender.com/auth/discord/callback`

Set `DISCORD_OAUTH_CLIENT_ID`, `DISCORD_OAUTH_CLIENT_SECRET`, `DISCORD_OAUTH_REDIRECT_URI`, and `NEXUS_SESSION_ENCRYPTION_KEY` on the same Render service as `NEXUS_TOKEN`.

Set `FIREBASE_URL` if you want server settings to persist outside Render's temporary filesystem. The dashboard and SERVER MANAGEMENT API are part of the same process; no second bot service or public module API secret is needed.
