@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
REM Режим "по максимуму": каждая редкая монета добавляется до лимита на человека.
REM Запускайте этот файл вместо RUN-SNIPER.bat, если нужен именно такой режим.
if not exist ".venv\Scripts\python.exe" goto :not_installed
if not exist ".venv\.installed" goto :not_installed
call ".venv\Scripts\activate.bat"
echo ================================================
echo   KAZCOINS SNIPER - режим MAX (до лимита)
echo ================================================
echo.
echo Каждая редкая монета будет добавлена по максимуму,
echo но не больше лимита на человека (сервер его режет).
echo.
python sniper.py --qty max --top 5 %*
echo.
echo Скрипт завершён. Окно можно закрыть.
pause
exit /b 0
:not_installed
echo [ОШИБКА] Установка не выполнена.
echo.
echo   Сначала запустите один раз:  SETUP.bat
echo.
pause
exit /b 1
