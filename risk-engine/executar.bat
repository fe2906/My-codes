@echo off
REM risk-engine: roda o pipeline completo e abre o relatorio.
REM   dados sinteticos -> nucleo R -> espelho Python -> cauda -> limites -> resgates -> paridade -> relatorio
REM Requisitos: Python 3.11+ com pandas, numpy, scipy, plotly e pyyaml (pip install -r requirements.txt).
REM             R 4.x opcional (so base R, nenhum pacote). Sem R, roda o lado Python e pula a paridade.
REM Variaveis opcionais: PYTHON (interpretador), RSCRIPT (caminho do Rscript.exe), NAO_ABRIR=1 (nao abre o HTML).
REM Opcoes repassadas: --sem-r  --refazer-dados
setlocal
chcp 65001 >nul
pushd "%~dp0"

set "PY="
if defined PYTHON (
    "%PYTHON%" -c "import pandas, numpy, scipy, plotly, yaml" >nul 2>&1 && set PY="%PYTHON%"
)
if not defined PY (
    python -c "import pandas, numpy, scipy, plotly, yaml" >nul 2>&1 && set PY=python
)
if not defined PY (
    py -3 -c "import pandas, numpy, scipy, plotly, yaml" >nul 2>&1 && set PY=py -3
)
if not defined PY (
    echo [ERRO] nenhum Python com pandas, numpy, scipy, plotly e pyyaml.
    echo        Rode: pip install -r requirements.txt   ou defina PYTHON=caminho\python.exe
    popd
    if not defined NAO_ABRIR pause
    exit /b 1
)

set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
%PY% -m risk_engine --config config\config.yaml tudo %*
set "ERR=%errorlevel%"
if "%ERR%"=="3" echo [ERRO] a paridade R x Python falhou - veja outputs\paridade.csv
if not "%ERR%"=="0" (
    echo [ERRO] a execucao falhou - veja outputs\execucao.log
    popd
    if not defined NAO_ABRIR pause
    exit /b %ERR%
)
if not defined NAO_ABRIR if exist outputs\relatorio.html start "" outputs\relatorio.html
popd
exit /b 0
