@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ================================================
echo   KAZCOINS SNIPER - УСТАНОВКА (запускается 1 раз)
echo ================================================
echo.

REM ---------- 1. Проверка Python ----------
set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY (
    where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo [ОШИБКА] Python не найден.
    echo.
    echo   1. Скачайте: https://www.python.org/downloads/windows/
    echo   2. При установке ОБЯЗАТЕЛЬНО галочка "Add python.exe to PATH"
    echo   3. Запустите этот файл заново
    echo.
    pause
    exit /b 1
)
for /f "tokens=*" %%v in ('%PY% --version 2^>^&1') do echo Python: %%v

REM ---------- 2. Виртуальное окружение ----------
if exist ".venv" (
    echo [1/4] Виртуальное окружение .venv уже есть.
) else (
    echo [1/4] Создаю .venv...
    %PY% -m venv .venv
    if errorlevel 1 (
        echo [ОШИБКА] Не удалось создать .venv
        pause
        exit /b 1
    )
)

call ".venv\Scripts\activate.bat"

REM ---------- 3. Зависимости ----------
echo [2/4] Обновляю pip...
python -m pip install --upgrade pip >nul
echo [3/4] Устанавливаю зависимости...
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ОШИБКА] pip install не удался. Проверьте интернет.
    pause
    exit /b 1
)

echo [4/4] Скачиваю Chromium для Playwright...
python -m playwright install chromium
if errorlevel 1 (
    echo [ОШИБКА] Не удалось скачать Chromium
    pause
    exit /b 1
)

REM ---------- Проверка ----------
type nul > ".venv\.installed"

echo.
echo ================================================
echo   ГОТОВО. Установка завершена.
echo.
echo   Теперь запускайте:  RUN-SNIPER.bat
echo   Повторно этот файл запускать не нужно.
echo ================================================
pause
