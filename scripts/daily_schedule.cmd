@echo off
chcp 65001 >nul
cd /d "%~dp0\.."

if not exist logs mkdir logs
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMM"') do set "YM=%%i"
set "LOGFILE=logs\%YM%.log"

echo [%date% %time%] Starting XHS Daily Report Pipeline >> "%LOGFILE%"
python run_pipeline.py >> "%LOGFILE%" 2>&1
set "RC=%ERRORLEVEL%"

if "%RC%"=="2" (
  echo [%date% %time%] [NEED_HUMAN] Login session expired or verification required. >> "%LOGFILE%"
) else if not "%RC%"=="0" (
  echo [%date% %time%] [ERROR] Pipeline exited with code %RC%. >> "%LOGFILE%"
) else (
  echo [%date% %time%] [OK] Daily report pipeline completed successfully. >> "%LOGFILE%"
)
exit /b %RC%
