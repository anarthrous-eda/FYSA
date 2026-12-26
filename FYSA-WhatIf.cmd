@echo off
setlocal
rem Open an unsaved multi-drop example from this checkout.
set "PYTHONW=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PYTHONW%" set "PYTHONW=%~dp0..\..\FYSA\.venv\Scripts\pythonw.exe"
if not exist "%PYTHONW%" (
    echo Run uv sync in this checkout to prepare FYSA's Python environment.
    pause
    exit /b 1
)
start "" /D "%~dp0." "%PYTHONW%" "%~dp0FYSA.py" gui --whatif multidrop
