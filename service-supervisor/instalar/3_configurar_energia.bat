@echo off
REM ============================================================
REM  Passo 3 (uma vez por maquina): a maquina nao pode dormir.
REM  Rode voce, manualmente. Se der "acesso negado": botao direito > Executar como administrador.
REM ============================================================
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /change monitor-timeout-ac 30
echo.
echo Pronto: o PC nao suspende nem hiberna na tomada (a tela ainda apaga em 30 min).
echo.
echo Faca tambem, uma vez (manual):
echo  1. Windows Update: Configuracoes ^> Windows Update ^> Opcoes avancadas ^> Horario ativo,
echo     para ele so reiniciar fora do horario de uso.
echo  2. BIOS: "Restore on AC Power Loss" = On, para religar sozinho depois de queda de energia.
echo  3. Login automatico apos reinicio (opcional, combine com a TI): sem login, a tarefa interativa
echo     do guardiao nao roda ate alguem entrar no Windows.
pause
