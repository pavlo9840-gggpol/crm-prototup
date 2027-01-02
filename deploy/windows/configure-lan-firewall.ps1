[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$LanSubnet,[switch]$Remove)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$ruleName = 'Kramo LAN HTTPS (TCP 443)'
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw 'Run this script in an elevated PowerShell session.' }
if ($Remove) { Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule; Write-Host 'Kramo LAN HTTPS firewall rule removed.'; exit 0 }
$parts = $LanSubnet.Split('/')
if ($parts.Count -ne 2) { throw 'Specify an IPv4 subnet in CIDR form, for example 192.168.1.0/24.' }
$ip = $null; $prefix = 0
if (-not [System.Net.IPAddress]::TryParse($parts[0], [ref]$ip) -or $ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { throw 'LanSubnet must contain a valid IPv4 network address.' }
if (-not [int]::TryParse($parts[1], [ref]$prefix) -or $prefix -lt 8 -or $prefix -gt 30) { throw 'IPv4 prefix must be between /8 and /30.' }
$octets = $ip.GetAddressBytes()
$isPrivate = ($octets[0] -eq 10) -or ($octets[0] -eq 172 -and $octets[1] -ge 16 -and $octets[1] -le 31) -or ($octets[0] -eq 192 -and $octets[1] -eq 168)
if (-not $isPrivate) { throw 'Only RFC1918 private LAN subnets are allowed; public ranges are rejected.' }
$privateProfiles = @(Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq 'Private' })
if ($privateProfiles.Count -eq 0) { throw 'No active Windows network profile is marked Private. Set the trusted LAN adapter to Private first; this script will not change network profiles.' }
$caddy = Get-Command caddy.exe -ErrorAction SilentlyContinue
if (-not $caddy) { throw 'Caddy is not installed or not on PATH. Install and configure Caddy, then rerun this script.' }
Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Action Allow -Protocol TCP -LocalPort 443 -RemoteAddress $LanSubnet -Profile Private -Program $caddy.Source | Out-Null
Write-Host "Created inbound TCP 443 rule for $LanSubnet on the Private profile only."
Write-Host 'No rules were opened for Waitress (8000) or PostgreSQL (5432).'
