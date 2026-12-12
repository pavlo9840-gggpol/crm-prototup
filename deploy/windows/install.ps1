[CmdletBinding()]
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Data = Join-Path $env:ProgramData 'Kramo'
$EnvFile = Join-Path $Data 'kramo.env'
$LicenseConfig = Join-Path $Root 'license-config.json'
$UpdateConfigDir = Join-Path $Data 'updates'
$UpdateConfig = Join-Path $UpdateConfigDir 'updater.json'
$ServiceHome = Join-Path $Data 'service'
$ServiceExe = Join-Path $ServiceHome 'KramoService.exe'
$Python = Join-Path $Root 'runtime\python.exe'
$App = Join-Path $Root 'app'
$ServiceName = 'KramoLocalCRM'

New-Item -ItemType Directory -Force -Path (Join-Path $Data 'logs') | Out-Null
$InstallLog = Join-Path $Data 'logs\install.log'
Start-Transcript -Path $InstallLog -Append | Out-Null
trap {
    Write-Host ("Kramo installation failed: " + $_.Exception.Message) -ForegroundColor Red
    try { Stop-Transcript | Out-Null } catch {}
    exit 1
}

$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $IsAdmin) { throw 'Run the installer as Administrator.' }
if (-not (Test-Path $Python) -or -not (Test-Path (Join-Path $Root 'KramoService.exe')) -or -not (Test-Path (Join-Path $App 'manage.py'))) {
    throw 'Installation payload is incomplete.'
}

New-Item -ItemType Directory -Force -Path $Data, (Join-Path $Data 'data'), (Join-Path $Data 'backups'), (Join-Path $Data 'logs'), $UpdateConfigDir | Out-Null

if (-not (Test-Path -LiteralPath $UpdateConfig)) {
    $PackagedUpdateConfig = Join-Path $Root 'update-config.json'
    if (Test-Path -LiteralPath $PackagedUpdateConfig) {
        Copy-Item -LiteralPath $PackagedUpdateConfig -Destination $UpdateConfig
    } else {
        '{"feed_url":"","public_key":""}' | Set-Content -LiteralPath $UpdateConfig -Encoding UTF8
    }
}

if (-not (Test-Path -LiteralPath $LicenseConfig)) { throw 'Publisher license public-key configuration is missing.' }
$LicenseSettings = Get-Content -Raw -LiteralPath $LicenseConfig | ConvertFrom-Json
$LicensePublicKey = [string]$LicenseSettings.public_key
if ($LicensePublicKey.Length -ne 43 -or $LicensePublicKey -match '[^A-Za-z0-9_-]') {
    throw 'Publisher Ed25519 public key is not configured. This installer cannot be used for an unlicensed installation.'
}

if (-not (Test-Path -LiteralPath $EnvFile)) {
    $Rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $RandomBytes = New-Object byte[] 64
    try { $Rng.GetBytes($RandomBytes) } finally { $Rng.Dispose() }
    $Secret = [Convert]::ToBase64String($RandomBytes)
    $EnvLines = @(
        "DJANGO_SECRET_KEY=$Secret",
        'DJANGO_DEBUG=0',
        'DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,[::1]',
        "AUTOZAPAZ_DATA_DIR=$(Join-Path $Data 'data')",
        "AUTOZAPAZ_BACKUP_DIR=$(Join-Path $Data 'backups')"
    )
} else {
    $EnvLines = @(Get-Content -LiteralPath $EnvFile)
    $ExistingSecret = $EnvLines | Where-Object { $_ -match '^DJANGO_SECRET_KEY=' } | Select-Object -First 1
    if (-not $ExistingSecret) { throw 'Existing Kramo configuration has no DJANGO_SECRET_KEY.' }
    $Secret = $ExistingSecret.Substring('DJANGO_SECRET_KEY='.Length)

    $ExistingLicenseLine = $EnvLines | Where-Object { $_ -match '^AUTOZAPAZ_LICENSE_PUBLIC_KEY=' } | Select-Object -First 1
    if ($ExistingLicenseLine) {
        $ExistingLicenseKey = $ExistingLicenseLine.Substring('AUTOZAPAZ_LICENSE_PUBLIC_KEY='.Length)
        if ($ExistingLicenseKey -ne $LicensePublicKey) {
            throw 'Existing publisher license key differs from this installer. Refusing an unsafe key replacement.'
        }
    }
}

$EnvLines = @($EnvLines | Where-Object {
    $_ -notmatch '^AUTOZAPAZ_LICENSE_PUBLIC_KEY=' -and $_ -notmatch '^AUTOZAPAZ_REQUIRE_LICENSE='
})
$Defaults = @{
    'DJANGO_ALLOWED_HOSTS' = 'localhost,127.0.0.1,[::1]'
    'DJANGO_CSRF_TRUSTED_ORIGINS' = ''
    'AUTOZAPAZ_SECURE_COOKIES' = '0'
    'KRAMO_TRUST_PROXY_HEADERS' = '0'
    'KRAMO_HSTS_SECONDS' = '0'
    'KRAMO_DESKTOP_URL' = 'http://127.0.0.1:8000/'
}
foreach ($Name in $Defaults.Keys) {
    $HasSetting = $false
    foreach ($ExistingLine in $EnvLines) {
        if ($ExistingLine.StartsWith($Name + '=', [StringComparison]::Ordinal)) {
            $HasSetting = $true
            break
        }
    }
    if (-not $HasSetting) {
        $EnvLines += ($Name + '=' + $Defaults[$Name])
    }
}
function Get-KramoRawEnvValue([string]$Name) {
    $Prefix = $Name + '='
    $Line = $EnvLines | Where-Object { $_.StartsWith($Prefix, [StringComparison]::Ordinal) } | Select-Object -First 1
    if ($null -eq $Line) { return '' }
    return $Line.Substring($Prefix.Length)
}
$AllowedHosts = Get-KramoRawEnvValue 'DJANGO_ALLOWED_HOSTS'
$CsrfOrigins = Get-KramoRawEnvValue 'DJANGO_CSRF_TRUSTED_ORIGINS'
$SecureCookies = Get-KramoRawEnvValue 'AUTOZAPAZ_SECURE_COOKIES'
$TrustProxy = Get-KramoRawEnvValue 'KRAMO_TRUST_PROXY_HEADERS'
$HstsSeconds = Get-KramoRawEnvValue 'KRAMO_HSTS_SECONDS'
$DesktopUrl = Get-KramoRawEnvValue 'KRAMO_DESKTOP_URL'
if ($SecureCookies -notin @('0', '1')) { throw 'AUTOZAPAZ_SECURE_COOKIES must be 0 or 1.' }
if ($TrustProxy -notin @('0', '1')) { throw 'KRAMO_TRUST_PROXY_HEADERS must be 0 or 1.' }
if ($HstsSeconds -notmatch '^\d+$') { throw 'KRAMO_HSTS_SECONDS must be a non-negative integer.' }
$DesktopUri = $null
if (-not [Uri]::TryCreate($DesktopUrl, [UriKind]::Absolute, [ref]$DesktopUri)) {
    throw 'KRAMO_DESKTOP_URL must be an absolute URL.'
}
if ($TrustProxy -eq '1') {
    if ($SecureCookies -ne '1') { throw 'HTTPS reverse proxy requires AUTOZAPAZ_SECURE_COOKIES=1.' }
    if ($AllowedHosts -eq 'localhost,127.0.0.1,[::1]' -or [string]::IsNullOrWhiteSpace($AllowedHosts)) {
        throw 'Set DJANGO_ALLOWED_HOSTS to the LAN hostname before enabling the HTTPS proxy.'
    }
    if ($CsrfOrigins -notmatch 'https://') { throw 'Set DJANGO_CSRF_TRUSTED_ORIGINS to the HTTPS LAN origin before enabling the proxy.' }
    if ($DesktopUri.Scheme -ne 'https') { throw 'KRAMO_DESKTOP_URL must use HTTPS when the LAN proxy is enabled.' }
    $DesktopHostAllowed = $false
    foreach ($AllowedHost in $AllowedHosts.Split(',')) {
        if ($AllowedHost.Trim() -eq $DesktopUri.Host) { $DesktopHostAllowed = $true; break }
    }
    if (-not $DesktopHostAllowed) { throw 'KRAMO_DESKTOP_URL host must also appear in DJANGO_ALLOWED_HOSTS.' }
} else {
    if ($DesktopUri.Scheme -ne 'http' -or $DesktopUri.Host -notin @('127.0.0.1', 'localhost') -or $DesktopUri.Port -ne 8000) {
        throw 'Without the HTTPS proxy, KRAMO_DESKTOP_URL must use local Waitress at http://127.0.0.1:8000/.'
    }
    if ($SecureCookies -eq '1') { throw 'Secure cookies require KRAMO_TRUST_PROXY_HEADERS=1 and HTTPS.' }
    if ([int]$HstsSeconds -gt 0) { throw 'KRAMO_HSTS_SECONDS must remain 0 until KRAMO_TRUST_PROXY_HEADERS=1.' }
}
$EnvLines += "AUTOZAPAZ_LICENSE_PUBLIC_KEY=$LicensePublicKey"
$EnvLines += 'AUTOZAPAZ_REQUIRE_LICENSE=1'
Set-Content -LiteralPath $EnvFile -Value $EnvLines -Encoding ASCII

# The desktop shell reads only this non-secret URL configuration. In LAN mode it
# must use the same HTTPS origin as browser clients, not the insecure loopback URL.
$DesktopConfig = Join-Path $Data 'desktop.json'
@{ app_url = $DesktopUri.AbsoluteUri } | ConvertTo-Json -Compress | Set-Content -LiteralPath $DesktopConfig -Encoding ASCII
$DesktopAcl = Get-Acl -LiteralPath $DesktopConfig
$DesktopAcl.SetAccessRuleProtection($true, $false)
$DesktopSystemRule = New-Object System.Security.AccessControl.FileSystemAccessRule('SYSTEM', 'FullControl', 'Allow')
$DesktopAdminRule = New-Object System.Security.AccessControl.FileSystemAccessRule('Administrators', 'FullControl', 'Allow')
$DesktopUsersSid = New-Object System.Security.Principal.SecurityIdentifier([System.Security.Principal.WellKnownSidType]::BuiltinUsersSid, $null)
$DesktopUsersRule = New-Object System.Security.AccessControl.FileSystemAccessRule($DesktopUsersSid, 'Read', 'Allow')
$DesktopAcl.SetAccessRule($DesktopSystemRule)
$DesktopAcl.SetAccessRule($DesktopAdminRule)
$DesktopAcl.SetAccessRule($DesktopUsersRule)
Set-Acl -LiteralPath $DesktopConfig -AclObject $DesktopAcl

function Get-KramoEnvValue([string]$Name, [string]$DefaultValue = '') {
    $Prefix = $Name + '='
    $Line = $EnvLines | Where-Object { $_.StartsWith($Prefix, [StringComparison]::Ordinal) } | Select-Object -First 1
    if ($null -eq $Line) { return $DefaultValue }
    return $Line.Substring($Prefix.Length)
}

function ConvertTo-KramoXmlAttribute([string]$Value) {
    $Escaped = [System.Security.SecurityElement]::Escape([string]$Value)
    return $Escaped.Replace('"', '&quot;').Replace("'", '&apos;')
}

$DbEngine = Get-KramoEnvValue 'KRAMO_DB_ENGINE' 'sqlite'
$DbName = Get-KramoEnvValue 'KRAMO_DB_NAME'
$DbUser = Get-KramoEnvValue 'KRAMO_DB_USER'
$DbPassword = Get-KramoEnvValue 'KRAMO_DB_PASSWORD'
$DbHost = Get-KramoEnvValue 'KRAMO_DB_HOST'
$DbPort = Get-KramoEnvValue 'KRAMO_DB_PORT' '5432'
$DbSslMode = Get-KramoEnvValue 'KRAMO_DB_SSLMODE'
$DbConnMaxAge = Get-KramoEnvValue 'KRAMO_DB_CONN_MAX_AGE' '60'
if ($DbEngine -notin @('sqlite', 'postgres', 'postgresql')) { throw 'KRAMO_DB_ENGINE must be sqlite or postgresql.' }
if ($DbEngine -in @('postgres', 'postgresql')) {
    if (-not $DbName -or -not $DbUser -or -not $DbPassword -or -not $DbHost) {
        throw 'PostgreSQL selected but KRAMO_DB_NAME, KRAMO_DB_USER, KRAMO_DB_PASSWORD or KRAMO_DB_HOST is missing.'
    }
}

$ServiceTemplate = Join-Path $Root 'KramoService.xml'
if (-not (Test-Path $ServiceTemplate)) { throw 'WinSW service configuration is missing.' }
New-Item -ItemType Directory -Force -Path $ServiceHome | Out-Null
Copy-Item -LiteralPath (Join-Path $Root 'KramoService.exe') -Destination $ServiceExe -Force
$ServiceXml = Get-Content -Raw -Path $ServiceTemplate
$Replacements = @{
    '__LICENSE_PUBLIC_KEY__' = $LicensePublicKey
    '__DJANGO_SECRET_KEY__' = $Secret
    '__DJANGO_ALLOWED_HOSTS__' = $AllowedHosts
    '__DJANGO_CSRF_TRUSTED_ORIGINS__' = $CsrfOrigins
    '__AUTOZAPAZ_SECURE_COOKIES__' = $SecureCookies
    '__KRAMO_TRUST_PROXY_HEADERS__' = $TrustProxy
    '__KRAMO_HSTS_SECONDS__' = $HstsSeconds
    '__PYTHON_EXE__' = $Python
    '__APP_DIR__' = $App
    '__DATA_DIR__' = (Join-Path $Data 'data')
    '__BACKUP_DIR__' = (Join-Path $Data 'backups')
    '__LOG_DIR__' = (Join-Path $Data 'logs')
    '__KRAMO_DB_ENGINE__' = $DbEngine
    '__KRAMO_DB_NAME__' = $DbName
    '__KRAMO_DB_USER__' = $DbUser
    '__KRAMO_DB_PASSWORD__' = $DbPassword
    '__KRAMO_DB_HOST__' = $DbHost
    '__KRAMO_DB_PORT__' = $DbPort
    '__KRAMO_DB_SSLMODE__' = $DbSslMode
    '__KRAMO_DB_CONN_MAX_AGE__' = $DbConnMaxAge
}
foreach ($Token in $Replacements.Keys) {
    $ServiceXml = $ServiceXml.Replace($Token, (ConvertTo-KramoXmlAttribute $Replacements[$Token]))
}
Set-Content -Path (Join-Path $ServiceHome 'KramoService.xml') -Value $ServiceXml -Encoding UTF8

$Acl = Get-Acl $Data
$Acl.SetAccessRuleProtection($true, $false)
$SystemRule = New-Object System.Security.AccessControl.FileSystemAccessRule('SYSTEM', 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
$AdminRule = New-Object System.Security.AccessControl.FileSystemAccessRule('Administrators', 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
$Acl.SetAccessRule($SystemRule)
$Acl.SetAccessRule($AdminRule)
Set-Acl -Path $Data -AclObject $Acl

$EnvAcl = Get-Acl -LiteralPath $EnvFile
$EnvAcl.SetAccessRuleProtection($true, $false)
$EnvSystemRule = New-Object System.Security.AccessControl.FileSystemAccessRule('SYSTEM', 'FullControl', 'Allow')
$EnvAdminRule = New-Object System.Security.AccessControl.FileSystemAccessRule('Administrators', 'FullControl', 'Allow')
$EnvAcl.SetAccessRule($EnvSystemRule)
$EnvAcl.SetAccessRule($EnvAdminRule)
Set-Acl -LiteralPath $EnvFile -AclObject $EnvAcl

$ConfigAcl = Get-Acl -LiteralPath $UpdateConfig
$UsersSid = New-Object System.Security.Principal.SecurityIdentifier([System.Security.Principal.WellKnownSidType]::BuiltinUsersSid, $null)
$UsersReadRule = New-Object System.Security.AccessControl.FileSystemAccessRule($UsersSid, 'Read', 'Allow')
$ConfigAcl.SetAccessRule($UsersReadRule)
Set-Acl -LiteralPath $UpdateConfig -AclObject $ConfigAcl

$ExistingService = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($ExistingService) {
    if ($ExistingService.Status -ne 'Stopped') {
        Stop-Service -Name $ServiceName -Force -ErrorAction Stop
        (Get-Service -Name $ServiceName).WaitForStatus('Stopped', [TimeSpan]::FromSeconds(45))
    }
    Push-Location $ServiceHome
    try {
        & $ServiceExe uninstall
        if ($LASTEXITCODE -ne 0) { throw "Could not remove previous service wrapper (exit $LASTEXITCODE)." }
    } finally { Pop-Location }
}

$env:DJANGO_SECRET_KEY = $Secret
$env:DJANGO_DEBUG = '0'
$env:DJANGO_ALLOWED_HOSTS = $AllowedHosts
$env:DJANGO_CSRF_TRUSTED_ORIGINS = $CsrfOrigins
$env:AUTOZAPAZ_SECURE_COOKIES = $SecureCookies
$env:KRAMO_TRUST_PROXY_HEADERS = $TrustProxy
$env:KRAMO_HSTS_SECONDS = $HstsSeconds
$env:AUTOZAPAZ_DATA_DIR = Join-Path $Data 'data'
$env:AUTOZAPAZ_BACKUP_DIR = Join-Path $Data 'backups'
$env:AUTOZAPAZ_LICENSE_PUBLIC_KEY = $LicensePublicKey
$env:AUTOZAPAZ_REQUIRE_LICENSE = '1'
$env:KRAMO_DB_ENGINE = $DbEngine
$env:KRAMO_DB_NAME = $DbName
$env:KRAMO_DB_USER = $DbUser
$env:KRAMO_DB_PASSWORD = $DbPassword
$env:KRAMO_DB_HOST = $DbHost
$env:KRAMO_DB_PORT = $DbPort
$env:KRAMO_DB_SSLMODE = $DbSslMode
$env:KRAMO_DB_CONN_MAX_AGE = $DbConnMaxAge

function Show-KramoServiceDiagnostics {
    Write-Host 'Kramo service status and recent logs:'
    try { & $ServiceExe status 2>&1 | ForEach-Object { Write-Host $_ } } catch {}
    $LogDirectory = Join-Path $Data 'logs'
    if (Test-Path $LogDirectory) {
        Get-ChildItem -LiteralPath $LogDirectory -File | Sort-Object LastWriteTime -Descending | Select-Object -First 5 | ForEach-Object {
            Write-Host ("--- " + $_.Name + " ---")
            Get-Content -LiteralPath $_.FullName -Tail 60 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ }
        }
    }
}

Push-Location $ServiceHome
try {
    & $ServiceExe install
    if ($LASTEXITCODE -ne 0) { throw "WinSW service registration failed with exit code $LASTEXITCODE." }
    $Registered = $false
    for ($i = 0; $i -lt 10; $i++) {
        if (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue) { $Registered = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $Registered) {
        & sc.exe query $ServiceName 2>&1 | ForEach-Object { Write-Host $_ }
        throw "WinSW returned success but Windows service $ServiceName was not registered."
    }
} finally { Pop-Location }

Push-Location $Root
try {
    & $Python (Join-Path $App 'manage.py') migrate --noinput
    if ($LASTEXITCODE -ne 0) { throw "Database migration failed with exit code $LASTEXITCODE." }
} finally { Pop-Location }

try {
    Start-Service -Name $ServiceName -ErrorAction Stop
} catch {
    Write-Host ("Start-Service failed: " + $_.Exception.Message)
    Show-KramoServiceDiagnostics
    throw
}

$Ready = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $Response = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/login/' -UseBasicParsing -TimeoutSec 2
        if ($Response.StatusCode -ge 200 -and $Response.StatusCode -lt 500) { $Ready = $true; break }
    } catch { Start-Sleep -Seconds 2 }
}
if (-not $Ready) {
    Show-KramoServiceDiagnostics
    throw 'Kramo service did not pass the local HTTP health check. See %ProgramData%\Kramo\logs\install.log and service logs.'
}
Stop-Transcript | Out-Null
Write-Host 'Kramo installed. Launch Kramo CRM from the Start menu or desktop shortcut.'

function Get-KramoEnvValue([string]$Name, [string]$DefaultValue = '') {
    $Prefix = $Name + '='
    $Line = $EnvLines | Where-Object { $_.StartsWith($Prefix, [StringComparison]::Ordinal) } | Select-Object -First 1
    if ($null -eq $Line) { return $DefaultValue }
    return $Line.Substring($Prefix.Length)
}

function ConvertTo-KramoXmlAttribute([string]$Value) {
    $Escaped = [System.Security.SecurityElement]::Escape([string]$Value)
    return $Escaped.Replace('"', '&quot;').Replace("'", '&apos;')
}

$DbEngine = Get-KramoEnvValue 'KRAMO_DB_ENGINE' 'sqlite'
$DbName = Get-KramoEnvValue 'KRAMO_DB_NAME'
$DbUser = Get-KramoEnvValue 'KRAMO_DB_USER'
$DbPassword = Get-KramoEnvValue 'KRAMO_DB_PASSWORD'
$DbHost = Get-KramoEnvValue 'KRAMO_DB_HOST'
$DbPort = Get-KramoEnvValue 'KRAMO_DB_PORT' '5432'
$DbSslMode = Get-KramoEnvValue 'KRAMO_DB_SSLMODE'
$DbConnMaxAge = Get-KramoEnvValue 'KRAMO_DB_CONN_MAX_AGE' '60'
if ($DbEngine -notin @('sqlite', 'postgres', 'postgresql')) { throw 'KRAMO_DB_ENGINE must be sqlite or postgresql.' }
if ($DbEngine -in @('postgres', 'postgresql')) {
    if (-not $DbName -or -not $DbUser -or -not $DbPassword -or -not $DbHost) {
        throw 'PostgreSQL selected but KRAMO_DB_NAME, KRAMO_DB_USER, KRAMO_DB_PASSWORD or KRAMO_DB_HOST is missing.'
    }
}

$ServiceTemplate = Join-Path $Root 'KramoService.xml'
if (-not (Test-Path $ServiceTemplate)) { throw 'WinSW service configuration is missing.' }
New-Item -ItemType Directory -Force -Path $ServiceHome | Out-Null
Copy-Item -LiteralPath (Join-Path $Root 'KramoService.exe') -Destination $ServiceExe -Force
$ServiceXml = Get-Content -Raw -Path $ServiceTemplate
$Replacements = @{
    '__LICENSE_PUBLIC_KEY__' = $LicensePublicKey
    '__DJANGO_SECRET_KEY__' = $Secret
    '__PYTHON_EXE__' = $Python
    '__APP_DIR__' = $App
    '__DATA_DIR__' = (Join-Path $Data 'data')
    '__BACKUP_DIR__' = (Join-Path $Data 'backups')
    '__LOG_DIR__' = (Join-Path $Data 'logs')
    '__KRAMO_DB_ENGINE__' = $DbEngine
    '__KRAMO_DB_NAME__' = $DbName
    '__KRAMO_DB_USER__' = $DbUser
    '__KRAMO_DB_PASSWORD__' = $DbPassword
    '__KRAMO_DB_HOST__' = $DbHost
    '__KRAMO_DB_PORT__' = $DbPort
    '__KRAMO_DB_SSLMODE__' = $DbSslMode
    '__KRAMO_DB_CONN_MAX_AGE__' = $DbConnMaxAge
}
foreach ($Token in $Replacements.Keys) {
    $ServiceXml = $ServiceXml.Replace($Token, (ConvertTo-KramoXmlAttribute $Replacements[$Token]))
}
Set-Content -Path (Join-Path $ServiceHome 'KramoService.xml') -Value $ServiceXml -Encoding UTF8

$Acl = Get-Acl $Data
$Acl.SetAccessRuleProtection($true, $false)
$SystemRule = New-Object System.Security.AccessControl.FileSystemAccessRule('SYSTEM', 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
$AdminRule = New-Object System.Security.AccessControl.FileSystemAccessRule('Administrators', 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
$Acl.SetAccessRule($SystemRule)
$Acl.SetAccessRule($AdminRule)
Set-Acl -Path $Data -AclObject $Acl

$EnvAcl = Get-Acl -LiteralPath $EnvFile
$EnvAcl.SetAccessRuleProtection($true, $false)
$EnvSystemRule = New-Object System.Security.AccessControl.FileSystemAccessRule('SYSTEM', 'FullControl', 'Allow')
$EnvAdminRule = New-Object System.Security.AccessControl.FileSystemAccessRule('Administrators', 'FullControl', 'Allow')
$EnvAcl.SetAccessRule($EnvSystemRule)
$EnvAcl.SetAccessRule($EnvAdminRule)
Set-Acl -LiteralPath $EnvFile -AclObject $EnvAcl

$ConfigAcl = Get-Acl -LiteralPath $UpdateConfig
$UsersSid = New-Object System.Security.Principal.SecurityIdentifier([System.Security.Principal.WellKnownSidType]::BuiltinUsersSid, $null)
$UsersReadRule = New-Object System.Security.AccessControl.FileSystemAccessRule($UsersSid, 'Read', 'Allow')
$ConfigAcl.SetAccessRule($UsersReadRule)
Set-Acl -LiteralPath $UpdateConfig -AclObject $ConfigAcl

$ExistingService = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($ExistingService) {
    if ($ExistingService.Status -ne 'Stopped') {
        Stop-Service -Name $ServiceName -Force -ErrorAction Stop
        (Get-Service -Name $ServiceName).WaitForStatus('Stopped', [TimeSpan]::FromSeconds(45))
    }
    Push-Location $ServiceHome
    try {
        & $ServiceExe uninstall
        if ($LASTEXITCODE -ne 0) { throw "Could not remove previous service wrapper (exit $LASTEXITCODE)." }
    } finally { Pop-Location }
}

$env:DJANGO_SECRET_KEY = $Secret
$env:DJANGO_DEBUG = '0'
$env:DJANGO_ALLOWED_HOSTS = $AllowedHosts
$env:DJANGO_CSRF_TRUSTED_ORIGINS = $CsrfOrigins
$env:AUTOZAPAZ_SECURE_COOKIES = $SecureCookies
$env:KRAMO_TRUST_PROXY_HEADERS = $TrustProxy
$env:KRAMO_HSTS_SECONDS = $HstsSeconds
$env:AUTOZAPAZ_DATA_DIR = Join-Path $Data 'data'
$env:AUTOZAPAZ_BACKUP_DIR = Join-Path $Data 'backups'
$env:AUTOZAPAZ_LICENSE_PUBLIC_KEY = $LicensePublicKey
$env:AUTOZAPAZ_REQUIRE_LICENSE = '1'
$env:KRAMO_DB_ENGINE = $DbEngine
$env:KRAMO_DB_NAME = $DbName
$env:KRAMO_DB_USER = $DbUser
$env:KRAMO_DB_PASSWORD = $DbPassword
$env:KRAMO_DB_HOST = $DbHost
$env:KRAMO_DB_PORT = $DbPort
$env:KRAMO_DB_SSLMODE = $DbSslMode
$env:KRAMO_DB_CONN_MAX_AGE = $DbConnMaxAge

function Show-KramoServiceDiagnostics {
    Write-Host 'Kramo service status and recent logs:'
    try { & $ServiceExe status 2>&1 | ForEach-Object { Write-Host $_ } } catch {}
    $LogDirectory = Join-Path $Data 'logs'
    if (Test-Path $LogDirectory) {
        Get-ChildItem -LiteralPath $LogDirectory -File | Sort-Object LastWriteTime -Descending | Select-Object -First 5 | ForEach-Object {
            Write-Host ("--- " + $_.Name + " ---")
            Get-Content -LiteralPath $_.FullName -Tail 60 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ }
        }
    }
}

Push-Location $ServiceHome
try {
    & $ServiceExe install
    if ($LASTEXITCODE -ne 0) { throw "WinSW service registration failed with exit code $LASTEXITCODE." }
    $Registered = $false
    for ($i = 0; $i -lt 10; $i++) {
        if (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue) { $Registered = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $Registered) {
        & sc.exe query $ServiceName 2>&1 | ForEach-Object { Write-Host $_ }
        throw "WinSW returned success but Windows service $ServiceName was not registered."
    }
} finally { Pop-Location }

Push-Location $Root
try {
    & $Python (Join-Path $App 'manage.py') migrate --noinput
    if ($LASTEXITCODE -ne 0) { throw "Database migration failed with exit code $LASTEXITCODE." }
} finally { Pop-Location }

try {
    Start-Service -Name $ServiceName -ErrorAction Stop
} catch {
    Write-Host ("Start-Service failed: " + $_.Exception.Message)
    Show-KramoServiceDiagnostics
    throw
}

$Ready = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $Response = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/login/' -UseBasicParsing -TimeoutSec 2
        if ($Response.StatusCode -ge 200 -and $Response.StatusCode -lt 500) { $Ready = $true; break }
    } catch { Start-Sleep -Seconds 2 }
}
if (-not $Ready) {
    Show-KramoServiceDiagnostics
    throw 'Kramo service did not pass the local HTTP health check. See %ProgramData%\Kramo\logs\install.log and service logs.'
}
Stop-Transcript | Out-Null
Write-Host 'Kramo installed. Launch Kramo CRM from the Start menu or desktop shortcut.'
