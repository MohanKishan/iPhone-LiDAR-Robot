# Runs the perception server in this window. Ctrl+C stops it.
. "$PSScriptRoot\common.ps1"
Assert-Setup
Set-Location $Root
& $Python -m server.main
