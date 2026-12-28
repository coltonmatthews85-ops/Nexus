# Repository layout

NEXUS has one canonical, deployable source tree:

- `bot/` — Discord bot and backend.
- `website/` — Cloudflare website and Worker.
- `tests/` — automated tests.
- `scripts/` — maintenance and development scripts.
- `ai-guide/` — contributor and AI coding guidance.
- `files/` — project notes and supporting documentation.
- `archive/source-drops/` — preserved incoming snapshots and update packages. These are historical references, not deployment sources.

Only the root `bot/`, `website/`, and `tests/` directories are canonical. Do not copy files back out of `archive/source-drops/` wholesale; compare individual changes against the current canonical files first.

The archived source drops were moved here intact to declutter the repository root. Nothing in those snapshots was merged or deleted as part of this organization change.
