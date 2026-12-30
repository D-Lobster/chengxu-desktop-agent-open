# Executed only by the Tunnel child. Manager imports diagnostic functions only.
function Get-CxWindowsProxy {
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
    $policy = Get-ItemProperty 'HKLM:\Software\Policies\Microsoft\Windows\CurrentVersion\Internet Settings' -ErrorAction SilentlyContinue
    if ($null -ne $policy.ProxySettingsPerUser -and $policy.ProxySettingsPerUser -eq 0) {
        $key = $key.Replace('HKCU:', 'HKLM:')
    }
    Get-ItemProperty $key -ErrorAction SilentlyContinue
}

function Resolve-CxProxy($Settings, $Override, $Https, $Http) {
    $source = 'Direct'
    if ($Override) {
        $source = 'Chengxu'
        $Http = $Https = $Override
    } elseif ($Https -or $Http) {
        $source = 'Environment'
    } elseif ($Settings.ProxyEnable -eq 1 -and $Settings.ProxyServer) {
        $source = 'Windows'
        $value = $Settings.ProxyServer.Trim()
        if ($value.Contains('=')) {
            foreach ($entry in $value.Split(';')) {
                if ($entry -match '^\s*(https?)\s*=\s*(\S+)\s*$') {
                    if ($Matches[1] -eq 'https') { $Https = $Matches[2] }
                    else { $Http = $Matches[2] }
                }
            }
            if (!$Http -and !$Https) { throw 'CX_PROXY_INVALID: HTTP proxy required' }
        } else { $Http = $Https = $value }
    } elseif ($Settings.AutoConfigURL) {
        throw 'CX_PROXY_PAC: set CHENGXU_HTTPS_PROXY for PAC networks'
    }
    if (!$Http) { $Http = $Https }
    if (!$Https) { $Https = $Http }
    $result = @{Source=$source; HTTP=$Http; HTTPS=$Https; Display=$source}
    foreach ($name in 'HTTPS','HTTP') {
        $v = $result[$name]
        if (!$v) { continue }
        $v = $v.Trim()
        if ($v -notmatch '://') { $v = "http://$v" }
        $u = $null
        if (![uri]::TryCreate($v, [UriKind]::Absolute, [ref]$u) -or
            $u.Scheme -notin 'http','https' -or !$u.Host -or $u.Port -lt 1 -or
            $u.AbsolutePath -ne '/' -or $u.Query -or $u.Fragment) {
            throw 'CX_PROXY_INVALID: check proxy URL and port'
        }
        $result[$name] = $v
        if ($name -eq 'HTTPS') {
            $node = $u.Host
            if ($u.HostNameType -eq 'IPv6') { $node = '[' + ([ipaddress]$u.DnsSafeHost).ToString() + ']' }
            $result.Display = "$source $($node):$($u.Port)"
        }
    }
    return $result
}

function Initialize-CxTunnelProxy {
    $cfg = Resolve-CxProxy (Get-CxWindowsProxy) $env:CHENGXU_HTTPS_PROXY $env:HTTPS_PROXY $env:HTTP_PROXY
    $env:NO_PROXY = ((@($env:NO_PROXY -split ',') + @('localhost','127.0.0.1','::1')) |
        ForEach-Object { $_.Trim() } | Where-Object { $_ } | Select-Object -Unique) -join ','
    Write-Output "CX_ROUTE $($cfg.Display)"
    if (!$cfg.HTTPS) { return }
    $uri = [uri]$cfg.HTTPS
    $tcp = New-Object Net.Sockets.TcpClient
    try {
        $pending = $tcp.ConnectAsync($uri.DnsSafeHost, $uri.Port)
        if (!$pending.Wait(2500)) { throw 'timeout' }
    } catch {
        throw "CX_PROXY_UNREACHABLE: $($cfg.Display)"
    } finally { $tcp.Dispose() }
    $env:HTTPS_PROXY = $cfg.HTTPS
    $env:HTTP_PROXY = $cfg.HTTP
}

function Get-CxTunnelFailure([string]$Text) {
    switch -Regex ($Text) {
        'CX_PROXY_PAC' { return 'PAC detected. Set CHENGXU_HTTPS_PROXY.' }
        'CX_PROXY_INVALID' { return 'Invalid proxy URL or protocol.' }
        'CX_PROXY_UNREACHABLE|proxyconnect|proxy authentication|\b407\b' { return 'Proxy unavailable. Check port and proxy authentication.' }
        'tunnel.{0,48}(not found|does not exist|invalid)|invalid tunnel id|\b404\b' { return 'Check Tunnel ID and profile (not found).' }
        '\b(401|403)\b|unauthorized|forbidden|invalid api key' { return 'Check Runtime API key and Tunnel permissions.' }
        'timeout|timed out|deadline exceeded' { return 'Network timeout. Check outbound connectivity.' }
        default { return 'Check tunnel.stdout.log and tunnel.stderr.log.' }
    }
}

function Get-CxTunnelRoute {
    $file = Join-Path $logs 'tunnel.stdout.log'
    $line = Get-Content -LiteralPath $file -TotalCount 8 -ErrorAction SilentlyContinue |
        Where-Object { $_ -match '^CX_ROUTE ' } | Select-Object -First 1
    if ($line) { return ('  ' + $line.Substring(9)) }
    return '  (route unknown)'
}
