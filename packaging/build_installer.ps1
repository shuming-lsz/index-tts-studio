# Build the offline Inno Setup installer (requires Inno Setup 6.7+ / ISCC.exe).
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_installer.ps1
param([switch]$SkipSign)
$ErrorActionPreference = 'Stop'
$packaging = Split-Path -Parent $MyInvocation.MyCommand.Path
$iss = Join-Path $packaging 'installer.iss'
$candidates = @()
if ($env:LOCALAPPDATA) { $candidates += (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe') }
if (${env:ProgramFiles(x86)}) { $candidates += (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe') }
if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe') }
$iscc = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $iscc) {
  $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
  if ($cmd) { $iscc = $cmd.Source }
}
if (-not $iscc) { throw 'ISCC.exe not found. Install Inno Setup 6.7+: winget install --id JRSoftware.InnoSetup --exact' }
Write-Host ('Using ' + $iscc)

$isccArgs = @($iss)
if (-not $SkipSign) {
  $thumbFile = Join-Path $packaging 'signing\cert-thumbprint.txt'
  if (Test-Path -LiteralPath $thumbFile) {
    $thumb = (Get-Content -LiteralPath $thumbFile -Raw).Trim()
    $cert = Get-Item -LiteralPath ('Cert:\CurrentUser\My\' + $thumb) -ErrorAction SilentlyContinue
    if ($cert -and $cert.HasPrivateKey) {
      $signtool = Get-ChildItem -LiteralPath 'C:\Program Files (x86)\Windows Kits\10\bin' -Filter 'signtool.exe' -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -match '\\x64\\signtool\.exe$' } | Sort-Object FullName -Descending | Select-Object -First 1
      if (-not $signtool) { throw 'signtool.exe not found; cannot use the configured signing certificate.' }
      $signCommand = '$q' + $signtool.FullName + '$q sign /fd sha256 /sha1 ' + $thumb + ' $f'
      $isccArgs = @('/DSignTool=yuanhuan', ('/Syuanhuan=' + $signCommand), $iss)
      Write-Host ('Signing Setup and uninstaller with certificate ' + $thumb)
    } else {
      Write-Warning 'Signing certificate not found in the current-user store; building unsigned.'
    }
  } else {
    Write-Warning 'packaging\signing\cert-thumbprint.txt not found; building unsigned.'
  }
}

& $iscc @isccArgs
$code = $LASTEXITCODE
if ($code -eq 0 -and $isccArgs.Count -gt 1) {
  $setup = Join-Path (Split-Path -Parent $packaging) 'dist\IndexTTS-Studio-Setup-0.1.4.exe'
  & (Join-Path $packaging 'sign_release.ps1') -Path $setup -VerifyOnly
}
exit $code
