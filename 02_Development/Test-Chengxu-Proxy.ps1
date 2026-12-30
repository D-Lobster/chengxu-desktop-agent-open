$ErrorActionPreference = 'Stop'
foreach ($file in 'Chengxu-Proxy.ps1','Start-Chengxu-Tunnel.ps1','Chengxu-Manager.ps1') {
    $errors = $null
    [void][Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot $file),[ref]$null,[ref]$errors)
    if ($errors) { throw $errors[0] }
}
. (Join-Path $PSScriptRoot 'Chengxu-Proxy.ps1')
function Check($ok, $case) { if (!$ok) { throw $case }; Write-Output "PASS $case" }
$win = @{ProxyEnable=1; ProxyServer='http=local.test:81;https=secure.test:82'}
$c = Resolve-CxProxy $win '' '' ''
Check ($c.HTTP -eq 'http://local.test:81' -and $c.HTTPS -eq 'http://secure.test:82') split
$c = Resolve-CxProxy $win '' 'http://a:83' 'http://b:84'
Check ($c.Source -eq 'Environment' -and $c.HTTP -eq 'http://b:84' -and $c.HTTPS -eq 'http://a:83') env
$c = Resolve-CxProxy $win 'http://user:fake@host.test:85' 'x' 'y'
Check ($c.Display -eq 'Chengxu host.test:85' -and $c.HTTP -eq $c.HTTPS) redaction
Check ((Resolve-CxProxy @{ProxyEnable=0;ProxyServer='x'} '' '' '').Source -eq 'Direct') disabled
Check ((Resolve-CxProxy $null '' '' 'local.test:87').HTTPS -eq 'http://local.test:87') fallback
Check ((Resolve-CxProxy $null '' '[::1]:88' '').Display -eq 'Environment [::1]:88') ipv6
foreach ($case in @('407 proxy authentication','network timeout','401 unauthorized','Tunnel not found')) {
    $expected = @{'407 proxy authentication'='Proxy';'network timeout'='Network';'401 unauthorized'='Check Runtime';'Tunnel not found'='Check Tunnel'}
    Check ((Get-CxTunnelFailure $case).StartsWith($expected[$case])) $case
}
try { Resolve-CxProxy $null 'bad:99999' '' ''; throw 'invalid accepted' } catch { if ($_ -notmatch 'CX_PROXY_INVALID') { throw } }
try { Resolve-CxProxy @{AutoConfigURL='test'} '' '' ''; throw 'PAC ignored' } catch { if ($_ -notmatch 'CX_PROXY_PAC') { throw } }
$listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
$listener.Start()
try {
    $port = $listener.LocalEndpoint.Port
    function Get-CxWindowsProxy { @{ProxyEnable=1;ProxyServer="127.0.0.1:$port"} }
    $env:CHENGXU_HTTPS_PROXY = $env:HTTP_PROXY = $env:HTTPS_PROXY = $null
    $env:NO_PROXY = 'corp.test,localhost'
    $route = Initialize-CxTunnelProxy
    Check ($route -eq "CX_ROUTE Windows 127.0.0.1:$port" -and $listener.Pending()) port
    Check ($env:NO_PROXY -eq 'corp.test,localhost,127.0.0.1,::1') bypass
    Check ((& $env:ComSpec /d /c 'echo %HTTPS_PROXY%') -eq "http://127.0.0.1:$port") child
} finally { $listener.Stop() }
try { Initialize-CxTunnelProxy; throw 'closed accepted' } catch { if ($_ -notmatch 'CX_PROXY_UNREACHABLE') { throw } }
Write-Output 'PASS invalid, PAC, closed port'
