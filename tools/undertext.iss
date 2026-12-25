; The Windows setup, undertext-setup.exe. Built by tools/make_setup.py (which fills dist\setup\undertext with
; the app, its own Python, ffmpeg and the opus-mt model) with Inno Setup 6:
;   ISCC /DVersion=1.0.1 /DSource=dist\setup\undertext /DOutDir=dist tools\undertext.iss
; Per user, no admin rights (only the optional firewall rule asks for them).

#ifndef Version
  #define Version "0.0.0"
#endif
#ifndef Source
  #define Source "..\dist\setup\undertext"
#endif
#ifndef OutDir
  #define OutDir "..\dist"
#endif
#define TaskName "undertext server"

[Setup]
AppId={{6F1C2B9E-6A4D-4C1B-9B0E-5D2A7E1F3C80}
AppName=undertext
AppVersion={#Version}
AppVerName=undertext {#Version}
AppPublisher=The undertext contributors
AppPublisherURL=https://github.com/SvenGustav/undertext
AppSupportURL=https://github.com/SvenGustav/undertext/issues
DefaultDirName={localappdata}\Programs\undertext
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir={#OutDir}
OutputBaseFilename=undertext-setup
SetupIconFile={#Source}\undertext.ico
UninstallDisplayIcon={app}\undertext.ico
UninstallDisplayName=undertext
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=no

[Tasks]
Name: autostart; Description: "Start undertext in the background when I sign in"
Name: firewall; Description: "Let other devices on my home network open it (asks for admin rights)"
Name: hymt; Description: "Better translation with Hy-MT3 (2.7 GB download)"; Check: HasNvidia
Name: whisper; Description: "Download the Whisper model now instead of at the first programme that needs it (3 GB, or 500 MB without an NVIDIA card)"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\undertext"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\tools\launch.py"""; WorkingDir: "{app}"; IconFilename: "{app}\undertext.ico"; Comment: "Open undertext"
Name: "{userprograms}\undertext settings"; Filename: "{app}\python\python.exe"; Parameters: """{app}\tools\settings.py"""; WorkingDir: "{app}"; IconFilename: "{app}\undertext.ico"; Comment: "Keys for the subtitle sites and TMDB"

[Run]
Filename: "{app}\python\python.exe"; Parameters: "{code:PostInstallArgs}"; WorkingDir: "{app}"; StatusMsg: "Setting up undertext (the window shows how far it has got)..."; Flags: waituntilterminated
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\install-autostart.ps1"" -NoMigrate"; StatusMsg: "Starting with Windows..."; Flags: runhidden waituntilterminated; Tasks: autostart
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\tools\launch.py"""; WorkingDir: "{app}"; Description: "Open undertext now"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "schtasks.exe"; Parameters: "/Delete /TN ""{#TaskName}"" /F"; Flags: runhidden; RunOnceId: "RemoveTask"

[InstallDelete]
; an update replaces the program files whole (Python keeps its CUDA libraries)
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\static"
Type: filesandordirs; Name: "{app}\tools"
Type: filesandordirs; Name: "{app}\scripts"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\tools"

[Code]
var
  KeysPage: TInputQueryWizardPage;

function HasNvidia: Boolean;
begin
  Result := FileExists(ExpandConstant('{sys}\nvidia-smi.exe'));
end;

{ Stop undertext's own processes (the server, llama-server, ffmpeg) by their path, so files can be replaced. }
procedure StopUndertext(Dir: String);
var
  Code: Integer;
begin
  Exec('schtasks.exe', '/End /TN "{#TaskName}"', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec('powershell.exe', '-NoProfile -Command "Get-Process | Where-Object { $_.Path -like ''' + Dir +
    '\*'' } | Stop-Process -Force"', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

procedure InitializeWizard;
begin
  KeysPage := CreateInputQueryPage(wpSelectTasks, 'Subtitle sites and ratings',
    'Free keys that find real English subtitles (all optional)',
    'undertext finds real English subtitles on three free sites, and ratings on TMDB. Sign up on each and ' +
    'paste its key here; leave a box empty to skip it. Without any key the English comes from SVT''s own ' +
    'subtitles and Whisper. You can change these later with "undertext settings" in the Start menu.' + #13#10#13#10 +
    'OpenSubtitles: opensubtitles.com/en/consumers  |  SubDL: subdl.com/panel/api  |  ' +
    'SubSource: your account''s API page  |  TMDB: themoviedb.org/settings/api');
  KeysPage.Add('OpenSubtitles API key:', False);
  KeysPage.Add('OpenSubtitles username (20 downloads a day instead of 5):', False);
  KeysPage.Add('OpenSubtitles password:', True);
  KeysPage.Add('SubDL API key:', False);
  KeysPage.Add('SubSource API key:', False);
  KeysPage.Add('TMDB key (ratings and themed rows):', False);
end;

{ An update keeps the keys it has; "undertext settings" changes them. }
function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (KeysPage <> nil) and (PageID = KeysPage.ID) and FileExists(ExpandConstant('{app}\.env'));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopUndertext(ExpandConstant('{app}'));
  Result := '';
end;

function KeysFile: String;
begin
  Result := ExpandConstant('{app}\data\setup-keys.txt');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Lines: TArrayOfString;
  Names: array[0..5] of String;
  I, N: Integer;
  Code: Integer;
  Cmd: String;
begin
  if CurStep = ssPostInstall then begin
    Names[0] := 'OPENSUBTITLES_API_KEY'; Names[1] := 'OPENSUBTITLES_USERNAME'; Names[2] := 'OPENSUBTITLES_PASSWORD';
    Names[3] := 'SUBDL_API_KEY'; Names[4] := 'SUBSOURCE_API_KEY'; Names[5] := 'TMDB_API_KEY';
    N := 0;
    SetArrayLength(Lines, 6);
    for I := 0 to 5 do
      if Trim(KeysPage.Values[I]) <> '' then begin
        Lines[N] := Names[I] + '=' + Trim(KeysPage.Values[I]);
        N := N + 1;
      end;
    SetArrayLength(Lines, N);
    ForceDirectories(ExpandConstant('{app}\data'));
    if N > 0 then SaveStringsToUTF8File(KeysFile, Lines, False);

    if WizardIsTaskSelected('firewall') then begin
      Cmd := '-NoProfile -Command "if (-not (Get-NetFirewallRule -DisplayName undertext -ErrorAction SilentlyContinue)) ' +
        '{ New-NetFirewallRule -DisplayName undertext -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private }"';
      ShellExec('runas', 'powershell.exe', Cmd, '', SW_HIDE, ewWaitUntilTerminated, Code);
    end;
  end;
  if CurStep = ssDone then
    DeleteFile(KeysFile);  { postinstall.py deletes it once read; this is in case it couldn't run }
end;

function PostInstallArgs(Param: String): String;
begin
  Result := '"' + ExpandConstant('{app}\tools\postinstall.py') + '"';
  if FileExists(KeysFile) then Result := Result + ' --keys "' + KeysFile + '"';
  if WizardIsTaskSelected('hymt') then Result := Result + ' --hymt';
  if WizardIsTaskSelected('whisper') then Result := Result + ' --whisper';
end;

procedure CurPageChanged(CurPageID: Integer);
var
  Url: AnsiString;
begin
  if (CurPageID = wpFinished) and LoadStringFromFile(ExpandConstant('{app}\data\address.txt'), Url) then
    WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10#13#10 +
      'To watch on the TV, a phone or another computer, open this address in its browser:' + #13#10#13#10 +
      String(Url) + #13#10#13#10 + 'This computer has to be on while you watch.';
end;

function InitializeUninstall: Boolean;
begin
  StopUndertext(ExpandConstant('{app}'));
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DirExists(ExpandConstant('{app}\data')) then
    if (not UninstallSilent) and (MsgBox('Also delete the downloaded models, your keys and the subtitle cache?' + #13#10 +
        '(' + ExpandConstant('{app}\data') + ')', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES) then begin
      DelTree(ExpandConstant('{app}\data'), True, True, True);
      DelTree(ExpandConstant('{app}'), True, True, True);
    end;
end;
