@echo off
REM ============================================================
REM  service-supervisor - linha de comando (uso real, com PM2)
REM  Dois cliques: mostra o status.  Pelo terminal:  supervisor <comando>
REM    status | validar | logs <servico> | reiniciar <servico> | parar <servico>
REM    iniciar [servico] | adicionar <servico> | remover <servico>
REM    recarregar --confirmar | monitor | testar-alerta
REM  Python: SUPERVISOR_PYTHON (se definido), senao "py", senao "python".
REM ============================================================
setlocal
set "PY=%SUPERVISOR_PYTHON%"
if not defined PY (
  py -c "import sys" >nul 2>&1 && set "PY=py"
)
if not defined PY set "PY=python"
set "PATH=%PATH%;%ProgramFiles%\nodejs;%APPDATA%\npm"
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
if "%~1"=="" (
  "%PY%" -m supervisor_servicos status
  pause
  exit /b
)
"%PY%" -m supervisor_servicos %*
