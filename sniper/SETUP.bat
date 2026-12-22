@echo off
rem Установка kazcoins sniper на Windows. Нужна один раз, потом программу открывает START.bat.
chcp 65001 >nul
cd /d "%~dp0"
echo Готовлю kazcoins sniper. Обычно это пара минут, окно не закрывайте.
echo.

rem Папка .venv от старой версии или с другого компьютера не подойдёт, её создаём заново.
if not exist ".venv" goto :find
".venv\Scripts\python.exe" -c "import sys; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 15))" >nul 2>&1
if not errorlevel 1 goto :libs
rmdir /s /q ".venv"

:find
set "PY="
call :try py -3.14
call :try py -3.13
call :try py -3.12
call :try py -3.11
call :try py -3.15
call :try python
if not defined PY goto :nopython
%PY% -m venv .venv
if errorlevel 1 goto :novenv

:libs
if exist ".venv\.ready" del ".venv\.ready"
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt -r requirements-pult.txt
if errorlevel 1 goto :nolibs
".venv\Scripts\python.exe" -c "import nicegui, playwright, webview"
if errorlevel 1 goto :nolibs
type nul > ".venv\.ready"
echo Готово. Теперь открывайте программу файлом START.bat
echo.
pause
exit /b 0

:try
if defined PY exit /b 0
%* -c "import sys; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 15))" >nul 2>&1
if errorlevel 1 exit /b 0
set "PY=%*"
exit /b 0

:nopython
echo Нужен Python версии от 3.11 до 3.15. Сейчас откроется страница загрузки.
echo При установке поставьте галочку "Add python.exe to PATH", потом запустите этот файл снова.
start "" "https://www.python.org/downloads/"
goto :end
:novenv
echo Не получилось создать папку .venv. Переместите папку программы на рабочий стол и попробуйте снова.
goto :end
:nolibs
echo.
echo Библиотеки не установились. Проверьте интернет и запустите этот файл снова.
:end
echo.
pause
exit /b 1
