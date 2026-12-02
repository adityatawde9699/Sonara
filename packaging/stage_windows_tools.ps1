param(
  [Parameter(Mandatory = $true)][string]$OutputDirectory,
  # Python 3.14 or later: staging Tesseract reads zstd package archives.
  [Parameter(Mandatory = $true)][string]$Python
)

$ErrorActionPreference = "Stop"
$popplerVersion = "26.07.0-0"
$popplerUrl = "https://github.com/oschwartz10612/poppler-windows/releases/download/v$popplerVersion/Release-$popplerVersion.zip"
$popplerSha256 = "A711B0563B06EDC488583D28198B6734C5A494AFBBD1B9D87D3D2866062FB7E2"
$downloadDirectory = Join-Path $env:RUNNER_TEMP "sonara-native-tools"
$popplerZip = Join-Path $downloadDirectory "poppler.zip"
$popplerExtract = Join-Path $downloadDirectory "poppler"
$binDirectory = Join-Path $OutputDirectory "bin"
$shareDirectory = Join-Path $OutputDirectory "share"
$tessdataDirectory = Join-Path $OutputDirectory "tessdata"
$licenseDirectory = Join-Path $OutputDirectory "licenses"

New-Item -ItemType Directory -Force -Path $downloadDirectory, $OutputDirectory, $binDirectory, $shareDirectory, $tessdataDirectory, $licenseDirectory | Out-Null

Invoke-WebRequest -Uri $popplerUrl -OutFile $popplerZip
if ((Get-FileHash $popplerZip -Algorithm SHA256).Hash -ne $popplerSha256) { throw "Poppler archive SHA-256 mismatch." }
Expand-Archive -Path $popplerZip -DestinationPath $popplerExtract -Force
$popplerLibrary = Get-ChildItem $popplerExtract -Directory -Recurse | Where-Object { $_.Name -eq "Library" } | Select-Object -First 1
if (-not $popplerLibrary) { throw "Poppler archive did not contain its Library directory." }
$popplerBin = Join-Path $popplerLibrary.FullName "bin"
foreach ($name in @("pdftotext.exe", "pdftoppm.exe")) {
  $source = Join-Path $popplerBin $name
  if (-not (Test-Path $source)) { throw "Poppler archive is missing $name." }
  Copy-Item $source $binDirectory
}
Copy-Item (Join-Path $popplerBin "*.dll") $binDirectory -Force
$popplerData = Join-Path $popplerLibrary.FullName "share\poppler"
if (Test-Path $popplerData) { Copy-Item $popplerData $shareDirectory -Recurse -Force }
$popplerLicenses = Get-ChildItem $popplerExtract -File -Recurse | Where-Object { $_.Name -match "^(COPYING|LICENSE)(\..*)?$" }
foreach ($license in $popplerLicenses) {
  $destination = "poppler-$($license.Directory.Name)-$($license.Name)"
  Copy-Item $license.FullName (Join-Path $licenseDirectory $destination)
}

# Tesseract, its DLLs and English data come from the MSYS2 packages pinned in
# windows-tesseract.lock.json (each SHA-256 checked). Neither upstream nor
# UB-Mannheim publishes a Windows installer at the 5.5.4 security floor.
& $Python (Join-Path $PSScriptRoot "windows_tesseract_lock.py") --stage $OutputDirectory
if ($LASTEXITCODE -ne 0) { throw "Staging Tesseract failed with exit code $LASTEXITCODE." }
