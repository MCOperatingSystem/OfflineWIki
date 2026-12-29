# Builds out\offline-wiki-VERSION-windows-setup.exe (GitHub Actions, windows-latest), or
# out\offline-wiki-VERSION-windows-arm64-setup.exe on a PC with an ARM processor (windows-11-arm):
# PyInstaller makes the program, Inno Setup its installer.
param([string]$Version = "0.0.0")
$ErrorActionPreference = "Stop"
$arm = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -eq "Arm64"
Set-Location (Resolve-Path "$PSScriptRoot\..\..")
python -m pip install --disable-pip-version-check pyinstaller pillow PyQt6 PyQt6-WebEngine zstandard $(if (-not $arm) { "libzim" })
if ($LASTEXITCODE -ne 0) { throw "pip failed" }
Set-Content -Path VERSION -Value $Version -NoNewline

python -m PyInstaller --noconfirm --clean --distpath dist --workpath build-win packaging\windows\app.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
if ($arm) {
  # libzim isn't made for ARM: the Intel/AMD one with its own Python, which Windows on ARM runs too
  $x64 = "dist\Offline Wikipedia\_internal\x64"
  Invoke-WebRequest "https://www.python.org/ftp/python/3.13.9/python-3.13.9-embed-amd64.zip" -OutFile python-x64.zip
  Expand-Archive python-x64.zip $x64
  python -m pip install --disable-pip-version-check --only-binary=:all: --platform win_amd64 --python-version 3.13 --target $x64 libzim
  if ($LASTEXITCODE -ne 0) { throw "pip failed" }
  Copy-Item packaging\windows\fulltext.py $x64
}
if ($env:MCOS_SIGN) { & $env:MCOS_SIGN "dist\Offline Wikipedia" }
$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { choco install innosetup -y --no-progress }
$for = if ($arm) { "/DArm64" } else { "/DX64" }
$sign = if ($env:MCOS_ISCC) { @("/DSign", $env:MCOS_ISCC) } else { @() }
& $iscc @sign "/DAppVersion=$Version" $for packaging\windows\app.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Get-ChildItem out
