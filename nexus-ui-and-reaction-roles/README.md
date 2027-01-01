# Reaction roles integration bundle

This folder is an incoming snapshot, not the live application directory.

## Sorted into the live project

- `bot/reaction_roles.py` → `bot/reaction_roles.py`
- `tests/test_reaction_roles.py` → `tests/test_reaction_roles.py`
- The reaction-role button compatibility, validation, and builder wiring from `bot/server_management.py` were merged into the current `bot/server_management.py`.
- The `/reaction-roles` command and Setup Console entry were merged into the current `bot/nexus_hub.py`.
- The live Server Management page now documents `/reaction-roles`.

## Kept as reference

The remaining bot and website files are full-file snapshots. They are intentionally not copied over the live files: the current root versions contain newer changes and additional fixes. In particular, keep the active `website/dashboard.js`, `website/server-management.html`, and `website/resource-selects.js` as the canonical versions unless a targeted, tested merge is made.

The original snapshots remain here for comparison and audit; runtime code is loaded from `bot/`, `tests/`, and `website/`, not from this folder.
