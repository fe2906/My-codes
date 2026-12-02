@echo off
REM ============================================================
REM  Passo 2 (uma vez por maquina): agenda o GUARDIAO no Windows.
REM  Rode voce, manualmente. Detalhes e como remover: 2_agendar_guardiao.ps1
REM ============================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp02_agendar_guardiao.ps1" %*
pause
