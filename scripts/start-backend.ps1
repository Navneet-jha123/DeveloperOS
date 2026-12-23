# Starts the Developer OS backend for local development.
#
# Binds to 127.0.0.1 only. Never change this to 0.0.0.0 before authentication
# exists (see docs/security.md).

[CmdletBinding()]
param(
    [int]$Port = 8000,
    [switch]$NoReload
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $repoRoot 'backend'
$python = Join-Path $env:LOCALAPPDATA 'DeveloperOS\venv\Scripts\python.exe'

if (-not (Test-Path $python)) {
    Write-Error "Virtual environment not found at $python. See README.md setup steps."
    exit 1
}

if (-not (Test-Path (Join-Path $backend 'app\main.py'))) {
    Write-Error "Backend sources not found under $backend."
    exit 1
}

Write-Host "Developer OS backend" -ForegroundColor Cyan
Write-Host "  python : $python"
Write-Host "  cwd    : $backend"
Write-Host "  url    : http://127.0.0.1:$Port"
Write-Host "  docs   : http://127.0.0.1:$Port/docs"
Write-Host ""

$uvicornArgs = @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', "$Port")
if (-not $NoReload) { $uvicornArgs += '--reload' }

Push-Location $backend
try {
    & $python @uvicornArgs
}
finally {
    Pop-Location
}
