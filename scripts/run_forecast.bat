@echo off
REM CryptoForecast Wrapper - log nhe, tu dong xoa log cu
chcp 65001 >nul 2>&1
cd /d "E:\crypto"

set LOG_DIR=E:\crypto\outputs\logs
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" 2>nul

echo [%DATE% %TIME%] CRYPTO START>> "%LOG_DIR%\task_scheduler_run.log"
"E:\crypto\.venv\Scripts\python.exe" -X utf8 "E:\crypto\crypto_forecast_full.py" >> "%LOG_DIR%\crypto_output.log" 2>&1
echo [%DATE% %TIME%] CRYPTO END exit=%ERRORLEVEL%>> "%LOG_DIR%\task_scheduler_run.log"

REM Tu dong xoa log cu neu qua 5MB
for %%F in ("%LOG_DIR%\crypto_output.log") do if %%~zF GTR 5000000 del "%%F"
for %%F in ("%LOG_DIR%\task_scheduler_run.log") do if %%~zF GTR 1000000 del "%%F"