@echo off
REM ======================================================================
REM  StrawShield - upload the code to the Raspberry Pi 5
REM
REM  upload_to_board.bat          copy code + model, install on first run, restart
REM  upload_to_board.bat full     also re-run the full installer (apt + pip)
REM
REM  Set the Pi's user name and address in board.cfg
REM ======================================================================
setlocal EnableExtensions
cd /d "%~dp0"

set PI_USER=pi
set PI_HOST=raspberrypi.local
set PI_PORT=8000
if exist board.cfg for /f "usebackq eol=# tokens=1,* delims==" %%a in ("board.cfg") do set "%%a=%%b"
set TARGET=%PI_USER%@%PI_HOST%
set FULL=0
if /i "%~1"=="full" set FULL=1

where ssh >nul 2>nul || (
  echo [X] The OpenSSH client was not found.
  echo     Install it: Settings ^> System ^> Optional features ^> OpenSSH Client
  pause & exit /b 1
)
where tar >nul 2>nul || (
  echo [X] tar.exe was not found. It ships with Windows 10 1803 and later.
  pause & exit /b 1
)

echo.
echo  StrawShield upload to %TARGET%
echo  -----------------------------------------------
echo  You may be asked for the Pi password (and the sudo password on first install).
echo.

echo [1/3] Packing code, dashboard and AI model...
set PKG=%TEMP%\strawshield_upload.tgz
if exist "%PKG%" del /q "%PKG%"
tar -czf "%PKG%" --exclude=.venv --exclude=__pycache__ --exclude=*.pyc --exclude=constraints.txt pi web
if errorlevel 1 ( echo [X] Packing failed. & pause & exit /b 1 )

echo [2/3] Copying to the Pi...
scp "%PKG%" %TARGET%:/tmp/strawshield_upload.tgz
if errorlevel 1 (
  echo [X] Could not reach %TARGET%.
  echo     Check the Pi is powered, on the same Wi-Fi, and that PI_HOST in board.cfg is right.
  pause & exit /b 1
)

echo [3/3] Installing and restarting on the Pi...
ssh -t %TARGET% "mkdir -p ~/strawshield && tar -xzf /tmp/strawshield_upload.tgz -C ~/strawshield && rm /tmp/strawshield_upload.tgz && sed -i 's/\r$//' ~/strawshield/pi/install.sh && if [ %FULL% = 1 ] || [ ! -x ~/strawshield/pi/.venv/bin/python ] || [ ! -f /etc/systemd/system/strawshield.service ]; then bash ~/strawshield/pi/install.sh; fi && sudo systemctl restart strawshield && sleep 2 && systemctl is-active strawshield"
if errorlevel 1 (
  echo.
  echo [!] Something went wrong on the Pi. See the messages above,
  echo     or run:  ssh %TARGET% journalctl -u strawshield -n 50
  pause & exit /b 1
)

del /q "%PKG%" >nul 2>nul
echo.
echo  Done. The robot is running.
echo  Dashboard: http://%PI_HOST%:%PI_PORT%
echo  Start or restart any time with start_system.bat
echo.
pause
