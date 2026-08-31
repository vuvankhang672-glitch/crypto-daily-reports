@echo off
REM ============================================================
REM  BACKUP DỮ LIỆU SỐNG (data/) — chạy định kỳ để tránh mất dữ liệu
REM  Cách dùng: double-click hoặc chạy từ Task Scheduler
REM  Kết quả: e:\crypto\data\backup_YYYYMMDD_HHMMSS\
REM ============================================================
chcp 65001 >nul 2>&1
cd /d "E:\crypto"

set STAMP=%DATE:~-4%%DATE:~4,2%%DATE:~7,2%_%TIME:~0,2%%TIME:~3,2%%TIME:~6,2%
set STAMP=%STAMP: =0%
set BK=E:\crypto\data\backup_%STAMP%
mkdir "%BK%" 2>nul

echo [%DATE% %TIME%] BACKUP START >> "E:\crypto\outputs\logs\backup_data.log"

REM Các file quan trọng — backup nguyên vẹn
copy /Y "E:\crypto\data\history_all.csv"        "%BK%\" >nul 2>&1
copy /Y "E:\crypto\data\forecast_all.csv"       "%BK%\" >nul 2>&1
copy /Y "E:\crypto\data\forecast_detail_all.csv" "%BK%\" >nul 2>&1
copy /Y "E:\crypto\config\model_weights.json"   "%BK%\" >nul 2>&1

REM Giữ 10 bản backup gần nhất, xóa bản cũ hơn
for /f "skip=10 delims=" %%d in ('dir /b /ad /o-d "E:\crypto\data\backup_*" 2^>nul') do (
    rmdir /s /q "E:\crypto\data\%%d"
)

echo [%DATE% %TIME%] BACKUP DONE -> %BK% >> "E:\crypto\outputs\logs\backup_data.log"
echo Backup hoàn tất: %BK%
