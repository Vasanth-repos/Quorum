$ErrorActionPreference = "Stop"

$RootDir = $PSScriptRoot
$VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { "python.exe" }
$EnvFile = Join-Path $RootDir ".env"
$EnvExample = Join-Path $RootDir ".env.example"

if (-not (Test-Path $EnvFile) -and (Test-Path $EnvExample)) {
    Copy-Item $EnvExample $EnvFile
    Write-Host "Created .env from .env.example" -ForegroundColor Yellow
}

Write-Host "Starting Quorum backend (port 8000) and frontend (port 5173)..." -ForegroundColor Cyan

$backendProc = Start-Process -FilePath $PythonExe `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory (Join-Path $RootDir "backend") `
    -PassThru

$frontendProc = Start-Process -FilePath "npm.cmd" `
    -ArgumentList "run", "dev" `
    -WorkingDirectory (Join-Path $RootDir "frontend") `
    -PassThru

Write-Host "Backend PID: $($backendProc.Id) -> http://127.0.0.1:8000/docs"
Write-Host "Frontend PID: $($frontendProc.Id) -> http://127.0.0.1:5173"
Write-Host "Press Ctrl+C or close windows to stop."
