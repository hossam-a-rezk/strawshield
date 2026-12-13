@echo off
REM ======================================================================
REM  StrawShield - start the system
REM
REM  start_system.bat          start (or restart) the robot on the Pi and open the dashboard
REM  start_system.bat stop     stop the robot service
REM  start_system.bat logs     watch the robot's live log
REM  start_system.bat sim      run everything on this PC with simulated hardware
REM
REM  Add "usb" to go over the USB-C cable, or "wifi" for the network:
REM     start_system.bat usb       start_system.bat logs usb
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

if /i "%CMD%"=="sim" goto sim
if /i "%CONNECTION%"=="usb" set "PI_HOST=%USB_HOST%"
set TARGET=%PI_USER%@%PI_HOST%

where ssh >nul 2>nul || ( echo [X] OpenSSH client not found. Install it from Windows Optional features. & pause & exit /b 1 )
if /i "%CONNECTION%"=="usb" (
  call :checkusb || ( pause & exit /b 1 )
)
if /i "%CMD%"=="stop" goto stop
if /i "%CMD%"=="logs" goto logs

REM ---------------------------------------------------------------- robot
echo Starting StrawShield on %TARGET%  [%CONNECTION%] ...
ssh -t %TARGET% "sudo systemctl restart strawshield && sleep 3 && systemctl is-active strawshield"
if errorlevel 1 (
  echo.
  echo [X] The robot did not start. Has the code been uploaded? Run upload_to_board.bat first.
  echo     To try the dashboard without the robot:  start_system.bat sim
  pause & exit /b 1
)
echo Waiting for the robot to answer...
powershell -NoProfile -Command "$u='http://%PI_HOST%:%PI_PORT%/api/health'; for($i=0;$i -lt 30;$i++){ try{ Invoke-RestMethod $u -TimeoutSec 2 | Out-Null; exit 0 } catch { Start-Sleep 1 } }; exit 1"
if errorlevel 1 echo [!] The dashboard is not answering yet. The AI model can take up to a minute to load.
start "" "http://%PI_HOST%:%PI_PORT%"
echo Dashboard opened: http://%PI_HOST%:%PI_PORT%
goto end

:stop
ssh -t %TARGET% "sudo systemctl stop strawshield && echo StrawShield stopped."
goto end

:logs
ssh -t %TARGET% "journalctl -u strawshield -f -n 100"
goto end

REM ---------------------------------------------------------------- simulation on this PC
:sim
where python >nul 2>nul || ( echo [X] Python 3.10+ is needed for the simulation. Get it from python.org & pause & exit /b 1 )
cd /d "%~dp0pi"
if not exist .venv\Scripts\python.exe (
  echo Setting up the simulation environment, first run only...
  python -m venv .venv || ( pause & exit /b 1 )
  .venv\Scripts\python -m pip install --quiet --upgrade pip
  .venv\Scripts\python -m pip install --quiet -r requirements-sim.txt || ( pause & exit /b 1 )
)
echo Starting the simulated robot. Close this window or press Ctrl+C to stop.
start "" "http://localhost:%PI_PORT%"
.venv\Scripts\python run.py --sim --port %PI_PORT%
goto end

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

:end
endlocal
