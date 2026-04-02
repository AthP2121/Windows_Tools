@echo off
setlocal
cd /d "%~dp0"
title Building Universal Media Converter...

echo ================================================
echo   Universal Media Converter  ^|  Build to EXE
echo ================================================
echo.

echo [1/3] Installing PyInstaller...
pip install pyinstaller --quiet
if %errorlevel% neq 0 (
    echo   FAILED to install PyInstaller.
    goto :error
)
echo   Done.
echo.

echo [2/3] Building executable (this may take a minute)...
python -m PyInstaller ^
  --onefile ^
  --windowed ^
  --name "UniversalMediaConverter" ^
  --collect-all sv_ttk ^
  --collect-all tkinterdnd2 ^
  --collect-all pillow_heif ^
  --hidden-import PIL._tkinter_finder ^
  converter.py

if %errorlevel% neq 0 (
    echo.
    echo   Build FAILED. See errors above.
    goto :error
)
echo.

echo [3/3] Cleaning up build artifacts...
if exist build     rmdir /s /q build
if exist "UniversalMediaConverter.spec" del /q "UniversalMediaConverter.spec"
echo   Done.
echo.

echo ================================================
echo   SUCCESS!
echo   dist\UniversalMediaConverter.exe is ready.
echo ================================================
echo.
echo NOTE: The EXE bundles Python and all pip
echo       dependencies. ffmpeg is a system tool
echo       and must still be installed separately
echo       (the app will prompt on first run).
echo.
pause
exit /b 0

:error
echo.
pause
exit /b 1
