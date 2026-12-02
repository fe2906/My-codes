@echo off
REM Sobe a API de conciliacao com os dados sinteticos e abre o front no navegador.
REM Primeira vez: pip install -r requirements.txt
REM Para parar: Ctrl+C nesta janela.
pushd "%~dp0"
set PYTHONPATH=%~dp0src;%PYTHONPATH%

python -c "import fastapi, uvicorn, yaml" 2>nul
if errorlevel 1 (
    echo [ERRO] dependencias ausentes. Rode: pip install -r requirements.txt
    popd
    pause
    exit /b 1
)

if not exist data\sistema_interno.db python scripts\seed_banco.py

python -m recon servir --abrir %*
if errorlevel 1 (
    echo.
    echo [ERRO] o servidor encerrou com erro - veja logs\recon.log
    echo Se a porta 8780 estiver em uso, rode: executar.bat --porta 8790
    popd
    pause
    exit /b 1
)
popd
