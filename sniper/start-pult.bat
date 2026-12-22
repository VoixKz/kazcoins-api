@echo off
rem Пульт kazcoins sniper для Windows. Первый запуск сам ставит всё нужное.
chcp 65001 >nul
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto :libs

set "PY="
call :try py -3.14
call :try py -3.13
call :try py -3.12
call :try py -3.11
call :try python
if not defined PY goto :nopython
echo Первый запуск, готовлю программу. Обычно это пара минут.
%PY% -m venv .venv
if errorlevel 1 goto :novenv

:libs
if exist ".venv\.pult-installed" goto :run
echo Устанавливаю библиотеки...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt "nicegui>=4.2,<5"
if errorlevel 1 goto :nolibs
type nul > ".venv\.pult-installed"

:run
echo Открываю пульт в браузере. Это окно не закрывайте, пока он работает.
".venv\Scripts\python.exe" pult.py --web %*
if errorlevel 1 goto :crashed
exit /b 0

:try
if defined PY exit /b 0
%* -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 exit /b 0
set "PY=%*"
exit /b 0

:nopython
echo.
echo Нужен Python 3.11 или новее. Сейчас откроется страница загрузки.
echo При установке поставьте галочку "Add python.exe to PATH", потом запустите этот файл снова.
start "" "https://www.python.org/downloads/"
goto :end
:novenv
echo.
echo Не получилось создать папку .venv.
goto :end
:nolibs
echo.
echo Библиотеки не установились. Проверьте интернет и запустите этот файл снова.
goto :end
:crashed
echo.
echo Пульт закрылся с ошибкой. Сделайте снимок этого окна и отправьте автору программы.
:end
echo.
pause
exit /b 1
