[CmdletBinding()]
param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot 'build'),
    [string]$AppVersion = '0.1.6',
    [string]$WinSWVersion = 'v2.12.0'
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Stage = Join-Path $OutputDirectory 'Kramo'
$App = Join-Path $Stage 'app'
$Runtime = Join-Path $Stage 'runtime'
$Tools = Join-Path $OutputDirectory 'tools'
New-Item -ItemType Directory -Force -Path $OutputDirectory, $Tools | Out-Null

$LicensePublicKey = ([string]$env:KRAMO_LICENSE_PUBLIC_KEY).Trim()
$BetaLicenseToken = $env:KRAMO_BETA_LICENSE_TOKEN
if (-not $BetaLicenseToken -or $BetaLicenseToken.Length -gt 8192 -or $BetaLicenseToken -notmatch '^AZ1[.]([A-Za-z0-9_-]+)[.]([A-Za-z0-9_-]+)$') { throw 'KRAMO_BETA_LICENSE_TOKEN is required and must be a signed AZ1 beta token.' }
if (-not $LicensePublicKey -or $LicensePublicKey.Length -ne 43 -or $LicensePublicKey -match '[^A-Za-z0-9_-]') {
    throw 'KRAMO_LICENSE_PUBLIC_KEY is required and must be a 32-byte Ed25519 public key encoded as Base64URL.'
}
$NormalizedPublicKey = $LicensePublicKey.Replace('-', '+').Replace('_', '/')
$PublicKeyBytes = [Convert]::FromBase64String($NormalizedPublicKey + ('=' * ((4 - ($NormalizedPublicKey.Length % 4)) % 4)))
if ($PublicKeyBytes.Length -ne 32) { throw 'KRAMO_LICENSE_PUBLIC_KEY must decode to exactly 32 Ed25519 public-key bytes.' }
$Sha256 = [Security.Cryptography.SHA256]::Create()
try {
    $LicenseKeyFingerprint = [BitConverter]::ToString($Sha256.ComputeHash($PublicKeyBytes)).Replace('-', '').ToLowerInvariant()
} finally {
    $Sha256.Dispose()
}
$ExpectedLicenseKeyFingerprint = ([string]$env:KRAMO_LICENSE_PUBLIC_KEY_SHA256).Trim()
if ($ExpectedLicenseKeyFingerprint -notmatch '^[A-Fa-f0-9]{64}$') {
    throw 'KRAMO_LICENSE_PUBLIC_KEY_SHA256 must pin the SHA-256 fingerprint of the publisher key already trusted by customer installations.'
}
if (-not [string]::Equals($LicenseKeyFingerprint, $ExpectedLicenseKeyFingerprint, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Publisher key pin mismatch. Expected SHA-256 $ExpectedLicenseKeyFingerprint but configured key is $LicenseKeyFingerprint. Refusing to build an incompatible installer."
}
Write-Host "Publisher key fingerprint verified: $LicenseKeyFingerprint"

$PythonVersion = (& python -c "import sys; print('.'.join(map(str,sys.version_info[:3])))").Trim()
$PythonMajorMinor = (& python -c "import sys; print(str(sys.version_info.major)+str(sys.version_info.minor))").Trim()
if ($PythonMajorMinor -ne '312') { throw "Build must use CPython 3.12 x64; got $PythonVersion." }

if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
New-Item -ItemType Directory -Force -Path $App, $Runtime | Out-Null

$PythonZip = Join-Path $Tools 'python-embed.zip'
Invoke-WebRequest -Uri "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip" -OutFile $PythonZip
Expand-Archive -Path $PythonZip -DestinationPath $Runtime -Force
$SitePackages = Join-Path $Tools 'site-packages'
New-Item -ItemType Directory -Force -Path $SitePackages | Out-Null
& python -m pip install --disable-pip-version-check --no-warn-script-location --only-binary=:all: --target $SitePackages -r (Join-Path $RepoRoot 'requirements.txt') openpyxl
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }

$RuntimeSitePackages = Join-Path $Runtime 'Lib\site-packages'
New-Item -ItemType Directory -Force -Path $RuntimeSitePackages | Out-Null
Copy-Item -Path (Join-Path $SitePackages '*') -Destination $RuntimeSitePackages -Recurse -Force
$Pth = Join-Path $Runtime 'python312._pth'
if (-not (Test-Path $Pth)) { throw 'Embedded Python path configuration missing.' }
@('python312.zip', '.', 'Lib\site-packages', '..\app', 'import site') | Set-Content -Path $Pth -Encoding ASCII

$Exclude = @('.git', '.github', 'venv', '.venv', '__pycache__', 'staticfiles', 'media', 'backups', 'deploy', 'scripts', 'website')
Get-ChildItem -Force $RepoRoot | Where-Object { $_.Name -notin $Exclude } | ForEach-Object {
    Copy-Item -Path $_.FullName -Destination $App -Recurse -Force
}

# Client updater needs the verifier; publisher-only key and signing CLIs stay out of customer installs.
$ClientScripts = Join-Path $App 'scripts'
New-Item -ItemType Directory -Force -Path $ClientScripts | Out-Null
Copy-Item (Join-Path $RepoRoot 'scripts\verify_release.py') $ClientScripts
Copy-Item (Join-Path $RepoRoot 'scripts\prepare_sqlite_migration.py') $ClientScripts

Copy-Item (Join-Path $RepoRoot 'deploy\windows\service.xml') (Join-Path $Stage 'KramoService.xml')
Copy-Item (Join-Path $RepoRoot 'deploy\windows\install.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\install-bootstrap.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\uninstall.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\diagnose.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\update.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\configure-lan-firewall.ps1') $Stage
$KramoAssets = Join-Path $Stage 'assets'
New-Item -ItemType Directory -Force -Path $KramoAssets | Out-Null
Copy-Item (Join-Path $RepoRoot 'deploy\windows\assets\kramo-mark.ico') $KramoAssets
Copy-Item (Join-Path $RepoRoot 'deploy\windows\assets\kramo-mark.png') $KramoAssets
Copy-Item (Join-Path $RepoRoot 'deploy\windows\assets\kramo-logo.png') $KramoAssets
# Windows PowerShell 5.1 treats UTF-8 scripts without BOM as ANSI; normalize staged PowerShell payload to UTF-8 BOM.
$PowerShellPayload = @('install.ps1', 'install-bootstrap.ps1', 'uninstall.ps1', 'diagnose.ps1', 'update.ps1', 'configure-lan-firewall.ps1')
$Utf8Bom = New-Object System.Text.UTF8Encoding($true)
foreach ($ScriptName in $PowerShellPayload) {
    $ScriptPath = Join-Path $Stage $ScriptName
    $ScriptText = [System.IO.File]::ReadAllText($ScriptPath, [System.Text.Encoding]::UTF8)
    [System.IO.File]::WriteAllText($ScriptPath, $ScriptText, $Utf8Bom)
    $Bytes = [System.IO.File]::ReadAllBytes($ScriptPath)
    if ($Bytes.Length -lt 3 -or $Bytes[0] -ne 0xEF -or $Bytes[1] -ne 0xBB -or $Bytes[2] -ne 0xBF) {
        throw "PowerShell payload encoding preflight failed: UTF-8 BOM missing for $ScriptName"
    }
}
Copy-Item (Join-Path $RepoRoot 'deploy\windows\Caddyfile.lan.example') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\update-config.json') $Stage
@{ public_key = $LicensePublicKey; beta_token = $BetaLicenseToken } | ConvertTo-Json | Set-Content -Path (Join-Path $Stage 'license-config.json') -Encoding ASCII
# Fail the build early if the root-level license config expected by install.ps1 is absent or malformed.
$StagedLicenseConfig = Join-Path $Stage 'license-config.json'
if (-not (Test-Path -LiteralPath $StagedLicenseConfig)) { throw 'Staged license-config.json is missing from the installer payload root.' }
$StagedLicense = Get-Content -Raw -LiteralPath $StagedLicenseConfig | ConvertFrom-Json
if ([string]$StagedLicense.public_key -ne $LicensePublicKey -or [string]$StagedLicense.beta_token -ne $BetaLicenseToken) {
    throw 'Staged license-config.json does not match the configured publisher key and beta token.'
}
if (-not (Test-Path -LiteralPath (Join-Path $Stage 'install.ps1'))) { throw 'Installer entry script is missing from the staged payload root.' }
if (-not (Test-Path -LiteralPath (Join-Path $Stage 'install-bootstrap.ps1'))) { throw 'Installer diagnostic bootstrap is missing from the staged payload root.' }
Write-Host 'Installer preflight: root license-config.json and install.ps1 verified; install-bootstrap.ps1 verified.'
$LicenseValidationData = Join-Path $env:TEMP ("Kramo-license-build-check-" + [Guid]::NewGuid().ToString('N'))
$SavedEnvironment = @{}
foreach ($EnvironmentName in @('DJANGO_SETTINGS_MODULE', 'DJANGO_DEBUG', 'AUTOZAPAZ_DATA_DIR', 'AUTOZAPAZ_LICENSE_PUBLIC_KEY')) {
    $SavedEnvironment[$EnvironmentName] = [Environment]::GetEnvironmentVariable($EnvironmentName, 'Process')
}
try {
    $env:DJANGO_SETTINGS_MODULE = 'config.settings'
    $env:DJANGO_DEBUG = '1'
    $env:AUTOZAPAZ_DATA_DIR = $LicenseValidationData
    $env:AUTOZAPAZ_LICENSE_PUBLIC_KEY = $LicensePublicKey
    & (Join-Path $Runtime 'python.exe') (Join-Path $RepoRoot 'scripts\verify_beta_license_config.py')
    if ($LASTEXITCODE -ne 0) { throw 'The staged beta token does not verify with the pinned publisher public key.' }
} finally {
    foreach ($EnvironmentName in $SavedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($EnvironmentName, $SavedEnvironment[$EnvironmentName], 'Process')
    }
    if (Test-Path -LiteralPath $LicenseValidationData) {
        Remove-Item -LiteralPath $LicenseValidationData -Recurse -Force
    }
}
Copy-Item (Join-Path $RepoRoot 'deploy\windows\Kramo.iss') $Tools

$env:DJANGO_SETTINGS_MODULE = 'config.settings'
$env:DJANGO_DEBUG = '1'
& (Join-Path $Runtime 'python.exe') (Join-Path $App 'manage.py') collectstatic --noinput
if ($LASTEXITCODE -ne 0) { throw 'collectstatic failed in bundled runtime.' }
& (Join-Path $Runtime 'python.exe') -c "import django,waitress,cryptography; print('Bundled runtime imports OK')"
if ($LASTEXITCODE -ne 0) { throw 'Bundled runtime smoke test failed.' }

$DesktopOutput = Join-Path $Stage 'desktop'
New-Item -ItemType Directory -Force -Path $DesktopOutput | Out-Null
$DesktopProject = Join-Path $PSScriptRoot 'desktop\Kramo.Desktop.csproj'
& dotnet publish $DesktopProject --configuration Release --runtime win-x64 --self-contained true -p:PublishSingleFile=false -p:DebugType=None -p:DebugSymbols=false --output $DesktopOutput
if ($LASTEXITCODE -ne 0) { throw 'Kramo desktop shell publish failed.' }
if (-not (Test-Path (Join-Path $DesktopOutput 'Kramo.Desktop.exe'))) { throw 'Kramo desktop executable was not produced.' }

$WinSW = Join-Path $Stage 'KramoService.exe'
Invoke-WebRequest -Uri "https://github.com/winsw/winsw/releases/download/$WinSWVersion/WinSW-x64.exe" -OutFile $WinSW
if ((Get-Item $WinSW).Length -lt 100000) { throw 'Downloaded WinSW binary is unexpectedly small.' }
Write-Host "Windows staging complete: $Stage"
