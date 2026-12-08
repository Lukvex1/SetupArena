@echo off
cd /d "%~dp0"
where python >nul 2>nul || (echo Bitte Python 3.11 oder neuer installieren und zu PATH hinzufuegen. & pause & exit /b 1)
if not exist .venv\Scripts\python.exe python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (pause & exit /b 1)
where ffmpeg >nul 2>nul || echo HINWEIS: FFmpeg fehlt. Bilder gehen, Videos erst nach FFmpeg-Installation.
start "" http://127.0.0.1:8000
.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
pause
