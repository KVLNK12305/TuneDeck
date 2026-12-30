; Inno Setup script. Build the app first, then from the repo root:
;   iscc /DAppVersion=0.5.1 packaging\windows\tunedeck.iss
#ifndef AppVersion
  #error Pass the version: /DAppVersion=x.y.z
#endif

[Setup]
; Never change AppId: Windows uses it to recognise an existing install when updating.
AppId={{8E1F6C0B-5B0E-4C39-9D1C-6A1E2F0B7D54}
AppName=TuneDeck
AppVersion={#AppVersion}
AppPublisher=TuneDeck Contributors
AppPublisherURL=https://github.com/KVLNK12305/TuneDeck
DefaultDirName={autopf}\TuneDeck
DefaultGroupName=TuneDeck
DisableProgramGroupPage=yes
; Installs for the current user only, so no administrator prompt.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
LicenseFile=..\..\LICENSE
SetupIconFile=..\..\build\logo.ico
UninstallDisplayIcon={app}\tunedeck-gui.exe
OutputDir=..\..\dist
OutputBaseFilename=TuneDeck-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktop; Description: "Create desktop shortcuts"
Name: startup; Description: "Start the Quick Deck when I sign in (Ctrl+Alt+J opens it)"

[InstallDelete]
; Files the previous version had and this one does not.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\tunedeck\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; Same names as `tunedeck setup` uses, so an older pip/uv install's shortcuts are replaced.
Name: "{group}\TuneDeck"; Filename: "{app}\tunedeck-gui.exe"
Name: "{group}\TuneDeck Quick Deck"; Filename: "{app}\tunedeck-sidebar.exe"; Parameters: "--toggle"
Name: "{group}\TuneDeck Terminal"; Filename: "{app}\tunedeck.exe"
Name: "{autodesktop}\TuneDeck"; Filename: "{app}\tunedeck-gui.exe"; Tasks: desktop
Name: "{autodesktop}\TuneDeck Quick Deck"; Filename: "{app}\tunedeck-sidebar.exe"; Parameters: "--toggle"; Tasks: desktop
Name: "{userstartup}\TuneDeck Quick Deck"; Filename: "{app}\tunedeck-sidebar.exe"; Parameters: "--daemon"; Tasks: startup

[Run]
; Creates the starter init.lua.
Filename: "{app}\tunedeck.exe"; Parameters: "setup --no-start"; Flags: runhidden
Filename: "{app}\tunedeck-sidebar.exe"; Parameters: "--daemon"; Flags: nowait; Tasks: startup
Filename: "{app}\tunedeck-gui.exe"; Description: "Open TuneDeck"; Flags: nowait postinstall skipifsilent

[Code]
// Windows cannot replace or delete the files of a running program.
procedure StopDeck();
var
  Code: Integer;
begin
  if Exec(ExpandConstant('{app}\tunedeck-sidebar.exe'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Sleep(3000);
  // Studio and the terminal app don't listen for --quit when they run on their own.
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM tunedeck-gui.exe /IM tunedeck.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopDeck();
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    StopDeck();
end;
