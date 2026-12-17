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
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
New-Item -ItemType Directory -Force -Path $App, $Runtime | Out-Null

$LicensePublicKey = $env:KRAMO_LICENSE_PUBLIC_KEY
$BetaLicenseToken = $env:KRAMO_BETA_LICENSE_TOKEN
if (-not $BetaLicenseToken -or $BetaLicenseToken.Length -gt 8192 -or $BetaLicenseToken -notmatch '^AZ1[.]([A-Za-z0-9_-]+)[.]([A-Za-z0-9_-]+)$') { throw 'KRAMO_BETA_LICENSE_TOKEN is required and must be a signed AZ1 beta token.' }
if (-not $LicensePublicKey -or $LicensePublicKey.Length -ne 43 -or $LicensePublicKey -match '[^A-Za-z0-9_-]') {
    throw 'KRAMO_LICENSE_PUBLIC_KEY is required and must be a 32-byte Ed25519 public key encoded as Base64URL.'
}

$PythonVersion = (& python -c "import sys; print('.'.join(map(str,sys.version_info[:3])))").Trim()
$PythonMajorMinor = (& python -c "import sys; print(str(sys.version_info.major)+str(sys.version_info.minor))").Trim()
if ($PythonMajorMinor -ne '312') { throw "Build must use CPython 3.12 x64; got $PythonVersion." }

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

$Exclude = @('.git', '.github', 'venv', '.venv', '__pycache__', 'staticfiles', 'media', 'backups', 'deploy', 'scripts')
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
Copy-Item (Join-Path $RepoRoot 'deploy\windows\uninstall.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\diagnose.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\update.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\configure-lan-firewall.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\Caddyfile.lan.example') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\update-config.json') $Stage
@{ public_key = $LicensePublicKey; beta_token = $BetaLicenseToken } | ConvertTo-Json | Set-Content -Path (Join-Path $App 'license-config.json') -Encoding ASCII
Copy-Item (Join-Path $RepoRoot 'deploy\windows\Kramo.iss') $Tools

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
) { throw 'KRAMO_BETA_LICENSE_TOKEN is required and must be a signed AZ1 beta token.' }
if (-not $LicensePublicKey -or $LicensePublicKey.Length -ne 43 -or $LicensePublicKey -match '[^A-Za-z0-9_-]') {
    throw 'KRAMO_LICENSE_PUBLIC_KEY is required and must be a 32-byte Ed25519 public key encoded as Base64URL.'
}

$PythonVersion = (& python -c "import sys; print('.'.join(map(str,sys.version_info[:3])))").Trim()
$PythonMajorMinor = (& python -c "import sys; print(str(sys.version_info.major)+str(sys.version_info.minor))").Trim()
if ($PythonMajorMinor -ne '312') { throw "Build must use CPython 3.12 x64; got $PythonVersion." }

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

$Exclude = @('.git', '.github', 'venv', '.venv', '__pycache__', 'staticfiles', 'media', 'backups', 'deploy', 'scripts')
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
Copy-Item (Join-Path $RepoRoot 'deploy\windows\uninstall.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\diagnose.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\update.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\configure-lan-firewall.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\Caddyfile.lan.example') $Stage
Copy-Item (Join-Path $RepoRoot 'deploy\windows\update-config.json') $Stage
@{ public_key = $LicensePublicKey } | ConvertTo-Json | Set-Content -Path (Join-Path $Stage 'license-config.json') -Encoding ASCII
Copy-Item (Join-Path $RepoRoot 'deploy\windows\Kramo.iss') $Tools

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
