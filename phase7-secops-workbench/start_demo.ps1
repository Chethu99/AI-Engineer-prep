$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
Get-NetTCPConnection -LocalPort 8001 -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique |
    ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
$uv = Get-ChildItem -Path (Split-Path $PSScriptRoot -Parent) -Recurse -Filter "uvicorn.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
Start-Process "http://127.0.0.1:8001"
& $uv.FullName secops_server:app --reload --port 8001
