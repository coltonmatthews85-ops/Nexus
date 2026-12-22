# NEXUS project notes

This folder is for documentation and feature-planning notes only. It is **not** a second source tree and is not deployed.

Edit the canonical production code at the repository root:

- `../bot/` — Discord bot and FastAPI backend
- `../website/` — Cloudflare website, static assets, Worker, and Wrangler config
- `../tests/` — automated tests

Cloudflare's deployment workflow publishes only `website/` using `website/wrangler.jsonc`. Changes placed in this folder will not appear on the live site. Do not recreate copies of `bot/`, `website/`, or `tests/` under this folder.

The feature recovery notes and preview/OAuth documentation in this folder are retained as reference material.
