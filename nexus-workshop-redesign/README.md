# NEXUS — Raid Workshop redesign

NEXUS remains one Discord application and one bot process. The Raid Workshop is an additional Games interface, not a second bot or a replacement for the existing NEXUS modules.

## Package status

This folder is an integration package stored at `nexus-workshop-redesign/`. It is **not the production deployment root**. Its presence in this folder does not change the live website or Wispbyte bot by itself.

Keep the existing root-level `bot/` and `website/` deployment in place while reviewing and integrating these files. Do not point Wispbyte or Cloudflare at this nested folder until its contents have been reconciled with the production project and tested.

## Included

- The single NEXUS bot and its Server Management, Echo, Archives, and Games modules.
- The Games dashboard and the Raid Workshop interface.
- Shared dashboard styles, navigation, motion, theme, and resource selectors.
- Raid workspaces for Combat, Loot, Encounters, Progression & Rewards, and administrator-only Raid Setup.

The Workshop is designed to use the existing Games configuration. Do not rename or migrate saved configuration keys as part of a visual integration.

## Production hosting

The current production arrangement is:

- **Discord bot and FastAPI backend:** Wispbyte, at `https://nexusbothub.wispbyte.app`.
- **Public website and static dashboard pages:** Cloudflare Worker / Pages at `https://nexus.nexus-bot.workers.dev`.
- **Backend API, Discord OAuth, and health requests:** forwarded by the Cloudflare Worker to Wispbyte.

Do not create a second Render service or move the production deployment to Render. The old Render instructions are not applicable to this project.

## Environment

Keep the existing Wispbyte environment variables and secrets. The application uses:

- `NEXUS_TOKEN` — the single NEXUS Discord bot token.
- `SITE_URL` — public website URL.
- `DISCORD_OAUTH_CLIENT_ID` and `DISCORD_OAUTH_CLIENT_SECRET` — Discord OAuth credentials.
- `DISCORD_OAUTH_REDIRECT_URI` — exact callback URL registered in Discord.
- `NEXUS_SESSION_ENCRYPTION_KEY` — Fernet-compatible session encryption key.
- `FIREBASE_URL` and, when configured, `FIREBASE_SERVICE_ACCOUNT_JSON` — persistent configuration storage.
- `BOT_OWNER_IDS` — optional comma-separated owner IDs.
- Existing internal management API settings, if configured by the current deployment.

Never commit tokens, OAuth secrets, encryption keys, or Firebase credentials.

## Discord commands

The code in this package registers `/help` and `/nexus` as directory commands, plus the moderation commands `/ban`, `/kick`, and `/mute`. Module-specific command groups are controlled by each server's enabled-module configuration. Keep this behavior intact during integration.

## Permissions and data safety

- Dashboard writes require a valid Discord session and a fresh server permission check.
- Builder access remains server-specific and role-based.
- Raid Setup and rewards administration remain restricted to authorized administrators/managers.
- Do not bypass permission checks to make a page load.
- Preserve existing Firebase/configuration keys so current servers do not lose saved settings.

## Local development

Python 3.11+ is recommended. Install dependencies from this folder's `requirements.txt`, set the environment variables above, and run `python -m bot.main` from this package root. This local workflow is for testing only; it does not deploy or replace the production services.
