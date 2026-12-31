# Build the Inno Setup installer (requires Inno Setup 6.7+ / ISCC.exe).
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_installer.ps1
param([switch]$SkipSign, [switch]$Lightweight)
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

$isccArgs = @('/Qp')
$setupBase = '声笺-Setup'
if ($Lightweight) {
  $uv = Get-Command uv.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $uv) { throw 'uv.exe is required for the lightweight installer. Install uv and add it to PATH.' }
  $isccArgs += @('/DLightweight', ('/DUvExe=' + $uv.Source))
  $setupBase = '声笺-轻量版-安装程序'
}
$sign = $false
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
      $isccArgs += @('/DSignTool=yuanhuan', ('/Syuanhuan=' + $signCommand))
      $sign = $true
      Write-Host ('Signing Setup and uninstaller with certificate ' + $thumb)
    } else {
      Write-Warning 'Signing certificate not found in the current-user store; building unsigned.'
    }
  } else {
    Write-Warning 'packaging\signing\cert-thumbprint.txt not found; building unsigned.'
  }
}

& $iscc @isccArgs $iss
$code = $LASTEXITCODE
if ($code -ne 0) { exit $code }

$version = (Select-String -LiteralPath $iss -Pattern '^#define MyAppVersion "([^"]+)"').Matches[0].Groups[1].Value
$dist = Join-Path (Split-Path -Parent $packaging) 'dist'
$filename = "$setupBase-$version.exe"
$setup = Join-Path $dist $filename
if ($sign) {
  & (Join-Path $packaging 'sign_release.ps1') -Path $setup -VerifyOnly
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if ($Lightweight) {
  $manifest = Join-Path $dist 'SHA256SUMS.txt'
  $existing = @()
  if (Test-Path -LiteralPath $manifest) {
    $entryPattern = '^[a-f0-9]{64}\s+\*?' + [regex]::Escape($filename) + '$'
    $existing = @(Get-Content -LiteralPath $manifest -Encoding UTF8 | Where-Object { $_ -notmatch $entryPattern })
  }
  $digest = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant()
  $lines = [string[]]($existing + "$digest  $filename")
  $temp = Join-Path $dist ('checksum-' + [guid]::NewGuid().ToString('N') + '.tmp')
  try {
    [IO.File]::WriteAllLines($temp, $lines, [Text.UTF8Encoding]::new($false))
    if (Test-Path -LiteralPath $manifest) {
      [IO.File]::Replace($temp, $manifest, [NullString]::Value)
    } else {
      [IO.File]::Move($temp, $manifest)
    }
  } finally {
    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp }
  }
  Write-Host ('Updated checksum manifest: ' + $manifest)
}
exit 0
