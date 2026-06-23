
Write-Host "?? Initializing Local Jarvis Setup Primitives..." -ForegroundColor Cyan

# 1. Download official Python package organizer (uv)
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "?? Installing environment manager (uv)..." -ForegroundColor Yellow
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh | iex"
}

# 2. Build local Virtual Environment inside your project
Write-Host "?? Constructing local Python environment layers..." -ForegroundColor Yellow
uv venv .venv
& .venv\Scripts\activate.ps1

# 3. Synchronize development dependencies
Write-Host "?? Synchronizing core engine dependencies..." -ForegroundColor Yellow
uv sync --extra dev

Write-Host "? System primitives built! Run .\OpenJarvis\frontend setup to finish." -ForegroundColor Green

