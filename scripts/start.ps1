# Run Agent Studio without Docker (Windows PowerShell). Needs Python 3.12+ and Node 20+.
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1
# Set $env:REBUILD = "1" to rebuild the web UI after pulling changes.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

if (-not (Test-Path ".venv")) { py -3 -m venv .venv }
& .\.venv\Scripts\pip.exe install -q -r backend\requirements.txt

if (-not (Test-Path "frontend\dist") -or $env:REBUILD -eq "1") {
    Push-Location frontend
    npm ci --no-audit --no-fund
    npm run build
    Pop-Location
}

Set-Location backend
Write-Host "Agent Studio: http://127.0.0.1:8000"
& ..\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
