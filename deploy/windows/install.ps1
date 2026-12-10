[CmdletBinding()]
$ErrorActionPreference='Stop'; Set-StrictMode -Version Latest
$Root=Split-Path -Parent $MyInvocation.MyCommand.Path; $Data=Join-Path $env:ProgramData 'Kramo'
$EnvFile=Join-Path $Data 'kramo.env'; $LicenseConfig=Join-Path $Root 'license-config.json'; $UpdateConfigDir=Join-Path $Data 'updates'; $UpdateConfig=Join-Path $UpdateConfigDir 'updater.json'; $ServiceHome=Join-Path $Data 'service'; $ServiceExe=Join-Path $ServiceHome 'KramoService.exe'; $Python=Join-Path $Root 'runtime\python.exe'; $App=Join-Path $Root 'app'; $ServiceName='KramoLocalCRM'
New-Item -ItemType Directory -Force -Path (Join-Path $Data 'logs') | Out-Null
$InstallLog=Join-Path $Data 'logs\install.log'
Start-Transcript -Path $InstallLog -Append | Out-Null
trap { Write-Host ("Kramo installation failed: " + $_.Exception.Message) -ForegroundColor Red; try { Stop-Transcript | Out-Null } catch {}; exit 1 }
$IsAdmin=([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if(-not $IsAdmin){throw 'Run the installer as Administrator.'}
if(-not(Test-Path $Python) -or -not(Test-Path (Join-Path $Root 'KramoService.exe')) -or -not(Test-Path (Join-Path $App 'manage.py'))){throw 'Installation payload is incomplete.'}
New-Item -ItemType Directory -Force -Path $Data,(Join-Path $Data 'data'),(Join-Path $Data 'backups'),(Join-Path $Data 'logs'),$UpdateConfigDir | Out-Null
if(-not(Test-Path -LiteralPath $UpdateConfig)){
 $PackagedUpdateConfig=Join-Path $Root 'update-config.json'
 if(Test-Path -LiteralPath $PackagedUpdateConfig){Copy-Item -LiteralPath $PackagedUpdateConfig -Destination $UpdateConfig}
 else {'{"feed_url":"","public_key":""}' | Set-Content -LiteralPath $UpdateConfig -Encoding UTF8}
}
if(-not(Test-Path -LiteralPath $LicenseConfig)){throw 'Publisher license public-key configuration is missing.'}
$LicenseSettings=Get-Content -Raw -LiteralPath $LicenseConfig | ConvertFrom-Json
$LicensePublicKey=[string]$LicenseSettings.public_key
if($LicensePublicKey.Length -ne 43 -or $LicensePublicKey -match '[^A-Za-z0-9_-]'){throw 'Publisher Ed25519 public key is not configured. This installer cannot be used for an unlicensed installation.'}
 $Rng=[Security.Cryptography.RandomNumberGenerator]::Create()
 $RandomBytes=New-Object byte[] 64
 try { $Rng.GetBytes($RandomBytes) } finally { $Rng.Dispose() }
 $Secret=[Convert]::ToBase64String($RandomBytes)
 @("DJANGO_SECRET_KEY=$Secret","DJANGO_DEBUG=0","DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,[::1]","AUTOZAPAZ_DATA_DIR=$(Join-Path $Data 'data')","AUTOZAPAZ_BACKUP_DIR=$(Join-Path $Data 'backups')","AUTOZAPAZ_LICENSE_PUBLIC_KEY=$LicensePublicKey","AUTOZAPAZ_REQUIRE_LICENSE=1","AUTOZAPAZ_SECURE_COOKIES=0") | Set-Content -Path $EnvFile -Encoding ASCII
}
else {
 $ExistingSecret=(Get-Content $EnvFile | Where-Object {$_ -match '^DJANGO_SECRET_KEY='} | Select-Object -First 1)
 if(-not $ExistingSecret){throw 'Existing Kramo configuration has no DJANGO_SECRET_KEY.'}
 $Secret=$ExistingSecret.Substring('DJANGO_SECRET_KEY='.Length)
 $ExistingLicenseLine=(Get-Content $EnvFile | Where-Object {$_ -match '^AUTOZAPAZ_LICENSE_PUBLIC_KEY='} | Select-Object -First 1)
 if($ExistingLicenseLine){
  $ExistingLicenseKey=$ExistingLicenseLine.Substring('AUTOZAPAZ_LICENSE_PUBLIC_KEY='.Length)
  if($ExistingLicenseKey -ne $LicensePublicKey){throw 'Existing publisher license key differs from this installer. Refusing an unsafe key replacement.'}
 } else {
  Add-Content -LiteralPath $EnvFile -Value "AUTOZAPAZ_LICENSE_PUBLIC_KEY=$LicensePublicKey" -Encoding ASCII
 }
}
$ServiceTemplate=Join-Path $Root 'KramoService.xml'
if(-not(Test-Path $ServiceTemplate)){throw 'WinSW service configuration is missing.'}
New-Item -ItemType Directory -Force -Path $ServiceHome | Out-Null
Copy-Item -LiteralPath (Join-Path $Root 'KramoService.exe') -Destination $ServiceExe -Force
$ServiceXml=Get-Content -Raw -Path $ServiceTemplate
$ServiceXml=$ServiceXml.Replace('__LICENSE_PUBLIC_KEY__',$LicensePublicKey).Replace('__DJANGO_SECRET_KEY__',$Secret).Replace('__PYTHON_EXE__',$Python).Replace('__APP_DIR__',$App).Replace('__DATA_DIR__',(Join-Path $Data 'data')).Replace('__BACKUP_DIR__',(Join-Path $Data 'backups')).Replace('__LOG_DIR__',(Join-Path $Data 'logs'))
Set-Content -Path (Join-Path $ServiceHome 'KramoService.xml') -Value $ServiceXml -Encoding UTF8
$Acl=Get-Acl $Data; $Acl.SetAccessRuleProtection($true,$false)
$SystemRule=New-Object System.Security.AccessControl.FileSystemAccessRule('SYSTEM','FullControl','ContainerInherit,ObjectInherit','None','Allow')
$AdminRule=New-Object System.Security.AccessControl.FileSystemAccessRule('Administrators','FullControl','ContainerInherit,ObjectInherit','None','Allow')
$Acl.SetAccessRule($SystemRule); $Acl.SetAccessRule($AdminRule); Set-Acl -Path $Data -AclObject $Acl
$ConfigAcl=Get-Acl -LiteralPath $UpdateConfig
$UsersSid=New-Object System.Security.Principal.SecurityIdentifier([System.Security.Principal.WellKnownSidType]::BuiltinUsersSid,$null)
$UsersReadRule=New-Object System.Security.AccessControl.FileSystemAccessRule($UsersSid,'Read','Allow')
$ConfigAcl.SetAccessRule($UsersReadRule); Set-Acl -LiteralPath $UpdateConfig -AclObject $ConfigAcl
$ExistingService=Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if($ExistingService){
 if($ExistingService.Status -ne 'Stopped'){
  Stop-Service -Name $ServiceName -Force -ErrorAction Stop
  (Get-Service -Name $ServiceName).WaitForStatus('Stopped',[TimeSpan]::FromSeconds(45))
 }
 Push-Location $ServiceHome
 try {
  & $ServiceExe uninstall
  if($LASTEXITCODE -ne 0){throw "Could not remove previous service wrapper (exit $LASTEXITCODE)."}
 } finally { Pop-Location }
}
$env:DJANGO_SECRET_KEY=$Secret
$env:DJANGO_DEBUG='0'
$env:DJANGO_ALLOWED_HOSTS='localhost,127.0.0.1,[::1]'
$env:AUTOZAPAZ_DATA_DIR=Join-Path $Data 'data'
$env:AUTOZAPAZ_BACKUP_DIR=Join-Path $Data 'backups'
$env:AUTOZAPAZ_LICENSE_PUBLIC_KEY=$LicensePublicKey
$env:AUTOZAPAZ_REQUIRE_LICENSE='1'
function Show-KramoServiceDiagnostics {
 Write-Host 'Kramo service status and recent logs:'
 try { & $ServiceExe status 2>&1 | ForEach-Object { Write-Host $_ } } catch {}
 $LogDirectory=Join-Path $Data 'logs'
 if(Test-Path $LogDirectory){
  Get-ChildItem -LiteralPath $LogDirectory -File | Sort-Object LastWriteTime -Descending | Select-Object -First 5 | ForEach-Object {
   Write-Host ("--- " + $_.Name + " ---")
   Get-Content -LiteralPath $_.FullName -Tail 60 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ }
  }
 }
}
Push-Location $ServiceHome
try {
 & $ServiceExe install
 if($LASTEXITCODE -ne 0){throw "WinSW service registration failed with exit code $LASTEXITCODE."}
 $Registered=$false
 for($i=0;$i -lt 10;$i++){
  if(Get-Service -Name $ServiceName -ErrorAction SilentlyContinue){$Registered=$true;break}
  Start-Sleep -Seconds 1
 }
 if(-not $Registered){
  & sc.exe query $ServiceName 2>&1 | ForEach-Object { Write-Host $_ }
  throw "WinSW returned success but Windows service $ServiceName was not registered."
 }
} finally { Pop-Location }

Push-Location $Root
try {
 & $Python (Join-Path $App 'manage.py') migrate --noinput
 if($LASTEXITCODE -ne 0){throw "Database migration failed with exit code $LASTEXITCODE."}
} finally { Pop-Location }

try {
 Start-Service -Name $ServiceName -ErrorAction Stop
} catch {
 Write-Host ("Start-Service failed: " + $_.Exception.Message)
 Show-KramoServiceDiagnostics
 throw
}
$Ready=$false
for($i=0;$i -lt 30;$i++){
 try {
  $Response=Invoke-WebRequest -Uri 'http://127.0.0.1:8000/login/' -UseBasicParsing -TimeoutSec 2
  if($Response.StatusCode -ge 200 -and $Response.StatusCode -lt 500){$Ready=$true;break}
 } catch { Start-Sleep -Seconds 2 }
}
if(-not $Ready){
 Show-KramoServiceDiagnostics
 throw 'Kramo service did not pass the local HTTP health check. See %ProgramData%\\Kramo\\logs\\install.log and service logs.'
}
Stop-Transcript | Out-Null
Write-Host 'Kramo installed. Launch Kramo CRM from the Start menu or desktop shortcut.'){throw 'Publisher Ed25519 public key is not configured. This installer cannot be used for an unlicensed installation.'}
$Secret=''
if(-not(Test-Path $EnvFile)){
 $Rng=[Security.Cryptography.RandomNumberGenerator]::Create()
 $RandomBytes=New-Object byte[] 64
 try { $Rng.GetBytes($RandomBytes) } finally { $Rng.Dispose() }
 $Secret=[Convert]::ToBase64String($RandomBytes)
 @("DJANGO_SECRET_KEY=$Secret","DJANGO_DEBUG=0","DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,[::1]","AUTOZAPAZ_DATA_DIR=$(Join-Path $Data 'data')","AUTOZAPAZ_BACKUP_DIR=$(Join-Path $Data 'backups')","AUTOZAPAZ_REQUIRE_LICENSE=1","AUTOZAPAZ_SECURE_COOKIES=0") | Set-Content -Path $EnvFile -Encoding ASCII
}
else {
 $ExistingSecret=(Get-Content $EnvFile | Where-Object {$_ -match '^DJANGO_SECRET_KEY='} | Select-Object -First 1)
 if(-not $ExistingSecret){throw 'Existing Kramo configuration has no DJANGO_SECRET_KEY.'}
 $Secret=$ExistingSecret.Substring('DJANGO_SECRET_KEY='.Length)
}
$ServiceTemplate=Join-Path $Root 'KramoService.xml'
if(-not(Test-Path $ServiceTemplate)){throw 'WinSW service configuration is missing.'}
New-Item -ItemType Directory -Force -Path $ServiceHome | Out-Null
Copy-Item -LiteralPath (Join-Path $Root 'KramoService.exe') -Destination $ServiceExe -Force
$ServiceXml=Get-Content -Raw -Path $ServiceTemplate
$ServiceXml=$ServiceXml.Replace('__DJANGO_SECRET_KEY__',$Secret).Replace('__PYTHON_EXE__',$Python).Replace('__APP_DIR__',$App).Replace('__DATA_DIR__',(Join-Path $Data 'data')).Replace('__BACKUP_DIR__',(Join-Path $Data 'backups')).Replace('__LOG_DIR__',(Join-Path $Data 'logs'))
Set-Content -Path (Join-Path $ServiceHome 'KramoService.xml') -Value $ServiceXml -Encoding UTF8
$Acl=Get-Acl $Data; $Acl.SetAccessRuleProtection($true,$false)
$SystemRule=New-Object System.Security.AccessControl.FileSystemAccessRule('SYSTEM','FullControl','ContainerInherit,ObjectInherit','None','Allow')
$AdminRule=New-Object System.Security.AccessControl.FileSystemAccessRule('Administrators','FullControl','ContainerInherit,ObjectInherit','None','Allow')
$Acl.SetAccessRule($SystemRule); $Acl.SetAccessRule($AdminRule); Set-Acl -Path $Data -AclObject $Acl
$ConfigAcl=Get-Acl -LiteralPath $UpdateConfig
$UsersSid=New-Object System.Security.Principal.SecurityIdentifier([System.Security.Principal.WellKnownSidType]::BuiltinUsersSid,$null)
$UsersReadRule=New-Object System.Security.AccessControl.FileSystemAccessRule($UsersSid,'Read','Allow')
$ConfigAcl.SetAccessRule($UsersReadRule); Set-Acl -LiteralPath $UpdateConfig -AclObject $ConfigAcl
$ExistingService=Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if($ExistingService){
 if($ExistingService.Status -ne 'Stopped'){
  Stop-Service -Name $ServiceName -Force -ErrorAction Stop
  (Get-Service -Name $ServiceName).WaitForStatus('Stopped',[TimeSpan]::FromSeconds(45))
 }
 Push-Location $ServiceHome
 try {
  & $ServiceExe uninstall
  if($LASTEXITCODE -ne 0){throw "Could not remove previous service wrapper (exit $LASTEXITCODE)."}
 } finally { Pop-Location }
}
$env:DJANGO_SECRET_KEY=$Secret
$env:DJANGO_DEBUG='0'
$env:DJANGO_ALLOWED_HOSTS='localhost,127.0.0.1,[::1]'
$env:AUTOZAPAZ_DATA_DIR=Join-Path $Data 'data'
$env:AUTOZAPAZ_BACKUP_DIR=Join-Path $Data 'backups'
$env:AUTOZAPAZ_REQUIRE_LICENSE='1'
function Show-KramoServiceDiagnostics {
 Write-Host 'Kramo service status and recent logs:'
 try { & $ServiceExe status 2>&1 | ForEach-Object { Write-Host $_ } } catch {}
 $LogDirectory=Join-Path $Data 'logs'
 if(Test-Path $LogDirectory){
  Get-ChildItem -LiteralPath $LogDirectory -File | Sort-Object LastWriteTime -Descending | Select-Object -First 5 | ForEach-Object {
   Write-Host ("--- " + $_.Name + " ---")
   Get-Content -LiteralPath $_.FullName -Tail 60 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ }
  }
 }
}
Push-Location $ServiceHome
try {
 & $ServiceExe install
 if($LASTEXITCODE -ne 0){throw "WinSW service registration failed with exit code $LASTEXITCODE."}
 $Registered=$false
 for($i=0;$i -lt 10;$i++){
  if(Get-Service -Name $ServiceName -ErrorAction SilentlyContinue){$Registered=$true;break}
  Start-Sleep -Seconds 1
 }
 if(-not $Registered){
  & sc.exe query $ServiceName 2>&1 | ForEach-Object { Write-Host $_ }
  throw "WinSW returned success but Windows service $ServiceName was not registered."
 }
} finally { Pop-Location }

Push-Location $Root
try {
 & $Python (Join-Path $App 'manage.py') migrate --noinput
 if($LASTEXITCODE -ne 0){throw "Database migration failed with exit code $LASTEXITCODE."}
} finally { Pop-Location }

try {
 Start-Service -Name $ServiceName -ErrorAction Stop
} catch {
 Write-Host ("Start-Service failed: " + $_.Exception.Message)
 Show-KramoServiceDiagnostics
 throw
}
$Ready=$false
for($i=0;$i -lt 30;$i++){
 try {
  $Response=Invoke-WebRequest -Uri 'http://127.0.0.1:8000/login/' -UseBasicParsing -TimeoutSec 2
  if($Response.StatusCode -ge 200 -and $Response.StatusCode -lt 500){$Ready=$true;break}
 } catch { Start-Sleep -Seconds 2 }
}
if(-not $Ready){
 Show-KramoServiceDiagnostics
 throw 'Kramo service did not pass the local HTTP health check. See %ProgramData%\\Kramo\\logs\\install.log and service logs.'
}
Stop-Transcript | Out-Null
Write-Host 'Kramo installed. Launch Kramo CRM from the Start menu or desktop shortcut.'