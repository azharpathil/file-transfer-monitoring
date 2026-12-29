# Run on the PC that has Docker, from the project folder. Tests the other PC, then saves its address in .env.
param([Parameter(Mandatory = $true)][ipaddress]$OllamaPcIp)
$ErrorActionPreference = "Stop"
$url = "http://${OllamaPcIp}:11434"
$envFile = Join-Path (Split-Path $PSScriptRoot -Parent) ".env"

Write-Host "Testing $url ..."
try { $version = (Invoke-RestMethod "$url/api/version" -TimeoutSec 10).version }
catch {
    Write-Host "Cannot reach Ollama: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Nothing was changed. Check that:"
    Write-Host "  - both PCs are on the same network, and the other PC is awake with Ollama running"
    Write-Host "  - 1-ollama-pc.ps1 finished there, and was given THIS PC's address"
    Write-Host "  - the Wi-Fi is not a guest network (those often stop PCs from seeing each other)"
    exit 1
}
Write-Host "OK  Ollama $version answers"

$lines = @(Get-Content $envFile | Where-Object { $_ -notmatch '^\s*OLLAMA_URL=' }) + "OLLAMA_URL=$url"
[IO.File]::WriteAllText($envFile, ($lines -join "`n") + "`n")
Write-Host "OK  Saved in .env"
Write-Host ""
Write-Host "Now run:" -ForegroundColor Green
Write-Host "  docker compose up -d --build"
Write-Host "  docker compose exec monitor python check_ollama.py"
