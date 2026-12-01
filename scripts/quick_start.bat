@echo off
:: Quick start: launch Ars Memoriae backend (if not already up) and open the browser.
set "ROOT=%~dp0.."
netstat -ano | findstr ":8000.*LISTENING" >nul
if errorlevel 1 (
    where ollama >nul 2>&1
    if not errorlevel 1 (
        netstat -ano | findstr ":11434.*LISTENING" >nul
        if errorlevel 1 start /min "Ollama" ollama serve
    )
    start "Ars Memoriae server" /min /d "%ROOT%\backend" "%ROOT%\backend\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app
    timeout /t 4 /nobreak >nul
)
start "" http://localhost:8000
