$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$WshShell   = New-Object -ComObject WScript.Shell
$Desktop    = [Environment]::GetFolderPath("Desktop")
$LinkPath   = Join-Path $Desktop "Compensator Design.lnk"

$Shortcut = $WshShell.CreateShortcut($LinkPath)
$Shortcut.TargetPath       = Join-Path $ProjectDir "run_app.vbs"
$Shortcut.WorkingDirectory = $ProjectDir
$Shortcut.IconLocation     = Join-Path $ProjectDir "icon.ico"
$Shortcut.Description      = "Compensator Design"
$Shortcut.Save()

Write-Host "Desktop shortcut created: $LinkPath"
