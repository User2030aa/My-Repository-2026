@echo off
setlocal
cd /d "%~dp0"
if not exist v7_local.py (
  echo Runtime file missing.
  pause
  exit /b 1
)
where py >nul 2>&1
if not errorlevel 1 (
  py -3.12 -c "import sys; assert sys.version_info[:2] == (3,12)" >nul 2>&1
  if not errorlevel 1 (
    py -3.12 -B v7_local.py --self-test
    if errorlevel 1 goto finish
    py -3.12 -B v7_local.py --port 18765 --local-claude --resume-local "%LOCALAPPDATA%\AskClaude8\synthetic-staging"
    goto finish
  )
)
where python >nul 2>&1
if errorlevel 1 goto missing
python -c "import sys; assert sys.version_info[:2] == (3,12)" >nul 2>&1
if errorlevel 1 goto missing
python -B v7_local.py --self-test
if errorlevel 1 goto finish
python -B v7_local.py --port 18765 --local-claude --resume-local "%LOCALAPPDATA%\AskClaude8\synthetic-staging"
goto finish
:missing
echo Python 3.12 is required. Install it with: py install 3.12
pause
exit /b 1
:finish
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" pause
exit /b %RESULT%
