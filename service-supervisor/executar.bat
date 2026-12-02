@echo off
REM ============================================================
REM  Demonstracao em 1 clique: gera um estado SINTETICO, simula o PM2
REM  e os bots, roda o vigia de verdade e abre o painel no navegador.
REM  NAO usa o PM2 de verdade e NAO agenda nada no Windows.
REM  Porta padrao 8799 (outra:  executar.bat --porta 8800). Ctrl+C encerra.
REM  Uso real (com PM2): supervisor.bat e o README.
REM ============================================================
setlocal
pushd "%~dp0"
set "PY="
py -3 -c "import sys; raise SystemExit(sys.version_info < (3, 10))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; raise SystemExit(sys.version_info < (3, 10))" >nul 2>&1 && set "PY=python"
if not defined PY goto sem_python
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
%PY% exemplos\demo\demo.py %*
if errorlevel 1 goto falhou
popd
exit /b 0

:sem_python
echo [ERRO] Python 3.10+ nao encontrado no PATH (nem "py -3" nem "python").
popd
pause
exit /b 1

:falhou
echo.
echo [ERRO] a demonstracao falhou - veja as mensagens acima
popd
pause
exit /b 1
