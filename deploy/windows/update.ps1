param([Parameter(Mandatory=$true)][string]$ReleaseDirectory)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$ServiceName = 'KramoLocalCRM'
$InstallRoot = $PSScriptRoot
$DataRoot = Join-Path $env:ProgramData 'Kramo'
$EnvFile = Join-Path $DataRoot 'kramo.env'
$BackupRoot = Join-Path $DataRoot 'backups'
$StateRoot = Join-Path $DataRoot 'updates'
$Python = Join-Path $InstallRoot 'runtime\python.exe'
$CurrentApp = Join-Path $InstallRoot 'app'
$CurrentRuntime = Join-Path $InstallRoot 'runtime'
$CurrentDesktop = Join-Path $InstallRoot 'desktop'
$Release = (Resolve-Path -LiteralPath $ReleaseDirectory).Path
$Stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$UpdateLog = Join-Path (Join-Path $DataRoot 'logs') "update-$Stamp.log"
$StateFile = Join-Path $StateRoot 'update-state.json'
$LockFile = Join-Path $StateRoot 'update.lock'
$UpdateLock = $null
$StateCreated = $false
$BackupPath = $null
$RestoreDirectory = Join-Path $StateRoot "restore-$Stamp"
$OldPaths = @{}
$NewPaths = @{}
$ServiceWasRunning = $false
$Switched = $false
$UpdateCommitted = $false

function Stop-WithError([string]$Message) { throw "Оновлення Kramo зупинено: $Message" }
function Write-UpdateState([object]$UpdateState) {
    $temporaryState = Join-Path $StateRoot ("update-state.tmp-" + [Guid]::NewGuid().ToString('N'))
    try {
        $json = ConvertTo-Json -InputObject $UpdateState -Depth 8
        Set-Content -LiteralPath $temporaryState -Value $json -Encoding UTF8
        if (Test-Path -LiteralPath $StateFile -PathType Leaf) {
            [IO.File]::Replace($temporaryState, $StateFile, $null)
        } else {
            [IO.File]::Move($temporaryState, $StateFile)
        }
    } finally {
        if (Test-Path -LiteralPath $temporaryState) {
            Remove-Item -LiteralPath $temporaryState -Force
        }
    }
}
function Write-UpdateLog([string]$Message) {
    $line = "[$(Get-Date -Format o)] $Message"
    Write-Host $line
    Add-Content -LiteralPath $UpdateLog -Value $line -Encoding UTF8
}
function Import-KramoEnvironment {
    if (-not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) { Stop-WithError "Не знайдено конфігурацію $EnvFile." }
    foreach ($line in Get-Content -LiteralPath $EnvFile) {
        if ($line -match '^([A-Z0-9_]+)=(.*)$') {
            [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], 'Process')
        }
    }
    if (-not $env:AUTOZAPAZ_DATA_DIR -or -not $env:AUTOZAPAZ_BACKUP_DIR) {
        Stop-WithError 'У конфігурації відсутні шляхи постійних даних або резервних копій.'
    }
    $UpdaterConfig = Join-Path $DataRoot 'updates\updater.json'
    if (-not (Test-Path -LiteralPath $UpdaterConfig -PathType Leaf)) {
        Stop-WithError 'Не знайдено конфігурацію стабільного каналу оновлень.'
    }
    $UpdateSettings = Get-Content -LiteralPath $UpdaterConfig -Raw | ConvertFrom-Json
    if (-not $UpdateSettings.public_key) { Stop-WithError 'Не налаштовано публічний ключ підпису релізів.' }
    $env:AUTOZAPAZ_RELEASE_PUBLIC_KEY = [string]$UpdateSettings.public_key
}
function Test-LocalHealth {
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        try {
            $response = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/login/' -UseBasicParsing -TimeoutSec 3
            if ($response.StatusCode -ge 200 -and $response.StatusCode -lt 400) { return $true }
        } catch { Start-Sleep -Seconds 2 }
    }
    return $false
}
function Invoke-BackupRestore([string]$Archive, [string]$Target) {
    & $Python (Join-Path $CurrentApp 'manage.py') restore_backup $Archive $Target --apply
    if ($LASTEXITCODE -ne 0) { Stop-WithError 'Не вдалося розпакувати перевірену резервну копію в ізольований каталог.' }
}
function Restore-CustomerData {
    if (-not $BackupPath -or -not (Test-Path -LiteralPath $BackupPath -PathType Leaf)) {
        Stop-WithError 'Немає перевіреної резервної копії для відновлення.'
    }
    if (-not (Test-Path -LiteralPath $RestoreDirectory -PathType Container)) {
        Stop-WithError 'Не знайдено заздалегідь підготовлений ізольований каталог відновлення.'
    }
    $LiveData = $env:AUTOZAPAZ_DATA_DIR
    $LiveDatabase = Join-Path $LiveData 'db.sqlite3'
    $RestoredDatabase = Join-Path $RestoreDirectory 'db.sqlite3'
    if (-not (Test-Path -LiteralPath $RestoredDatabase -PathType Leaf)) {
        Stop-WithError 'У резервній копії після перевірки не знайдено SQLite.'
    }
    if (Test-Path -LiteralPath $LiveDatabase) {
        Move-Item -LiteralPath $LiveDatabase -Destination "$LiveDatabase.failed-$Stamp"
    }
    foreach ($suffix in @('-wal','-shm')) {
        $sidecar = "$LiveDatabase$suffix"
        if (Test-Path -LiteralPath $sidecar) { Move-Item -LiteralPath $sidecar -Destination "$sidecar.failed-$Stamp" }
    }
    Copy-Item -LiteralPath $RestoredDatabase -Destination "$LiveDatabase.restore-$Stamp"
    Move-Item -LiteralPath "$LiveDatabase.restore-$Stamp" -Destination $LiveDatabase
    $LiveMedia = Join-Path $LiveData 'media'
    $RestoredMedia = Join-Path $RestoreDirectory 'media'
    if (Test-Path -LiteralPath $LiveMedia) { Move-Item -LiteralPath $LiveMedia -Destination "$LiveMedia.failed-$Stamp" }
    if (Test-Path -LiteralPath $RestoredMedia) {
        Move-Item -LiteralPath $RestoredMedia -Destination $LiveMedia
    } else {
        New-Item -ItemType Directory -Path $LiveMedia | Out-Null
    }
}
function Restore-ProgramFiles {
    foreach ($name in @('app','runtime','desktop')) {
        $live = Join-Path $InstallRoot $name
        $old = $OldPaths[$name]
        if ($old -and (Test-Path -LiteralPath $old)) {
            if (Test-Path -LiteralPath $live) {
                $failed = "$live.failed-$Stamp"
                if (Test-Path -LiteralPath $failed) { Stop-WithError "Шлях для збереження невдалої версії зайнятий: $failed" }
                Move-Item -LiteralPath $live -Destination $failed
            }
            Move-Item -LiteralPath $old -Destination $live
        }
    }
    foreach ($name in @('release-manifest.json','release-manifest.sig')) {
        $live = Join-Path $InstallRoot $name
        $old = $OldPaths[$name]
        if ($old -and (Test-Path -LiteralPath $old)) {
            if (Test-Path -LiteralPath $live) {
                $failed = "$live.failed-$Stamp"
                if (Test-Path -LiteralPath $failed) { Stop-WithError "Шлях для збереження невдалого маніфесту зайнятий: $failed" }
                Move-Item -LiteralPath $live -Destination $failed
            }
            Move-Item -LiteralPath $old -Destination $live
        }
    }
}
try {
    New-Item -ItemType Directory -Force -Path (Join-Path $DataRoot 'logs'),$StateRoot,$BackupRoot | Out-Null
    Start-Transcript -Path $UpdateLog -Append | Out-Null
    $principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Stop-WithError 'Запустіть updater від імені адміністратора.'
    }
    try {
        # Exclusive file sharing prevents two elevated updater processes from
        # racing through backup, service stop and live-directory replacement.
        $UpdateLock = [IO.File]::Open($LockFile, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    } catch {
        Stop-WithError 'Інший процес оновлення вже працює або файл блокування недоступний.'
    }
    if (Test-Path -LiteralPath $StateFile) {
        Stop-WithError "Знайдено незавершене оновлення ($StateFile). Потрібна діагностика; повторний запуск заблоковано."
    }
    Import-KramoEnvironment
    if (-not (Test-Path -LiteralPath $Release -PathType Container)) { Stop-WithError 'Каталог релізу не знайдено.' }
    foreach ($required in @('app','runtime','desktop')) {
        if (-not (Test-Path -LiteralPath (Join-Path $Release $required) -PathType Container)) {
            Stop-WithError "У пакеті відсутній каталог $required."
        }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Release 'app\manage.py')) -or
        -not (Test-Path -LiteralPath (Join-Path $Release 'runtime\python.exe'))) {
        Stop-WithError 'Структура пакета Kramo некоректна.'
    }
    $Verifier = Join-Path $CurrentApp 'scripts\verify_release.py'
    $TrustedVerifier = Join-Path $StateRoot 'verify_release_trusted.py'
    if (-not (Test-Path -LiteralPath $Verifier -PathType Leaf)) { Stop-WithError 'Не знайдено довірений verifier із поточної інсталяції.' }
    Copy-Item -LiteralPath $Verifier -Destination $TrustedVerifier -Force
    if (-not $env:AUTOZAPAZ_RELEASE_PUBLIC_KEY) { Stop-WithError 'Не задано AUTOZAPAZ_RELEASE_PUBLIC_KEY.' }

    $CurrentSequenceText = & $Python $TrustedVerifier --release $InstallRoot --public-key $env:AUTOZAPAZ_RELEASE_PUBLIC_KEY --print-sequence
    if ($LASTEXITCODE -ne 0 -or "$CurrentSequenceText" -notmatch '^\d+$') {
        Stop-WithError 'Поточна версія не має чинного підписаного маніфесту. Потрібна базова підписана інсталяція.'
    }
    $CurrentSequence = [long]$CurrentSequenceText
    $NewSequenceText = & $Python $TrustedVerifier --release $Release --public-key $env:AUTOZAPAZ_RELEASE_PUBLIC_KEY --print-sequence
    if ($LASTEXITCODE -ne 0 -or "$NewSequenceText" -notmatch '^\d+$') {
        Stop-WithError 'Новий реліз не має чинного підписаного маніфесту.'
    }
    $NewSequence = [long]$NewSequenceText
    if ($NewSequence -le $CurrentSequence) { Stop-WithError 'Реліз не новіший за встановлений або повторює попередню послідовність.' }
    $VersionOutput = & $Python $TrustedVerifier --release $Release --public-key $env:AUTOZAPAZ_RELEASE_PUBLIC_KEY --minimum-sequence ($CurrentSequence + 1)
    if ($LASTEXITCODE -ne 0) { Stop-WithError 'Перевірка підпису, SHA-256 або послідовності нового релізу не пройдена.' }
    Write-UpdateLog "Перевірено підписаний stable-реліз: $VersionOutput; sequence=$NewSequence."

    $service = Get-Service -Name $ServiceName -ErrorAction Stop
    $ServiceWasRunning = $service.Status -eq 'Running'
    $answer = Read-Host "Доступне стабільне оновлення Kramo ($VersionOutput). Встановити зараз? Введіть ТАК для підтвердження"
    if ($answer -cne 'ТАК') {
        Write-UpdateLog 'Клієнт відклав оновлення; жодні файли та дані не змінено.'
        return
    }
    $state = [ordered]@{
        version = 1; phase = 'maintenance_pending'; created_at = (Get-Date).ToString('o')
        backup = $null; restore = $RestoreDirectory
        old_sequence = $CurrentSequence; new_sequence = $NewSequence
        release = $Release; install_root = $InstallRoot
    }
    Write-UpdateState $state
    $StateCreated = $true
    $service = Get-Service -Name $ServiceName
    if ($service.Status -eq 'Running') {
        Stop-Service -Name $ServiceName -Force
        (Get-Service -Name $ServiceName).WaitForStatus('Stopped',[TimeSpan]::FromSeconds(45))
    }

    # The service is stopped, so this check cannot race with new local writes.
    # Refuse the update before backup if a cashier, return or supplier workflow is open.
    & $Python (Join-Path $CurrentApp 'manage.py') kramo_update_preflight
    if ($LASTEXITCODE -ne 0) {
        Stop-WithError 'Знайдено незавершені операції. Службу буде відновлено; завершіть операції та повторіть оновлення.'
    }

    # Stop the local writer before taking the snapshot so a failed migration
    # cannot roll back sales entered after the backup was taken.
    $backupCommand = "from core.admin_tools import save_backup; print(save_backup())"
    $backupOutput = & $Python (Join-Path $CurrentApp 'manage.py') shell -c $backupCommand
    if ($LASTEXITCODE -ne 0) { Stop-WithError 'Створення резервної копії завершилося помилкою.' }
    $BackupPath = ($backupOutput | Where-Object { "$_" -match '\.zip$' } | Select-Object -Last 1)
    if (-not $BackupPath -or -not (Test-Path -LiteralPath $BackupPath -PathType Leaf)) {
        Stop-WithError 'Команда резервного копіювання не повернула шлях до ZIP.'
    }
    & $Python (Join-Path $CurrentApp 'manage.py') verify_backup $BackupPath
    if ($LASTEXITCODE -ne 0) { Stop-WithError 'Резервна копія не пройшла перевірку; оновлення скасовано.' }
    Write-UpdateLog "Резервну копію створено та перевірено: $BackupPath"
    $state.backup = $BackupPath
    $state.phase = 'backup_verified'
    Write-UpdateState $state

    # Prove that the verified archive can be fully restored before touching the
    # installed program. Rollback then consumes this isolated, already-checked tree.
    Invoke-BackupRestore $BackupPath $RestoreDirectory
    $state.phase = 'rollback_ready'
    Write-UpdateState $state
    Write-UpdateLog "Ізольовану копію для відкату підготовлено: $RestoreDirectory"

    foreach ($name in @('release-manifest.json','release-manifest.sig')) {
        $sourceManifest = Join-Path $Release $name
        if (-not (Test-Path -LiteralPath $sourceManifest -PathType Leaf)) { Stop-WithError "У пакеті відсутній підписаний файл $name." }
        $oldManifest = Join-Path $StateRoot "$name.previous-$Stamp"
        Copy-Item -LiteralPath (Join-Path $InstallRoot $name) -Destination $oldManifest
        $OldPaths[$name] = $oldManifest
        $stagedManifest = Join-Path $InstallRoot "$name.next-$Stamp"
        Copy-Item -LiteralPath $sourceManifest -Destination $stagedManifest
        $NewPaths[$name] = $stagedManifest
    }

    foreach ($name in @('app','runtime','desktop')) {
        $live = Join-Path $InstallRoot $name
        $new = Join-Path $Release $name
        $old = Join-Path $StateRoot "$name.previous-$Stamp"
        if (-not (Test-Path -LiteralPath $live -PathType Container)) { Stop-WithError "Поточний каталог $name відсутній." }
        Copy-Item -LiteralPath $live -Destination $old -Recurse
        $OldPaths[$name] = $old
        $stage = Join-Path $InstallRoot "$name.next-$Stamp"
        if (Test-Path -LiteralPath $stage) { Stop-WithError "Тимчасовий каталог зайнятий: $stage" }
        Copy-Item -LiteralPath $new -Destination $stage -Recurse
        $NewPaths[$name] = $stage
    }
    # Persist exact rollback/staging paths before the first live rename. If
    # Windows is powered off mid-switch, the journal is sufficient to identify
    # every old and staged directory without guessing from timestamps.
    $state.old_paths = $OldPaths
    $state.new_paths = $NewPaths
    $state.phase = 'files_staged'
    Write-UpdateState $state

    $Switched = $true
    foreach ($name in @('app','runtime','desktop')) {
        $live = Join-Path $InstallRoot $name
        $failed = "$live.pre-update-$Stamp"
        Move-Item -LiteralPath $live -Destination $failed
        Move-Item -LiteralPath $NewPaths[$name] -Destination $live
    }
    foreach ($name in @('release-manifest.json','release-manifest.sig')) {
        $live = Join-Path $InstallRoot $name
        $failed = "$live.pre-update-$Stamp"
        Move-Item -LiteralPath $live -Destination $failed
        Move-Item -LiteralPath $NewPaths[$name] -Destination $live
    }
    $state.phase = 'files_switched'
    Write-UpdateState $state

    $NewPython = Join-Path $CurrentRuntime 'python.exe'
    & $NewPython $TrustedVerifier --release $InstallRoot --public-key $env:AUTOZAPAZ_RELEASE_PUBLIC_KEY
    if ($LASTEXITCODE -ne 0) { Stop-WithError 'Після перемикання не пройшла повторна перевірка цілісності нового релізу.' }
    & $NewPython (Join-Path $CurrentApp 'manage.py') migrate --noinput
    if ($LASTEXITCODE -ne 0) { Stop-WithError 'Міграції завершилися помилкою.' }
    & $NewPython (Join-Path $CurrentApp 'manage.py') check
    if ($LASTEXITCODE -ne 0) { Stop-WithError 'Django system check не пройшов.' }
    & $NewPython (Join-Path $CurrentApp 'manage.py') collectstatic --noinput
    if ($LASTEXITCODE -ne 0) { Stop-WithError 'Підготовка static-файлів завершилася помилкою.' }
    Start-Service -Name $ServiceName
    if (-not (Test-LocalHealth)) { Stop-WithError 'Нова версія не пройшла локальний HTTP health-check.' }

    # The new release is committed only after its service answers the local
    # health-check. Cleanup failures must never roll back a healthy release:
    # the restore tree may already be partially removed at this point.
    $UpdateCommitted = $true
    $state.phase = 'healthy'
    Write-UpdateState $state
    if (Test-Path -LiteralPath $RestoreDirectory) {
        Remove-Item -LiteralPath $RestoreDirectory -Recurse -Force
    }
    Remove-Item -LiteralPath $StateFile -Force
    Write-UpdateLog "Оновлення до $VersionOutput успішне. Резервну копію залишено: $BackupPath"
    Write-Host 'Kramo успішно оновлено. Резервна копія збережена.' -ForegroundColor Green
}
catch {
    $failure = $_.Exception.Message
    Write-UpdateLog "ПОМИЛКА: $failure"
    if ($UpdateCommitted) {
        # Keep the working service online and retain the journal for manual
        # cleanup/recovery. Never consume a possibly partial rollback tree.
        Write-UpdateLog "ОНОВЛЕННЯ ВЖЕ ПІДТВЕРДЖЕНО HEALTH-CHECK; автоматичний відкат не запускається. Журнал залишено: $StateFile"
        throw "Kramo оновлено успішно, але не вдалося очистити тимчасові файли. Служба залишена працювати; журнал оновлення збережено для діагностики: $failure"
    }
    try {
        $service = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
        if ($service -and $service.Status -ne 'Stopped') {
            Stop-Service -Name $ServiceName -Force
            (Get-Service -Name $ServiceName).WaitForStatus('Stopped',[TimeSpan]::FromSeconds(45))
        }
        if ($Switched) {
            Restore-ProgramFiles
            Restore-CustomerData
            if ($ServiceWasRunning) {
                Start-Service -Name $ServiceName
                if (-not (Test-LocalHealth)) { Stop-WithError 'Попередня версія не пройшла health-check після відкату.' }
            }
            if (Test-Path -LiteralPath $RestoreDirectory) {
                Remove-Item -LiteralPath $RestoreDirectory -Recurse -Force
            }
            Write-UpdateLog 'Відкат програмних файлів і даних виконано.'
            if ($StateCreated -and (Test-Path -LiteralPath $StateFile)) { Remove-Item -LiteralPath $StateFile -Force }
        } elseif ($ServiceWasRunning) {
            Start-Service -Name $ServiceName
            if (-not (Test-LocalHealth)) { Stop-WithError 'Стара версія не пройшла health-check після скасування оновлення.' }
            if (Test-Path -LiteralPath $RestoreDirectory) {
                Remove-Item -LiteralPath $RestoreDirectory -Recurse -Force
            }
            if ($StateCreated -and (Test-Path -LiteralPath $StateFile)) { Remove-Item -LiteralPath $StateFile -Force }
        } else {
            if (Test-Path -LiteralPath $RestoreDirectory) {
                Remove-Item -LiteralPath $RestoreDirectory -Recurse -Force
            }
            if ($StateCreated -and (Test-Path -LiteralPath $StateFile)) { Remove-Item -LiteralPath $StateFile -Force }
        }
    } catch {
        Write-UpdateLog "КРИТИЧНО: автоматичний відкат не завершено: $($_.Exception.Message). Службу залишено зупиненою; backup=$BackupPath"
        throw
    }
    throw "Оновлення скасовано. Попередню версію повернуто. Причина: $failure"
}
finally {
    if ($UpdateLock) { $UpdateLock.Dispose() }
    try { Stop-Transcript | Out-Null } catch {}
}