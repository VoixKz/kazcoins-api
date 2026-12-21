@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
REM Запуск с фильтром по названию монеты (ищет, даже если она не новинка).
REM Использование из cmd:
REM     run-watch.bat FIFA
REM     run-watch.bat Olympic --qty max
REM или отредактируйте WATCH ниже и просто запускайте этот файл.
if not exist ".venv\Scripts\python.exe" goto :not_installed
if not exist ".venv\.installed" goto :not_installed
call ".venv\Scripts\activate.bat"
if "%~1"=="" (
    set "WATCH=FIFA"
) else (
    set "WATCH=%*"
)
echo Ждём монету: !WATCH!
python sniper.py --no-rare-only --top 5 --watch !WATCH!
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
