$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Clear any stale process holding port 8000
Get-NetTCPConnection -LocalPort 8000 -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique |
    ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }

$uv = Get-ChildItem -Path (Split-Path $PSScriptRoot -Parent) -Recurse -Filter "uvicorn.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $uv) {
    Write-Host "uvicorn.exe not found. Check your Python virtual environment." -ForegroundColor Red
    exit 1
}

Write-Host "Launching Vexora SpendOS at http://127.0.0.1:8000 ..." -ForegroundColor Cyan
Start-Process "http://127.0.0.1:8000"
& $uv.FullName vexora_server:app --reload --port 8000
