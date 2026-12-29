; Inno Setup: the Windows installer of Offline Wikipedia (built by build.ps1 in CI).
; Installs for the person who runs it, so Windows doesn't ask for an administrator.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

#ifdef Arm64
  #define Arch "arm64"
  #define Suffix "-windows-arm64-setup"
#else
  #define Arch "x64compatible"
  #define Suffix "-windows-setup"
#endif

[Setup]
AppId={{3C767D53-2563-5096-A232-35C7B92F89E2}
AppName=Offline Wikipedia
AppVersion={#AppVersion}
AppPublisher=MC OS
AppPublisherURL=https://github.com/MCOperatingSystem/OfflineWIki
DefaultDirName={autopf}\Offline Wikipedia
DisableProgramGroupPage=yes
DisableDirPage=auto
OutputDir=..\..\out
OutputBaseFilename=offline-wiki-{#AppVersion}{#Suffix}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed={#Arch}
ArchitecturesInstallIn64BitMode={#Arch}
PrivilegesRequired=lowest
WizardStyle=modern
UninstallDisplayName=Offline Wikipedia
CloseApplications=force
RestartApplications=no
#ifdef Sign
SignTool=mcos
#endif

[Tasks]
Name: "desktopicon"; Description: "Put Offline Wikipedia on the desktop"; Flags: unchecked

[InstallDelete]
; an update must not leave the older version's files behind
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\Offline Wikipedia\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Offline Wikipedia"; Filename: "{app}\Offline Wikipedia.exe"
Name: "{autodesktop}\Offline Wikipedia"; Filename: "{app}\Offline Wikipedia.exe"; Tasks: desktopicon

[Registry]
; .zim files open with it (a double-click)
Root: HKA; Subkey: "Software\Classes\.zim\OpenWithProgids"; ValueType: string; ValueName: "OfflineWikipedia.zim"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\OfflineWikipedia.zim"; ValueType: string; ValueName: ""; ValueData: "Offline encyclopedia"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\OfflineWikipedia.zim\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Offline Wikipedia.exe"" ""%1"""

[Run]
Filename: "{app}\Offline Wikipedia.exe"; Description: "Open Offline Wikipedia"; Flags: nowait postinstall skipifsilent
