# Changing animations

| I want to change | File | Search for |
|---|---|---|
| Stars, lines, mouse links, glow, ripple, progress bar | `website/nexus-fx.js` | `FX:SETTINGS` |
| Entrance speed, distance, stagger, orbit and banner speed | `website/motion.css` | `MOTION:SETTINGS` |
| When scroll reveals happen | `website/motion.js` (home page: inline script in `index.html`) | `revealTargets`, `.rv` |

Rules: give each animation a job (arrive, respond, or show the network is alive). Put new values in a
settings block. Edit the original rule rather than adding an override. Keep reduced motion working.
After editing, bump the `?v=` number in the HTML files and run `python ai-guide/check_background.py`.
