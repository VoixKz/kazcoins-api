@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
REM Запуск с фильтром по названию монеты (ищет даже если не "редкая").
REM Использование:  drag-and-drop не нужен, запускайте из cmd:
REM     run-watch.bat FIFA
REM или отредактируйте WATCH ниже и просто запускайте этот файл.
if "%~1"=="" (
    set "WATCH=FIFA"
) else (
    set "WATCH=%*"
)
echo Ждём монету: !WATCH!
python sniper.py --watch !WATCH! --no-rare-only --top 5 %*
