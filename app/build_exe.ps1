$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$StudioHome = Split-Path -Parent $PSScriptRoot

python -B make_icon.py
if ($LASTEXITCODE -ne 0) { throw "Failed to generate cutpilot.ico" }

$IconPath = Join-Path $PSScriptRoot "cutpilot.ico"
python -m PyInstaller --noconfirm --clean --onefile --windowed --name CutPilot --icon $IconPath --distpath dist --workpath build --specpath build app.py
if ($LASTEXITCODE -ne 0) { throw "Failed to build CutPilot.exe" }

$ExePath = Join-Path $PSScriptRoot "dist\CutPilot.exe"
if (-not (Test-Path $ExePath)) { throw "Expected executable was not created: $ExePath" }
Write-Host "Build OK: $ExePath"

# Create / update Desktop shortcut
$Desktop = [Environment]::GetFolderPath("Desktop")
$LnkPath = Join-Path $Desktop "CutPilot.lnk"
$Wsh = New-Object -ComObject WScript.Shell
$Shortcut = $Wsh.CreateShortcut($LnkPath)
$Shortcut.TargetPath = $ExePath
$Shortcut.WorkingDirectory = $StudioHome
$Shortcut.IconLocation = (Join-Path $PSScriptRoot "cutpilot.ico")
$Shortcut.Description = "CutPilot — Lightweight AI-assisted 2D & gameplay NLE"
$Shortcut.Save()
Write-Host "Shortcut OK: $LnkPath"
