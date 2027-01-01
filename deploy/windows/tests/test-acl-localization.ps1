[CmdletBinding()]
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$InstallerPath = Join-Path (Split-Path -Parent $PSScriptRoot) 'install.ps1'
if (-not (Test-Path -LiteralPath $InstallerPath)) {
    throw "Installer script not found: $InstallerPath"
}

$Tokens = $null
$ParseErrors = $null
$Ast = [System.Management.Automation.Language.Parser]::ParseFile($InstallerPath, [ref]$Tokens, [ref]$ParseErrors)
if ($ParseErrors.Count -gt 0) {
    throw ("install.ps1 has PowerShell parse errors: " + (($ParseErrors | ForEach-Object { $_.Message }) -join '; '))
}

$FunctionAst = $Ast.Find({
    param($Node)
    ($Node -is [System.Management.Automation.Language.FunctionDefinitionAst]) -and
    ($Node.Name -eq 'Test-KramoIcaclsFindSidResult')
}, $true)
if (-not $FunctionAst) {
    throw 'Locale-independent ACL verification function was not found in install.ps1.'
}
. ([ScriptBlock]::Create($FunctionAst.Extent.Text))

$Target = 'C:\ProgramData\Kramo'
$Cases = @(
    @{ Locale = 'English'; Output = "SID Found: $Target"; Expected = $true },
    @{ Locale = 'Russian'; Output = "Найден SID: $Target."; Expected = $true },
    @{ Locale = 'Ukrainian'; Output = "Знайдено SID: $Target."; Expected = $true },
    @{ Locale = 'No match'; Output = 'No matching files found.'; Expected = $false }
)

$Failures = @()
foreach ($Case in $Cases) {
    $Actual = Test-KramoIcaclsFindSidResult -OutputText $Case.Output -TargetPath $Target -ExitCode 0
    if ($Actual -ne $Case.Expected) {
        $Failures += ("{0}: expected {1}, got {2}" -f $Case.Locale, $Case.Expected, $Actual)
    } else {
        Write-Host ("PASS: {0} localized icacls output" -f $Case.Locale)
    }
}
if (Test-KramoIcaclsFindSidResult -OutputText "SID Found: $Target" -TargetPath $Target -ExitCode 1) {
    $Failures += 'Non-zero icacls exit code must fail verification.'
} else {
    Write-Host 'PASS: non-zero icacls exit code is rejected'
}

$InstallerText = Get-Content -Raw -LiteralPath $InstallerPath
if ($InstallerText -notmatch 'Start-Transcript\s+-LiteralPath\s+\$ConsoleLog') {
    $Failures += 'Transcript must write to the separate console log.'
}
if ($InstallerText -match 'Start-Transcript\s+-LiteralPath\s+\$InstallLog') {
    $Failures += 'Transcript still shares the structured install.log file.'
}
if ($Failures.Count -gt 0) {
    $Failures | ForEach-Object { Write-Error $_ }
    exit 1
}

Write-Host 'All ACL localization and log-separation tests passed.'
exit 0
