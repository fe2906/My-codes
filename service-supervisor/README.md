# service-supervisor

Mantém bots Python ligados **24h numa máquina Windows**: religa o que **cai**, religa o que **trava** (processo
vivo, mas parado), avisa por canais plugáveis (arquivo, e-mail, webhook) e mostra tudo num **painel web local,
só leitura**. Usa o PM2 para gerenciar os processos e acrescenta o que ele não faz: batimento de cada bot, vigia
com regras de incidente, guardião no Agendador do Windows e validação do inventário.

Nasceu para supervisionar bots de produção (coletores de dados, relatórios agendados, agentes de IA) numa
estação de trabalho. Esta versão é genérica: os bots do exemplo são fictícios.

## O problema

Script agendado ou janela de console aberta não aguenta 24h. O processo cai e ninguém percebe. Pior: fica **vivo e
travado** (esperando uma rede que não responde) e nenhum gerenciador de processos nota, porque o PID existe. A
máquina reinicia de madrugada e nada volta. O alerta depende do próprio bot que caiu. E o "está tudo ok?" exige
abrir cinco janelas.

## Arquitetura

```
 ① Máquina   sem suspensão · religa após queda de energia          (instalar\3_configurar_energia.bat)
 ② PM2       sobe cada bot do inventário, religa o que cai (espera crescente, nunca desiste),
             reinício preventivo por cron, limite de memória, logs com rotação      (ecosystem.config.js)
 ③ Vigia     serviço no próprio PM2. A cada minuto confere o BATIMENTO de cada bot:
             mudo além do limite = travado -> religa (máx. 1x a cada 10 min); abre/fecha incidentes,
             entrega os alertas, resumo diário, grava status.json                (supervisor_servicos/vigia.py)
 ④ Guardião  tarefa do Agendador do Windows, a cada 10 min e no logon: sobe o daemon do PM2,
             inicia SÓ o que falta, religa o vigia se ele ficar mudo            (supervisor_servicos/guardiao.py)
 ⑤ Alertas   canais plugáveis: log, caixa de saída, e-mail SMTP, webhook       (supervisor_servicos/notificadores.py)
 ⑥ Painel    http://127.0.0.1:8765, só leitura, também supervisionado pelo vigia (supervisor_servicos/painel/)

 bot ──cliente.batimento()──► <runtime>/batimentos/<bot>.json ◄── vigia lê ──► PM2 restart
 bot ──cliente.alerta()─────► <runtime>/fila_alertas/*.json  ──► vigia ──► canais ──► entregas.jsonl ◄── painel
```

O vigia vigia os bots; o guardião vigia o PM2 e o vigia; o vigia vigia o painel. O estado de execução (batimentos,
incidentes, logs do vigia) fica em **disco local** (`%LOCALAPPDATA%\service-supervisor`), para que a queda de um
drive de rede, onde pode morar o código, não vire falso alarme.

## Falhas tratadas

| Falha | Como é percebida | O que acontece |
|---|---|---|
| Bot cai (exceção, kill) | PM2 | religado na hora, com espera crescente entre tentativas |
| Bot cai em loop | vigia conta os reinícios | alerta "instável" com 4+ reinícios/hora (configurável) |
| Bot vivo mas travado | batimento mais velho que `max_min` | vigia religa (máx. 1x/10 min) e alerta; "Resolvido" quando volta |
| Bot precisa de uma pessoa (login, token) | batimento com estado `aguardando_acao` | alerta crítico, **não** religa |
| Bot sem batimento depois de subir | nenhum sinal após a tolerância de partida | alerta (o bot usa a biblioteca?) |
| PM2 morto | guardião (`pm2 ping`) | daemon sobe de novo e o guardião inicia o que falta |
| PM2 não responde à leitura | `pm2 jlist` falha ou sai ilegível | **nenhuma ação às cegas**: um incidente "PM2 sem leitura", nunca "todos ausentes" |
| PM2 diz "online", mas o spawn falhou (interpretador inexistente) | validação do inventário antes de subir | o serviço não sobe e o erro aparece em `supervisor validar` |
| Vigia travado | guardião vê o batimento do vigia velho | religa o vigia |
| Painel travado | o painel só bate quando o próprio `/saude` responde | vigia religa o painel |
| Inventário quebrado durante uma edição | JSON inválido | vigia segue com a última versão válida e abre incidente |
| Canal de alerta fora | exceção no envio | os outros canais seguem; o alerta é reenviado a cada 5 min; pedido de bot só é apagado depois de entregue |
| Canal que depende de um bot supervisionado (ex.: um bot de chat) | `depende_de` | enquanto esse bot estiver com problema o canal é pulado; o "Resolvido" sai por todos |
| Drive de rede travado | leitura em processo filho com prazo | o painel mostra "arquivos sem resposta" e o último dado bom marcado como velho |
| Programa externo pendurado (pm2, PowerShell) | prazo + `taskkill /T` | nunca prende o vigia/painel; processo que não morre é abandonado sem abrir outro igual |
| VPN em túnel completo cortando rede interna | adaptador de VPN ligado | aviso no painel |
| Máquina reiniciou | gatilho de logon + `StartWhenAvailable` no guardião | tudo volta no login (veja Limitações) |

## Como rodar

**Demonstração em 1 clique (sem PM2, sem agendar nada):** `executar.bat` (ou `python exemplos/demo/demo.py`).
Gera um estado **sintético** numa pasta temporária, simula o PM2 (`PM2Simulado`, um JSON no formato do
`pm2 jlist`) e os bots de exemplo, roda o **vigia de verdade** a cada 20 s e abre o painel em
`http://127.0.0.1:8799`. O job instável cai e trava sozinho: dá para ver o vigia religar, abrir e fechar
incidentes. Só canais que gravam arquivo ficam ligados na demonstração. Opções: `--porta`, `--pasta`,
`--duracao SEG`, `--sem-navegador`.

**Uso real.** Pré-requisitos: Windows 10/11, Python 3.10+ (só biblioteca padrão) e **Node.js + PM2**.

1. `instalar\1_instalar_pm2.bat`: Node.js LTS (winget), PM2 e `pm2-logrotate`.
2. Copie `config\servicos.example.json` para `config\servicos.json` (fora do git) e descreva seus bots.
   Opcional: `config\painel.example.json` para `config\painel.json`.
3. `supervisor validar`, depois `supervisor iniciar` (sobe os ativos que faltam e o vigia).
4. `instalar\2_agendar_guardiao.bat`: registra o guardião no Agendador. **Daí em diante tudo sobe sozinho.**
5. `instalar\3_configurar_energia.bat`: impede o PC de dormir e lista os ajustes manuais.

### Linha de comando (`supervisor.bat <comando>`)

| Comando | O que faz |
|---|---|
| `status` | estado de cada serviço (PM2, no ar há, reinícios, memória, último batimento) e incidentes abertos |
| `validar` | confere o inventário (interpretador, pastas, cron, memória, segredos escritos no arquivo...) |
| `adicionar <nome>` | valida o bloco novo e sobe **só ele**, sem religar os outros |
| `iniciar [<nome>]` | sobe um serviço ausente; sem nome, **só os que faltam** (nunca religa quem roda) |
| `reiniciar <nome>` / `parar <nome>` | religa / para (o vigia e o guardião respeitam serviço parado de propósito) |
| `remover <nome>` | tira um serviço do PM2 (recusa se ele ainda está ativo no inventário) |
| `recarregar --confirmar` | reaplica o inventário inteiro: **religa** quem roda (por isso pede confirmação) |
| `logs <nome> [n]`, `monitor` | logs do PM2 / monitor ao vivo |
| `testar-alerta` | manda uma mensagem de teste por cada canal e diz qual falhou |

### Inventário (`config/servicos.json`)

| Campo | Para quê |
|---|---|
| `nome` | identificador (minúsculas, sem espaço) |
| `pasta` + `script`, ou `modulo` | onde está o bot e como chamá-lo (`python -u script` ou `python -m modulo`); pasta relativa parte da raiz do projeto |
| `python` / `python_padrao` | interpretador; aceita `%VAR%` (variável inexistente é erro, nunca texto vazio) |
| `args`, `env` | argumentos e ambiente; segredo no `env` só como referência (`"%MINHA_SENHA%"`) |
| `reinicio_diario` | reinício preventivo em cron (`"0 5 * * *"`) |
| `memoria_max` | religa acima disso (`"300M"`) |
| `batimento` | `{"tipo": "cliente", "max_min": 5, "tolerancia_inicio_min": 5}`, `{"tipo": "arquivo", "caminho": "...\\bot*.log"}` (bot legado: a idade do log é o sinal) ou `{"tipo": "nenhum"}` |
| `ativo` | `false` desliga sem apagar o bloco. Com `true`, o guardião sobe o serviço sozinho em até 10 min |
| `alertas` | `resumo_diario` (HH:MM), `repetir_alerta_horas`, `reinicios_para_alertar_por_hora`, `canais` |

### No bot: 3 linhas

```python
from supervisor_servicos import cliente     # o PM2 põe src/ no PYTHONPATH de cada bot
cliente.batimento()                          # dentro do laço principal ("estou vivo")
cliente.alerta("API fora do ar")             # opcional: o vigia entrega, sem repetir o mesmo aviso
```

Também: `cliente.batimento("processando", pedido=3)` (o `info` aparece no painel), `cliente.notificar(texto)`
(mensagem informativa, ex.: relatório pronto) e `cliente.registrar_uso(modelo, entrada, saida)` (consumo de API
paga por token, somado no painel). Nada na biblioteca levanta exceção: o monitoramento nunca derruba o bot.

### Canais de alerta

`log` (JSONL), `arquivo` (um `.txt` por mensagem, para outro programa entregar), `email` (SMTP com STARTTLS/SSL)
e `webhook` (POST JSON; serve para Slack, Teams, Discord). Servidor, usuário, senha e URL vêm **só de variáveis
de ambiente** (`SUPERVISOR_SMTP_*`, `SUPERVISOR_WEBHOOK_URL`); a validação recusa segredo escrito no inventário.
Cada canal tem `nivel_minimo` e, opcionalmente, `depende_de`. Interface nova: subclasse de `Notificador` com
`enviar()` e uma linha em `TIPOS`.

### Painel

Estado geral e pontos de atenção; seis números do momento; infraestrutura (sondas de pasta/porta, PM2, VPN);
**mapa do sistema** (fontes → serviços → vigia → canais, com pontos animados só no que foi medido); matriz de
saúde de 24 h (meia em meia hora, a partir de uma amostra por minuto guardada 8 dias); cartão por serviço; tarefas
do Agendador e canais; consumo de API (hoje/7/30 dias, custo equivalente pela tabela do `painel.json`); linha do
tempo de 48 h. Regras: só leitura (não existe rota que age), ouve só em 127.0.0.1 e confere o cabeçalho `Host`
(DNS rebinding), CSP sem nada externo, DOM só com `textContent`, **dado faltante é n/d, nunca 0**, seção atrasada
vira problema, e o painel nunca ressuscita o daemon do PM2 (confere o `pm2.pid` antes de perguntar).

## Estrutura

| Arquivo | Responsabilidade |
|---|---|
| `ecosystem.config.js` | traduz o inventário para o PM2 (política de religamento, ambiente, vigia) |
| `src/supervisor_servicos/caminhos.py` | variáveis de ambiente e caminhos (calculados na chamada: testável) |
| `cliente.py` | biblioteca dos bots: batimento, alerta, notificação, consumo de API |
| `inventario.py` | leitura e validação do inventário |
| `regras.py` | regras **puras**: idade do batimento, nível do serviço, transições de incidente |
| `pm2.py` | CLI do PM2 (falha de leitura é `ErroPM2`) e o `PM2Simulado` |
| `processo.py` | programas externos com prazo real (sem pipe, árvore morta no prazo) |
| `vigia.py` / `guardiao.py` | o watchdog e o guardião |
| `notificadores.py` | interface de canais, fábrica, seleção e despachante |
| `cli.py` | linha de comando |
| `painel/` | `servidor.py` (HTTP + threads), `coletas.py`, `montagem.py`, `tarefas.py`, `historico.py`, `uso_api.py`, `coletor_isolado.py`, `index.html` |
| `config/*.example.json` | inventário e painel de exemplo (dados fictícios) |
| `exemplos/bots/` | coletor de preços (loop), relatório diário (agendado), job instável (cai e trava de propósito) |
| `exemplos/demo/demo.py` | demonstração sem PM2 |
| `instalar/` | PM2, tarefa do guardião (PowerShell, `StartWhenAvailable` + logon) e energia |

**Testes:** `pytest` (95 testes, ~10 s, sem PM2 e sem rede): regras de batimento e de nível, transições de
incidente do vigia ponta a ponta com PM2 simulado e relógio controlado, guardião, validação do inventário,
escolha e falha de canais (SMTP e webhook falsos), leitura do `jlist`, consumo de API incremental, histórico,
tarefas do Agendador, processos com prazo, montagem do status e o servidor HTTP (Host, CSP, rotas).

## Da versão original para esta

A versão original rodava em produção com inventário, alertas e caminhos de uma instalação específica. A
generalização trocou o canal de alerta fixo por canais plugáveis, levou dependências e nomes de serviço do
painel para a configuração, separou as regras puras (`regras.py`) dos efeitos (vigia, guardião) e acrescentou a
validação do inventário, o `PM2Simulado` e a demonstração. Problemas encontrados na revisão:

| # | No original | Agora |
|---|---|---|
| 1 | Falha ao ler o PM2 (`jlist` com erro, saída ilegível) devolvia lista vazia: o vigia abria um alerta "ausente" por serviço e o guardião mandava iniciar todos, o que religa os que estavam rodando | `ErroPM2`; nenhum dos dois age sem leitura, um único incidente "PM2 sem leitura" |
| 2 | `iniciar` sem nome rodava `pm2 start <ecosystem>`, que também religa os apps já em execução | inicia só os que faltam |
| 3 | O aviso de serviço ausente sugeria "recarregar", o comando que religa tudo | sugere `iniciar <nome>`; `recarregar` exige `--confirmar` |
| 4 | Incidentes que nunca fechavam: serviço sem batimento que entrou em `errored`; serviço parado de propósito; serviço removido do inventário | fechados (ou encerrados sem "Resolvido", quando parado ou removido) |
| 5 | Resumo diário comparava horas como texto: `"8:30"` fazia o resumo nunca sair | hora interpretada e validada |
| 6 | Resultado dos canais ignorado: alerta não entregue contava como enviado (sem nova tentativa por horas) e o pedido de alerta do bot era apagado mesmo sem entrega; a memória de repetição crescia sem limite | reenvio a cada 5 min, pedido apagado só depois de entregue (ou movido para `falhas/` em 24 h), memória podada |
| 7 | `status.json` e o estado do vigia gravados sem troca atômica: leitura pela metade e, numa queda durante a gravação, perda de todo o estado (incidentes reenviados) | gravação atômica (`os.replace`, com nova tentativa no Windows) |
| 8 | Inventário com JSON inválido (durante uma edição) derrubava o ciclo do vigia antes do batimento: vigilância parada, nenhum alerta, e o guardião religando o vigia sem resolver | segue com a última versão válida e abre incidente |
| 9 | Batimento por arquivo de log: um log rotacionado entre a listagem e o `stat` derrubava o ciclo inteiro | arquivo que some no meio é ignorado |
| 10 | Variável `%VAR%` inexistente no caminho do interpretador virava texto vazio: o PM2 mostrava "online" com o spawn falhando (ENOENT) | o serviço não é carregado e a validação acusa o erro |

## Limitações conhecidas

- **Depende de alguém logado no Windows** com a tarefa interativa padrão. Rodar sem login exige registrar a tarefa
  com uma conta de serviço (o script explica) e garantir que o PM2 dessa conta é o mesmo.
- Depende do PM2/Node.js: o vigia supervisiona o que o PM2 gerencia. Não há supervisão remota: se a máquina
  inteira cair, ninguém avisa. Um monitor externo ("dead man's switch") seria o próximo passo.
- Depois de o daemon do PM2 morrer, o guardião inicia o que está ativo no inventário, inclusive um serviço que
  estava parado de propósito.
- O painel mostra, não avisa (quem avisa é o vigia), não tem login e só abre na própria máquina.
- O consumo de API depende de cada bot registrar as chamadas; a tabela de preços do exemplo é fictícia.
- O histórico de 24 h só existe a partir de quando o painel passou a rodar.
