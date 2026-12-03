param(
  [Parameter(Mandatory = $true)][string]$Installer
)

$ErrorActionPreference = "Stop"
$installDirectory = Join-Path $env:RUNNER_TEMP "Sonara-clean-install"
$userDataDirectory = Join-Path $env:LOCALAPPDATA "com.sonara.reader"
$sentinel = Join-Path $userDataDirectory "uninstall-preservation-check.txt"
New-Item -ItemType Directory -Force -Path $userDataDirectory | Out-Null
Set-Content -Path $sentinel -Value "Keep this user data during uninstall."

# Without signing secrets the release is published unsigned on purpose
# (SONARA_WINDOWS_UNSIGNED=1); every other check still runs.
$unsigned = $env:SONARA_WINDOWS_UNSIGNED -eq "1"
function Assert-Signed([string]$Path, [string]$What) {
  if ($unsigned) { return }
  $status = (Get-AuthenticodeSignature $Path).Status
  if ($status -ne "Valid") { throw "$What is not validly signed: $status." }
}

$installerPath = (Resolve-Path $Installer).Path
Assert-Signed $installerPath "The Windows installer"
$install = Start-Process -FilePath $installerPath -ArgumentList "/S /D=$installDirectory" -Wait -PassThru
if ($install.ExitCode -ne 0) { throw "Windows installer returned $($install.ExitCode)." }

$app = Get-ChildItem $installDirectory -Filter "sonara-desktop.exe" -File -Recurse | Select-Object -First 1
$runtime = Get-ChildItem $installDirectory -Filter "sonara-runtime.exe" -File -Recurse | Select-Object -First 1
$tools = Get-ChildItem $installDirectory -Directory -Recurse | Where-Object { $_.Name -eq "tools" -and (Test-Path (Join-Path $_.FullName "bin\tesseract.exe")) } | Select-Object -First 1
if (-not $app -or -not $runtime -or -not $tools) { throw "The installed application is missing its executable, runtime, or PDF/OCR tools." }
Assert-Signed $app.FullName "The installed Sonara executable"
Assert-Signed $runtime.FullName "The bundled Python runtime"
foreach ($name in @("pdftotext.exe", "pdftoppm.exe", "tesseract.exe")) {
  Assert-Signed (Join-Path $tools.FullName "bin\$name") "The bundled native tool $name"
}

# Sonara is a GUI-subsystem app with no console of its own, so a failed
# check (a setup error or panic message) is only visible if its output is
# captured here.
$smokeOut = Join-Path $env:RUNNER_TEMP "sonara-smoke-stdout.txt"
$smokeErr = Join-Path $env:RUNNER_TEMP "sonara-smoke-stderr.txt"
$smoke = Start-Process -FilePath $app.FullName -ArgumentList "--sonara-smoke-check" -Wait -PassThru -RedirectStandardOutput $smokeOut -RedirectStandardError $smokeErr
if ($smoke.ExitCode -ne 0) {
  foreach ($log in @($smokeOut, $smokeErr)) {
    if ((Test-Path $log) -and (Get-Item $log).Length -gt 0) {
      Write-Output "--- $(Split-Path $log -Leaf) ---"
      Get-Content $log | Write-Output
    }
  }
  $code = "0x{0:X8}" -f [BitConverter]::ToUInt32([BitConverter]::GetBytes([int32]$smoke.ExitCode), 0)
  throw "Installed app resource smoke check failed with exit code $($smoke.ExitCode) ($code)."
}
$env:PATH = "$($tools.FullName)\bin;$env:PATH"
$env:TESSDATA_PREFIX = Join-Path $tools.FullName "tessdata"
$env:POPPLER_DATADIR = Join-Path $tools.FullName "share\poppler"
& (Join-Path $tools.FullName "bin\pdftotext.exe") -v
if ($LASTEXITCODE -ne 0) { throw "Installed Poppler pdftotext failed with exit code $LASTEXITCODE." }
& (Join-Path $tools.FullName "bin\pdftoppm.exe") -v
if ($LASTEXITCODE -ne 0) { throw "Installed Poppler pdftoppm failed with exit code $LASTEXITCODE." }
$languages = & (Join-Path $tools.FullName "bin\tesseract.exe") --list-langs
if ($LASTEXITCODE -ne 0 -or $languages -notcontains "eng") { throw "Installed Tesseract or English model failed its startup check." }

$uninstaller = Get-ChildItem $installDirectory -Filter "uninstall.exe" -File -Recurse | Select-Object -First 1
if (-not $uninstaller) { throw "Installed NSIS uninstaller was not found." }
$remove = Start-Process -FilePath $uninstaller.FullName -ArgumentList "/S" -Wait -PassThru
if ($remove.ExitCode -ne 0) { throw "Windows uninstaller returned $($remove.ExitCode)." }
if (-not (Test-Path $sentinel)) { throw "Uninstall unexpectedly removed Sonara user data." }
$signing = if ($unsigned) { "unsigned build, signatures not checked" } else { "code signatures" }
Write-Output "Windows clean install, resource discovery, PDF/OCR, uninstall-data checks passed ($signing)."
