@echo off
REM ======================================================================
REM  StrawShield - start the system
REM
REM  start_system.bat          start (or restart) the robot on the Pi and open the dashboard
REM  start_system.bat stop     stop the robot service
REM  start_system.bat logs     watch the robot's live log
REM  start_system.bat sim      run everything on this PC with simulated hardware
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

if /i "%~1"=="sim"  goto sim
if /i "%~1"=="stop" goto stop
if /i "%~1"=="logs" goto logs

REM ---------------------------------------------------------------- robot
where ssh >nul 2>nul || ( echo [X] OpenSSH client not found. Install it from Windows Optional features. & pause & exit /b 1 )
echo Starting StrawShield on %TARGET% ...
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

:end
endlocal
