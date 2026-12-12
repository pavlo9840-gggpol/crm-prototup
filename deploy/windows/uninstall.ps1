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
  if(-not (Test-Path -LiteralPath $ServiceExe)){throw 'Kramo service exists but its service wrapper is missing; refusing to remove installed files.'}
  if($Service.Status -ne 'Stopped'){
   Stop-Service -Name $ServiceName -Force -ErrorAction Stop
   (Get-Service -Name $ServiceName).WaitForStatus('Stopped',[TimeSpan]::FromSeconds(30))
  }
  Push-Location $ServiceHome
  try { & $ServiceExe uninstall; if($LASTEXITCODE -ne 0){throw "Could not unregister Kramo service (exit $LASTEXITCODE)."} }
  finally { Pop-Location }
  for($i=0;$i -lt 30;$i++){
   if(-not (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue)){break}
   Start-Sleep -Seconds 1
  }
  if(Get-Service -Name $ServiceName -ErrorAction SilentlyContinue){throw 'Kramo service is still registered; refusing to remove installed files.'}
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