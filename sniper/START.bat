@echo off
rem Открывает kazcoins sniper отдельным окном. Чёрное окно сразу закроется само.
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\.ready" goto :nosetup
start "" ".venv\Scripts\pythonw.exe" pult.py
exit /b 0

:nosetup
echo Сначала запустите SETUP.bat, он поставит всё нужное. Это нужно один раз.
echo.
pause
exit /b 1
