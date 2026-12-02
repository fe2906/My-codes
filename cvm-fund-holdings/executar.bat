@echo off
setlocal
REM ============================================================================
REM  cvm-fund-holdings - um clique: roda o pipeline e abre o relatorio.
REM    executar.bat                 demonstracao OFFLINE com dados sinteticos (config\exemplo.yaml)
REM    executar.bat real            dados reais: CVM + Yahoo Finance (config\config.yaml)
REM    executar.bat real --top-n 20 --sem-backtest    (opcoes extras vao para a linha de comando)
REM  Primeira vez: pip install -r requirements.txt
REM  Variaveis opcionais: PYTHON (interpretador a usar), SEM_ABRIR=1 (nao abre o navegador nem pausa)
REM ============================================================================
pushd "%~dp0"
if not defined PYTHON set "PYTHON=python"
"%PYTHON%" -c "import pandas, scipy, yaml, pyarrow, requests" 1>nul 2>nul
if errorlevel 1 (
    echo [ERRO] "%PYTHON%" nao encontrado ou sem as dependencias. Rode: pip install -r requirements.txt
    goto :falha
)

set "CFG=config\exemplo.yaml"
set "SAIDA=saida\exemplo"
if /I "%~1"=="real" (
    set "CFG=config\config.yaml"
    set "SAIDA=saida"
    shift
)
set "ARGS="
:coleta
if "%~1"=="" goto :roda
set ARGS=%ARGS% %1
shift
goto :coleta

:roda
if /I "%CFG%"=="config\exemplo.yaml" if not exist "exemplos\cvm\registro_fundo_classe.zip" "%PYTHON%" scripts\gerar_exemplo_sintetico.py
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
"%PYTHON%" -m cvm_holdings --config %CFG% %ARGS%
if errorlevel 1 (
    echo.
    echo [ERRO] a execucao falhou - veja %SAIDA%\execucao.log
    goto :falha
)
if not defined SEM_ABRIR if exist "%SAIDA%\relatorio.html" start "" "%SAIDA%\relatorio.html"
popd
endlocal
exit /b 0

:falha
popd
if not defined SEM_ABRIR pause
endlocal
exit /b 1
