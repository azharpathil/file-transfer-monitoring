# Run on the PC that has the GPU and Ollama, in PowerShell opened with "Run as administrator".
# Lets ONE other PC use Ollama. Ollama has no login, so everyone else stays blocked.
param(
    [Parameter(Mandatory = $true)][ipaddress]$DockerPcIp,
    [string]$Model = "gpt-oss:20b"
)
$ErrorActionPreference = "Stop"
$ruleName = "Ollama for file-transfer-monitor"

$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Please open PowerShell with 'Run as administrator' and run this again." -ForegroundColor Red
    exit 1
}

# 1. Make Ollama listen on the network, not only on this PC
[Environment]::SetEnvironmentVariable("OLLAMA_HOST", "0.0.0.0:11434", "Machine")
if ([Environment]::GetEnvironmentVariable("OLLAMA_HOST", "User")) {
    [Environment]::SetEnvironmentVariable("OLLAMA_HOST", "0.0.0.0:11434", "User")
}
Write-Host "OK  Ollama is set to listen on the network"

# 2. Windows may have made its own rules for ollama.exe. A "block" rule would win over ours,
#    and an "allow" rule would open Ollama to everyone, so turn both kinds off.
Get-NetFirewallApplicationFilter | Where-Object { $_.Program -like "*\ollama*.exe" } |
    Get-NetFirewallRule | Where-Object { $_.Direction -eq "Inbound" -and $_.Enabled -eq "True" } |
    ForEach-Object { Disable-NetFirewallRule -Name $_.Name; Write-Host "OK  Turned off old firewall rule: $($_.DisplayName) ($($_.Action))" }

# 3. Allow only the Docker PC
Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Action Allow -Protocol TCP -LocalPort 11434 -RemoteAddress "$DockerPcIp" -Profile Any | Out-Null
Write-Host "OK  Firewall allows only $DockerPcIp on port 11434"

# 4. Ollama reads the new setting only when it starts
Write-Host ""
Write-Host "Now restart Ollama: right-click its icon near the clock, choose Quit, then open Ollama from the Start menu." -ForegroundColor Yellow
Read-Host "Press Enter when it is running again" | Out-Null

$open = Get-NetTCPConnection -LocalPort 11434 -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -notin "127.0.0.1", "::1" }
if (-not $open) {
    Write-Host "Ollama is not listening on the network yet. Quit it fully and start it again, or restart this PC, then run this script again." -ForegroundColor Red
    exit 1
}
Write-Host "OK  Ollama is listening on the network"

$names = (Invoke-RestMethod "http://127.0.0.1:11434/api/tags" -TimeoutSec 15).models.name
if ($names -notcontains $Model) { Write-Host "The model is missing. Run:  ollama pull $Model" -ForegroundColor Yellow }
else { Write-Host "OK  Model $Model is installed" }

$ip = (Find-NetRoute -RemoteIPAddress "$DockerPcIp" | Select-Object -First 1).IPAddress
Write-Host ""
Write-Host "Done. On the Docker PC, in the project folder, run:" -ForegroundColor Green
Write-Host "  powershell -ExecutionPolicy Bypass -File two-pc\2-docker-pc.ps1 -OllamaPcIp $ip"
