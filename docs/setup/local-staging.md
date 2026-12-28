# Local NEXUS staging

This runs a separate Discord test application on your PC. It does not need another Wispbyte service and does not stop the production bot.

## Safety boundary

- Use a separate Discord application and bot token named **NEXUS Testing**.
- Do not use the production bot token.
- The launcher clears Firebase and OAuth credentials and refuses to start if either is configured.
- Staging stores its settings in the local `bot_config.json`; that file is ignored by Git.
- The local API uses port `8765`, not the Wispbyte port.
- This staging setup is for bot/command testing. The production website dashboard and OAuth login are intentionally not connected.

## One-time setup

From the repository root in PowerShell:

```powershell
Copy-Item .env.staging.example .env.staging
notepad .env.staging
```

Paste the **test bot token only** into `NEXUS_TOKEN`. Leave Firebase and OAuth fields blank. Never paste a token into chat or commit `.env.staging`.

In the Discord Developer Portal for the test application:
1. Enable the Server Members and Message Content privileged gateway intents if the test features require them.
2. Invite the test bot to the private **NEXUS Testing** server with the `bot` and `applications.commands` scopes.
3. Grant only the permissions needed for the tests. Do not invite it to the production server.

## Start and stop

Activate the existing Python 3.11 virtual environment, then run:

```powershell
.\.venv\Scripts\Activate.ps1
.\scripts\run-staging.ps1
```

Stop it with **Ctrl+C**. The production bot on Wispbyte continues running independently.

## Important limitations

The local staging process does not have dashboard OAuth, the Wispbyte management API, or Firebase persistence. Its local `bot_config.json` is disposable test data. Do not copy production data into it. To test dashboard flows or persistence, set up a separate Firebase test project and a separate OAuth callback deliberately; never point staging at production services.
