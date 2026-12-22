# Traps

- **Background layers** (`body::before` at z-index -2, `#nx-stars` and `#nx-glow` at -1): the background colour
  belongs on `html` only. An opaque `body` background paints over them.
- **Animating `body`:** a `transform` (or a forwards fill) on `body` makes `position: fixed` children scroll with
  the page. This affects the stars, glow, progress bar and modals.
- **Caching:** assets are versioned by query string (`nexus-fx.js?v=7`). Bump it in every HTML file that uses it.
- **Line endings:** many files use CRLF, some are mixed. Do not convert them.
- **CI reads inline scripts:** `validate.yml` extracts the first `<script>` block of `echo.html`, `games.html` and
  `raids.html`. Check that it still matches those files before moving scripts around.
- **Reduced motion:** motion stops, but content and static decoration must stay visible.
