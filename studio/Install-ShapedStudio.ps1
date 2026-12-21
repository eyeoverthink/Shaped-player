# Installs Shaped Studio for this Windows user: a private Python environment, the app, a Start menu
# entry and a desktop shortcut. Run it again to update. Nothing is installed system-wide and nothing
# is downloaded except Shaped Studio's Python dependencies from PyPI (the matting model ships inside).
#
#   powershell -ExecutionPolicy Bypass -File Install-ShapedStudio.ps1 [-Wheel path\to\shaped_studio-*.whl]
param([string]$Wheel = "")
$ErrorActionPreference = 'Stop'

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
# Not in AppData: Windows redirects AppData for packaged apps, so an install started from one
# (Claude's desktop app, for instance) would land in that app's private copy, invisible elsewhere.
$app  = Join-Path $env:USERPROFILE 'ShapedStudio\app'
$venv = Join-Path $app 'venv'

# onnxruntime (the matting engine) publishes wheels for Python 3.10-3.14. A newer default Python
# (3.15) has none yet, so ask the launcher for the newest supported version first.
$Supported = @('3.14', '3.13', '3.12', '3.11', '3.10')

function Find-Python {
  if (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($ver in $Supported) {
      & py "-$ver" -c "pass" 2>$null
      if ($LASTEXITCODE -eq 0) { return @('py', "-$ver") }
    }
  }
  if (Get-Command python -ErrorAction SilentlyContinue) {
    $v = & python -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    if ($LASTEXITCODE -eq 0 -and $Supported -contains $v) { return @('python', '') }
  }
  throw "Python $($Supported[-1]) to $($Supported[0]) is needed (the matting engine has no build for newer Python yet). Install Python 3.14 from https://www.python.org/downloads/, then run this again."
}

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
  Write-Warning 'ffmpeg was not found. Install it with:  winget install Gyan.FFmpeg   then open a new window.'
}

$py = Find-Python
New-Item -ItemType Directory -Force -Path $app | Out-Null
$existing = Join-Path $venv 'Scripts\python.exe'
if (Test-Path $existing) {
  $have = & $existing -c "import sys; print('%d.%d' % sys.version_info[:2])"
  if ($Supported -notcontains $have) {
    Write-Host "Replacing the app's Python $have environment (unsupported) with a supported one."
    Remove-Item -Recurse -Force $venv
  }
}
if (-not (Test-Path (Join-Path $venv 'Scripts\python.exe'))) {
  Write-Host "Creating the app's Python environment in $venv"
  if ($py[1]) { & $py[0] $py[1] -m venv $venv } else { & $py[0] -m venv $venv }
}
$vpy = Join-Path $venv 'Scripts\python.exe'
& $vpy -m pip install --quiet --upgrade pip
$target = if ($Wheel) { (Resolve-Path $Wheel).Path } else { $here }
Write-Host "Installing Shaped Studio from $target"
& $vpy -m pip install --quiet --upgrade $target
if ($LASTEXITCODE -ne 0) { throw 'pip could not install Shaped Studio.' }
# pip skips a package whose version didn't change, so always refresh Shaped Studio itself.
& $vpy -m pip install --quiet --force-reinstall --no-deps $target
if ($LASTEXITCODE -ne 0) { throw 'pip could not refresh Shaped Studio.' }

# Shortcuts: Start menu and desktop, both run the studio and open it in the browser.
$exe = Join-Path $venv 'Scripts\shaped-studio.exe'
$icon = Join-Path $here 'shaped_studio\web\icon.ico'
$shell = New-Object -ComObject WScript.Shell
$targets = @(
  (Join-Path ([Environment]::GetFolderPath('Programs')) 'Shaped Studio.lnk'),
  (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Shaped Studio.lnk')
)
foreach ($lnk in $targets) {
  $s = $shell.CreateShortcut($lnk)
  $s.TargetPath = $exe
  $s.Arguments = 'serve --open'
  $s.WorkingDirectory = $app
  $s.WindowStyle = 7
  $s.Description = 'Make shaped avatars from your webcam, a video or a photo'
  if (Test-Path $icon) { $s.IconLocation = "$icon,0" }
  $s.Save()
}
& $exe --version
Write-Host ''
Write-Host 'Done. Open "Shaped Studio" from the Start menu or the desktop.'
Write-Host "Your avatars are kept in $env:USERPROFILE\ShapedStudio (set SHAPED_STUDIO_HOME to change it)."
