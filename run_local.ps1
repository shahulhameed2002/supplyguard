# One command to run SupplyGuard locally on Windows PowerShell:  .\run_local.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path backend\.venv)) { python -m venv backend\.venv }
& backend\.venv\Scripts\Activate.ps1
pip install -q -r backend\requirements.txt
if (-not (Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env }
Push-Location frontend
if (-not (Test-Path node_modules)) { npm install --no-audit --no-fund }
npm run build
Pop-Location
Set-Location backend
$erp = Start-Process -PassThru -NoNewWindow uvicorn -ArgumentList "mock_erp.main:app","--port","8100"
try {
  Write-Host "SupplyGuard on http://localhost:8000  (API docs: http://localhost:8000/docs)"
  uvicorn app.main:app --port 8000
} finally { Stop-Process -Id $erp.Id -ErrorAction SilentlyContinue }
