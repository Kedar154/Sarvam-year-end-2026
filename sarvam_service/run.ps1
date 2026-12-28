$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv")) {
    Write-Host "Creating Python virtual environment..."
    python -m venv .venv
}

Write-Host "Installing dependencies..."
.\.venv\Scripts\python.exe -m pip install -q -r requirements.txt

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example -- remember to paste your real SARVAM_API_KEY in sarvam_service\.env"
}

Write-Host "Starting Loka x Sarvam Python layer on http://127.0.0.1:8081 (forwarding to Rust on http://127.0.0.1:8082)..."
.\.venv\Scripts\uvicorn.exe main:app --host 127.0.0.1 --port 8081 --reload --timeout-graceful-shutdown 3
