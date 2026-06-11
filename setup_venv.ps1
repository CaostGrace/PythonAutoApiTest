# Setup virtual environment on Windows
param(
    [string]$VenvDir = ".venv"
)

Write-Host "Creating virtual environment at $VenvDir ..." -ForegroundColor Cyan
python -m venv $VenvDir

Write-Host "Activating virtual environment ..." -ForegroundColor Cyan
& "$VenvDir\Scripts\Activate.ps1"

Write-Host "Upgrading pip ..." -ForegroundColor Cyan
python -m pip install --upgrade pip --quiet

Write-Host "Installing dependencies ..." -ForegroundColor Cyan
pip install -r requirements.txt --quiet

Write-Host "Setup complete." -ForegroundColor Green
Write-Host "To activate later: .venv\Scripts\Activate.ps1" -ForegroundColor Yellow
