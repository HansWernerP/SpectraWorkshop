@echo off
rem Starts SpectraWorkshop without a console window.
rem Uses the virtual environment of the project (.venv) if there is one,
rem otherwise pythonw.exe from the PATH. No installation of the package is needed.
cd /d "%~dp0"

set "PYW=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw.exe"
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"

start "" "%PYW%" -m spectra_workshop %*
