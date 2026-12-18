$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$env:PYTHONPATH = "$RepoRoot\apps\api;$RepoRoot\packages\contracts\python;$RepoRoot\integrations;$RepoRoot\policies;$RepoRoot\apps\worker"
$env:QUORUM_DATABASE_URL = if ($env:QUORUM_DATABASE_URL) { $env:QUORUM_DATABASE_URL } else { "sqlite:///./quorum_local.db" }
$env:QUORUM_ENV = if ($env:QUORUM_ENV) { $env:QUORUM_ENV } else { "development" }
$env:QUORUM_SANDBOX_ENABLED = "true"

# Auto-enable live litellm mode if GEMINI_API_KEY is configured in environment or .env; else test_double
$hasGeminiKey = [bool]($env:GEMINI_API_KEY -and $env:GEMINI_API_KEY.Trim().Length -gt 0)
if (-not $hasGeminiKey -and (Test-Path (Join-Path $RepoRoot ".env"))) {
    $keyLine = Get-Content (Join-Path $RepoRoot ".env") | Where-Object { $_ -match '^GEMINI_API_KEY=(.+)$' } | Select-Object -First 1
    if ($keyLine -and ($keyLine -split '=', 2)[1].Trim().Length -gt 0) {
        $hasGeminiKey = $true
    }
}
$env:QUORUM_LLM_MODE = if ($env:QUORUM_LLM_MODE) { $env:QUORUM_LLM_MODE } elseif ($hasGeminiKey) { "litellm" } else { "test_double" }
$env:QUORUM_CELERY_ALWAYS_EAGER = "true"
$env:QUORUM_CHAOS_SWITCHBOARD_ENABLED = "true"

Write-Host "Migrating Quorum database ($($env:QUORUM_DATABASE_URL))..."
& .\.venv\Scripts\python.exe -m alembic -c apps/api/alembic.ini upgrade head
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Starting Quorum API (http://127.0.0.1:8000) and Frontend (http://127.0.0.1:5173)..."
$apiProc = Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "-m", "uvicorn", "quorum_api.main:app", "--app-dir", "apps\api", "--host", "127.0.0.1", "--port", "8000" -PassThru
$webProc = Start-Process -FilePath "npm.cmd" -ArgumentList "--prefix", "apps\web", "run", "dev", "--", "--host", "127.0.0.1", "--port", "5173" -PassThru

Write-Host "Quorum running:"
Write-Host "  Portal & Command Centre: http://127.0.0.1:5173"
Write-Host "  API Swagger Docs:        http://127.0.0.1:8000/docs"
Write-Host "  API PID: $($apiProc.Id) | Web PID: $($webProc.Id)"
