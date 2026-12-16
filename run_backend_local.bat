@echo off
cd /d "%~dp0"
set ENV_FILE=.env_local
echo ==========================================
echo   FYORGYN HUB BACKEND - LOCAL (:8000)
echo ==========================================
echo Liberando processos antigos na porta 8000...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8000 " ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a >nul 2>&1
)
echo Iniciando Uvicorn com --reload conectado ao banco local (5433)...
C:\Python314\python.exe -m uvicorn main:app --port 8000 --reload
pause
