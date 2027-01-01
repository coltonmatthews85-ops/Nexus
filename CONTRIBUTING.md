# Contributing to NEXUS

Welcome. This guide is the starting point for anyone helping with NEXUS.

## Before you start

1. Read the root [README](README.md).
2. Read [AGENTS.md](AGENTS.md) and the [AI guide](ai-guide/README.md).
3. Check the current issue or ask the project owner for the task and acceptance criteria.
4. Confirm which area you are changing: `bot/`, `website/`, `tests/`, or documentation.

Do not assume an old snapshot is current. The canonical application code is in the root `bot/` and `website/` directories.

## Development workflow

1. Start from an up-to-date `main`.
2. Create one focused branch: `feature/short-name`, `fix/short-name`, or `docs/short-name`.
3. Make the smallest change that solves the task.
4. Add or update tests when behavior changes.
5. Run the checks relevant to your change.
6. Open a pull request. Do not push directly to `main` or deploy without owner approval.
7. Explain what changed, what you tested, and anything still unverified.

## Local setup

Use Python 3.11 or newer.

```bash
python -m venv .venv
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Create a local `.env` from `.env.example` and fill it with credentials supplied through an approved secure channel. Never commit `.env`, tokens, OAuth secrets, Firebase credentials, session keys, or production configuration.

Run locally with:

```bash
python -m bot.main
```

Do not use production credentials for local testing.

## Validation

Run checks relevant to the files you changed:

```bash
python -m compileall -q bot
node --check website/nexus-fx.js
```

Run the test suite when dependencies and test configuration are available:

```bash
python -m pytest
```

The GitHub Actions validation workflow is the final automated check. Report any check you could not run.

## Rules that protect production

- Keep the existing Discord application, Wispbyte service, Cloudflare Worker, and Firebase integration unless the owner explicitly approves an architecture change.
- Preserve per-server data isolation and verify authorization on every backend read and write.
- Never copy an archived snapshot over live code.
- Do not rename, move, or delete production files as part of an unrelated task.
- Do not add dependencies without explaining why they are needed.
- Do not claim a feature is deployed until the live service has been checked.
- If a change affects secrets, permissions, data migrations, deployment, or production behavior, stop and get owner review first.

## Pull request expectations

A pull request should be small enough to review and include:

- Purpose and summary.
- Files or systems affected.
- Tests and checks run, with results.
- Screenshots for meaningful UI changes.
- Risks, migration notes, or follow-up work.
- Confirmation that no secrets or private user data were added.

The project owner reviews and approves merges and production deployments.
