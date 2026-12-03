; GRETA's Windows installer, made by Inno Setup:   tools\build_windows.py --installer
; The build gives the version, the publisher, the folder of the built app (dist\GRETA), where
; the installer goes and the icon. With a signing certificate it also defines Sign and the
; sign tool "greta": the installer and the uninstaller it puts beside the app are then signed.
;
; It installs for the user who runs it, without administrator rights (or for everyone, when
; that user asks for it). Over a GRETA that is there already it says which version it found
; and replaces it, in the same folder and for the same user or users. The documents and results
; in Documents\GRETA are the user's own: neither installing a new version nor uninstalling
; touches them.

#ifndef AppVersion
  #error This file is used by tools\build_windows.py --installer, which says what to pack.
#endif
#define FullName "Gap and Risk Evaluation Tool for environmental Assessments"

[Setup]
; The same in every version: by this Windows knows a new GRETA from another program.
AppId={{276599AC-F019-43E4-A565-82EC72C2365B}
AppName=GRETA
AppVersion={#AppVersion}
AppVerName=GRETA {#AppVersion}
AppPublisher={#Publisher}
AppPublisherURL={#Url}
AppSupportURL={#Url}
AppComments={#FullName}
VersionInfoVersion={#AppVersion}
VersionInfoDescription=GRETA - {#FullName} (Setup)
; The first page says what GRETA stands for and where the user's work will be kept.
DisableWelcomePage=no
DefaultDirName={autopf}\GRETA
; "auto": when GRETA is there already its folder is used and not asked for, so that the new version
; takes the old one's place and the page that says so (below) is true.
DisableDirPage=auto
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=GRETA-{#AppVersion}-setup
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\GRETA.exe
UninstallDisplayName=GRETA
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
#ifdef Sign
SignTool=greta
SignedUninstaller=yes
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel1=GRETA%n{#FullName}
WelcomeLabel2=This will install [name/ver] on your computer.
FinishedLabel=Setup has finished installing [name] on your computer.%n%nGRETA keeps your work in the folder GRETA in your Documents folder, not in the program. The foot of its Documents tab shows where that is.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "demo"; Description: "Add documents about Atlantia, a country that does not exist, to try GRETA with"; GroupDescription: "Demonstration documents:"; Flags: unchecked

; A new version replaces the whole of the program: nothing of the old one is left among the new.
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\Resources"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\GRETA"; Filename: "{app}\GRETA.exe"; Comment: "{#FullName}"
Name: "{autodesktop}\GRETA"; Filename: "{app}\GRETA.exe"; Comment: "{#FullName}"; Tasks: desktopicon

[Run]
; The demonstration documents go into the work folder of the user who started Setup, and only when that folder holds
; no documents (greta/demo). They are that user's from then on: no upgrade or uninstall takes them away.
Filename: "{app}\GRETA.exe"; Parameters: "--add-demo"; StatusMsg: "Adding the demonstration documents..."; Flags: runasoriginaluser waituntilterminated; Tasks: demo
Filename: "{app}\GRETA.exe"; Description: "{cm:LaunchProgram,GRETA}"; Flags: nowait postinstall skipifsilent

[Code]
var
  Replaced: String;                                     // the version found installed, for the last page before installing

// A page of its own after the first one, shown only when GRETA is installed already (in the way
// this installation is made: for this user, or for everyone): which version, where, and that its
// program is replaced. [InstallDelete] and [Files] above are what replaces it.
procedure SayWhatIsReplaced;
var
  Key, Version, Folder, Caption, Does, Found: String;
  Old, New: Int64;
  Order: Integer;
  Said: TOutputMsgWizardPage;
begin
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\' + ExpandConstant('{#SetupSetting("AppId")}') + '_is1';
  if not RegQueryStringValue(HKA, Key, 'DisplayVersion', Version) then
    exit;
  Order := -1;                                          // GRETA's versions have three numbers, Windows' four
  if StrToVersion(Version + '.0', Old) and StrToVersion('{#AppVersion}.0', New) then
    Order := ComparePackedVersion(Old, New);
  if Order < 0 then
  begin
    Caption := 'An earlier version of GRETA was found';
    Does := 'Setup removes that version and installs GRETA {#AppVersion} in its place.';
  end
  else if Order = 0 then
  begin
    Caption := 'This version of GRETA is installed already';
    Does := 'Setup removes it and installs it again.';
  end
  else
  begin
    Caption := 'A newer version of GRETA was found';
    Does := 'Setup removes that newer version and installs the older GRETA {#AppVersion} in its place.';
  end;
  Replaced := Version;
  Found := 'GRETA ' + Version + ' is installed on this computer.';
  if RegQueryStringValue(HKA, Key, 'Inno Setup: App Path', Folder) then
    Found := 'GRETA ' + Version + ' is installed in this folder:' + #13#10#13#10 + Folder;
  Said := CreateOutputMsgPage(wpWelcome, Caption, 'GRETA is on this computer already.',
    Found + #13#10#13#10 + Does + #13#10#13#10 +
    'Your work is not touched: the laws and reports you have added, the results and your settings stay in your ' +
    'GRETA folder.');
  Said.MsgLabel.AutoSize := False;                      // the whole page: a long folder name must not cut off the end
  Said.MsgLabel.Height := Said.SurfaceHeight;
end;

// Where the user's work will be kept, said on the first page, before anything is installed.
// GRETA asks Windows for the same folder (greta/config.py), so a Documents folder that Windows
// keeps in OneDrive is named as it is. Installed for everyone, each user has a folder of their own.
// The folder stands alone, with an empty line above and below. The page has room for about
// fifteen lines under the name, so the rest is kept short.
procedure InitializeWizard;
var
  Folder, Text, Page, Next: String;
begin
  SayWhatIsReplaced;
  Text := 'Your work is not kept in the program. ';
  if IsAdminInstallMode then
    Text := Text + 'Each user of this computer gets a folder GRETA in their own Documents folder, for the laws ' +
                   'and reports they add, the results and their settings.' + #13#10#13#10
  else
  begin
    Folder := ExpandConstant('{userdocs}\GRETA');
    Text := Text + 'GRETA keeps the laws and reports you add, the results and your settings in this folder:';
    Text := Text + #13#10#13#10 + Folder + #13#10#13#10;
    if Pos('\onedrive', Lowercase(Folder)) > 0 then
      Text := Text + 'The folder is in OneDrive, which keeps a copy of it outside this computer.' + #13#10;
  end;
  Text := Text + 'Installing a new version, or uninstalling GRETA, leaves that folder as it is.';
  // Before "Click Next to continue…", which Setup has put last on the page.
  Page := WizardForm.WelcomeLabel2.Caption;
  Next := SetupMessage(msgClickNext);
  if StringChangeEx(Page, Next, Text + #13#10#13#10 + Next, True) = 0 then
    Page := Page + #13#10#13#10 + Text;
  WizardForm.WelcomeLabel2.Caption := Page;
end;

// The last page before installing ("Ready to Install") says what will be done, whether or not the
// folder was asked for: Setup's own summary names the folder only when its page was shown, and then
// left only the optional tasks, which read like a list cut off.
function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  S: String;
begin
  S := 'GRETA {#AppVersion} will be installed in this folder:' + NewLine + Space + ExpandConstant('{app}') + NewLine;
  if Replaced <> '' then
    S := S + Space + '(GRETA ' + Replaced + ', which is there now, is removed first)' + NewLine;
  S := S + NewLine;
  if IsAdminInstallMode then
    S := S + 'Installed for: every user of this computer' + NewLine + NewLine
  else
    S := S + 'Installed for: you only' + NewLine + NewLine;
  S := S + 'Start menu: GRETA' + NewLine + NewLine;
  S := S + 'Your work (laws, reports, results, settings):' + NewLine;
  if IsAdminInstallMode then
    S := S + Space + 'a folder GRETA in each user''s Documents folder' + NewLine
  else
    S := S + Space + ExpandConstant('{userdocs}\GRETA') + NewLine;
  S := S + Space + 'Installing and uninstalling leave it as it is.' + NewLine;
  if MemoTasksInfo <> '' then
    S := S + NewLine + MemoTasksInfo + NewLine
  else
    S := S + NewLine + 'No desktop shortcut and no demonstration documents were chosen.' + NewLine;
  Result := S;
end;
