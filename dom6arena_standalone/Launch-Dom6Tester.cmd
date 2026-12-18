@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if defined DOM6_DESKTOP_PYTHON (
  "%DOM6_DESKTOP_PYTHON%" -c "import sys;sys.exit(sys.version_info < (3,10))" >nul 2>&1
  if not errorlevel 1 goto custom
)
py -3 -c "import sys;sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 goto launcher
python -c "import sys;sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 goto standard
echo Dom6Tester requires Python 3.10 or newer. Set DOM6_DESKTOP_PYTHON to python.exe.
popd
pause
exit /b 1

:custom
"%DOM6_DESKTOP_PYTHON%" -B -m dom6arena.desktop_web %*
goto finish
:launcher
py -3 -B -m dom6arena.desktop_web %*
goto finish
:standard
python -B -m dom6arena.desktop_web %*
:finish
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
