@echo off
rem Adapted from FYPA-Sandbox.cmd at FYPA commit 624cefa.
rem AGPL-3.0-or-later. See NOTICE.
setlocal
rem Launch this copy of FYSA with the bundled four-layer Sandbox.
set "PYTHONW=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PYTHONW%" set "PYTHONW=%~dp0..\FYSA\.venv\Scripts\pythonw.exe"
if not exist "%PYTHONW%" set "PYTHONW=%~dp0..\..\FYSA\.venv\Scripts\pythonw.exe"
set "SANDBOX=%~dp0ExampleDesigns\Sandbox\Sandbox.PrjPcb"

if not exist "%PYTHONW%" (
    echo Could not find FYSA's Python environment in this checkout or the main FYSA folder.
    goto failed
)
if not exist "%SANDBOX%" (
    echo Could not find "%SANDBOX%".
    goto failed
)

start "" /D "%~dp0." "%PYTHONW%" "%~dp0FYSA.py" gui "%SANDBOX%"
if not errorlevel 1 exit /b 0

:failed
pause
exit /b 1
