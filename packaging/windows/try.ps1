# Installs the built installer, opens the app like a person would, and removes it again.
$ErrorActionPreference = "Stop"
# a real window: the tests before this run without one
$env:QT_QPA_PLATFORM = $env:QTWEBENGINE_CHROMIUM_FLAGS = $null
$setup = Get-ChildItem out\*-setup.exe | Select-Object -First 1
$p = Start-Process $setup.FullName "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=$env:RUNNER_TEMP\setup.log" -PassThru -Wait
if ($p.ExitCode -ne 0) { Get-Content "$env:RUNNER_TEMP\setup.log"; throw "the installer failed: $($p.ExitCode)" }
$app = "$env:LOCALAPPDATA\Programs\Offline Wikipedia"
if (-not (Test-Path "$app\Offline Wikipedia.exe")) { $app = "$env:ProgramFiles\Offline Wikipedia" }
$x64 = "$app\_internal\x64"
if (Test-Path $x64) {
  # searching inside articles, with the Intel/AMD Python that comes along
  $said = & "$x64\python.exe" "$x64\fulltext.py" "$PWD\tests\data\tiny.zim" 5 minecraft
  "Found inside articles: $said"
  if ($said -notmatch '"') { throw "searching inside articles doesn't work" }
}
$p = Start-Process "$app\Offline Wikipedia.exe" -ArgumentList "`"$PWD\tests\data\tiny.zim`"" -PassThru
$title = ""
for ($i = 0; $i -lt 60 -and -not $title; $i++) { Start-Sleep 1; $p.Refresh(); $title = $p.MainWindowTitle }
Start-Sleep 8
$p.Refresh()
# a look at it, in the log of pull requests (base64 of a .jpg)
if ($env:GITHUB_EVENT_NAME -eq "pull_request") {
  Add-Type -AssemblyName System.Windows.Forms, System.Drawing
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  [System.Drawing.Graphics]::FromImage($bmp).CopyFromScreen(0, 0, 0, 0, $bmp.Size)
  $bmp.Save("$env:RUNNER_TEMP\look.jpg", [System.Drawing.Imaging.ImageFormat]::Jpeg)
  "PICTURE " + [Convert]::ToBase64String([IO.File]::ReadAllBytes("$env:RUNNER_TEMP\look.jpg"))
}
if ($p.HasExited) { throw "the app closed by itself: $($p.ExitCode)" }
Write-Host "Window: $($p.MainWindowTitle)"
if ($p.MainWindowTitle -notlike "*Wikipedia*") { throw "the app's window didn't open" }
taskkill /F /T /PID $p.Id
Start-Sleep 2
$p = Start-Process "$app\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES" -PassThru -Wait
if ($p.ExitCode -ne 0) { throw "removing it failed" }
Write-Host "Installed, opened and removed."
exit 0
