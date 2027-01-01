# Streams SIMULATED depth, for testing without the iPhone.
param(
    [ValidateSet('room', 'wall', 'approach', 'corridor', 'blackout')][string]$Scene = 'room',
    [double]$Fps = 10,
    [switch]$Portrait
)
. "$PSScriptRoot\common.ps1"
Assert-Setup
Set-Location $Root
$roll = if ($Portrait) { 90 } else { 0 }
$fpsText = $Fps.ToString([Globalization.CultureInfo]::InvariantCulture)
& $Python -m simulator.run --url "ws://127.0.0.1:$(Get-ServerPort)/ws/sensor" --scene $Scene --fps $fpsText --roll $roll
