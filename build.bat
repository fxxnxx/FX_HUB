@echo off
rem Build FLEETHUB.exe -> ..\App  (see tools\build.py)
"%~dp0.venv\Scripts\python.exe" "%~dp0tools\build.py" %*
if errorlevel 1 pause
