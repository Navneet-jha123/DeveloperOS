# Creates a consistent copy of the live SQLite database using the SQLite
# online-backup API (never a raw file copy, which can capture a torn state).
#
# Output goes to backups\ in the repository by default. Phase 2 will add
# manifests, hashes and a Dropbox target; this script is the manual interim.

[CmdletBinding()]
param(
    [string]$Destination = ''
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $env:LOCALAPPDATA 'DeveloperOS\venv\Scripts\python.exe'
$source = Join-Path $env:LOCALAPPDATA 'DeveloperOS\data\developer_os.db'

if (-not $Destination) {
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH-mm-ssZ')
    $Destination = Join-Path $repoRoot "backups\developer_os-$stamp.db"
}

if (-not (Test-Path $python)) {
    Write-Error "Virtual environment not found at $python."
    exit 1
}

if (-not (Test-Path $source)) {
    Write-Error "Live database not found at $source. Start the backend once first."
    exit 1
}

$destDir = Split-Path -Parent $Destination
if (-not (Test-Path $destDir)) { New-Item -ItemType Directory -Path $destDir -Force | Out-Null }

if (Test-Path $Destination) {
    Write-Error "Destination already exists: $Destination (refusing to overwrite)."
    exit 1
}

$script = @'
import sqlite3, sys, hashlib, os

source, destination = sys.argv[1], sys.argv[2]
src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
dst = sqlite3.connect(destination)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()

check = sqlite3.connect(destination)
try:
    integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
    version = check.execute("PRAGMA user_version").fetchone()[0]
finally:
    check.close()

digest = hashlib.sha256()
with open(destination, "rb") as handle:
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
        digest.update(chunk)

size = os.path.getsize(destination)
print(f"backup     : {destination}")
print(f"bytes      : {size}")
print(f"sha256     : {digest.hexdigest()}")
print(f"integrity  : {integrity}")
print(f"schema_ver : {version}")

if integrity != "ok":
    print("FAILED: snapshot failed the integrity check", file=sys.stderr)
    sys.exit(1)
'@

$tempScript = Join-Path $env:TEMP "devos_backup_$([guid]::NewGuid().ToString('N')).py"
Set-Content -Path $tempScript -Value $script -Encoding UTF8

try {
    & $python $tempScript $source $Destination
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    Remove-Item $tempScript -Force -ErrorAction SilentlyContinue
}

Write-Host "Backup complete." -ForegroundColor Green
