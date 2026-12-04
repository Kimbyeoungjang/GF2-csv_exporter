@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
if errorlevel 1 exit /b 1
REM Trusted Windows build driver: packaging/build_windows.py is invoked by the release workflow.
py -3.14 -I -X utf8 "%~dp0packaging\build_release.py" %*
set "BUILD_RESULT=%ERRORLEVEL%"
if "%BUILD_RESULT%"=="0" echo Build workflow complete.
if "%BUILD_RESULT%"=="2" echo Build ready; missing evidence listed above.
if not "%BUILD_RESULT%"=="0" if not "%BUILD_RESULT%"=="2" echo Build workflow failed. See the messages above.
if "%BUILD_RESULT%"=="0" exit /b 0
:check_pause
if "%~1"=="" goto :pause_result
if /i "%~1"=="--no-pause" exit /b %BUILD_RESULT%
shift
goto :check_pause
:pause_result
pause
exit /b %BUILD_RESULT%
