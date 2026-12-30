; Inno Setup 6 installer script for GTClient (Windows)
; Keep this file strictly ASCII for broad compiler compatibility.

#ifndef AppVersion
  #define AppVersion "2026.1230"
#endif
#ifndef AppArch
  #define AppArch "x64"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\GTClient"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist\release"
#endif
#ifndef IconFile
  #define IconFile "assets\gtclient.ico"
#endif

[Setup]
AppId={{8D6E4A2F-59B1-4C7D-9F2A-3C8B1E7D4A60}
AppName=GTClient
AppVersion={#AppVersion}
AppPublisher=Green Tracker
DefaultDirName={localappdata}\Programs\GTClient
DefaultGroupName=GTClient
DisableDirPage=no
DisableProgramGroupPage=auto
OutputDir={#OutputDir}
OutputBaseFilename=GTClient-{#AppVersion}-windows-{#AppArch}-setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\GTClient.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
CloseApplications=yes
RestartApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked
Name: "startupicon"; Description: "Start GTClient when Windows starts"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\GTClient"; Filename: "{app}\GTClient.exe"
Name: "{group}\Uninstall GTClient"; Filename: "{uninstallexe}"
Name: "{autodesktop}\GTClient"; Filename: "{app}\GTClient.exe"; Tasks: desktopicon
Name: "{userstartup}\GTClient"; Filename: "{app}\GTClient.exe"; Tasks: startupicon

[Run]
Filename: "{app}\GTClient.exe"; Description: "Launch GTClient"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\logs"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ConfigDir: string;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if not UninstallSilent then
    begin
      ConfigDir := ExpandConstant('{userappdata}\GTClient');
      if DirExists(ConfigDir) then
      begin
        if MsgBox(
          'Do you also want to remove the GTClient user configuration directory (' + ConfigDir + ')?' + #13#10 +
          'Your collected data in green_tracker_data will NOT be deleted.',
          mbConfirmation,
          MB_YESNO or MB_DEFBUTTON2
        ) = IDYES then
        begin
          DelTree(ConfigDir, True, True, True);
        end;
      end;
    end;
  end;
end;
