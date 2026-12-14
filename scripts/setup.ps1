$ErrorActionPreference='Stop'
python -m pip install -r (Join-Path $PSScriptRoot '..\requirements.txt')
& (Join-Path $PSScriptRoot 'build_cpp.ps1')
python (Join-Path $PSScriptRoot 'seed_database.py')
Write-Host 'Next: python scripts/create_admin.py, then python app.py'
