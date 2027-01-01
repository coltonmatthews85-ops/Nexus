# NEXUS

NEXUS is one Discord application with a public website and independent server modules. SERVER MANAGEMENT, Echo, Games, and Archive run in the same bot process. They are not separate bots.

## Hosting
- **Bot + FastAPI:** the existing Wispbyte service.
- **Website + routing:** Cloudflare Worker configured in `website/wrangler.jsonc`.
- **Backend routing:** `website/worker.js` forwards dashboard, authentication, and health requests to Wispbyte.
- **Persistence:** Firebase when configured; local JSON is only a fallback.

Keep one bot application and one Wispbyte service. Do not deploy to Render as part of normal updates.

## Project structure
- `bot/` — canonical Discord bot and FastAPI backend.
- `website/` — canonical Cloudflare website, Worker, and static assets.
- `tests/` — automated tests.
- `scripts/` — development and maintenance scripts.
- `docs/` — current setup guides.
- `past-versions/` — historical source drops and superseded planning notes; never deploy these directly.
- `CONTRIBUTING.md` — developer onboarding and contribution workflow.
- `ai-guide/` — shared contributor and AI coding guidance.

## Modules
- **SERVER MANAGEMENT:** moderation, AutoMod, tickets, welcome cards, logging, roles, voice tools, events, and security.
- **Echo:** configurable conversational help.
- **Games:** raid gameplay, builders, crates, rewards, inventory, progression, and the Moveset Forge for block-based or scripted custom movesets.
- **Archive:** conversation books, quotes, search, and browsing.
- **Community:** suggestions, polls, announcements, and suggestion review.

## Run locally
Python 3.11+ is recommended.

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m bot.main
```

Configure environment variables from `.env.example`. The production host also requires the Discord OAuth values, session encryption key, Firebase settings, and any configured owner IDs. Never commit tokens, OAuth secrets, encryption keys, or Firebase credentials.

## Wispbyte
Keep the existing service and assigned port. Startup command:

```bash
/usr/local/bin/python -m bot.main
```

Install dependencies from `requirements.txt`. The app binds to `0.0.0.0` and uses the host-provided `PORT`.

## Cloudflare
The Worker configuration is `website/wrangler.jsonc`. It serves static assets and forwards `/api/*`, `/auth/*`, and `/health` to the Wispbyte backend origin configured in `website/worker.js`.

The Moveset Forge is available at `/forge`; it uses the existing Discord sign-in, per-server Raid Builder permissions, and the FastAPI `/api/forge/{guild_id}` endpoints.

The production Discord OAuth callback is:

```
https://nexus.nexus-bot.workers.dev/auth/discord/callback
```

After changing the backend hostname, verify `/health`, Discord sign-in, dashboard guild loading, and a harmless settings read.

## Discord command behavior
- `/nexus` opens the interactive Control Center.
- `/help` gives the quick module guide.
- Module-specific commands are published per server when the corresponding module is enabled.
- Games uses `/raid` for the Raid Console.
- Archive uses `/archive`, `/quote`, and the Quote message context menu.

Deep configuration stays on the NEXUS website.

## Development and release safety
- Develop new features on a branch and validate them before merging.
- Preserve per-server data and enforce authorization on every backend read/write.
- Keep one bot application and the existing Wispbyte service.
- Do not replace production files with historical snapshots wholesale.
- Do not claim deployment until the relevant workflow and live endpoint are verified.

## Security
Keep Discord tokens, OAuth secrets, Firebase credentials, and the session encryption key private. Rotate a token immediately if exposed. NEXUS uses Discord OAuth for identity and server-list access and is not affiliated with Discord.

## AI coding instructions
Start with [`AGENTS.md`](AGENTS.md), then follow [`ai-guide/README.md`](ai-guide/README.md) before changing code. These are tool-neutral project instructions for any coding assistant.

## Documentation and history
Current setup guides are indexed in [`docs/README.md`](docs/README.md). Superseded packages and planning notes are preserved in [`past-versions/README.md`](past-versions/README.md). The canonical deployable source is always the root `bot/`, `website/`, and `tests/` directories.

## Contributing
New developers should start with [`CONTRIBUTING.md`](CONTRIBUTING.md). Pull requests use the [repository template](.github/PULL_REQUEST_TEMPLATE.md). All contributors and coding assistants must follow [`AGENTS.md`](AGENTS.md) and the [AI guide](ai-guide/README.md).
