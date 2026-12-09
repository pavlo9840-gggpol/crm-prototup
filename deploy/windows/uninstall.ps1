[CmdletBinding()]
param([switch]$RemoveBusinessData)
$ErrorActionPreference='Stop'; $ServiceName='KramoLocalCRM'; $Root=Split-Path -Parent $MyInvocation.MyCommand.Path
$ServiceHome=Join-Path (Join-Path $env:ProgramData 'Kramo') 'service'
$ServiceExe=Join-Path $ServiceHome 'KramoService.exe'
$IsAdmin=([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if(-not $IsAdmin){throw 'Run uninstaller as Administrator.'}
$Service=Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
try {
 if($Service){
  if($Service.Status -ne 'Stopped'){
   Stop-Service -Name $ServiceName -Force -ErrorAction Stop
   (Get-Service -Name $ServiceName).WaitForStatus('Stopped',[TimeSpan]::FromSeconds(30))
  }
  if(Test-Path $ServiceExe){
   Push-Location $ServiceHome
   try { & $ServiceExe uninstall; if($LASTEXITCODE -ne 0){throw "Could not unregister Kramo service (exit $LASTEXITCODE)."} }
   finally { Pop-Location }
  }
 }
} catch {
 $CurrentService=Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
 if($CurrentService -and $CurrentService.Status -eq 'Stopped'){
  try { Start-Service -Name $ServiceName -ErrorAction Stop } catch {}
 }
 throw
}
if(Test-Path $ServiceHome){Remove-Item -LiteralPath $ServiceHome -Recurse -Force}
if($RemoveBusinessData){$Data=Join-Path $env:ProgramData 'Kramo';if(Test-Path $Data){Remove-Item -LiteralPath $Data -Recurse -Force}}
Write-Host 'Kramo service removed. Business data is preserved unless -RemoveBusinessData was explicitly supplied.'