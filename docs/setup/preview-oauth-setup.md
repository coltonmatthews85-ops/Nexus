# Preview Discord OAuth setup

The preview dashboard is `https://nexus-next-preview.nexus-bot.workers.dev`. Its Worker proxies `/auth/*` and `/api/*` to a configurable backend.

## Isolated test service setup

Create a separate Wispbyte service from branch `nexus-vnext-preview`. Do not point the preview Worker at production if you want test data and bot actions isolated.

Set these environment values on the test service:
- `SITE_URL=https://nexus-next-preview.nexus-bot.workers.dev`
- `NEXUS_OAUTH_ALLOWED_HOSTS=nexus-next-preview.nexus-bot.workers.dev`
- `DISCORD_OAUTH_REDIRECT_URI=https://nexus-next-preview.nexus-bot.workers.dev/auth/discord/callback`
- `DISCORD_OAUTH_CLIENT_ID` and `DISCORD_OAUTH_CLIENT_SECRET` (keep values in Wispbyte secrets; never commit or paste them into chat)
- `NEXUS_SESSION_ENCRYPTION_KEY` (a new, unique Fernet key for this test service)
- `NEXUS_TOKEN` (a separate test bot token if you want the test bot to run independently)
- Separate Firebase test-project credentials and other required service environment values.

In Discord Developer Portal, add this exact URL to the OAuth application's Redirects list:

`https://nexus-next-preview.nexus-bot.workers.dev/auth/discord/callback`

The backend selects the forwarded preview callback host only when it exactly matches `NEXUS_OAUTH_ALLOWED_HOSTS` and the forwarded scheme is HTTPS. When the allow-list is empty, the existing configured redirect URI is retained, so normal production behavior is unchanged.

## Point the preview Worker at the test backend

Set the Cloudflare Worker variable `BACKEND_ORIGIN` for `nexus-next-preview` to the test Wispbyte service's HTTPS origin (for example, the service's assigned `https://...wispbyte.app` hostname), then redeploy the preview Worker. The Worker retains the old production origin only as a fallback until this variable is configured.

## Verification

1. Open the preview dashboard and choose Discord sign-in.
2. Confirm the Discord authorization URL contains the preview callback URL.
3. Complete sign-in and confirm the browser returns to the preview dashboard.
4. Confirm `/api/dashboard/me` succeeds on the preview host.
5. Confirm the test service is using its own bot token, session key, and Firebase project.

This repository change does not provision Wispbyte or Cloudflare resources, set secrets, or add the Discord redirect URL. Those account-side steps must be completed in their respective dashboards.