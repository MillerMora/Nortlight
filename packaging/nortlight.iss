; SPDX-FileCopyrightText: 2026 Surnight
; SPDX-License-Identifier: GPL-3.0-or-later
; Windows installer, made with Inno Setup: iscc /DVersion=1.6.0 packaging\nortlight.iss
; It needs no administrator: GIMP loads plug-ins from the folder of each user.
#ifndef Version
  #error Pass the version: /DVersion=x.y.z
#endif

[Setup]
AppId={{5B0D3C5E-6C1B-4C55-9C3E-2F6E0B0E7A41}
AppName=Nortlight
AppVersion={#Version}
AppVerName=Nortlight {#Version} for GIMP
AppPublisher=Surnight
AppPublisherURL=https://github.com/MillerMora/Nortlight
AppSupportURL=https://github.com/MillerMora/Nortlight/issues
AppUpdatesURL=https://github.com/MillerMora/Nortlight/releases/latest
DefaultDirName={code:PluginFolder}
UsePreviousAppDir=no
DisableDirPage=yes
DisableProgramGroupPage=yes
AlwaysShowDirOnReadyPage=yes
PrivilegesRequired=lowest
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=Nortlight-{#Version}-setup
; Away from the plug-in, because GIMP looks at every program that it finds there.
UninstallFilesDir={localappdata}\Nortlight
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "pt_BR"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "it"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"

[CustomMessages]
en.Restart=Restart GIMP and look for the Nortlight menu.
es.Restart=Reinicia GIMP y busca el menú Nortlight.
pt_BR.Restart=Reinicie o GIMP e procure o menu Nortlight.
fr.Restart=Redémarrez GIMP et cherchez le menu Nortlight.
de.Restart=Starten Sie GIMP neu und suchen Sie das Menü Nortlight.
it.Restart=Riavvia GIMP e cerca il menu Nortlight.
ru.Restart=Перезапустите GIMP и найдите меню Nortlight.
ja.Restart=GIMP を再起動して、Nortlight メニューを探してください。

[InstallDelete]
; What an older version had and this one has not.
Type: filesandordirs; Name: "{app}\nortlight_core"
Type: filesandordirs; Name: "{app}\locale"

[Files]
Source: "..\nortlight\*"; DestDir: "{app}"; Excludes: "__pycache__,*.pyc"; Flags: recursesubdirs ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[UninstallDelete]
Type: filesandordirs; Name: "{app}\nortlight_core\__pycache__"
Type: dirifempty; Name: "{app}\nortlight_core"
Type: dirifempty; Name: "{app}"
; What "Remove background" downloads.
Type: filesandordirs; Name: "{app}\..\..\nortlight-subject"

[Code]
// The newest GIMP that this user has opened, from 3.2 on. If there is none yet, 3.2.
function PluginFolder(Param: String): String;
var
  Minor: Integer;
begin
  Result := ExpandConstant('{userappdata}\GIMP\3.2\plug-ins\nortlight');
  for Minor := 9 downto 2 do
    if DirExists(ExpandConstant('{userappdata}\GIMP\3.') + IntToStr(Minor)) then
    begin
      Result := ExpandConstant('{userappdata}\GIMP\3.') + IntToStr(Minor) + '\plug-ins\nortlight';
      Exit;
    end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    WizardForm.FinishedLabel.Caption := CustomMessage('Restart');
end;
