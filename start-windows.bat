@echo off
setlocal
cd /d "%~dp0"
title Brochures

echo ============================================
echo  Brochures - starting
echo ============================================
echo.

rem --- Find Python: standard install folder first, then py, then PATH ---
set "PYEXE="
set "PYARGS="
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PYEXE (
  where py >nul 2>nul && set "PYEXE=py" && set "PYARGS=-3"
)
if not defined PYEXE (
  where python >nul 2>nul && set "PYEXE=python"
)
if not defined PYEXE (
  echo Python was not found on this computer.
  echo.
  echo Please install Python 3.12 from:
  echo   https://www.python.org/downloads/
  echo During installation, tick "Add python.exe to PATH".
  echo Then double-click this file again.
  echo.
  pause
  exit /b 1
)

rem --- Python must be 3.11 or newer (3.12 recommended) ---
"%PYEXE%" %PYARGS% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if errorlevel 1 (
  echo The Python found on this computer is too old.
  echo Brochures needs Python 3.11 or newer ^(3.12 recommended^).
  echo.
  echo Please install Python 3.12 from:
  echo   https://www.python.org/downloads/
  echo During installation, tick "Add python.exe to PATH".
  echo Then double-click this file again.
  echo.
  pause
  exit /b 1
)

rem --- First run: create the Python environment and install ---
if not exist "backend\.venv\Scripts\python.exe" (
  echo First run: setting up. This can take a few minutes...
  "%PYEXE%" %PYARGS% -m venv backend\.venv
  if errorlevel 1 goto :failed
  backend\.venv\Scripts\python.exe -m pip install --upgrade pip
  if errorlevel 1 goto :failed
  backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
  if errorlevel 1 goto :failed
  rem Optional extras (watermark AI helpers) are best-effort: never fatal,
  rem and no AI model is downloaded during first run.
  if exist "backend\requirements-optional.txt" (
    backend\.venv\Scripts\python.exe -m pip install -r backend\requirements-optional.txt
    if errorlevel 1 echo NOTE: optional extras did not install. The app still works; some photo-cleaning features may be off.
  )
  backend\.venv\Scripts\python.exe -m playwright install chromium
  if errorlevel 1 echo WARNING: browser download failed. Link reading and PDF export may not work. See docs\TROUBLESHOOTING.md
)

rem --- Photo-cleaning packages check (runs every start; cheap) ---
rem If the environment drifted (e.g. OpenCV removed or upgraded badly),
rem repair it now instead of letting photo cleaning fail silently later.
backend\.venv\Scripts\python.exe -c "import cv2, numpy" >nul 2>nul
if errorlevel 1 (
  echo Photo-cleaning packages need repair. Installing them now...
  backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
  backend\.venv\Scripts\python.exe -c "import cv2, numpy" >nul 2>nul
  if errorlevel 1 (
    echo WARNING: photo-cleaning packages could not be installed.
    echo The app will still open, but logo cleaning will be off.
    echo Check your internet connection, then run this file again.
    echo Help: docs\TROUBLESHOOTING.md
  )
)
rem Optional AI runtime: best-effort, only attempted when missing.
backend\.venv\Scripts\python.exe -c "import onnxruntime" >nul 2>nul
if errorlevel 1 (
  if exist "backend\requirements-optional.txt" (
    backend\.venv\Scripts\python.exe -m pip install -r backend\requirements-optional.txt >nul 2>nul
  )
)

rem --- Screens: never run a stale frontend\dist -----------------------
rem packaging\frontend_dist_stamp.py compares dist\version.txt
rem (version + source hash) and source timestamps:
rem   0 = fresh (Node not needed), 3 = legacy dist with no stamp but
rem   no source newer than it, 2 = stale/missing (rebuild required).
set "DIST_STATE=2"
set "DIST_REASON=the ready-made screens folder (frontend\dist) is missing"
if not exist "packaging\frontend_dist_stamp.py" goto :dist_checker_missing
backend\.venv\Scripts\python.exe packaging\frontend_dist_stamp.py check --root "%CD%" > "%TEMP%\brochures-dist-check.txt" 2>nul
set "DIST_STATE=%ERRORLEVEL%"
if exist "%TEMP%\brochures-dist-check.txt" set /p DIST_REASON=<"%TEMP%\brochures-dist-check.txt"
goto :dist_decide
:dist_checker_missing
if exist "frontend\dist\index.html" set "DIST_STATE=3"
if exist "frontend\dist\index.html" set "DIST_REASON=the screens checker (packaging\frontend_dist_stamp.py) is missing, so the screens could not be verified"
:dist_decide
if "%DIST_STATE%"=="0" goto :dist_fresh
where npm >nul 2>nul
if not errorlevel 1 goto :dist_rebuild
if "%DIST_STATE%"=="3" goto :dist_legacy_warn
echo Cannot start: %DIST_REASON%,
echo and Node.js is not installed to rebuild the screens.
echo Starting anyway would show old screens, so nothing was started.
echo.
echo Either use the full Brochures package (which includes fresh
echo frontend\dist), or install Node 20 or newer from
echo https://nodejs.org/ and double-click this file again.
echo.
pause
exit /b 1
:dist_legacy_warn
echo WARNING: %DIST_REASON%.
echo Node.js is not installed, so the screens cannot be rebuilt or
echo fully verified. Starting with the screens as they are. Install
echo Node 20 or newer from https://nodejs.org/ to rebuild them.
goto :dist_done
:dist_rebuild
echo Screens need rebuilding: %DIST_REASON%.
echo Building the screens now. This can take a few minutes...
pushd frontend
call npm install
if errorlevel 1 (
  popd
  goto :failed
)
call npm run build
if errorlevel 1 (
  popd
  goto :failed
)
popd
if exist "packaging\frontend_dist_stamp.py" backend\.venv\Scripts\python.exe packaging\frontend_dist_stamp.py write --root "%CD%" >nul
echo Screens rebuilt.
goto :dist_done
:dist_fresh
echo Screens check: %DIST_REASON%.
:dist_done

rem --- Core packages check (marker file: only re-checked in full when ---
rem --- backend\requirements.txt changes since the last good check)    ---
if not exist "data" mkdir data
backend\.venv\Scripts\python.exe -c "import hashlib,pathlib,sys; h=hashlib.sha256(pathlib.Path('backend/requirements.txt').read_bytes()).hexdigest(); m=pathlib.Path('data/.core-imports-ok'); sys.exit(0 if m.exists() and m.read_text().strip()==h else 1)" >nul 2>nul
if errorlevel 1 (
  backend\.venv\Scripts\python.exe -c "import fastapi, uvicorn, sqlalchemy, PIL, segno, jwt, argon2" >nul 2>nul
  if errorlevel 1 (
    echo Core packages need repair. Installing them now...
    backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
    backend\.venv\Scripts\python.exe -c "import fastapi, uvicorn, sqlalchemy, PIL, segno, jwt, argon2" >nul 2>nul
    if errorlevel 1 (
      echo WARNING: core packages could not be installed.
      echo Check your internet connection, then run this file again.
      echo Help: docs\TROUBLESHOOTING.md
      pause
      exit /b 1
    )
  )
  backend\.venv\Scripts\python.exe -c "import hashlib,pathlib; pathlib.Path('data/.core-imports-ok').write_text(hashlib.sha256(pathlib.Path('backend/requirements.txt').read_bytes()).hexdigest())" >nul 2>nul
)

set "BROCHURE_DATA_DIR=%CD%\data"
set "BROCHURE_TEMPLATES_DIR=%CD%\templates"
set "BROCHURE_FRONTEND_DIST=%CD%\frontend\dist"
if not exist "data" mkdir data

rem --- Find this PC's Wi-Fi address so the phone app can connect ---
set "LANIP="
for /f "tokens=2 delims=:" %%A in ('ipconfig ^| findstr /c:"IPv4 Address"') do (
  for /f "tokens=* delims= " %%B in ("%%A") do if not defined LANIP set "LANIP=%%B"
)

echo.
echo ============================================
echo  Brochures is starting
echo ============================================
echo.
echo On this PC, your browser will open:
echo   http://localhost:8000
echo.
if defined LANIP (
  echo On your phone app, type this address:
  echo   %LANIP%:8000
) else (
  echo On your phone app, type this PC's Wi-Fi address followed by :8000
  echo ^(run ipconfig in a command window to see the IPv4 Address^).
)
echo.
echo If Windows Firewall asks, click "Allow access" so the phone
echo can reach this PC. The phone and PC must be on the same Wi-Fi.
echo.
echo Keep this window open while you use the software.
echo To stop: press Ctrl+C in this window, or double-click stop-windows.bat
echo.
start "" cmd /c "timeout /t 3 >nul & start http://localhost:8000"
rem Record our process id for stop-windows.bat (best effort; the stop
rem file also verifies the process command line before stopping it).
if exist "data\brochure.pid" del "data\brochure.pid" >nul 2>nul
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep 6; $c=Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; if($c){$c.OwningProcess | Out-File -Encoding ascii 'data\brochure.pid'}"
backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
set "EXITCODE=%ERRORLEVEL%"
if exist "data\brochure.pid" del "data\brochure.pid" >nul 2>nul
if not "%EXITCODE%"=="0" (
  echo.
  echo Brochures stopped with an error ^(code %EXITCODE%^).
  echo Please read the message above. Common causes:
  echo  - Port 8000 is already in use: close the other copy, or run
  echo    stop-windows.bat first, then try again.
  echo  - A setup step did not finish: see docs\TROUBLESHOOTING.md
  echo.
  pause
  exit /b %EXITCODE%
)
echo.
echo Brochures has stopped.
pause
exit /b 0

:failed
echo.
echo Setup did not finish. Please read the message above.
echo Help: docs\TROUBLESHOOTING.md
echo.
pause
exit /b 1
