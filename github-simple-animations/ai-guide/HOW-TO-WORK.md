# How to work

1. **Restate the task** in one line. Ask only if a wrong guess would be costly or hard to undo.
2. **Find the live file.** Follow the `<link>` and `<script>` tags; names repeat across snapshot folders.
3. **Reproduce first.** Measure the fault in a running page before editing. Reading code gives a guess.
4. **Fix the cause**, not the symptom. No extra `z-index` or `!important` until you know why the layer is hidden.
5. **Keep the diff small.** Match the style and line endings around you. No unrequested redesigns or refactors.
6. **Verify** with the same measurement, before and after. Test scrolled, narrow, and reduced motion.
7. **Report plainly:** what was wrong, what changed, what you tested, what you did not.

Never print or commit tokens or secrets. Never run the bot with production credentials to test.

## Checks

    node --check website/nexus-fx.js
    python ai-guide/check_background.py        # needs: pip install playwright && playwright install chromium
    python -m compileall -q bot                # if you touched Python

The full set is in `.github/workflows/validate.yml`.
