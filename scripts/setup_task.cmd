@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "TARGET=%~dp0daily_schedule.cmd"
set "TASK_NAME=XHS_Daily_Report_1010"

echo ============================================================
echo   Register Windows Scheduled Task: %TASK_NAME% (Daily 10:10)
echo ============================================================
echo Target: %TARGET%
echo.

schtasks /create /tn "%TASK_NAME%" /tr "\"%TARGET%\"" /sc DAILY /st 10:10 /f
if errorlevel 1 (
  echo.
  echo [FAILED] Run this script as Administrator if Access is denied.
  pause
  exit /b 1
)

echo.
echo [OK] Scheduled task created. Current task status:
schtasks /query /tn "%TASK_NAME%" /v /fo LIST
echo.
echo To remove later:
echo   schtasks /delete /tn "%TASK_NAME%" /f
pause
