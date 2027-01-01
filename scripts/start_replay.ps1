# Replays a recorded session in the dashboard. Without -File, the newest one.
param([string]$File, [double]$Speed = 1, [switch]$Loop)
. "$PSScriptRoot\common.ps1"
Assert-Setup
$arguments = @('-m', 'replay.run', '--url', "ws://127.0.0.1:$(Get-ServerPort)/ws/sensor",
    '--speed', $Speed.ToString([Globalization.CultureInfo]::InvariantCulture))
if ($File) { $arguments += (Resolve-Path $File).Path }
if ($Loop) { $arguments += '--loop' }
Set-Location $Root
& $Python @arguments
