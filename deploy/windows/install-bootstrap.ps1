[CmdletBinding()]
param(
    [string]$InstallScript = (Join-Path $PSScriptRoot 'install.ps1')
)
$ErrorActionPreference = 'Stop'
$DataRoot = Join-Path $env:ProgramData 'Kramo'
$LogRoot = Join-Path $DataRoot 'logs'
$BootstrapLog = Join-Path $LogRoot 'install-bootstrap.log'
$StdoutLog = Join-Path $LogRoot 'install-console.log'
$StderrLog = Join-Path $LogRoot 'install-stderr.log'
try {
    New-Item -ItemType Directory -Path $LogRoot -Force | Out-Null
} catch {
    $LogRoot = Join-Path $env:TEMP 'Kramo-install-diagnostics'
    New-Item -ItemType Directory -Path $LogRoot -Force | Out-Null
    $BootstrapLog = Join-Path $LogRoot 'install-bootstrap.log'
    $StdoutLog = Join-Path $LogRoot 'install-console.log'
    $StderrLog = Join-Path $LogRoot 'install-stderr.log'
}
foreach ($Path in @($BootstrapLog, $StdoutLog, $StderrLog)) {
    try { if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Force } } catch { }
}
function Write-BootstrapLog([string]$Message) {
    Add-Content -LiteralPath $BootstrapLog -Encoding UTF8 -Value ("[{0}] {1}" -f (Get-Date -Format o), $Message)
}
try {
    Write-BootstrapLog 'BOOTSTRAP START'
    Write-BootstrapLog ("Identity: {0}" -f [Security.Principal.WindowsIdentity]::GetCurrent().Name)
    Write-BootstrapLog ("PowerShell: {0}; Edition: {1}; Process: {2}" -f $PSVersionTable.PSVersion, $PSVersionTable.PSEdition, (Get-Process -Id $PID).Path)
    Write-BootstrapLog ("Install root: {0}" -f $PSScriptRoot)
    Write-BootstrapLog ("Install script: {0}; Exists: {1}" -f $InstallScript, (Test-Path -LiteralPath $InstallScript))
    Write-BootstrapLog ("Log root: {0}" -f $LogRoot)
    Write-BootstrapLog ("Stdout: {0}; Stderr: {1}" -f $StdoutLog, $StderrLog)
    if (-not (Test-Path -LiteralPath $InstallScript -PathType Leaf)) {
        throw "Install script is missing: $InstallScript"
    }
    $PowerShellExe = Join-Path $PSHOME 'powershell.exe'
    if (-not (Test-Path -LiteralPath $PowerShellExe -PathType Leaf)) {
        $PowerShellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    }
    if (-not (Test-Path -LiteralPath $PowerShellExe -PathType Leaf)) {
        throw 'Windows PowerShell executable could not be located.'
    }
    $Arguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}"' -f $InstallScript
    Write-BootstrapLog ("Launching child process: {0} {1}" -f $PowerShellExe, $Arguments)
    $Child = Start-Process -FilePath $PowerShellExe -ArgumentList $Arguments -WorkingDirectory $PSScriptRoot -RedirectStandardOutput $StdoutLog -RedirectStandardError $StderrLog -Wait -PassThru -NoNewWindow
    Write-BootstrapLog ("Child process exit code: {0}" -f $Child.ExitCode)
    foreach ($OutputPath in @($StdoutLog, $StderrLog)) {
        if (Test-Path -LiteralPath $OutputPath) {
            $Info = Get-Item -LiteralPath $OutputPath
            Write-BootstrapLog ("Captured output: {0}; bytes: {1}" -f $OutputPath, $Info.Length)
        } else {
            Write-BootstrapLog ("Captured output file missing: {0}" -f $OutputPath)
        }
    }
    if ($Child.ExitCode -ne 0) {
        Write-BootstrapLog 'BOOTSTRAP RESULT: INSTALL FAILED'
        Write-Host "Kramo install.ps1 failed with exit code $($Child.ExitCode)."
        Write-Host "Bootstrap log: $BootstrapLog"
        Write-Host "PowerShell stdout: $StdoutLog"
        Write-Host "PowerShell stderr: $StderrLog"
        $TransientRepairMarkers = @(
            'Kramo service did not pass',
            'port 8000',
            'KramoLocalCRM',
            'WinSW',
            'HTTP',
            'connection',
            'UnicodeEncodeError'
        )
        $DiagnosticText = ''
        foreach ($OutputPath in @($StdoutLog, $StderrLog, (Join-Path $LogRoot 'install.log'), (Join-Path $LogRoot 'service-install.log'))) {
            if (Test-Path -LiteralPath $OutputPath) {
                $DiagnosticText += Get-Content -LiteralPath $OutputPath -Raw -ErrorAction SilentlyContinue
            }
        }
        $NeedsRepair = $false
        foreach ($Marker in $TransientRepairMarkers) {
            if ($DiagnosticText -match [regex]::Escape($Marker)) { $NeedsRepair = $true; break }
        }
        if ($NeedsRepair) {
            Write-BootstrapLog 'SELF-REPAIR: retrying service registration and health checks after a 10-second stabilization delay.'
            Write-Host 'Базова самодіагностика: виявлено тимчасову помилку служби. Повторна спроба безпечної реєстрації...'
            Start-Sleep -Seconds 10
            $Repair = Start-Process -FilePath $PowerShellExe -ArgumentList $Arguments -WorkingDirectory $PSScriptRoot -RedirectStandardOutput $StdoutLog -RedirectStandardError $StderrLog -Wait -PassThru -NoNewWindow
            Write-BootstrapLog ("SELF-REPAIR exit code: {0}" -f $Repair.ExitCode)
            if ($Repair.ExitCode -eq 0) {
                Write-BootstrapLog 'BOOTSTRAP RESULT: INSTALL SUCCEEDED AFTER SELF-REPAIR'
                exit 0
            }
        }
        exit $Child.ExitCode
    }
    Write-BootstrapLog 'BOOTSTRAP RESULT: INSTALL SUCCEEDED'
    exit 0
} catch {
    $Failure = $_
    $Line = if ($Failure.InvocationInfo) { $Failure.InvocationInfo.ScriptLineNumber } else { 0 }
    $Command = if ($Failure.InvocationInfo) { $Failure.InvocationInfo.Line.Trim() } else { '<not available>' }
    $Stack = [string]$Failure.ScriptStackTrace
    $Detail = "BOOTSTRAP FAILURE | Line=$Line | Command=$Command | Error=$($Failure.Exception.ToString()) | Stack=$Stack"
    try { Write-BootstrapLog $Detail } catch { }
    Write-Error $Detail
    exit 90
}
