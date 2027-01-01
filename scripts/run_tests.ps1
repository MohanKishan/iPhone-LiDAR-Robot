# Runs the automated tests. Extra arguments go to pytest.
. "$PSScriptRoot\common.ps1"
Assert-Setup
Set-Location $Root
& $Python -m pytest -q @args
exit $LASTEXITCODE
