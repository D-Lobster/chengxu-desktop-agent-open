$ErrorActionPreference = "Stop"

$tailscale = Get-Command tailscale -ErrorAction SilentlyContinue
if (-not $tailscale) {
    throw "Tailscale CLI was not found. Install Tailscale and sign in to the intended tailnet first."
}

$listener = Get-NetTCPConnection -LocalAddress "127.0.0.1" -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
if (-not $listener) {
    throw "Chengxu Relay is not listening on 127.0.0.1:8765. Start the Relay before enabling Tailscale Serve."
}

$statusText = & tailscale status --json
if ($LASTEXITCODE -ne 0) {
    throw "Tailscale is not connected. Sign in to the same tailnet used by the macOS device."
}

try {
    $status = $statusText | ConvertFrom-Json
} catch {
    throw "Could not parse Tailscale status output."
}

if ($status.BackendState -ne "Running") {
    throw "Tailscale backend state is '$($status.BackendState)'. Sign in before publishing the Relay."
}

Write-Host "Publishing local Chengxu Relay to the tailnet using Tailscale Serve..."
& tailscale serve --bg 8765
if ($LASTEXITCODE -ne 0) {
    throw "Tailscale Serve configuration failed."
}

Write-Host ""
Write-Host "Current Serve configuration:"
& tailscale serve status
