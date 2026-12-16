@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 (
  py -3.12 -c "import sys; assert sys.version_info[:2] == (3,12)" >nul 2>&1
  if not errorlevel 1 (
    py -3.12 install_v7_local.py --start
    goto finish
  )
)
where python >nul 2>&1
if errorlevel 1 goto missing
python -c "import sys; assert sys.version_info[:2] == (3,12)" >nul 2>&1
if errorlevel 1 goto missing
python install_v7_local.py --start
goto finish
:missing
echo Python 3.12 is required. Install it from python.org and try again.
pause
exit /b 1
:finish
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" pause
exit /b %RESULT%
