# NEXUS dashboard setup

The SERVER MANAGEMENT dashboard is served by the NEXUS application at:

`https://nexus.nexus-bot.workers.dev/server-management`

The website is hosted by Cloudflare. The Discord bot and FastAPI backend run on the existing Wispbyte service. Keep the current single bot service; a separate dashboard service is not required.

## Discord OAuth

Register this exact redirect URI in the Discord Developer Portal:

`https://nexus.nexus-bot.workers.dev/auth/discord/callback`

Configure these environment variables on the existing Wispbyte service:

- `DISCORD_OAUTH_CLIENT_ID`
- `DISCORD_OAUTH_CLIENT_SECRET`
- `DISCORD_OAUTH_REDIRECT_URI`
- `NEXUS_SESSION_ENCRYPTION_KEY`
- `SITE_URL=https://nexus.nexus-bot.workers.dev`

Keep secrets in Wispbyte's environment settings. Never commit them or paste them into chat.

## Persistence

Set `FIREBASE_URL` and the required Firebase credentials if the deployment uses Firebase persistence. Do not rely on local JSON files as durable hosted storage.

## Verification

After changing OAuth or backend settings, verify:

1. `/health` responds successfully through the public website.
2. Discord sign-in returns to the production website.
3. The dashboard loads the signed-in user's guilds.
4. A harmless settings read succeeds.

The website Worker forwards dashboard and authentication requests to the existing Wispbyte backend. The bot and dashboard API run in the same application process.
