@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title Stop Brochure Generator

echo Stopping Brochure Generator...

rem --- Safety: only stop a process that is verifiably THIS app. -------
rem A process is ours only if its command line / executable path shows
rem uvicorn serving app.main:app from this folder's backend venv.
rem Anything else listening on port 8000 is left alone and reported.
set "FOUND="
set "FOREIGN="

rem 1) PID recorded by start-windows.bat (data\brochure.pid)
if exist "data\brochure.pid" (
  set /p PIDFILE_PID=<"data\brochure.pid"
  if defined PIDFILE_PID call :try_stop !PIDFILE_PID!
  if defined FOUND del "data\brochure.pid" >nul 2>nul
)

rem 2) Fallback: whoever listens on port 8000, identity-checked the same way
if not defined FOUND (
  for /f "tokens=5" %%P in ('netstat -ano ^| findstr /c:":8000" ^| findstr /c:"LISTENING"') do (
    call :try_stop %%P
  )
)

if defined FOUND (
  echo Brochure Generator has stopped.
) else if defined FOREIGN (
  echo Something else is using port 8000 ^(process !FOREIGN!^), but it is
  echo not Brochure Generator, so it was NOT stopped.
  echo If Brochure Generator is running from another folder, stop it
  echo from that folder's stop-windows.bat, or press Ctrl+C in its window.
) else (
  echo Brochure Generator does not seem to be running.
  echo ^(Nothing of ours is listening on port 8000.^)
)
echo.
pause
exit /b 0

rem --- :try_stop PID -- kill only if the process is verifiably ours ---
:try_stop
set "CMDLINE="
for /f "usebackq delims=" %%C in (`powershell -NoProfile -Command "$p=Get-CimInstance Win32_Process -Filter 'ProcessId=%~1'; if($p){$p.ExecutablePath+' '+$p.CommandLine}"`) do set "CMDLINE=%%C"
if not defined CMDLINE goto :eof
echo "!CMDLINE!" | findstr /i /c:"uvicorn" >nul || goto :foreign
echo "!CMDLINE!" | findstr /i /c:"app.main:app" >nul || goto :foreign
echo "!CMDLINE!" | findstr /i /c:"%CD%" >nul && goto :ours
echo "!CMDLINE!" | findstr /i /c:"backend\.venv\Scripts\python" >nul && goto :ours
goto :foreign
:ours
echo Found Brochure Generator ^(process %~1^). Stopping...
taskkill /PID %~1 /F >nul 2>nul
set "FOUND=1"
goto :eof
:foreign
set "FOREIGN=%~1"
goto :eof
