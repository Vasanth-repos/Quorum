$ErrorActionPreference = "Stop"

Write-Host "Starting Quorum backend (port 8000) and frontend (port 5173)..." -ForegroundColor Cyan

$backendProc = Start-Process -FilePath "c:\Quorum\.venv\Scripts\python.exe" `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory "c:\Quorum\backend" `
    -PassThru

$frontendProc = Start-Process -FilePath "npm.cmd" `
    -ArgumentList "run", "dev" `
    -WorkingDirectory "c:\Quorum\frontend" `
    -PassThru

Write-Host "Backend PID: $($backendProc.Id) -> http://127.0.0.1:8000/docs"
Write-Host "Frontend PID: $($frontendProc.Id) -> http://127.0.0.1:5173"
Write-Host "Press Ctrl+C or close windows to stop."
