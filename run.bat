@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Criando ambiente virtual .venv...
    where py >nul 2>&1
    if %errorlevel%==0 (
        py -m venv .venv
    ) else (
        python -m venv .venv
    )
)

echo Instalando/verificando dependencias...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Falha ao instalar dependencias.
    pause
    exit /b 1
)

echo Iniciando engine em nova janela...
start "Maestro - Engine" ".venv\Scripts\python.exe" engine.py

echo Iniciando painel Streamlit...
".venv\Scripts\python.exe" -m streamlit run app.py %*
