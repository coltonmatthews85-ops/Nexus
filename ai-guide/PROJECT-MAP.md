# NEXUS project map

This file describes the current repository layout. If code and documentation disagree, inspect the actual imports, startup command, deployment workflow, and live configuration before changing anything.

## Canonical source

| Path | Purpose |
|---|---|
| `bot/` | Current Python Discord bot and FastAPI backend. Start with `python -m bot.main`. |
| `website/` | Current website: HTML, CSS, JavaScript, static assets, and Cloudflare Worker files. |
| `tests/` | Automated tests for the current application. |
| `scripts/` | Development and maintenance scripts. |
| `docs/` | Setup instructions and project planning notes. |
| `ai-guide/` | Instructions and maps for AI coding assistants. |
| `.github/workflows/` | Validation and deployment workflows. |

## Historical and incoming material

- `archive/` contains preserved historical material. It is not a deployment source.
- `NEXUS-forge/` and root-level `nexus-*` / patch items are legacy or incoming snapshots. Do not treat them as canonical or copy them over live files.
- When a historical file appears useful, compare it with the current source and ask the owner before restoring anything.

## Hosting model

- The existing Discord bot and FastAPI backend run on the current Wispbyte service.
- The website and routing use the Cloudflare Worker configuration in `website/wrangler.jsonc`.
- Firebase is the intended persistence layer when configured; local JSON is only a fallback.
- Keep the existing production services. Do not introduce a replacement host or a second bot process without explicit owner approval.

## Change safety

1. Trace the current runtime path before editing.
2. Make a small, focused change.
3. Preserve per-server data boundaries and authorization checks.
4. Validate locally and through the relevant GitHub Actions checks.
5. Open a pull request; do not push directly to `main`.
6. Get owner approval before deployment, data migrations, credential changes, or architecture changes.

## Known documentation rule

Older notes may describe previous hosting or file layouts. Treat those notes as historical until verified against current workflows and production configuration. Do not rely on an outdated note to change deployment behavior.
