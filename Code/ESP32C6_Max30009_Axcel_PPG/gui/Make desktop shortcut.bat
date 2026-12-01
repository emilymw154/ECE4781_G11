@echo off
rem Run once: puts a "NeckBioZ GUI" shortcut on your desktop that opens the GUI.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d=[Environment]::GetFolderPath('Desktop');" ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'NeckBioZ GUI.lnk'));" ^
  "$s.TargetPath='%~dp0Open NeckBioZ GUI.bat';" ^
  "$s.WorkingDirectory='%~dp0';" ^
  "$s.WindowStyle=7;" ^
  "$s.Description='Open the NeckBioZ neck bioimpedance GUI';" ^
  "$s.Save(); Write-Host ('Shortcut created: ' + (Join-Path $d 'NeckBioZ GUI.lnk'))"
pause
