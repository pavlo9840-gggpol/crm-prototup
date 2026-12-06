#define MyAppName "Kramo CRM"
#define MyAppVersion "0.1.1"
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
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\install.ps1"""; Flags: runhidden waituntilterminated; StatusMsg: "Installing Kramo local service..."
[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\uninstall.ps1"""; Flags: runhidden waituntilterminated; RunOnceId: "KramoServiceUninstall"
[Code]
function InitializeSetup(): Boolean;
begin
 Result := IsWin64;
 if not Result then MsgBox('Kramo CRM requires 64-bit Windows 10 or Windows 11.', mbError, MB_OK);
end;