# NEXUS Next — isolated test build

Branch: `nexus-vnext-preview`.

This branch copies the new `Nexus/` project snapshot into the normal `bot/` and `website/` paths for testing. Production `main` is not modified. The website preview uses a separate Cloudflare Worker named `nexus-next-preview`; it is not the production Worker. Bot code is included for review but must not be run with the production Discord token or production Firebase data. Use a separate test Discord application and isolated data. OAuth callback/session behavior on the preview hostname needs explicit configuration before authenticated workflows can be treated as tested. No production data migration is included.
