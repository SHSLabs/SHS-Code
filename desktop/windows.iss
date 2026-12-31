[Setup]
AppId=org.shslab.shscode
AppName=SHS Code
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\SHS Code
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\SHSCode.exe

[Files]
Source: "{#Payload}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\SHS Code"; Filename: "{app}\SHSCode.exe"
