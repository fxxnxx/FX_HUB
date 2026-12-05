@echo off
rem Publish the release to GitHub (run build.bat --release first). See tools\publish.py
"%~dp0.venv\Scripts\python.exe" "%~dp0tools\publish.py" %*
pause
