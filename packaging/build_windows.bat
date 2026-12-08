@echo off
rem Builds the Windows program: dist\SpectraWorkshop\SpectraWorkshop.exe
rem Needs the project's virtual environment (.venv) with the packages and PyInstaller:
rem     .venv\Scripts\pip install -e . pyinstaller
cd /d "%~dp0.."

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python.exe"

"%PY%" -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging\SpectraWorkshop.spec
if errorlevel 1 (
    echo.
    echo Build failed.
    pause
    exit /b 1
)
echo.
echo Done: dist\SpectraWorkshop\SpectraWorkshop.exe
echo Give the whole folder dist\SpectraWorkshop to other people (e.g. as a zip file).
