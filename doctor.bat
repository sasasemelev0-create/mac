@echo off
cd /d "%~dp0"

echo ============================================
echo   Diagnostics
echo ============================================
echo.

echo [code page]
chcp
echo.

echo [python candidates]
where python
where py
where python3
echo.

echo [python --version]
python --version
py -3 --version
echo.

echo [launcher file]
findstr /C:"launcher build" start.bat
findstr /C:"chcp" start.bat
echo   (no chcp line above means the file is correct)
echo.

echo [bootstrap diagnostics]
python bootstrap.py --diagnose
if errorlevel 1 py -3 bootstrap.py --diagnose
echo.
pause
