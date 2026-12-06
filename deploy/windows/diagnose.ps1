[CmdletBinding()]
param()

$ErrorActionPreference = 'Continue'
$ServiceName = 'KramoLocalCRM'
$InstallRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataRoot = Join-Path $env:ProgramData 'Kramo'
$ServiceRoot = Join-Path $DataRoot 'service'
$Python = Join-Path $InstallRoot 'runtime\python.exe'
$Manage = Join-Path $InstallRoot 'app\manage.py'
$ReportPath = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Kramo-diagnostic.txt'
$Report = [System.Collections.Generic.List[string]]::new()

function Add-Section([string]$Title) {
    $Report.Add('')
    $Report.Add(('=' * 72))
    $Report.Add($Title)
    $Report.Add(('=' * 72))
}

Add-Section 'KRAMO WINDOWS DIAGNOSTICS'
$Report.Add("Date: $(Get-Date -Format o)")
$Report.Add("Windows: $([Environment]::OSVersion.VersionString)")
$Report.Add("Install root: $InstallRoot")
$Report.Add("Data root: $DataRoot")

Add-Section 'SERVICE STATUS'
$Service = Get-CimInstance Win32_Service -Filter "Name='$ServiceName'" -ErrorAction SilentlyContinue
if ($Service) {
    $Report.Add("State: $($Service.State)")
    $Report.Add("Start mode: $($Service.StartMode)")
    $Report.Add("Start name: $($Service.StartName)")
    $Report.Add("Exit code: $($Service.ExitCode)")
    $Report.Add("Process ID: $($Service.ProcessId)")
    $Report.Add("Path: $($Service.PathName)")
} else {
    $Report.Add("Service $ServiceName was not found.")
}
$Report.Add(((& sc.exe queryex $ServiceName 2>&1) | Out-String))
$Wrapper = Join-Path $ServiceRoot 'KramoService.exe'
if (Test-Path $Wrapper) {
    $Report.Add('WinSW status:')
    $Report.Add(((& $Wrapper status 2>&1) | Out-String))
}

Add-Section 'LOCAL PORT 8000'
$Report.Add(((& netstat.exe -ano 2>&1 | Select-String ':8000') | Out-String))

Add-Section 'BUNDLED PYTHON AND DJANGO CHECK'
if ((Test-Path $Python) -and (Test-Path $Manage)) {
    $EnvFile = Join-Path $DataRoot 'kramo.env'
    if (Test-Path $EnvFile) {
        foreach ($Line in Get-Content $EnvFile) {
            if ($Line -match '^([A-Z0-9_]+)=(.*)$') {
                $Name = $Matches[1]
                if ($Name -in @('DJANGO_SECRET_KEY','DJANGO_DEBUG','DJANGO_ALLOWED_HOSTS','AUTOZAPAZ_DATA_DIR','AUTOZAPAZ_BACKUP_DIR','AUTOZAPAZ_REQUIRE_LICENSE','AUTOZAPAZ_SECURE_COOKIES')) {
                    [Environment]::SetEnvironmentVariable($Name, $Matches[2], 'Process')
                }
            }
        }
    }
    $Report.Add('Python version:')
    $Report.Add(((& $Python --version 2>&1) | Out-String))
    $Report.Add('Waitress import:')
    $Report.Add(((& $Python -c "import waitress; print('Waitress import OK')" 2>&1) | Out-String))
    $Report.Add('Django system check:')
    Push-Location (Join-Path $InstallRoot 'app')
    try {
        $CheckOutput = & $Python $Manage check 2>&1
        $CheckCode = $LASTEXITCODE
        $Report.Add(($CheckOutput | Out-String))
        $Report.Add("Django check exit code: $CheckCode")
    } finally {
        Pop-Location
    }
} else {
    $Report.Add('Bundled Python or manage.py is missing.')
}

Add-Section 'RECENT KRAMO LOG FILES'
$LogRoot = Join-Path $DataRoot 'logs'
if (Test-Path $LogRoot) {
    Get-ChildItem $LogRoot -File | Sort-Object LastWriteTime -Descending | Select-Object -First 8 | ForEach-Object {
        $Report.Add("--- $($_.Name) | $($_.LastWriteTime) ---")
        $Report.Add((Get-Content $_.FullName -Tail 100 -ErrorAction SilentlyContinue | Out-String))
    }
} else {
    $Report.Add("Log directory not found: $LogRoot")
}

Add-Section 'WINDOWS SERVICE CONTROL MANAGER EVENTS'
try {
    $Events = Get-WinEvent -FilterHashtable @{ LogName='System'; ProviderName='Service Control Manager'; StartTime=(Get-Date).AddDays(-3) } -ErrorAction Stop |
        Where-Object { $_.Message -match 'KramoLocalCRM|KramoService' } |
        Select-Object -First 20
    foreach ($Event in $Events) {
        $Report.Add("--- $($Event.TimeCreated) | Event $($Event.Id) ---")
        $Report.Add($Event.Message)
    }
    if (-not $Events) { $Report.Add('No matching Service Control Manager events found in the last 3 days.') }
} catch {
    $Report.Add("Could not read System event log: $($_.Exception.Message)")
}

$Report | Set-Content -Path $ReportPath -Encoding UTF8
Write-Host "Diagnostic report saved to: $ReportPath" -ForegroundColor Green
Start-Process notepad.exe -ArgumentList ('"' + $ReportPath + '"')
