@echo off
REM ======================================================================
REM  StrawShield - upload the code to the Raspberry Pi 5
REM
REM  upload_to_board.bat              copy code + model, install on first run, restart
REM  upload_to_board.bat full         also re-run the full installer (apt + pip)
REM  upload_to_board.bat enable-usb   upload, then turn on the USB cable link (Pi reboots)
REM
REM  Add "usb" to go over the USB-C cable, or "wifi" for the network:
REM     upload_to_board.bat usb       upload_to_board.bat full usb
REM
REM  Settings (user name, address, default connection) are in board.cfg
REM ======================================================================
setlocal EnableExtensions
cd /d "%~dp0"

set PI_USER=pi
set PI_HOST=raspberrypi.local
set PI_PORT=8000
set CONNECTION=wifi
set USB_HOST=10.12.194.1
if exist board.cfg for /f "usebackq eol=# tokens=1,* delims==" %%a in ("board.cfg") do set "%%a=%%b"

set "CMD="
:args
if "%~1"=="" goto argsdone
if /i "%~1"=="usb"  ( set "CONNECTION=usb" & shift & goto args )
if /i "%~1"=="wifi" ( set "CONNECTION=wifi" & shift & goto args )
if not defined CMD set "CMD=%~1"
shift
goto args
:argsdone

set FULL=0
set ENABLEUSB=0
if /i "%CMD%"=="full" set FULL=1
if /i "%CMD%"=="enable-usb" set ENABLEUSB=1
if "%ENABLEUSB%"=="1" if /i "%CONNECTION%"=="usb" (
  echo [X] enable-usb has to run over Wi-Fi, because the USB link isn't on yet.
  echo     Run:  upload_to_board.bat enable-usb wifi
  pause & exit /b 1
)
if /i "%CONNECTION%"=="usb" set "PI_HOST=%USB_HOST%"
set TARGET=%PI_USER%@%PI_HOST%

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
echo  StrawShield upload to %TARGET%  [%CONNECTION%]
echo  -----------------------------------------------
echo  You may be asked for the Pi password (and the sudo password on first install).
echo.

if /i "%CONNECTION%"=="usb" (
  call :checkusb || ( pause & exit /b 1 )
)

echo [1/3] Packing code, dashboard and AI model...
set PKG=%TEMP%\strawshield_upload.tgz
if exist "%PKG%" del /q "%PKG%"
tar -czf "%PKG%" --exclude=.venv --exclude=__pycache__ --exclude=*.pyc --exclude=constraints.txt pi web
if errorlevel 1 ( echo [X] Packing failed. & pause & exit /b 1 )

echo [2/3] Copying to the Pi...
scp "%PKG%" %TARGET%:/tmp/strawshield_upload.tgz
if errorlevel 1 (
  echo [X] Could not reach %TARGET%.
  echo     Check the Pi is powered and connected, and that board.cfg is right.
  pause & exit /b 1
)

echo [3/3] Installing and restarting on the Pi...
ssh -t %TARGET% "mkdir -p ~/strawshield && tar -xzf /tmp/strawshield_upload.tgz -C ~/strawshield && rm /tmp/strawshield_upload.tgz && sed -i 's/\r$//' ~/strawshield/pi/*.sh && if [ %FULL% = 1 ] || [ ! -x ~/strawshield/pi/.venv/bin/python ] || [ ! -f /etc/systemd/system/strawshield.service ]; then bash ~/strawshield/pi/install.sh; fi && sudo systemctl restart strawshield && sleep 2 && systemctl is-active strawshield"
if errorlevel 1 (
  echo.
  echo [!] Something went wrong on the Pi. See the messages above,
  echo     or run:  ssh %TARGET% journalctl -u strawshield -n 50
  pause & exit /b 1
)
del /q "%PKG%" >nul 2>nul

if "%ENABLEUSB%"=="1" (
  echo.
  echo Turning on the USB cable link. The Pi will reboot...
  ssh -t %TARGET% "bash ~/strawshield/pi/usb_link.sh on"
  echo.
  echo  When the Pi is back up, plug the PC into the Pi 5's USB-C port,
  echo  wait about a minute, then run:  start_system.bat usb
  echo  To make USB the default, set CONNECTION=usb in board.cfg
  echo.
  pause
  exit /b 0
)

echo.
echo  Done. The robot is running.
echo  Dashboard: http://%PI_HOST%:%PI_PORT%
echo  Start or restart any time with start_system.bat
echo.
pause
exit /b 0

REM ---------------------------------------------------------------- helpers
:checkusb
ping -n 2 -w 1500 %PI_HOST% | find "TTL=" >nul && exit /b 0
echo [X] No Pi answered on the USB cable at %PI_HOST%.
echo     - Plug into the Pi 5's USB-C port with a data cable (charge-only cables won't work).
echo     - Turn the USB link on once, over Wi-Fi:  upload_to_board.bat enable-usb wifi
echo     - Wait about a minute after plugging in.
echo     - Device Manager shows an unknown device? Install rpi-usb-gadget-driver-setup.exe
echo       from https://github.com/raspberrypi/rpi-usb-gadget/releases
echo     - Internet Connection Sharing on for the Pi adapter? Then set USB_HOST=your-pi-name.local in board.cfg
exit /b 1
