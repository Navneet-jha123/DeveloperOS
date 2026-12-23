# Runs the backend test suite.
#
# Tests use temporary runtime directories and never touch the real database.

[CmdletBinding()]
param(
    [string]$Filter = ''
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $repoRoot 'backend'
$python = Join-Path $env:LOCALAPPDATA 'DeveloperOS\venv\Scripts\python.exe'

if (-not (Test-Path $python)) {
    Write-Error "Virtual environment not found at $python. See README.md setup steps."
    exit 1
}

# This repository sits inside Dropbox. Python bytecode caches and pytest's cache
# are high-churn, zero-value files that would generate constant sync traffic, so
# both are redirected outside the synced folder for the duration of the run.
$env:PYTHONPYCACHEPREFIX = Join-Path $env:LOCALAPPDATA 'DeveloperOS\tmp\pycache'
$cacheDir = Join-Path $env:LOCALAPPDATA 'DeveloperOS\tmp\pytest_cache'

$pytestArgs = @('-m', 'pytest', '-q', '-o', "cache_dir=$cacheDir")
if ($Filter) { $pytestArgs += @('-k', $Filter) }

Push-Location $backend
try {
    & $python @pytestArgs
    $code = $LASTEXITCODE
}
finally {
    Pop-Location
}

if ($code -ne 0) {
    Write-Host "Tests failed (exit $code)." -ForegroundColor Red
    exit $code
}

Write-Host "All tests passed." -ForegroundColor Green
