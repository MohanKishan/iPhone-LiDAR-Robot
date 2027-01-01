# Creates the Python environment. Run once, and again after requirements change.
. "$PSScriptRoot\common.ps1"
if (-not (Test-Path $Python)) {
    $base = Get-Command py, python -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $base) { throw 'Python 3.11 or newer is required: https://www.python.org/downloads/' }
    & $base.Source -m venv (Join-Path $Root '.venv')
    if ($LASTEXITCODE) { throw 'Could not create the Python environment.' }
}
& $Python -m pip install --disable-pip-version-check -r (Join-Path $Root 'server\requirements.txt')
if ($LASTEXITCODE) { throw 'Could not install the Python packages.' }
Write-Host 'Ready. Start everything with scripts\start_all.ps1'
