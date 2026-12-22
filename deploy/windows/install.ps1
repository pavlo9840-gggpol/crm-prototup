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
$HadExistingService = [bool](Get-Service -Name $ServiceName -ErrorAction SilentlyContinue)
$PreviousServiceConfig = Join-Path $ServiceHome 'KramoService.xml.rollback'
$PreviousDatabaseBackup = ''
$ServiceRegistrationAttempted = $false
$MigrationStarted = $false

$InstallLog = Join-Path $Data 'logs\install.log'
$BootstrapLog = Join-Path $env:TEMP 'Kramo-install-bootstrap.log'
$ConsoleLog = Join-Path $Data 'logs\install-console.log'
try {
    New-Item -ItemType Directory -Force -Path (Join-Path $Data 'logs') | Out-Null
    try {
        Start-Transcript -Path $InstallLog -Append -ErrorAction Stop | Out-Null
    } catch {
        if (-not (Test-Path -LiteralPath $InstallLog)) {
            New-Item -ItemType File -Path $InstallLog -Force | Out-Null
        }
        Add-Content -LiteralPath $InstallLog -Value ("[{0}] Transcript initialization failed: {1}" -f (Get-Date -Format o), $_.Exception.Message)
    }
} catch {
    # Do not let an unavailable ProgramData log directory hide the real installer error.
    $InstallLog = $BootstrapLog
    Add-Content -LiteralPath $InstallLog -Value ("[{0}] Could not initialize ProgramData log directory: {1}" -f (Get-Date -Format o), $_.Exception.Message)
}

try { $Host.UI.RawUI.WindowTitle = 'Kramo CRM — встановлення' } catch { }
function Write-KramoInstallFailure([string]$Message) {
    $Entry = "[{0}] INSTALL FAILURE: {1}" -f (Get-Date -Format o), $Message
    try { Add-Content -LiteralPath $InstallLog -Value $Entry } catch { }
    try { Add-Content -LiteralPath $ConsoleLog -Value $Entry -Encoding UTF8 } catch { }
    if ($InstallLog -ne $BootstrapLog) {
        try { Add-Content -LiteralPath $BootstrapLog -Value $Entry -Encoding UTF8 } catch { }
    }
}
Write-Host '============================================================'
Write-Host 'KRAMO CRM | ІНСТАЛЯЦІЯ ТА ПЕРЕВІРКА СЛУЖБИ'
Write-Host ("Журнал: " + $InstallLog)
Write-Host ("Каталог даних: " + $Data)
Write-Host '============================================================'
Write-Progress -Activity 'Встановлення Kramo CRM' -Status 'Підготовка та перевірка пакета' -PercentComplete 5
trap {
    $FailureRecord = $_
    $FailureMessage = [string]$FailureRecord.Exception.Message
    $FailureLocation = if ($FailureRecord.InvocationInfo) {
        "{0}:{1} ({2})" -f $FailureRecord.InvocationInfo.ScriptName, $FailureRecord.InvocationInfo.ScriptLineNumber, $FailureRecord.InvocationInfo.Line.Trim()
    } else { 'Unknown PowerShell location' }
    $FailureStack = [string]$FailureRecord.ScriptStackTrace
    Write-Host ("Kramo installation failed: " + $FailureMessage) -ForegroundColor Red
    Write-Host ("Failure location: " + $FailureLocation) -ForegroundColor Red
    if ($FailureStack) { Write-Host ("PowerShell stack: " + $FailureStack) -ForegroundColor Red }
    Write-KramoInstallFailure ($FailureMessage + " | Location: " + $FailureLocation + " | Stack: " + $FailureStack)
    # If an upgrade fails after replacing the service configuration, restore
    # the previous wrapper and SQLite snapshot before returning control.
    if ($ServiceRegistrationAttempted) {
        try {
            $FailedService = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
            if ($FailedService -and $FailedService.Status -ne 'Stopped') {
                Stop-Service -Name $ServiceName -Force -ErrorAction Stop
                (Get-Service -Name $ServiceName -ErrorAction Stop).WaitForStatus('Stopped', [TimeSpan]::FromSeconds(45))
            }
            if (Test-Path -LiteralPath $ServiceExe) {
                Push-Location $ServiceHome
                try {
                    & $ServiceExe uninstall 2>&1 | ForEach-Object { Write-Host $_ }
                } finally { Pop-Location }
            }
        } catch {
            Write-Host ("Could not clean up failed service registration: " + $_.Exception.Message) -ForegroundColor Yellow
        }
    }
    if ($MigrationStarted -and $PreviousDatabaseBackup -and (Test-Path -LiteralPath $PreviousDatabaseBackup)) {
        try {
            Copy-Item -LiteralPath $PreviousDatabaseBackup -Destination (Join-Path (Join-Path $Data 'data') 'db.sqlite3') -Force
            Write-Host 'Previous SQLite database snapshot restored.' -ForegroundColor Yellow
        } catch {
            Write-Host ("Database rollback failed; preserve backup at " + $PreviousDatabaseBackup + ". " + $_.Exception.Message) -ForegroundColor Red
        }
    }
    if ($HadExistingService -and (Test-Path -LiteralPath $PreviousServiceConfig)) {
        try {
            Copy-Item -LiteralPath $PreviousServiceConfig -Destination (Join-Path $ServiceHome 'KramoService.xml') -Force
            if ($ServiceRegistrationAttempted) {
                Push-Location $ServiceHome
                try {
                    & $ServiceExe install
                    if ($LASTEXITCODE -ne 0) { throw "Previous service registration failed with exit code $LASTEXITCODE." }
                } finally { Pop-Location }
            }
            Start-Service -Name $ServiceName -ErrorAction Stop
            Write-Host 'Previous Kramo service configuration restored and service restarted.' -ForegroundColor Yellow
        } catch {
            Write-Host ("Service rollback failed. Previous config: " + $PreviousServiceConfig + ". " + $_.Exception.Message) -ForegroundColor Red
        }
    }
    try { Stop-Transcript | Out-Null } catch {}
    exit 1
}

# Preserve the previous service definition before any validation can abort an upgrade.
if ($HadExistingService) {
    $ExistingServiceConfig = Join-Path $ServiceHome 'KramoService.xml'
    if (-not (Test-Path -LiteralPath $ExistingServiceConfig)) {
        throw 'Existing Kramo service has no saved XML configuration; refusing an unsafe in-place upgrade.'
    }
    New-Item -ItemType Directory -Force -Path $ServiceHome | Out-Null
    Copy-Item -LiteralPath $ExistingServiceConfig -Destination $PreviousServiceConfig -Force
    Write-Host 'Saved previous service configuration for rollback.'
}

Write-Host '[1/6] Перевірка прав адміністратора та цілісності пакета...'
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

Write-Progress -Activity 'Встановлення Kramo CRM' -Status 'Перевірка ліцензійної конфігурації' -PercentComplete 20
Write-Host '[2/6] Перевірка підпису видавця та конфігурації ліцензії...'
if (-not (Test-Path -LiteralPath $LicenseConfig)) { throw 'Publisher license public-key configuration is missing.' }
$LicenseSettings = Get-Content -Raw -LiteralPath $LicenseConfig | ConvertFrom-Json
$LicensePublicKey = [string]$LicenseSettings.public_key
if ($LicensePublicKey.Length -ne 43 -or $LicensePublicKey -match '[^A-Za-z0-9_-]') {
    throw 'Publisher Ed25519 public key is not configured. This installer cannot be used for an unlicensed installation.'
}

if (-not (Test-Path -LiteralPath $EnvFile)) {
    # Windows PowerShell 5.1 on older Windows/.NET Framework builds can
    # fail inside RandomNumberGenerator.GetBytes. Generate the installation
    # secret from OS-generated GUIDs instead; no PowerShell RNG method call
    # is required and the value remains unique per installation.
    $Secret = [string]::Concat(
        [Guid]::NewGuid().ToString('N'),
        [Guid]::NewGuid().ToString('N'),
        [Guid]::NewGuid().ToString('N'),
        [Guid]::NewGuid().ToString('N')
    )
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
$DesktopConfig = Join-Path $Root 'desktop.json'
@{ app_url = $DesktopUri.AbsoluteUri } | ConvertTo-Json -Compress | Set-Content -LiteralPath $DesktopConfig -Encoding ASCII
# Program Files grants standard users read access while reserving writes for administrators.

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

Write-Progress -Activity 'Встановлення Kramo CRM' -Status 'Підготовка Windows-служби та захисту даних' -PercentComplete 40
Write-Host '[3/6] Підготовка служби Windows, параметрів мережі та прав доступу...'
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
if ($ServiceXml.Contains(([string][char]92 + 'n'))) { throw 'WinSW service XML contains an invalid literal newline escape.' }
if ([regex]::IsMatch($ServiceXml, '__[A-Z0-9_]+__')) { throw 'WinSW service XML contains an unresolved configuration placeholder.' }
[xml]$ParsedServiceXml = $ServiceXml
if ($ParsedServiceXml.service.id -ne $ServiceName) { throw 'WinSW service XML has an unexpected service id.' }
Set-Content -Path (Join-Path $ServiceHome 'KramoService.xml') -Value $ServiceXml -Encoding UTF8

# Explicit .NET enum values and SIDs avoid PowerShell 5.1 string-to-enum overload inference.
function Invoke-KramoAclStep([string]$Step, [scriptblock]$Action) {
    try {
        & $Action
        $SuccessEntry = "[{0}] ACL OK | Step={1}" -f (Get-Date -Format o), $Step
        try { Add-Content -LiteralPath $ConsoleLog -Value $SuccessEntry -Encoding UTF8 } catch {}
        Write-Host ("ACL OK: " + $Step)
    } catch {
        $Record = $_
        $Command = if ($Record.InvocationInfo -and $Record.InvocationInfo.Line) { $Record.InvocationInfo.Line.Trim() } else { '<command unavailable>' }
        $LineNumber = if ($Record.InvocationInfo) { $Record.InvocationInfo.ScriptLineNumber } else { 0 }
        $Stack = [string]$Record.ScriptStackTrace
        $Detail = "[{0}] ACL FAILURE | Step={1} | Line={2} | Command={3} | Error={4} | Stack={5}" -f (Get-Date -Format o), $Step, $LineNumber, $Command, $Record.Exception.ToString(), $Stack
        try { Add-Content -LiteralPath $InstallLog -Value $Detail -Encoding UTF8 } catch {}
        try { Add-Content -LiteralPath $BootstrapLog -Value $Detail -Encoding UTF8 } catch {}
        try { Add-Content -LiteralPath $ConsoleLog -Value $Detail -Encoding UTF8 } catch {}
        throw ("ACL step '{0}' failed at script line {1}: {2}" -f $Step, $LineNumber, $Record.Exception.Message)
    }
}

[System.Security.Principal.SecurityIdentifier]$SystemSid = New-Object System.Security.Principal.SecurityIdentifier('S-1-5-18')
[System.Security.Principal.SecurityIdentifier]$AdministratorsSid = New-Object System.Security.Principal.SecurityIdentifier('S-1-5-32-544')
[System.Security.Principal.SecurityIdentifier]$UsersSid = New-Object System.Security.Principal.SecurityIdentifier([System.Security.Principal.WellKnownSidType]::BuiltinUsersSid, $null)
[System.Security.AccessControl.FileSystemRights]$FullControlRights = [System.Security.AccessControl.FileSystemRights]::FullControl
[System.Security.AccessControl.FileSystemRights]$ReadRights = [System.Security.AccessControl.FileSystemRights]::Read
[System.Security.AccessControl.AccessControlType]$AllowAccess = [System.Security.AccessControl.AccessControlType]::Allow
[System.Security.AccessControl.InheritanceFlags]$DirectoryInheritance = [System.Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [System.Security.AccessControl.InheritanceFlags]::ObjectInherit
[System.Security.AccessControl.PropagationFlags]$NoPropagation = [System.Security.AccessControl.PropagationFlags]::None

# Avoid importing Microsoft.PowerShell.Security: Windows PowerShell 5.1 may throw duplicate
# ObjectSecurity type-data members when the module has already been loaded by the installer host.
function Get-KramoAcl([string]$Path) {
    if ((Get-Item -LiteralPath $Path -Force -ErrorAction Stop).PSIsContainer) {
        return [System.IO.Directory]::GetAccessControl($Path)
    }
    return [System.IO.File]::GetAccessControl($Path)
}
function Set-KramoAcl([string]$Path, [System.Security.AccessControl.FileSystemSecurity]$AclObject) {
    if ((Get-Item -LiteralPath $Path -Force -ErrorAction Stop).PSIsContainer) {
        [System.IO.Directory]::SetAccessControl($Path, $AclObject)
    } else {
        [System.IO.File]::SetAccessControl($Path, $AclObject)
    }
}

function Test-KramoAclEntry([string]$Path, [System.Security.Principal.SecurityIdentifier]$Identity, [System.Security.AccessControl.FileSystemRights]$Rights) {
    $ReadBack = Get-KramoAcl -Path $Path
    $Rules = $ReadBack.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier])
    foreach ($Rule in $Rules) {
        if ($Rule.IdentityReference.Value -eq $Identity.Value -and
            $Rule.AccessControlType -eq [System.Security.AccessControl.AccessControlType]::Allow -and
            (($Rule.FileSystemRights -band $Rights) -eq $Rights)) {
            return $true
        }
    }
    return $false
}

$DataAcl = $null
Invoke-KramoAclStep 'read ProgramData ACL' { $DataAcl = Get-KramoAcl -Path $Data }
Invoke-KramoAclStep 'protect ProgramData ACL inheritance' { $DataAcl.SetAccessRuleProtection($true, $false) }
$SystemDataRule = $null
Invoke-KramoAclStep 'construct SYSTEM directory rule' {
    $SystemDataRule = New-Object System.Security.AccessControl.FileSystemAccessRule($SystemSid, $FullControlRights, $DirectoryInheritance, $NoPropagation, $AllowAccess)
}
$AdminDataRule = $null
Invoke-KramoAclStep 'construct Administrators directory rule' {
    $AdminDataRule = New-Object System.Security.AccessControl.FileSystemAccessRule($AdministratorsSid, $FullControlRights, $DirectoryInheritance, $NoPropagation, $AllowAccess)
}
Invoke-KramoAclStep 'apply SYSTEM directory rule' { $DataAcl.SetAccessRule($SystemDataRule) }
Invoke-KramoAclStep 'apply Administrators directory rule' { $DataAcl.SetAccessRule($AdminDataRule) }
Invoke-KramoAclStep 'write ProgramData ACL' { Set-KramoAcl -Path $Data -AclObject $DataAcl }
Invoke-KramoAclStep 'verify ProgramData ACL protection' {
    $VerifiedDataAcl = Get-KramoAcl -Path $Data
    if (-not $VerifiedDataAcl.AreAccessRulesProtected) { throw 'ProgramData ACL inheritance is still enabled.' }
}
Invoke-KramoAclStep 'verify SYSTEM ProgramData permissions' {
    if (-not (Test-KramoAclEntry -Path $Data -Identity $SystemSid -Rights $FullControlRights)) { throw 'SYSTEM FullControl ACE is missing on ProgramData.' }
}
Invoke-KramoAclStep 'verify Administrators ProgramData permissions' {
    if (-not (Test-KramoAclEntry -Path $Data -Identity $AdministratorsSid -Rights $FullControlRights)) { throw 'Administrators FullControl ACE is missing on ProgramData.' }
}

$EnvAcl = $null
Invoke-KramoAclStep 'read environment-file ACL' { $EnvAcl = Get-KramoAcl -Path $EnvFile }
Invoke-KramoAclStep 'protect environment-file ACL inheritance' { $EnvAcl.SetAccessRuleProtection($true, $false) }
$EnvSystemRule = $null
Invoke-KramoAclStep 'construct SYSTEM environment-file rule' {
    $EnvSystemRule = New-Object System.Security.AccessControl.FileSystemAccessRule($SystemSid, $FullControlRights, $AllowAccess)
}
$EnvAdminRule = $null
Invoke-KramoAclStep 'construct Administrators environment-file rule' {
    $EnvAdminRule = New-Object System.Security.AccessControl.FileSystemAccessRule($AdministratorsSid, $FullControlRights, $AllowAccess)
}
Invoke-KramoAclStep 'apply SYSTEM environment-file rule' { $EnvAcl.SetAccessRule($EnvSystemRule) }
Invoke-KramoAclStep 'apply Administrators environment-file rule' { $EnvAcl.SetAccessRule($EnvAdminRule) }
Invoke-KramoAclStep 'write environment-file ACL' { Set-KramoAcl -Path $EnvFile -AclObject $EnvAcl }
Invoke-KramoAclStep 'verify environment-file ACL protection' {
    $VerifiedEnvAcl = Get-KramoAcl -Path $EnvFile
    if (-not $VerifiedEnvAcl.AreAccessRulesProtected) { throw 'Environment-file ACL inheritance is still enabled.' }
}
Invoke-KramoAclStep 'verify SYSTEM environment-file permissions' {
    if (-not (Test-KramoAclEntry -Path $EnvFile -Identity $SystemSid -Rights $FullControlRights)) { throw 'SYSTEM FullControl ACE is missing on environment file.' }
}
Invoke-KramoAclStep 'verify Administrators environment-file permissions' {
    if (-not (Test-KramoAclEntry -Path $EnvFile -Identity $AdministratorsSid -Rights $FullControlRights)) { throw 'Administrators FullControl ACE is missing on environment file.' }
}

$ConfigAcl = $null
Invoke-KramoAclStep 'read updater-config ACL' { $ConfigAcl = Get-KramoAcl -Path $UpdateConfig }
$UsersReadRule = $null
Invoke-KramoAclStep 'construct Builtin Users updater-config read rule' {
    $UsersReadRule = New-Object System.Security.AccessControl.FileSystemAccessRule($UsersSid, $ReadRights, $AllowAccess)
}
Invoke-KramoAclStep 'apply Builtin Users updater-config read rule' { $ConfigAcl.SetAccessRule($UsersReadRule) }
Invoke-KramoAclStep 'write updater-config ACL' { Set-KramoAcl -Path $UpdateConfig -AclObject $ConfigAcl }
Invoke-KramoAclStep 'verify Builtin Users updater-config read permissions' {
    if (-not (Test-KramoAclEntry -Path $UpdateConfig -Identity $UsersSid -Rights $ReadRights)) { throw 'Builtin Users Read ACE is missing on updater config.' }
}

$ExistingService = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($ExistingService) {
    if ($ExistingService.Status -ne 'Stopped') {
        Stop-Service -Name $ServiceName -Force -ErrorAction Stop
        (Get-Service -Name $ServiceName).WaitForStatus('Stopped', [TimeSpan]::FromSeconds(45))
    }
    Push-Location $ServiceHome
    try {
        $ServiceRegistrationAttempted = $true
        & $ServiceExe uninstall
        if ($LASTEXITCODE -ne 0) { throw "Could not remove previous service wrapper (exit $LASTEXITCODE)." }
    } finally { Pop-Location }
}

Write-Progress -Activity 'Встановлення Kramo CRM' -Status 'Реєстрація локальної служби' -PercentComplete 60
Write-Host '[4/6] Реєстрація локальної служби KramoLocalCRM...'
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

$ServiceInstallLog = Join-Path (Join-Path $Data 'logs') 'service-install.log'
function Invoke-KramoWinSW([string]$Operation) {
    $Identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $Header = "[{0}] Command: {1} {2}; WorkingDirectory: {3}; Identity: {4}" -f (Get-Date -Format o), $ServiceExe, $Operation, $ServiceHome, $Identity
    Add-Content -LiteralPath $ServiceInstallLog -Value $Header -Encoding UTF8
    Write-Host $Header
    $Output = @(& $ServiceExe $Operation 2>&1)
    $ExitCode = $LASTEXITCODE
    foreach ($Line in $Output) {
        $LineText = [string]$Line
        Add-Content -LiteralPath $ServiceInstallLog -Value $LineText -Encoding UTF8
        Write-Host $LineText
    }
    Add-Content -LiteralPath $ServiceInstallLog -Value ("[{0}] ExitCode: {1}" -f (Get-Date -Format o), $ExitCode) -Encoding UTF8
    if ($ExitCode -ne 0) { throw "WinSW command '$Operation' failed with exit code $ExitCode. Details: $ServiceInstallLog" }
}

Push-Location $ServiceHome
try {
    $ServiceRegistrationAttempted = $true
    Invoke-KramoWinSW 'install'
    $Registered = $false
    for ($i = 0; $i -lt 15; $i++) {
        $RegisteredService = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
        if ($RegisteredService) { $Registered = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $Registered) {
        Add-Content -LiteralPath $ServiceInstallLog -Value 'Windows SCM query after WinSW install:' -Encoding UTF8
        (& sc.exe query $ServiceName 2>&1 | Out-String) | Add-Content -LiteralPath $ServiceInstallLog -Encoding UTF8
        (& sc.exe qc $ServiceName 2>&1 | Out-String) | Add-Content -LiteralPath $ServiceInstallLog -Encoding UTF8
        throw "WinSW completed without registering Windows service $ServiceName. Inspect $ServiceInstallLog."
    }
    Add-Content -LiteralPath $ServiceInstallLog -Value ("[{0}] Windows SCM confirms service registration." -f (Get-Date -Format o)) -Encoding UTF8
} finally { Pop-Location }

Write-Progress -Activity 'Встановлення Kramo CRM' -Status 'Резервна копія та оновлення структури бази' -PercentComplete 75
Write-Host '[5/6] Резервне копіювання та міграція бази даних...'
if ($DbEngine -eq 'sqlite') {
    $SqliteDatabase = Join-Path (Join-Path $Data 'data') 'db.sqlite3'
    if (Test-Path -LiteralPath $SqliteDatabase) {
        $BackupName = 'preinstall-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.db.sqlite3'
        $PreviousDatabaseBackup = Join-Path (Join-Path $Data 'backups') $BackupName
        Copy-Item -LiteralPath $SqliteDatabase -Destination $PreviousDatabaseBackup -Force
        Write-Host "Created pre-migration SQLite backup: $PreviousDatabaseBackup"
    }
}
$MigrationStarted = $true
Push-Location $Root
try {
    & $Python (Join-Path $App 'manage.py') migrate --noinput
    if ($LASTEXITCODE -ne 0) { throw "Database migration failed with exit code $LASTEXITCODE." }
} finally { Pop-Location }

try {
    Add-Content -LiteralPath $ServiceInstallLog -Value ("[{0}] Starting service {1}." -f (Get-Date -Format o), $ServiceName) -Encoding UTF8
    Start-Service -Name $ServiceName -ErrorAction Stop
    (Get-Service -Name $ServiceName -ErrorAction Stop).WaitForStatus('Running', [TimeSpan]::FromSeconds(45))
    $RunningService = Get-CimInstance -ClassName Win32_Service -Filter ("Name='{0}'" -f $ServiceName) -ErrorAction Stop
    Add-Content -LiteralPath $ServiceInstallLog -Value ("[{0}] SCM state={1}; StartName={2}; ProcessId={3}" -f (Get-Date -Format o), $RunningService.State, $RunningService.StartName, $RunningService.ProcessId) -Encoding UTF8
} catch {
    $StartFailure = $_
    $StartLine = if ($StartFailure.InvocationInfo) { $StartFailure.InvocationInfo.ScriptLineNumber } else { 0 }
    $StartCommand = if ($StartFailure.InvocationInfo) { $StartFailure.InvocationInfo.Line.Trim() } else { '<command unavailable>' }
    $StartStack = [string]$StartFailure.ScriptStackTrace
    $StartDetail = "[{0}] SERVICE START FAILURE | Line={1} | Command={2} | Error={3} | Stack={4}" -f (Get-Date -Format o), $StartLine, $StartCommand, $StartFailure.Exception.ToString(), $StartStack
    Add-Content -LiteralPath $ServiceInstallLog -Value $StartDetail -Encoding UTF8
    Write-Host ("Start-Service failed: " + $StartFailure.Exception.Message)
    Show-KramoServiceDiagnostics
    throw
}

Write-Progress -Activity 'Встановлення Kramo CRM' -Status 'Запуск служби та перевірка доступності' -PercentComplete 90
Write-Host '[6/6] Запуск служби та перевірка локального HTTP health-check...'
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
if (Test-Path -LiteralPath $PreviousServiceConfig) {
    Remove-Item -LiteralPath $PreviousServiceConfig -Force
}
Write-Progress -Activity 'Встановлення Kramo CRM' -Completed
Stop-Transcript | Out-Null
Write-Host 'Kramo installed. Service health check passed; SQLite pre-migration backup retained in ProgramData\\Kramo\\backups.'
