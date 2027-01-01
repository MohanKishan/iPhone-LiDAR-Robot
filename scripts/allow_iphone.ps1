#Requires -RunAsAdministrator
# Lets devices on the same local network reach the server's port. Run once, in
# an administrator PowerShell. Undo: Remove-NetFirewallRule -Name iPhoneLiDAR
. "$PSScriptRoot\common.ps1"
$port = Get-ServerPort
Remove-NetFirewallRule -Name 'iPhoneLiDAR' -ErrorAction SilentlyContinue
New-NetFirewallRule -Name 'iPhoneLiDAR' -DisplayName 'iPhone LiDAR server' -Direction Inbound `
    -Action Allow -Protocol TCP -LocalPort $port -RemoteAddress LocalSubnet -Profile Any | Out-Null
Write-Host "Port $port is open to the local network."

# A block rule beats an allow rule. Windows adds one if its prompt is declined.
$blocked = Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue |
    Where-Object { $_.Program -like '*python*' } |
    Get-NetFirewallRule | Where-Object { $_.Action -eq 'Block' -and $_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' }
if ($blocked) {
    Write-Warning 'These rules still block Python. Remove them in Windows Defender Firewall > Inbound Rules:'
    $blocked | ForEach-Object { Write-Warning "  $($_.DisplayName)" }
}
