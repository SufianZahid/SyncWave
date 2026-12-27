# Allow the ports from config.json through Windows Firewall.
# Run in PowerShell as Administrator:
#   .\network\windows_firewall.ps1            add the rules
#   .\network\windows_firewall.ps1 -Remove    delete them again
param(
    [string]$Config = "config.json",
    [switch]$Remove
)

$settings = Get-Content $Config -Raw | ConvertFrom-Json
$tcpPorts = @($settings.tcp_port, $settings.file_port, $settings.p2p_port) | Where-Object { $_ }
$udpPorts = @($settings.udp_port, $settings.p2p_port) | Where-Object { $_ }

Get-NetFirewallRule -DisplayName "SyncWave *" -ErrorAction SilentlyContinue |
    Remove-NetFirewallRule

if (-not $Remove) {
    New-NetFirewallRule -DisplayName "SyncWave TCP" -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort $tcpPorts
    New-NetFirewallRule -DisplayName "SyncWave UDP" -Direction Inbound -Action Allow `
        -Protocol UDP -LocalPort $udpPorts
}
