# NEXUS dashboard setup

The SERVER MANAGEMENT dashboard is served at `/server-management`.

Configure the Discord OAuth2 application with the redirect URL:

`https://nexus-ddby.onrender.com/auth/discord/callback`

Add the OAuth client ID and secret to the NEXUS Render environment. Set `SERVER_MANAGEMENT_API_URL`, `SERVER_MANAGEMENT_API_SECRET`, and `SERVER_MANAGEMENT_CLIENT_ID` as described in `SERVER_MANAGEMENT_SETUP.md` in the SERVER MANAGEMENT repository. Never commit either Discord secret or the shared API secret.
