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

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $stage='build\GROW_ERP_Windows_EXE'; if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }; New-Item -ItemType Directory -Force -Path $stage | Out-Null; Copy-Item -Path 'dist\GROW_ERP\*' -Destination $stage -Recurse -Force; foreach ($file in @('START_WINDOWS.cmd','업데이트_확인.ps1','GROW_ERP_강제업데이트.cmd','GitHub_업데이트.bat','GROW_ERP_시작.vbs','README_통합관리.md')) { if (Test-Path $file) { Copy-Item -Path $file -Destination $stage -Force } }; foreach ($zip in @('GROW_ERP_Windows.zip','GROW_ERP_Windows_EXE.zip')) { if (Test-Path $zip) { Remove-Item $zip -Force } }; Compress-Archive -Path $stage -DestinationPath 'GROW_ERP_Windows.zip' -Force; Compress-Archive -Path $stage -DestinationPath 'GROW_ERP_Windows_EXE.zip' -Force"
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
