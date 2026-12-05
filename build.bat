@echo off
rem Build FX_HUB.exe -> ..\App  (see tools\build.py)
"%~dp0.venv\Scripts\python.exe" "%~dp0tools\build.py" %*
if errorlevel 1 pause
