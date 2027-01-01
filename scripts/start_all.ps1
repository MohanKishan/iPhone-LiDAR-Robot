# Starts the server in its own window and opens the dashboard.
#   .\scripts\start_all.ps1              wait for the iPhone
#   .\scripts\start_all.ps1 -Simulate    also start the simulator
param([switch]$Simulate)
. "$PSScriptRoot\common.ps1"
Assert-Setup
$port = Get-ServerPort
$window = { param($script) Start-Process powershell -ArgumentList '-NoProfile', '-NoExit', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSScriptRoot\$script`"" }
if (-not (Test-Server $port)) { & $window 'start_server.ps1' }
Wait-Server $port
if ($Simulate) { & $window 'start_simulator.ps1' }
Start-Process "http://localhost:$port"
