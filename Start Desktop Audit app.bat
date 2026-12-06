@echo off
rem Double-click to open the Desktop Audit app in your browser. No programming needed.
rem Keep this window open while you use the app; close it to stop the app.
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
  echo The Python environment .venv was not found next to this file. Ask whoever installed the tool.
  pause
  exit /b 1
)
if not exist "inputs\Tinlam Tranche Release.xlsx" (
  echo The tranche sheet "inputs\Tinlam Tranche Release.xlsx" was not found. Put the tranche .xlsx there and try again.
  pause
  exit /b 1
)
echo Starting the Desktop Audit app - your browser will open at http://127.0.0.1:8765/
".venv\Scripts\python.exe" -m da.app
pause
