@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-FormaCAD.ps1"
if errorlevel 1 pause
