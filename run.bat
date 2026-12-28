@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PYTHON_EXE=python"
if exist ".venv\Scripts\python.exe" set "PYTHON_EXE=.venv\Scripts\python.exe"
"%PYTHON_EXE%" main.py %*
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
