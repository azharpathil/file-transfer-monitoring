# Run on the Docker PC, in PowerShell opened with "Run as administrator".
# Lets ONE other PC open the monitor's page (port 8082). The page has no login, so everyone else stays blocked.
#   Undo:  add  -Off
param([ipaddress]$ViewerPcIp, [switch]$Off)
$ErrorActionPreference = "Stop"
$allow = "File transfer page: allow second PC"
$block = "File transfer page: block everyone else"
$envFile = Join-Path (Split-Path $PSScriptRoot -Parent) ".env"

$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Please open PowerShell with 'Run as administrator' and run this again." -ForegroundColor Red
    exit 1
}
if (-not $Off -and -not $ViewerPcIp) { Write-Host "Add the second PC's address:  -ViewerPcIp 10.0.0.5" -ForegroundColor Red; exit 1 }

function Step-Ip([ipaddress]$ip, [int]$by) {
    $b = $ip.GetAddressBytes(); [Array]::Reverse($b)
    $n = [BitConverter]::GetBytes([uint32]([BitConverter]::ToUInt32($b, 0) + $by)); [Array]::Reverse($n)
    return ([ipaddress]$n).ToString()
}

Get-NetFirewallRule -DisplayName $allow, $block -ErrorAction SilentlyContinue | Remove-NetFirewallRule
$bind = "127.0.0.1"
if (-not $Off) {
    # Docker Desktop has its own rule that allows everyone. A block rule wins over it, so block all other addresses.
    $others = @("1.0.0.0-$(Step-Ip $ViewerPcIp -1)", "$(Step-Ip $ViewerPcIp 1)-255.255.255.254")
    New-NetFirewallRule -DisplayName $block -Direction Inbound -Action Block -Protocol TCP -LocalPort 8082 -RemoteAddress $others -Profile Any | Out-Null
    New-NetFirewallRule -DisplayName $allow -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8082 -RemoteAddress "$ViewerPcIp" -Profile Any | Out-Null
    Write-Host "OK  Firewall: only $ViewerPcIp can open port 8082"
    $bind = "0.0.0.0"
}
$lines = @(Get-Content $envFile | Where-Object { $_ -notmatch '^\s*PAGE_BIND=' }) + "PAGE_BIND=$bind"
[IO.File]::WriteAllText($envFile, ($lines -join "`n") + "`n")
Write-Host "OK  Saved in .env"
Write-Host ""
Write-Host "Now apply it, in the project folder:" -ForegroundColor Green
Write-Host "  docker compose up -d"
if (-not $Off) {
    $ip = (Find-NetRoute -RemoteIPAddress "$ViewerPcIp" | Select-Object -First 1).IPAddress
    Write-Host "Then open on the second PC:"
    Write-Host "  http://${ip}:8082"
}
