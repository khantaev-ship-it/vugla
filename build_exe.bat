@echo off
cd /d "%~dp0"
python -m PyInstaller --noconfirm --clean --onefile --windowed --name vugla --icon "%~dp0vugla.ico" --add-data "%~dp0vugla_logo.png;." "%~dp0widget.py"
echo.
if exist "%~dp0dist\vugla.exe" (
    echo Build succeeded: "%~dp0dist\vugla.exe"
) else (
    echo Build failed!
)
pause
