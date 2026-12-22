# Start a local NEXUS staging bot without touching production Firebase or OAuth.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$envFile = Join-Path $root ".env.staging"
if (-not (Test-Path $envFile)) {
    Write-Host "Missing .env.staging. Copy .env.staging.example to .env.staging and add your TEST bot token."
    exit 1
}

# Clear sensitive production-facing variables before loading staging values.
$blocked = @(
    "FIREBASE_URL", "FIREBASE_SERVICE_ACCOUNT_JSON",
    "DISCORD_OAUTH_CLIENT_ID", "DISCORD_OAUTH_CLIENT_SECRET",
    "DISCORD_OAUTH_REDIRECT_URI", "NEXUS_SESSION_ENCRYPTION_KEY",
    "SERVER_MANAGEMENT_API_SECRET", "SERVER_MANAGEMENT_CLIENT_ID"
)
foreach ($name in $blocked) { Remove-Item "Env:$name" -ErrorAction SilentlyContinue }

foreach ($line in Get-Content $envFile) {
    $trimmed = $line.Trim()
    if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
    if ($trimmed -notmatch "^([A-Za-z_][A-Za-z0-9_]*)=(.*)$") {
        throw "Invalid .env.staging line. Use KEY=value format."
    }
    $name = $Matches[1]
    $value = $Matches[2].Trim()
    if (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'"))) {
        $value = $value.Substring(1, $value.Length - 2)
    }
    Set-Item "Env:$name" $value
}

if (-not $env:NEXUS_TOKEN -or $env:NEXUS_TOKEN -eq "PASTE_TEST_BOT_TOKEN_HERE") {
    throw "Set NEXUS_TOKEN to the separate TEST bot token in .env.staging."
}
if ($env:FIREBASE_URL -or $env:FIREBASE_SERVICE_ACCOUNT_JSON) {
    throw "Safety stop: staging must not use Firebase. Clear both Firebase settings."
}
if ($env:DISCORD_OAUTH_CLIENT_ID -or $env:DISCORD_OAUTH_CLIENT_SECRET) {
    throw "Safety stop: dashboard OAuth is disabled in local staging."
}
$env:PORT = "8765"
$env:SITE_URL = "http://127.0.0.1:8765"

Write-Host "Starting local NEXUS staging bot on port 8765."
Write-Host "Firebase and dashboard OAuth are disabled; local config is bot_config.json."
python -m bot.main
