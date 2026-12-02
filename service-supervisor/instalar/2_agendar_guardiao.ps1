<#
  Passo 2 (uma vez por máquina): registra o GUARDIÃO no Agendador do Windows.
  Rode você, manualmente (instalar\2_agendar_guardiao.bat). Nada aqui é executado pelos testes.

  A tarefa "\ServiceSupervisor\service-supervisor - guardiao":
    - roda a cada 10 minutos E ao entrar no Windows (gatilho de logon);
    - StartWhenAvailable: se a máquina estava desligada/suspensa na hora marcada, roda assim que puder;
    - IgnoreNew: nunca duas cópias ao mesmo tempo; limite de 5 min por execução;
    - pythonw.exe: sem janela piscando.
  O que o guardião faz: supervisor_servicos\guardiao.py (sobe o daemon do PM2, inicia SÓ o que falta e religa o vigia mudo).

  Limite conhecido: com "-LogonType Interactive" (padrão abaixo) nada roda antes de alguém entrar no Windows.
  Para rodar sem login, troque por uma conta de serviço com "Executar estando o usuário conectado ou não"
  (exige senha da conta ao registrar) e confira se o PM2 dessa conta é o mesmo (PM2_HOME).

  Remover: Unregister-ScheduledTask -TaskPath '\ServiceSupervisor\' -TaskName 'service-supervisor - guardiao' -Confirm:$false
#>
param(
    [string]$Python = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
)
$ErrorActionPreference = 'Stop'
$raiz = Split-Path -Parent $PSScriptRoot
if (-not $Python) { throw 'pythonw.exe não encontrado no PATH: rode com -Python "C:\caminho\pythonw.exe"' }

$lancador = Join-Path $PSScriptRoot 'guardiao.pyw'          # acha o pacote sozinho: não mexe no PYTHONPATH
$acao = New-ScheduledTaskAction -Execute $Python -Argument "`"$lancador`"" -WorkingDirectory $raiz
$gatilhos = @(
    (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 10)),
    (New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME")
)
$config = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskPath '\ServiceSupervisor\' -TaskName 'service-supervisor - guardiao' -Action $acao `
    -Trigger $gatilhos -Settings $config -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskPath '\ServiceSupervisor\' -TaskName 'service-supervisor - guardiao'
Write-Host 'Guardião agendado e executado agora. Em ~1 minuto confira com: supervisor status'
