; 声笺 installer (Inno Setup 6.7+)
; Build:  powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_installer.ps1
; Pass -Lightweight to the build script for an online first-run setup.

#define MyAppVersion "1.0"
#define MyAppExeName "声笺.exe"
#ifdef Lightweight
  #define MyAppName "声笺轻量版"
  #define SetupBase "声笺-轻量版-安装程序"
  #define DefaultInstallFolder "Shengjian-Lite"
  #define SourceExcludes "__pycache__\*,*.pyc,*.pt,*.pth,*.t7,*.bin,*.onnx,*.safetensors,*.ckpt,*.gguf"
#else
  #define MyAppName "声笺"
  #define SetupBase "声笺-Setup"
  #define DefaultInstallFolder "声笺"
  #define SourceExcludes "__pycache__\*,*.pyc"
#endif

[Setup]
#ifdef Lightweight
AppId={{18F92BCF-AEB0-4540-8A0B-F7FDF38B3660}
#else
AppId={{B5A1B5D7-4C9C-4F7E-A5B0-0D2EC1E13A42}
#endif
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=圆环科技部
AppComments=声笺 · 本地 AI 配音工作台
DefaultDirName={localappdata}\Programs\{#DefaultInstallFolder}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename={#SetupBase}-{#MyAppVersion}
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
#ifdef Lightweight
Compression=lzma2/fast
SolidCompression=yes
DiskSpanning=no
#else
Compression=zip/1
SolidCompression=no
DiskSpanning=yes
DiskSliceSize=max
#endif
WizardStyle=modern
UsePreviousAppDir=yes
CloseApplications=no
RestartApplications=no
AllowNoIcons=yes
MinVersion=10.0
SetupLogging=yes
VersionInfoVersion=1.0.0.0
VersionInfoTextVersion={#MyAppVersion}
VersionInfoProductTextVersion={#MyAppVersion}
VersionInfoDescription={#MyAppName}安装程序
VersionInfoProductName={#MyAppName}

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
Source: "..\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE_ZH.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\DISCLAIMER"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\pyproject.toml"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\uv.lock"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\.python-version"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\requirements-dev.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\start-webui.cmd"; DestDir: "{app}"; Flags: ignoreversion

Source: "..\studio\*"; DestDir: "{app}\studio"; Excludes: "{#SourceExcludes}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\indextts\*"; DestDir: "{app}\indextts"; Excludes: "{#SourceExcludes}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\tools\*"; DestDir: "{app}\tools"; Excludes: "{#SourceExcludes}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\backends\*"; DestDir: "{app}\backends"; Excludes: "{#SourceExcludes}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\examples\*"; DestDir: "{app}\examples"; Excludes: "{#SourceExcludes}"; Flags: ignoreversion recursesubdirs createallsubdirs
#ifndef Lightweight
Source: "..\tests\studio\*"; DestDir: "{app}\tests\studio"; Flags: ignoreversion recursesubdirs createallsubdirs
#endif
Source: "..\docs\studio\*"; DestDir: "{app}\docs\studio"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\evals\quality\README.md"; DestDir: "{app}\evals\quality"; Flags: ignoreversion
Source: "..\scripts\*"; DestDir: "{app}\scripts"; Excludes: "{#SourceExcludes}"; Flags: ignoreversion recursesubdirs createallsubdirs

; --- packaging sources kept for transparency/rebuilds ---
Source: "..\packaging\tts_window.py"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\build.ps1"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\version_info.txt"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\model_manifest.json"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\installer.iss"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "lightweight-install.txt.in"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\app.ico"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\app-icon.png"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\ChineseSimplified.isl"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\make_icon.py"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\build_installer.ps1"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\sign_release.ps1"; DestDir: "{app}\packaging"; Flags: ignoreversion
Source: "..\packaging\signing\*"; DestDir: "{app}\packaging\signing"; Flags: ignoreversion

; --- runtime: bundled CPython 3.11 + venv (installed relocatably by finalize_install.py) ---
#ifdef Lightweight
; setuptools test fixtures can exceed Win32 path limits inside a custom install directory.
Source: "..\runtime\*"; DestDir: "{app}\runtime"; Excludes: "*.pyc,\python\Lib\site-packages\pkg_resources\tests\*,\python\Lib\site-packages\setuptools\tests\*"; Flags: ignoreversion recursesubdirs
Source: "{#UvExe}"; DestDir: "{app}\runtime\bin"; DestName: "uv.exe"; Flags: ignoreversion
Source: "licenses\uv\*"; DestDir: "{app}\packaging\licenses\uv"; Flags: ignoreversion
Source: "lightweight-install.txt.in"; DestDir: "{app}\packaging"; DestName: "lightweight-install.txt"; Flags: ignoreversion
#else
Source: "..\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs
; Exclude C++ linker libraries/headers: tens of GB of build-time files are not
; needed to run Python/torch (about 2.7 GB less payload).
Source: "..\.venv\*"; DestDir: "{app}\.venv"; Excludes: "*.lib,*.h,*.hpp,*.pdb"; Flags: ignoreversion recursesubdirs createallsubdirs

; --- model checkpoint payload (~6.8 GB) ---
Source: "..\checkpoints\*"; DestDir: "{app}\checkpoints"; Flags: ignoreversion recursesubdirs createallsubdirs
#endif

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\使用说明"; Filename: "{app}\docs\studio\使用说明.md"; WorkingDir: "{app}"
#ifndef Lightweight
Name: "{group}\环境自检"; Filename: "{app}\scripts\env_check.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\packaging\app.ico"
#endif
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
#ifndef Lightweight
; Rewrite .venv\pyvenv.cfg to point at the bundled runtime\python. This runs
; with the bundled base interpreter before the venv is used for the first time.
Filename: "{app}\runtime\python\python.exe"; Parameters: """{app}\scripts\finalize_install.py"""; StatusMsg: "正在配置本地运行环境…"; Flags: runhidden waituntilterminated
#endif
Filename: "{app}\{#MyAppExeName}"; Description: "启动{#MyAppName}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\docs\studio\使用说明.md"; Description: "查看使用说明"; Flags: shellexec nowait postinstall skipifsilent unchecked
#ifndef Lightweight
Filename: "{app}\scripts\env_check.cmd"; Description: "运行环境自检（显卡/显存/模型）"; Flags: shellexec nowait postinstall skipifsilent unchecked
#endif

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
              '它用于显示声笺的窗口；Windows 11 一般已自带。' + #13#10 + #13#10 +
              '可以继续安装，但启动窗口可能失败。是否继续？', mbConfirmation, MB_YESNO) = IDNO then
      Result := False;
  end;
end;
