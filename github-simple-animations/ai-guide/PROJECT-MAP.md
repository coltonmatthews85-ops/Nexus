# Project map

| Path | What it is |
|---|---|
| `website/` | Live static site. Plain HTML, CSS and JavaScript, no build step. |
| `bot/` | Live Python app: Discord bot plus FastAPI (`main.py`). Start with `python -m bot.main`. |
| `website/worker.js` | Cloudflare Worker: serves pages, forwards `/api/*`, `/auth/*`, `/health` to the backend. |
| `.github/workflows/` | Validation and deploys. |
| `Nexus/`, `Nexus-mylast-recall/`, `nexus-workshop-redesign/` | Snapshots. Do not edit unless asked. |

- A push to `main` that touches `website/**` deploys to production. Ask before pushing.
- Adding a page means updating `PAGES` and `run_worker_first` (Cloudflare) and a route in `bot/main.py`.
- Pages load `nexus-ui.css` then `preview-blue.css` (colour overrides). `dashboard.css`, `module-consistency.css`,
  `nexus-theme.css` and `raids.css` were not referenced by any page or script when this was written. Check before editing them.
- `nexus-fx.js`: stars, glow, progress bar, ripples. `motion.css`: all animation tuning (loaded last). `motion.js`: scroll reveals (not loaded on `index.html`,
  which has its own inline script).
- The README describes Render hosting, but `worker.js` defaults to a Wispbyte backend. Ask which is current.
