@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 (
  py -3.12 -c "import sys; assert sys.version_info[:2] == (3,12)" >nul 2>&1
  if not errorlevel 1 (
    py -3.12 install_v7_local.py
    goto finish
  )
)
where python >nul 2>&1
if errorlevel 1 goto missing
python -c "import sys; assert sys.version_info[:2] == (3,12)" >nul 2>&1
if errorlevel 1 goto missing
python install_v7_local.py
goto finish
:missing
echo Python 3.12 is required. Install it with: py install 3.12
echo Existing Python runtimes should not be removed.
pause
exit /b 1
:finish
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
