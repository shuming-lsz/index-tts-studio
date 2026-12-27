# Build the IndexTTS Studio native launcher from packaging/tts_window.py.
# Requires the dedicated packaging build env (pywebview + PyInstaller).
# Usage (from anywhere):  pwsh packaging\build.ps1
param([switch]$SkipSign)
$ErrorActionPreference = 'Stop'
$packaging = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $packaging
Set-Location -LiteralPath $root

$pyinstaller = Join-Path $packaging '.buildenv\Scripts\pyinstaller.exe'
if (-not (Test-Path -LiteralPath $pyinstaller)) {
  throw 'Missing packaging\.buildenv (PyInstaller + pywebview). See docs/studio/DEVELOPMENT.md.'
}
$dist = Join-Path $packaging 'dist'
$work = Join-Path $packaging 'build'
$target = Join-Path $root 'IndexTTS 2.5.exe'
$built = Join-Path $dist 'IndexTTS 2.5.exe'

$env:PYTHONUTF8 = '1'
& $pyinstaller --noconfirm --clean --onefile --windowed --log-level WARN `
  --name 'IndexTTS 2.5' `
  --icon (Join-Path $packaging 'app.ico') `
  --version-file (Join-Path $packaging 'version_info.txt') `
  --collect-all webview `
  --hidden-import webview.platforms.edgechromium `
  --hidden-import webview.platforms.winforms `
  --distpath $dist --workpath $work --specpath $work `
  (Join-Path $packaging 'tts_window.py')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }
if (-not (Test-Path -LiteralPath $built)) { throw ('Build artifact not found: ' + $built) }
Copy-Item -LiteralPath $built -Destination $target -Force
$info = (Get-Item -LiteralPath $target).VersionInfo
Write-Host ('Built: ' + $target)
Write-Host ('Version: ' + $info.FileVersion + ' / ' + $info.ProductVersion)
Write-Host ('Size: ' + [math]::Round((Get-Item -LiteralPath $target).Length / 1MB, 2) + ' MB')

if (-not $SkipSign) {
  $signScript = Join-Path $packaging 'sign_release.ps1'
  $thumbFile = Join-Path $packaging 'signing\cert-thumbprint.txt'
  if ((Test-Path -LiteralPath $signScript) -and (Test-Path -LiteralPath $thumbFile)) {
    & $signScript -Path $target
    if ($LASTEXITCODE -ne 0) { throw 'Code signing failed.' }
  } else {
    Write-Warning 'Signing certificate not found; launcher left unsigned. Use -SkipSign to silence.'
  }
}
