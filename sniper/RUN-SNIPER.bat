@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ================================================
echo   KAZCOINS SNIPER
echo ================================================
echo.

REM ---------- Проверка установки ----------
if not exist ".venv\Scripts\python.exe" goto :not_installed
if not exist ".venv\.installed" goto :not_installed

call ".venv\Scripts\activate.bat"

echo В браузере, который откроется:
echo   1) Войдите через ЭЦП (если ещё не вошли)
echo   2) Скрипт ждёт открытия магазина
echo   3) Как найдёт монету - положит её в корзину
echo   4) Оплата вручную, ~15 минут
echo.

REM ---------- Аргументы ----------
set "ARGS=%*"
if "!ARGS!"=="" (
    echo Режим по умолчанию: топ-5 новых редких, по 1 шт, ОДИН филиал.
echo Если нужен любой филиал для каждой:  RUN-SNIPER.bat --branch-mode any
    echo Чтобы ждать конкретную монету - запускайте из командной строки:
    echo     run-watch.bat FIFA
    echo.
    set "ARGS=--rare-only --qty 1 --top 5 --branch-mode one"
)

python sniper.py !ARGS!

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
