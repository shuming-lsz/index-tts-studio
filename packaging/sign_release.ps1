# Sign release files with the local, self-signed 'Yuanhuan' code-signing certificate.
# The public certificate lives in packaging\signing; the private key stays in
# the current user's certificate store (Cert:\CurrentUser\My).
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [string[]] $Path,
  [switch] $VerifyOnly
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$thumbFile = Join-Path $here 'signing\cert-thumbprint.txt'
if (-not (Test-Path -LiteralPath $thumbFile)) { throw ('Missing ' + $thumbFile) }
$thumb = (Get-Content -LiteralPath $thumbFile -Raw).Trim()
$certPath = 'Cert:\CurrentUser\My\' + $thumb
$cert = Get-Item -LiteralPath $certPath -ErrorAction SilentlyContinue
if (-not $cert) { throw ('Code-signing certificate not found in current-user store: ' + $certPath) }
if (-not $cert.HasPrivateKey) { throw 'The signing certificate has no private key.' }
if ($cert.NotAfter -lt (Get-Date)) { throw ('Signing certificate expired: ' + $cert.NotAfter) }

$signtool = $null
if (-not $VerifyOnly) {
  $kits = @('C:\Program Files (x86)\Windows Kits\10\bin', 'C:\Program Files\Windows Kits\10\bin')
  foreach ($kit in $kits) {
    if (Test-Path -LiteralPath $kit) {
      $candidate = Get-ChildItem -LiteralPath $kit -Filter 'signtool.exe' -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -match '\\x64\\signtool\.exe$' } |
        Sort-Object FullName -Descending | Select-Object -First 1
      if ($candidate) { $signtool = $candidate.FullName; break }
    }
  }
  if (-not $signtool) { throw 'signtool.exe (Windows SDK, x64) not found.' }
}

$failed = $false
foreach ($item in $Path) {
  $full = (Resolve-Path -LiteralPath $item -ErrorAction Stop).Path
  if (-not $VerifyOnly) {
    & $signtool sign /fd sha256 /sha1 $thumb $full
    if ($LASTEXITCODE -ne 0) { throw ('signtool failed for ' + $full + ' (exit ' + $LASTEXITCODE + ')') }
  }
  $sig = Get-AuthenticodeSignature -FilePath $full
  $signer = $sig.SignerCertificate
  $match = ($signer -ne $null) -and ($signer.Thumbprint -eq $thumb)
  Write-Host ('Signature: ' + $full)
  Write-Host ('  status: ' + $sig.Status + ' (' + $sig.StatusMessage + ')')
  Write-Host ('  signer: ' + $(if ($signer) { $signer.Subject } else { '<none>' }))
  if ((-not $match) -or ($sig.Status -eq 'HashMismatch') -or ($sig.Status -eq 'NotSigned')) { $failed = $true }
}
if ($failed) { throw 'One or more files failed signature verification.' }
