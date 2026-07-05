@echo off
setlocal
cd /d "%~dp0"

set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"

"%PYTHON_EXE%" -m PyInstaller --clean --noconfirm GROW_ERP.spec
if errorlevel 1 (
    echo.
    echo Build failed.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "if (Test-Path 'GROW_ERP_Windows.zip') { Remove-Item 'GROW_ERP_Windows.zip' -Force }; Compress-Archive -Path 'dist\GROW_ERP' -DestinationPath 'GROW_ERP_Windows.zip' -Force; if (Test-Path 'GROW_ERP_Windows_EXE.zip') { Remove-Item 'GROW_ERP_Windows_EXE.zip' -Force }; Compress-Archive -Path 'dist\GROW_ERP' -DestinationPath 'GROW_ERP_Windows_EXE.zip' -Force"
if errorlevel 1 (
    echo.
    echo Zip failed.
    pause
    exit /b 1
)

echo.
echo Build complete: dist\GROW_ERP\GROW_ERP.exe
echo Zip complete: GROW_ERP_Windows.zip
echo Release zip complete: GROW_ERP_Windows_EXE.zip
pause
