; Inno Setup script: builds dist\SmartRecord-Update-<version>.exe, the small installer that only replaces the
; exe files of a PC that already has SmartRecord. The program's code is packed inside SmartRecord.exe and
; SmartRecord-cli.exe; the libraries, Python and ffmpeg stay as the full setup (SmartRecord.iss) put them.
; Build with build_simple.bat (packaging\build.py --update passes /DAppVersion and /DPythonVersion).
; Keep this file saved as UTF-8 *with* BOM: the French text below contains accents.

#ifndef AppVersion
  #error Build this script with build_simple.bat: it passes /DAppVersion
#endif
#ifndef PythonVersion
  #error Build this script with build_simple.bat: it passes /DPythonVersion
#endif
#define AppName "SmartRecord"

[Setup]
; Same AppId as SmartRecord.iss (never change it): that is how Setup finds the folder of the full installation.
AppId={{26E5FB4F-941B-4E84-B6C8-3CA30BE715A7}
AppName={#AppName}
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}.0
VersionInfoDescription={#AppName} update
; Per user, like the full setup: no administrator rights needed.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=SmartRecord-Update-{#AppVersion}
SetupIconFile=..\smartrecord\smartrecord.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=auto
; Registers nothing: the uninstaller of the full setup stays in charge of these files (same folder, same names),
; so it keeps removing the Task Scheduler entries and asking about the data. Windows Settings > Apps keeps
; showing the version of the last full setup.
Uninstallable=no
; A recording session holds this mutex (winutil.SessionLock): do not replace its files while it runs.
AppMutex=Local\SmartRecord.Session

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Files]
; The two programs, and the icon file the window reads (changes with the program, so it travels with it).
Source: "..\dist\SmartRecord\SmartRecord.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\SmartRecord\SmartRecord-cli.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\SmartRecord\_internal\smartrecord\smartrecord.ico"; DestDir: "{app}\_internal\smartrecord"; Flags: ignoreversion

[Run]
Filename: "{app}\SmartRecord.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[CustomMessages]
NotInstalled=This update needs SmartRecord to be installed already, with a recent full setup.%n%nInstall the full setup (SmartRecord-Setup-....exe) first, then run this update again.
french.NotInstalled=Cette mise à jour demande que SmartRecord soit déjà installé, avec un installeur complet récent.%n%nInstallez d'abord l'installeur complet (SmartRecord-Setup-....exe), puis relancez cette mise à jour.

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  { Only the exe files are replaced: the folder must already hold a full installation, made with the same Python. }
  if FileExists(AddBackslash(WizardDirValue) + '_internal\python{#PythonVersion}.dll') then
    Result := ''
  else
    Result := CustomMessage('NotInstalled');
end;
