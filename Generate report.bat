@echo off
rem Double-click to (re)generate Desktop Audit reports. No programming needed.
rem Files and answers in client_data\ are picked up automatically on every run.
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
  echo The Python environment .venv was not found next to this file. Ask whoever installed the tool.
  pause
  exit /b 1
)
set "XLSX=inputs\Tinlam Tranche Release.xlsx"
if not exist "%XLSX%" (
  echo The tranche sheet "%XLSX%" was not found. Put the tranche .xlsx there and try again.
  pause
  exit /b 1
)
echo.
echo Which sites? Type the numbers separated by spaces (e.g. 36565 43986),
echo or type ALL for every row of the tranche sheet, then press Enter.
set /p IDS="Sites: "
if "%IDS%"=="" (
  echo Nothing typed - nothing to do.
  pause
  exit /b 0
)
if /i "%IDS%"=="ALL" (
  ".venv\Scripts\python.exe" -m da.cli generate --xlsx "%XLSX%" --all --jobs 4
) else (
  ".venv\Scripts\python.exe" -m da.cli generate --xlsx "%XLSX%" --ids %IDS%
)
echo.
echo Done. Reports are in the "output" folder; what is still missing for each site, and where to put it,
echo is in client_data\TI-OPP-xxxxx\TI-OPP-xxxxx_fill_in.xlsx (sheet "Start here").
echo If a report is open in Word, close Word and run this again.
start "" "output"
start "" "client_data"
pause
