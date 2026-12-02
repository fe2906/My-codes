@echo off
REM Roda tudo e abre o relatorio: testes Python, demonstracao Python, testes R, pipeline R e paridade R x Python.
REM Primeira vez: python -m pip install -r python\requirements.txt   (a parte em R so usa o R base)
REM Opcao: executar.bat --offline   (nao baixa a curva da B3; usa a curva sintetica)
REM Python: variavel PYTHON, se definida; senao "python" do PATH.
REM R: variavel RSCRIPT, senao Rscript do PATH, senao a instalacao padrao em Arquivos de Programas ou LOCALAPPDATA.
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
pushd "%~dp0"
if /i "%~1"=="--offline" set "DERIVBR_OFFLINE=1"

if not defined PYTHON set "PYTHON=python"
"%PYTHON%" -c "import numpy, scipy, pandas, plotly, yaml, pytest" >nul 2>&1
if errorlevel 1 (
    echo [ERRO] faltam pacotes no Python "%PYTHON%". Rode: "%PYTHON%" -m pip install -r python\requirements.txt
    goto :erro
)
set "PYTHONPATH=%CD%\python\src;%PYTHONPATH%"

echo === 1/5 testes Python ===
"%PYTHON%" -m pytest python\tests || goto :erro
echo === 2/5 demonstracao Python ===
"%PYTHON%" -m derivbr --config python\config.yaml %* || goto :erro

call :achar_rscript
if not defined RSCRIPT (
    echo [aviso] R nao encontrado: parte em R pulada. Defina RSCRIPT com o caminho do Rscript.exe.
    goto :abrir
)
echo === 3/5 testes R ===
"%RSCRIPT%" r\tests\testar.R || goto :erro
echo === 4/5 pipeline R ===
"%RSCRIPT%" r\main.R || goto :erro
echo === 5/5 paridade R x Python ===
"%PYTHON%" python\scripts\paridade_r_python.py --rscript "%RSCRIPT%" || goto :erro

:abrir
echo.
echo Saidas em outputs\python, outputs\r e outputs\paridade
REM DERIVBR_SEM_ABRIR=1 (execucao automatica / CI) nao abre o navegador
if not defined DERIVBR_SEM_ABRIR if exist outputs\python\relatorio.html start "" outputs\python\relatorio.html
popd
exit /b 0

:erro
echo.
echo [ERRO] a execucao falhou - veja as mensagens acima
popd
pause
exit /b 1

:achar_rscript
if defined RSCRIPT if exist "%RSCRIPT%" exit /b 0
set "RSCRIPT="
for /f "delims=" %%i in ('where Rscript 2^>nul') do (
    set "RSCRIPT=%%i"
    exit /b 0
)
for /d %%d in ("%ProgramFiles%\R\R-*" "%LOCALAPPDATA%\Programs\R\R-*") do (
    if exist "%%d\bin\Rscript.exe" set "RSCRIPT=%%d\bin\Rscript.exe"
)
exit /b 0
