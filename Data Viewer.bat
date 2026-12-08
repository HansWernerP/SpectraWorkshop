@echo off
rem Starts the Data Viewer without a console window.
rem Uses the virtual environment of the project (.venv) if there is one,
rem otherwise pythonw.exe from the PATH.
cd /d "%~dp0"

set "PYW=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw.exe"

start "" "%PYW%" "%~dp0main.py" %*
