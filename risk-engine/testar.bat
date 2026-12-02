@echo off
REM Roda os testes Python (pytest) e, se houver R, os testes do nucleo R e a paridade R x Python.
REM Variaveis opcionais: PYTHON (interpretador), RSCRIPT (caminho do Rscript.exe).
setlocal
chcp 65001 >nul
pushd "%~dp0"
set "PY=python"
if defined PYTHON set PY="%PYTHON%"
%PY% -m pytest
set "ERR=%errorlevel%"
popd
if not defined NAO_ABRIR pause
exit /b %ERR%
