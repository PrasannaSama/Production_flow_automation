@echo off
cd /d "%~dp0"
echo Installing (one time, a few minutes)...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m playwright install chromium
echo.
echo Done. Now double-click Start.bat
pause
