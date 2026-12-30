; IndexTTS Studio installer (Inno Setup 6.7+)
; Build:  powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_installer.ps1
; The payload is an offline, per-user install: source, bundled CPython runtime,
; .venv, ffmpeg and checkpoints. User data is intentionally NOT in [Files] and
; is left in place by the uninstaller.

#define MyAppName "IndexTTS Studio"
#define MyAppVersion "0.1.5"
#define MyAppExeName "IndexTTS 2.5.exe"

[Setup]
AppId={{B5A1B5D7-4C9C-4F7E-A5B0-0D2EC1E13A42}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=圆环科技部
AppComments=IndexTTS 2.5 本地声音工作室
DefaultDirName={localappdata}\Programs\IndexTTS-Studio
DefaultGroupName=IndexTTS Studio
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=IndexTTS-Studio-Setup-{#MyAppVersion}
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
Compression=zip/1
SolidCompression=no
DiskSpanning=yes
DiskSliceSize=max
WizardStyle=modern
UsePreviousAppDir=yes
CloseApplications=no
RestartApplications=no
AllowNoIcons=yes
MinVersion=10.0
SetupLogging=yes
VersionInfoVersion=0.1.5.0
VersionInfoProductVersion=0.1.5
VersionInfoDescription=IndexTTS Studio installer
VersionInfoProductName=IndexTTS Studio

; Optional Authenticode signing. build_installer.ps1 defines SignTool and
; passes the matching /S<name>=... sign-tool command on the ISCC command line.
; SignedUninstaller makes Inno sign unins000.exe as well as Setup.
#ifdef SignTool
SignTool={#SignTool}
SignedUninstaller=yes
#endif
VersionInfoCompany=圆环科技部
VersionInfoCopyright=Copyright (c) 2026 圆环科技部

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
; --- application source (small) ---
Source: "..\webui.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\IndexTTS 2.5.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE_ZH.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\DISCLAIMER"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\pyproject.toml"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\uv.lock"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\.python-version"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\requirements-dev.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\start-webui.cmd"; DestDir: "{app}"; Flags: ignoreversion

Source: "..\studio\*"; DestDir: "{app}\studio"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\indextts\*"; DestDir: "{app}\indextts"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\tools\*"; DestDir: "{app}\tools"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\backends\*"; DestDir: "{app}\backends"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\examples\*"; DestDir: "{app}\examples"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\tests\studio\*"; DestDir: "{app}\tests\studio"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\docs\studio\*"; DestDir: "{app}\docs\studio"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\evals\quality\README.md"; DestDir: "{app}\evals\quality"; Flags: ignoreversion
Source: "..\scripts\*"; DestDir: "{app}\scripts"; Flags: ignoreversion recursesubdirs createallsubdirs

; --- packaging sources kept for transparency/rebuilds ---
Source: "..\packaging\tts_window.py"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\build.ps1"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\version_info.txt"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\model_manifest.json"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\installer.iss"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\app.ico"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\app-icon.png"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\ChineseSimplified.isl"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\make_icon.py"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\build_installer.ps1"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\sign_release.ps1"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\signing\*"; DestDir: "{app}\packaging\signing"; Flags: ignoreversion

; --- runtime: bundled CPython 3.11 + venv (installed relocatably by finalize_install.py) ---
Source: "..\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs
; Exclude C++ linker libraries/headers: tens of GB of build-time files are not
; needed to run Python/torch (about 2.7 GB less payload).
Source: "..\.venv\*"; DestDir: "{app}\.venv"; Excludes: "*.lib,*.h,*.hpp,*.pdb"; Flags: ignoreversion recursesubdirs createallsubdirs

; --- model checkpoint payload (~6.8 GB) ---
Source: "..\checkpoints\*"; DestDir: "{app}\checkpoints"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\IndexTTS 2.5"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\使用说明"; Filename: "{app}\docs\studio\使用说明.md"; WorkingDir: "{app}"
Name: "{group}\环境自检"; Filename: "{app}\scripts\env_check.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\packaging\app.ico"
Name: "{group}\卸载 IndexTTS Studio"; Filename: "{uninstallexe}"
Name: "{autodesktop}\IndexTTS 2.5"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
; Rewrite .venv\pyvenv.cfg to point at the bundled runtime\python. This runs
; with the bundled base interpreter before the venv is used for the first time.
Filename: "{app}\runtime\python\python.exe"; Parameters: """{app}\scripts\finalize_install.py"""; StatusMsg: "正在配置本地运行环境…"; Flags: runhidden waituntilterminated
Filename: "{app}\{#MyAppExeName}"; Description: "启动 IndexTTS Studio"; Flags: nowait postinstall skipifsilent
Filename: "{app}\docs\studio\使用说明.md"; Description: "查看使用说明"; Flags: shellexec nowait postinstall skipifsilent unchecked
Filename: "{app}\scripts\env_check.cmd"; Description: "运行环境自检（显卡/显存/模型）"; Flags: shellexec nowait postinstall skipifsilent unchecked

[Code]
function IsWebView2RuntimeInstalled(): Boolean;
begin
  Result :=
    RegKeyExists(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}') or
    RegKeyExists(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}') or
    RegKeyExists(HKCU, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}') or
    RegKeyExists(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}');
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
  if (not IsWebView2RuntimeInstalled()) and (not WizardSilent()) then
  begin
    if MsgBox('未检测到 Microsoft Edge WebView2 Runtime。' + #13#10 +
              '它用于显示 IndexTTS Studio 的窗口；Windows 11 一般已自带。' + #13#10 + #13#10 +
              '可以继续安装，但启动窗口可能失败。是否继续？', mbConfirmation, MB_YESNO) = IDNO then
      Result := False;
  end;
end;
