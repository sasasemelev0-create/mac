@echo off
cd /d "%~dp0"
set "BUILD=2.0"

echo ============================================
echo   Yandex reviews analyzer
echo   launcher build %BUILD%
echo ============================================
echo.

if /i "%~1"=="fast" goto mirrors
if /i "%~1"=="mirror" goto mirrors
goto find_python

:mirrors
set "PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/"
set "PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright"
echo   Fast mode: public mirrors for pip and Chromium.
echo.

:find_python
set "PY="
call :probe py -3
if not defined PY call :probe python
if not defined PY call :probe python3
if defined PY goto run_bootstrap
goto no_python

:run_bootstrap
echo   interpreter: %PY%
%PY% -c "import sys; print('   version:', sys.version.split()[0]); print('   path   :', sys.executable)"
echo.
%PY% bootstrap.py
if errorlevel 2 goto bad_python
if errorlevel 1 goto failed
goto end

:probe
set "CAND=%~1"
if not "%~2"=="" set "CAND=%~1 %~2"
%CAND% -c "import sys" >nul 2>nul
if errorlevel 1 exit /b
set "PY=%CAND%"
exit /b

:no_python
echo ERROR: no working Python was found.
echo.
echo   1. Install Python 3.10 or newer from https://www.python.org/downloads/
echo   2. During setup tick "Add python.exe to PATH".
echo   3. Close this window and run start.bat again.
echo.
echo   If Python is installed, run doctor.bat and send us its output.
goto end

:bad_python
echo.
echo The installed Python is too old. Install 3.10 or newer.
goto end

:failed
echo.
echo Setup did not finish. Scroll up for the exact reason.
echo.
echo   Slow download?  start.bat fast
echo   Diagnostics  :  doctor.bat
echo   Manual run   :  python bootstrap.py
goto end

:end
echo.
pause
