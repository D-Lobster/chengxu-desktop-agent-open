param([switch]$DoctorOnly)
$ErrorActionPreference = "Stop"
$base = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe = Join-Path $base "..\tools\tunnel-client\tunnel-client.exe"
$profileDir = Join-Path $base "tunnel-profiles"
$profileName = if ($env:CHENGXU_TUNNEL_PROFILE) { $env:CHENGXU_TUNNEL_PROFILE } else { "chengxu-windows" }
$secretsDir = Join-Path $base "local-secrets"
$clientCmd = Join-Path $secretsDir "client.cmd"
$apiKeyFile = Join-Path $secretsDir "control-plane-api-key.dpapi"

if (!(Test-Path $exe)) { throw "tunnel-client.exe not found: $exe" }
if (!(Test-Path $clientCmd)) { throw "Chengxu client credentials not found." }
if (!(Test-Path $secretsDir)) {
    New-Item -ItemType Directory -Path $secretsDir -Force | Out-Null
}

# Load the local Chengxu client token. This credential is separate from the
# OpenAI Runtime API key protected below.
$clientToken = $null
foreach ($line in Get-Content -LiteralPath $clientCmd) {
    if ($line -match '^\s*set\s+"?DC_CLIENT_TOKEN=(.*?)"?\s*$') {
        $clientToken = $matches[1].Trim('"')
        break
    }
}
if ([string]::IsNullOrWhiteSpace($clientToken)) { throw "DC_CLIENT_TOKEN was not found." }
$env:CHENGXU_MCP_AUTHORIZATION = "Bearer $clientToken"
$clientToken = $null

$env:TUNNEL_CLIENT_PROFILE_DIR = $profileDir
. (Join-Path $base 'Chengxu-Proxy.ps1')
Initialize-CxTunnelProxy

Write-Host "Chengxu Secure MCP Tunnel" -ForegroundColor Cyan
Write-Host "Profile: $profileName"
Write-Host "Local MCP: http://127.0.0.1:8765/mcp"

# ConvertFrom-SecureString uses Windows DPAPI CurrentUser by default.
# The encrypted blob is only decryptable by the same Windows user profile.
$apiKeySecure = $null
$apiKeyBstr = [IntPtr]::Zero
try {
    if (Test-Path -LiteralPath $apiKeyFile) {
        Write-Host "Loading Runtime API Key from Windows DPAPI store..." -ForegroundColor Cyan
        $encrypted = (Get-Content -LiteralPath $apiKeyFile -Raw).Trim()
        if ([string]::IsNullOrWhiteSpace($encrypted)) {
            throw "DPAPI credential file is empty. Run Reset-Chengxu-ApiKey.cmd to reconfigure."
        }
        $apiKeySecure = ConvertTo-SecureString -String $encrypted
    }
    else {
        if ($DoctorOnly) { throw "Configure Runtime API Key before diagnostics." }
        Write-Host "First-time setup: enter the Runtime API Key once." -ForegroundColor Yellow
        $apiKeySecure = Read-Host "OpenAI Runtime API Key (Tunnels Read + Use)" -AsSecureString
        if ($null -eq $apiKeySecure -or $apiKeySecure.Length -eq 0) {
            throw "No Runtime API Key was entered."
        }

        $encrypted = ConvertFrom-SecureString -SecureString $apiKeySecure
        $tempFile = "$apiKeyFile.tmp"
        Set-Content -LiteralPath $tempFile -Value $encrypted -Encoding ASCII
        Move-Item -LiteralPath $tempFile -Destination $apiKeyFile -Force
        Write-Host "Runtime API Key protected with Windows DPAPI (CurrentUser)." -ForegroundColor Green
    }

    $apiKeyBstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($apiKeySecure)
    $env:CONTROL_PLANE_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($apiKeyBstr)
}
finally {
    if ($apiKeyBstr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($apiKeyBstr)
    }
    if ($null -ne $apiKeySecure) { $apiKeySecure.Dispose() }
}

try {
    Write-Host "Checking profile and permissions..." -ForegroundColor Cyan
    $doctorOptions = @()
    if ($DoctorOnly) { $doctorOptions = @('--health.listen-addr','127.0.0.1:0') }
    & $exe doctor --profile $profileName --explain @doctorOptions
    $doctorExit = $LASTEXITCODE
    if ($doctorExit -ne 0) {
        Write-Warning "Tunnel doctor failed. Check the diagnostic output above."
        throw "Tunnel doctor failed; runtime not started."
    }

    if ($DoctorOnly) { Write-Host "Tunnel diagnostics passed."; return }
    Write-Host "Starting tunnel. Keep this window open." -ForegroundColor Green
    & $exe run --profile $profileName
    exit $LASTEXITCODE
}
finally {
    # Do not persist the plaintext API key in the user or machine environment.
    Remove-Item Env:\CONTROL_PLANE_API_KEY -ErrorAction SilentlyContinue
}
