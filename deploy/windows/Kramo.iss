#define MyAppName "Kramo CRM"
#define MyAppVersion "0.1.6"
#define MyAppPublisher "Kramo"
#define PayloadDir AddBackslash(SourcePath) + "build\Kramo"
[Setup]
AppId={{8F9D53B2-5E72-4F9A-9A17-2B1C9D4E8A71}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\Kramo
DefaultGroupName=Kramo CRM
OutputDir=build\installer
OutputBaseFilename=Kramo-Setup-{#MyAppVersion}-x64
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=admin
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
Uninstallable=yes
ShowLanguageDialog=no
DisableWelcomePage=no
DisableReadyPage=no
DisableFinishedPage=no
[Dirs]
Name: "{commonappdata}\Kramo"; Permissions: system-full admins-full
Name: "{commonappdata}\Kramo\data"; Permissions: system-full admins-full
Name: "{commonappdata}\Kramo\backups"; Permissions: system-full admins-full
Name: "{commonappdata}\Kramo\logs"; Permissions: system-full admins-full
[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Icons]
Name: "{group}\Kramo CRM"; Filename: "{app}\desktop\Kramo.Desktop.exe"
Name: "{autodesktop}\Kramo CRM"; Filename: "{app}\desktop\Kramo.Desktop.exe"; Tasks: desktopicon
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"
[Run]
Filename: "{app}\desktop\Kramo.Desktop.exe"; Description: "Запустити Kramo CRM"; Flags: postinstall nowait skipifsilent; StatusMsg: "Запуск Kramo CRM..."
[Code]
var
 InfoPage: TOutputMsgWizardPage;
 ServiceMayNeedRestart: Boolean;
 InstallFilesStarted: Boolean;
 SetupCompleted: Boolean;

procedure InitializeWizard();
begin
 InfoPage := CreateOutputMsgPage(wpWelcome,
  'Важлива інформація перед встановленням',
  'Що зробить інсталятор Kramo CRM:',
  '• Встановить локальну службу Kramo та вбудоване середовище Python.' + #13#10 +
  '• Перевірить ліцензійний ключ, зареєструє службу Windows і виконає міграції бази.' + #13#10 +
  '• Перевірить готовність програми за локальним HTTP health-check.' + #13#10 + #13#10 +
  'Дані магазину та резервні копії зберігаються окремо в %ProgramData%\Kramo.' + #13#10 +
  'Повторне встановлення не повинно видаляти дані. Для встановлення потрібні права адміністратора.' + #13#10 + #13#10 +
  'Якщо перевірка завершиться помилкою, відкрийте журнал:' + #13#10 +
  '%ProgramData%\Kramo\logs\install.log' + #13#10 +
  'Додатковий журнал консолі: %ProgramData%\Kramo\logs\install-console.log');
end;

function InitializeSetup(): Boolean;
begin
 Result := IsWin64;
 if not Result then MsgBox('Kramo CRM requires 64-bit Windows 10 or Windows 11.', mbError, MB_OK);
end;

function InitializeUninstall(): Boolean;
var
 ResultCode: Integer;
 PowerShell: String;
 Parameters: String;
begin
 Result := False;
 PowerShell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
 Parameters := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\uninstall.ps1') + '"';
 if Exec(PowerShell, Parameters, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  Result := ResultCode = 0;
 if not Result then
  MsgBox('Не вдалося безпечно видалити службу Kramo. Видалення програми скасовано, файли програми та дані клієнта збережено. Перевірте журнал і повторіть спробу.', mbError, MB_OK);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
 ResultCode: Integer;
 PowerShell: String;
 Parameters: String;
begin
 Result := '';
 { A reinstall must stop the local writer before Inno Setup overwrites app/runtime files. }
 ServiceMayNeedRestart := True;
 PowerShell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
 { A missing service is normal on first install. Suppress Get-Service's
   non-terminating "service not found" error and return success explicitly. }
 Parameters := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$s=Get-Service -Name KramoLocalCRM -ErrorAction SilentlyContinue 2>$null; if($null -eq $s){exit 0}; $ErrorActionPreference=''Stop''; if($s.Status -ne ''Stopped''){Stop-Service -Name KramoLocalCRM -Force -ErrorAction Stop; (Get-Service -Name KramoLocalCRM -ErrorAction Stop).WaitForStatus(''Stopped'',[TimeSpan]::FromSeconds(45))}; exit 0"';
 if not Exec(PowerShell, Parameters, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  Result := 'Не вдалося запустити PowerShell для безпечної зупинки служби Kramo.'
 else if ResultCode <> 0 then
  Result := 'Не вдалося зупинити службу Kramo. Файли програми не змінено; перевірте службу та повторіть інсталяцію.';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
 ResultCode: Integer;
 PowerShell: String;
 Parameters: String;
begin
 if CurStep = ssInstall then
  InstallFilesStarted := True;
 if CurStep = ssPostInstall then
 begin
  WizardForm.StatusLabel.Caption := 'Kramo: перевірка конфігурації, реєстрація служби, міграція бази та перевірка готовності...';
  WizardForm.Update;
  PowerShell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  { Invoke the installer script directly. The previous -Command/Tee pipeline
    could return success without launching install.ps1, leaving no transcript
    and no registered service. PowerShell's own transcript is the durable log. }
  Parameters := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\install.ps1') + '"';
  if not Exec(PowerShell, Parameters, ExpandConstant('{app}'), SW_SHOW, ewWaitUntilTerminated, ResultCode) then
   RaiseException('Не вдалося запустити сценарій встановлення Kramo. Перевірте права адміністратора та повторіть спробу.');
  if ResultCode <> 0 then
   RaiseException('Встановлення Kramo завершилося з помилкою (код ' + IntToStr(ResultCode) + '). Дані користувача збережено. Журнали: %ProgramData%\Kramo\logs\install.log та install-console.log');
 end;
 if CurStep = ssDone then
  SetupCompleted := True;
end;

procedure DeinitializeSetup();
var
 ResultCode: Integer;
 PowerShell: String;
begin
 { If setup was cancelled before file replacement, bring the previous service back. }
 if ServiceMayNeedRestart and not InstallFilesStarted and not SetupCompleted then
 begin
  PowerShell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  Exec(PowerShell, '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "Start-Service -Name KramoLocalCRM -ErrorAction SilentlyContinue"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
 end;
end;