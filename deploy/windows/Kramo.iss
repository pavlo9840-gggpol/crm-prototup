#define MyAppName "Kramo CRM"
#define MyAppVersion "0.1.0"
#define MyAppPublisher "Kramo"
#define PayloadDir AddBackslash(SourcePath) + "..\build\Kramo"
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
[Dirs]
Name: "{commonappdata}\Kramo"; Permissions: system-full administrators-full
Name: "{commonappdata}\Kramo\data"; Permissions: system-full administrators-full
Name: "{commonappdata}\Kramo\backups"; Permissions: system-full administrators-full
Name: "{commonappdata}\Kramo\logs"; Permissions: system-full administrators-full
[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Icons]
Name: "{group}\Kramo CRM"; Filename: "http://127.0.0.1:8000/"
Name: "{autodesktop}\Kramo CRM"; Filename: "http://127.0.0.1:8000/"; Tasks: desktopicon
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"
[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\install.ps1"""; Flags: runhidden waituntilterminated; StatusMsg: "Installing Kramo local service..."
[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\uninstall.ps1"""; Flags: runhidden waituntilterminated; RunOnceId: "KramoServiceUninstall"
[Code]
function InitializeSetup(): Boolean;
begin
 Result := IsWin64;
 if not Result then MsgBox('Kramo CRM requires 64-bit Windows 10 or Windows 11.', mbError, MB_OK);
end;