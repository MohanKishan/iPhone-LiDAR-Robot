# Opens the dashboard. The server itself serves the page.
. "$PSScriptRoot\common.ps1"
$port = Get-ServerPort
if (-not (Test-Server $port)) { throw 'The server is not running. Start scripts\start_server.ps1 first.' }
Start-Process "http://localhost:$port"
