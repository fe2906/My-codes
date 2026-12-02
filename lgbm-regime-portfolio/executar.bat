@echo off
REM Roda a estratégia com config\config.yaml e abre o relatório.
REM Primeira vez: pip install -e .   (ou pip install -r requirements.txt)
REM Teste rápido (20 rebalanceamentos, sem Optuna): executar.bat --ultimos 20 --sem-otimizacao
pushd "%~dp0"
if not exist data\exemplo\precos_sinteticos.csv python scripts\gerar_dados_sinteticos.py
set PYTHONPATH=%~dp0src;%PYTHONPATH%
python -m lgbm_regime --config config\config.yaml %*
if errorlevel 1 (
    echo.
    echo [ERRO] a execucao falhou - veja outputs\execucao.log
    popd
    pause
    exit /b 1
)
if exist outputs\relatorio.html start "" outputs\relatorio.html
popd
