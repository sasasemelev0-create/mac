@echo off
cd /d "%~dp0"
set "BUILD=1.0"

echo ============================================
echo   Build the standalone folder
echo   build script %BUILD%
echo ============================================
echo.
echo   Run this ONCE on a Windows machine. The result in dist\
echo   ReviewsAnalyzer\ is what you hand to the customer.
echo.

if /i "%~1"=="fast" set "PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/"

set "PY="
call :probe py -3
if not defined PY call :probe python
if defined PY goto check_venv
goto no_python

:probe
set "CAND=%~1"
if not "%~2"=="" set "CAND=%~1 %~2"
%CAND% -c "import sys" >nul 2>nul
if errorlevel 1 exit /b
set "PY=%CAND%"
exit /b

:check_venv
set "VPY=.venv\Scripts\python.exe"
if not exist "%VPY%" goto no_venv

echo [1/4] Checking the build tools ...
"%VPY%" -c "import PyInstaller" >nul 2>nul
if errorlevel 1 (
  echo       installing pyinstaller ...
  "%VPY%" -m pip install --disable-pip-version-check -q pyinstaller
  if errorlevel 1 goto pip_failed
)
"%VPY%" -c "import PyInstaller; print('      pyinstaller', PyInstaller.__version__)"

echo.
echo [2/4] Checking the runtime dependencies ...
"%VPY%" -c "import app.main" >nul 2>nul
if errorlevel 1 (
  echo       installing requirements ...
  "%VPY%" -m pip install --disable-pip-version-check -q -r requirements.txt
  if errorlevel 1 goto pip_failed
  "%VPY%" -m pip install --disable-pip-version-check -q -r requirements-parser.txt
  if errorlevel 1 goto pip_failed
)
echo       dependencies are in place

echo.
echo [3/4] Building ...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
"%VPY%" -m PyInstaller app.spec --noconfirm --clean
if errorlevel 1 goto build_failed

if not exist "dist\ReviewsAnalyzer\ReviewsAnalyzer.exe" goto build_failed

echo.
echo [4/4] Preparing the customer folder ...
if not exist "dist\ReviewsAnalyzer\data" mkdir "dist\ReviewsAnalyzer\data"
if not exist "dist\ReviewsAnalyzer\.env" (
  if exist ".env.example" copy /y ".env.example" "dist\ReviewsAnalyzer\.env" >nul
)
if exist "dist\ReviewsAnalyzer\browsers" rmdir /s /q "dist\ReviewsAnalyzer\browsers"

echo.
echo   ============================================
echo    Done.
echo   ============================================
echo.
echo    Folder : dist\ReviewsAnalyzer\
echo    Start  : ReviewsAnalyzer.exe
echo.
echo    Ship the WHOLE folder, zipped - not just the .exe.
echo    The first launch offers to download Chromium (about 130 MB).
echo    To skip that download for the customer, see README, section
echo    "Shipping an exe".
goto end

:no_python
echo ERROR: Python 3.10+ is required to BUILD the exe.
echo        The customer does not need it - only this machine does.
echo        https://www.python.org/downloads/
goto end

:no_venv
echo ERROR: .venv not found. Run start.bat once to create it, then retry.
goto end

:pip_failed
echo.
echo ERROR: installing the build tools failed.
echo        Try:  build_exe.bat fast
goto end

:build_failed
echo.
echo ERROR: the build failed. Scroll up for the PyInstaller message.
echo.
echo   Missing module in the output? Add it to hiddenimports in app.spec.
goto end

:end
echo.
pause
