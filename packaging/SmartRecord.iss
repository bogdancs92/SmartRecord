; Inno Setup script: builds dist\SmartRecord-Setup-<version>.exe from the PyInstaller output in dist\SmartRecord.
; Build with build.bat (packaging\build.py passes /DAppVersion=...). Needs Inno Setup 6.3 or newer.
; Keep this file saved as UTF-8 *with* BOM: the French text below contains accents.

#ifndef AppVersion
  #define AppVersion "1.2.1"
#endif
#define AppName "SmartRecord"

[Setup]
; Never change AppId: it is how Windows recognises an older SmartRecord when updating or uninstalling.
AppId={{26E5FB4F-941B-4E84-B6C8-3CA30BE715A7}
AppName={#AppName}
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}.0
VersionInfoDescription={#AppName} setup
; Per user: no administrator rights needed. The Task Scheduler entries are per user as well.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=SmartRecord-Setup-{#AppVersion}
SetupIconFile=..\smartrecord\smartrecord.ico
UninstallDisplayIcon={app}\SmartRecord.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=auto
InfoAfterFile=after-install.txt
; A recording session holds this mutex (winutil.SessionLock): do not replace its files while it runs.
AppMutex=Local\SmartRecord.Session

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\SmartRecord\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "THIRD-PARTY-NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\SmartRecord.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\SmartRecord.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\SmartRecord.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Remove the meetings' Windows Task Scheduler entries, or they would keep failing after the uninstall.
Filename: "{app}\SmartRecord-cli.exe"; Parameters: "unschedule"; Flags: runhidden; RunOnceId: "RemoveScheduledTasks"

[CustomMessages]
DeleteData=Also delete your SmartRecord settings, meeting list and logs?%n%nYour recordings (Videos\SmartRecord) are never deleted.
french.DeleteData=Supprimer aussi vos réglages, votre liste de réunions et les journaux SmartRecord ?%n%nVos enregistrements (Vidéos\SmartRecord) ne sont jamais supprimés.

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  { Asked once, after the program is gone. "No" is the default; a silent uninstall keeps the data. }
  if (CurUninstallStep = usPostUninstall) and (not UninstallSilent) then
    if MsgBox(CustomMessage('DeleteData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(ExpandConstant('{localappdata}\SmartRecord'), True, True, True);
end;
