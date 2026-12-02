@echo off
REM ============================================================
REM  Passo 1 (uma vez por maquina): Node.js + PM2 + rotacao de logs.
REM  Rode voce, manualmente. Nada aqui e executado pelos testes.
REM ============================================================
winget install --id OpenJS.NodeJS.LTS -e --source winget --accept-package-agreements --accept-source-agreements
set "PATH=%PATH%;%ProgramFiles%\nodejs;%APPDATA%\npm"
call npm install -g pm2 --no-fund --no-audit
call pm2 install pm2-logrotate
call pm2 set pm2-logrotate:max_size 10M
call pm2 set pm2-logrotate:retain 14
call pm2 set pm2-logrotate:compress false
echo.
echo PM2 instalado. Proximos passos:
echo   1. copie config\servicos.example.json para config\servicos.json e ajuste
echo   2. supervisor validar
echo   3. supervisor iniciar        (sobe os servicos ativos e o vigia)
echo   4. instalar\2_agendar_guardiao.bat
pause
