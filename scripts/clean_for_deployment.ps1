# Clean temporary caches, unused test media, and optional dev SQLite database before production deployment.
# Run: powershell -ExecutionPolicy Bypass -File scripts/clean_for_deployment.ps1 [-ResetDatabase]
param(
    [switch]$ResetDatabase
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

Write-Host "Cleaning Python and pytest caches..."
Get-ChildItem -Path $Root -Recurse -Directory -Force -Include "__pycache__", ".pytest_cache" |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

Write-Host "Cleaning test audio recordings, transcripts, and generated reports..."
foreach ($sub in @("recordings", "transcripts", "reports")) {
    $dir = Join-Path $Root "storage\$sub"
    if (Test-Path $dir) {
        Get-ChildItem -Path $dir -Force | Where-Object { $_.Name -ne ".gitkeep" } |
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if ($ResetDatabase) {
    $dbPath = Join-Path $Root "backend\exit_interviews.db"
    if (Test-Path $dbPath) {
        Remove-Item -Path $dbPath -Force
        Write-Host "Removed local dev SQLite DB: $dbPath"
    }
}

Write-Host "Deployment cleanup complete."
