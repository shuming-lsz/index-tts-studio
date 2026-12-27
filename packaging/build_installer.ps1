# Build the offline Inno Setup installer (requires Inno Setup 6.7+ / ISCC.exe).
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_installer.ps1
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
& $iscc $iss
exit $LASTEXITCODE
