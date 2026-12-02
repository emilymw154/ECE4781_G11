@echo off
rem Run once (double-click): puts two shortcuts on your desktop
rem   "BioZ measurement GUI"  - live data from the device
rem   "BioZ data app GUI"     - open and process recordings
rem The old "NeckBioZ GUI" shortcut, if there is one, is renamed to
rem "BioZ measurement GUI" (same target), so nothing is left pointing nowhere.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d=[Environment]::GetFolderPath('Desktop'); $sh=New-Object -ComObject WScript.Shell;" ^
  "$old=Join-Path $d 'NeckBioZ GUI.lnk'; if (Test-Path $old) { Remove-Item $old; Write-Host 'Removed old shortcut: NeckBioZ GUI' };" ^
  "foreach ($p in @(@('BioZ measurement GUI','Open BioZ measurement GUI.bat','Live NeckBioZ measurements: connect, record, view'),@('BioZ data app GUI','Open BioZ data app GUI.bat','Open and process NeckBioZ recordings'))) {" ^
  "  $s=$sh.CreateShortcut((Join-Path $d ($p[0]+'.lnk'))); $s.TargetPath=(Join-Path '%~dp0' $p[1]); $s.WorkingDirectory='%~dp0';" ^
  "  $s.WindowStyle=7; $s.Description=$p[2]; $s.Save(); Write-Host ('Shortcut created: ' + $p[0]) }"
pause
