# recon-system

Conciliação **3-vias** de carteiras de fundos para o back office (D-1): compara a carteira oficial do
**administrador** (XML ANBIMA 4.01), o **sistema interno** de gestão e o **broker** (API de posições ou
extrato CSV estilo Interactive Brokers), aponta cada divergência e diz o motivo provável. Backend
**FastAPI**, front estático sem build e uma CLI para rodar em lote.

Todos os dados do repositório são **sintéticos**: fundos, contas, tickers, ISINs, quantidades e preços são
inventados, com quebras propositais de cada tipo para exercitar as regras de casamento.

## O problema

As três fontes descrevem a mesma carteira e quase nunca batem de primeira, por motivos legítimos e por erros:

| Fonte | Como identifica o ativo | Particularidades |
|---|---|---|
| Administrador (XML ANBIMA 4.01) | código B3 (`ACME3`) ou ticker Bloomberg (`NOVA US`) | posição **liquidada**; short por `classeoperacao`; aluguel doado em nó separado; DI1 com sinal invertido |
| Sistema interno (banco) | ticker Bloomberg (`ACME3 BZ`, `UCZ6 Curncy`) | posição por **data de negociação**; ações às vezes classificadas como Swap |
| Broker (API) | código B3 | posição = custódia − tomado em aluguel (o doado continua na custódia) |
| Broker (extrato estilo IBKR) | símbolo da corretora (`NOVA`, `BRIXl`) | CSV multi-seção; o ISIN fica numa seção à parte |

O sistema normaliza as três, casa ativo a ativo e entrega, por fundo e data, as divergências com status e motivo.

## Regras de casamento

| Classe | Chave | Status |
|---|---|---|
| **Ações** (3 vias) | ADM × sistema por **ticker normalizado** (`ACME3 BZ Equity` = `ACME3`). ADM × broker por ticker e, na falta, por **ISIN** (vindo do ADM ou do cadastro do sistema). Broker com símbolo próprio casa **só por ISIN**. Cada posição do broker é consumida uma única vez | **vermelho**: quantidade diverge em qualquer par (tolerância 0,5 ação). **âmbar**: quantidade bate, mas o financeiro ADM × sistema diverge mais que max(1,00; 0,1%), ou não há chave para conferir no broker |
| **Futuros** (2 vias) | **ISIN** (B3 × cadastro do sistema); o que sobrar, pelo **radical** do contrato (`ES` × `ESZ6 Index`). ADM com ISIN só casa por radical com futuro do sistema *sem* ISIN (ISIN diferente = outro vencimento) | só pela quantidade (ajuste do ADM e P&L do sistema são conceitos diferentes) |
| **Títulos públicos** | **total financeiro** (os códigos não casam 1:1) | mesma tolerância de valor |
| **Cota / PL** | cota e PL do ADM × sistema; NAV do extrato do broker | informativo nos cartões |
| **Cota offshore** | cotas do fundo offshore no XML do master (BRL) × NAV do offshore no sistema (USD) × USDBRL | tolerância de valor |

Convenções de sinal (long `+`, short `−`): no XML, `C` = comprado, `T`/`V` = tomador/vendido, `D` (doador)
é ignorado porque a ação doada continua no nó `C`; quantidade = disponível + garantia. Em futuros, `V`
inverte o sinal e o DI1 inverte de novo (negociado em taxa: comprar taxa equivale a vender PU).

Cada linha leva um **motivo** legível que não altera o status, só orienta a investigação: `ausente no
sistema`, `só no broker`, `qtd ADM x broker diverge`, `casado por ISIN (broker: GRVA3)`, `provável evento
corporativo: razão 2:1 entre ADM e sistema com financeiro igual`...

## Arquitetura

```
 exemplos/adm/*.xml         data/sistema_interno.db         exemplos/broker_api/*.json   exemplos/ibkr/*.csv
        │                            │                                  │                         │
  AdmXmlAnbima                SistemaSQLite                 BrokerApiMock / BrokerApiRest   BrokerIbkrCsv
 (FonteAdministrador)         (FonteSistema)                       (FonteBroker)            (FonteBroker)
        └──────────────────────┬─────┴──────────────────────────────────┴─────────────────────────┘
                               ▼  modelos normalizados (quantidade com sinal, ISIN, preço, valor)
                       motor.Conciliador
            ações (3 vias) · futuros · títulos · KPIs de cota/PL · cota offshore
                               │  cada fonte e cada bloco isolados: uma falha vira status, não derruba o resto
                ┌──────────────┴──────────────┐
          api.py (FastAPI)              __main__.py (CLI)
  /api/reconciliation -> JSON        texto ou JSON no terminal
                │
          web/ (HTML + CSS + JS, sem build)
```

O motor só conhece as interfaces de `fontes/base.py`. Trocar o banco ou o broker é escrever um adapter
novo. O `BrokerApiMock` e o `BrokerApiRest` herdam a mesma regra de cálculo (`BrokerApiBase`): o mock só
troca o transporte por respostas gravadas em JSON. O REST lê URL e token **de variáveis de ambiente**
(`RECON_BROKER_URL`, `RECON_BROKER_TOKEN`) e recebe o transporte por injeção, o que permite testá-lo sem rede.

## Como rodar

```bash
pip install -e ".[dev]"            # Python 3.11+  (ou: pip install -r requirements.txt)
python scripts/seed_banco.py       # cria data/sistema_interno.db (banco sintético)
python -m recon servir --abrir     # http://127.0.0.1:8780
```

Sem o `pip install -e`, ponha `src` no `PYTHONPATH`. No Windows, **`executar.bat`** faz tudo: confere as
dependências, cria o banco se faltar, sobe a API e abre o navegador (`executar.bat --porta 8790` se a 8780
estiver ocupada).

A tela abre em 2026-11-30, o dia com quebras. Troque para **2026-11-27** para ver o dia limpo.

Pela linha de comando:

```text
$ python -m recon conciliar --fundo ALFA --data 2026-11-30

FUNDO ALFA MASTER FIM | 2026-11-30 | 8 divergência(s)
  fonte adm     OK
  fonte system  OK
  fonte broker  OK

[Ações] 7 divergência(s)
  bad  DUNA3      ADM   60,000 | Sis   65,000 | Brk   60,000  qtd ADM x sistema diverge
  bad  ECOS3      ADM   30,000 | Sis        0 | Brk   30,000  ausente no sistema
  bad  FARO4      ADM        0 | Sis   25,000 | Brk        0  só no sistema
  bad  HIDR3      ADM  200,000 | Sis  100,000 | Brk  200,000  provável evento corporativo: razão 2:1 entre ADM e sistema com financeiro igual
  warn IGUA3      ADM   75,000 | Sis   75,000 | Brk   75,000  preço/financeiro ADM x sistema diverge
  bad  KAPA3      ADM        0 | Sis        0 | Brk    3,000  só no broker
  bad  LUMA3      ADM   15,000 | Sis   15,000 | Brk        0  ausente no broker

[Futuros] 1 divergência(s)
  bad  WIN Z26    ADM      120 | Sis      100  qtd ADM x sistema diverge

[Títulos Públicos] 0 divergência(s)
```

Só as linhas divergentes são impressas; GIRO3 (ticker trocado no broker), o short com aluguel e o
futuro `ES` casado por radical estão conciliados.

`--json` imprime o resultado completo (o mesmo da API). Testes: `pytest` (94 testes).

**API:** `GET /api/funds`, `GET /api/default-date`, `GET /api/reconciliation?fund=ALFA&date=2026-11-30`,
`GET /api/health`; documentação interativa em `/docs`.

**Configuração:** `config/config.example.yaml` (comentado). Para customizar, copie para `config/config.yaml`
(fora do git) ou aponte outro arquivo com `RECON_CONFIG`. Chave desconhecida no YAML é erro. O bloco
`fundos:` é o de-para entre as fontes: nome do XML, entidade no sistema, broker, conta e quais grupos de
ativo do sistema contam como ação.

## Dados de exemplo

Gerados por `scripts/cenario.py` (fonte única), `scripts/gerar_exemplos.py` (arquivos) e
`scripts/seed_banco.py` (banco). Um teste garante que os arquivos versionados em `exemplos/` batem com o gerador.

| Fundo | Broker | Quebras de 2026-11-30 (o dia 27 é limpo) |
|---|---|---|
| **ALFA** (local, BRL) | API (mock) | DUNA3 compra do dia só no sistema (trade date × liquidado) · ECOS3 não carregada no sistema · FARO4 boleta no fundo errado · HIDR3 desdobramento 2:1 não processado no sistema · IGUA3 preço de outra fonte · KAPA3 só no broker · LUMA3 ausente no broker · futuro WIN com quantidade diferente. **Não são quebras:** GIRO3 com ticker novo no broker (casa por ISIN), short com aluguel tomado, ação doada, ação em garantia, DI1, futuro `ES` × `ESZ6 Index` por radical, look-through offshore (Swap) fora do book |
| **BETA** (local, BRL) | API (mock) | nenhuma: sempre limpo, com ação que o sistema classifica como Swap |
| **GLOBAL** (offshore, USD) | extrato estilo IBKR | BRIX LN com preço em GBP no sistema sem converter para USD · ECHO US com quantidade menor no broker · GLOW US ausente no ADM · ZETA só no broker · QRTZ só no broker e sem ISIN no extrato. As quebras do GLOBAL também aparecem no cartão da cota offshore do ALFA |

Os ISINs têm dígito verificador válido (ISO 6166); os estrangeiros usam o prefixo fictício `ZZ` depois do país.

## Estrutura

| Caminho | Responsabilidade |
|---|---|
| `src/recon/config.py` | YAML para dataclasses tipadas, validação e registro de fundos |
| `src/recon/modelos.py` | modelos normalizados entregues pelos adapters |
| `src/recon/normalizacao.py` | ticker canônico, ISIN (validação do dígito), radical de futuro, leitura de números |
| `src/recon/fontes/base.py` | interfaces `FonteAdministrador`, `FonteSistema`, `FonteBroker` |
| `src/recon/fontes/adm_xml.py` | parser do XML ANBIMA 4.01 com as convenções de sinal |
| `src/recon/fontes/sistema_sqlite.py` | posições, NAV, câmbio e feriados do sistema interno (somente leitura) |
| `src/recon/fontes/broker_api.py` | regra custódia − tomado; adapters mock (JSON) e REST (env vars, paginação) |
| `src/recon/fontes/broker_ibkr_csv.py` | extrato CSV multi-seção, ponte símbolo → ISIN, fallback de data |
| `src/recon/motor.py` | casamento, status, motivos, KPIs e orquestração resiliente |
| `src/recon/calendario.py` | dias úteis (fins de semana + feriados nacionais) |
| `src/recon/api.py`, `web/` | FastAPI (factory) e front |
| `src/recon/__main__.py` | CLI `servir` / `conciliar` |
| `scripts/` | cenário sintético, gerador de exemplos e seed do banco |
| `tests/` | normalização, adapters (REST com transporte falso), regras do motor, API e exemplos |

## Destaques

- **Adapters atrás de interfaces**: o motor não sabe o que é XML, SQL ou CSV. O mock do broker tem a mesma
  interface e a mesma regra de cálculo do adapter real.
- **Regras de domínio explícitas e testadas**: sinal por classe de operação, aluguel doado e tomado, garantia,
  inversão do DI1, ISIN como ponte entre convenções de nomes, radical de futuro.
- **Cada posição do broker é consumida uma vez**: nada é contado duas vezes, e o que sobra vira "só no broker".
- **Diagnóstico, não só diferença**: o motivo de cada linha, inclusive a assinatura de evento corporativo
  (quantidades em razão inteira com financeiro igual).
- **Resiliência**: fonte indisponível vira status da fonte; bloco que falhar não derruba os outros.
- **Fail-closed onde importa**: o adapter REST não troca a posição da data pedida pela atual sem configuração
  explícita, e quando troca, avisa na tela. O banco é aberto somente para leitura.
- **Sem segredos no código**: credenciais só por variável de ambiente; nenhuma chamada de rede nos testes.

## Da versão original para esta

O original era um protótipo interno ligado a fontes reais (banco de produção, API do broker, pastas de rede).
Aqui todas as fontes foram trocadas por equivalentes sintéticos, a configuração passou para YAML validado
(credenciais só por variável de ambiente), o motor passou a receber os adapters por injeção, o diagnóstico
no console virou `logging` (console + arquivo), entraram a coluna de motivo, a CLI e os testes. A metodologia de casamento e as convenções de sinal foram mantidas.

**Problemas encontrados na revisão** (corrigidos, cada um com teste de regressão):

| # | No original | Agora |
|---|---|---|
| 1 | Posição do broker com ticker diferente do ADM (ticker trocado) era casada por ISIN **e** listada de novo como "só no broker": contada duas vezes | cada posição do broker é consumida uma única vez |
| 2 | Broker carregado, mas sem o ativo que ADM e sistema têm: quantidade do broker ficava vazia e a linha passava como **OK** | ausência vira quantidade 0 e divergência ("ausente no broker"); sem chave para procurar, âmbar |
| 3 | A ponte de ISIN para o broker vinha só do ADM: ativo no sistema e no broker, mas ausente no ADM, virava **duas linhas** desconectadas | o ISIN do cadastro do sistema cobre o que o ADM não tem: uma linha, "ausente no ADM" |
| 4 | Posições do extrato cujo símbolo não resolvia para ISIN eram **descartadas em silêncio** | aparecem como "só no broker; símbolo sem ISIN" e geram aviso na fonte |
| 5 | O radical do futuro incluía a letra do vencimento (`BGIM26` virava `BGIM`, o comentário prometia `BGI`): o casamento por radical nunca achava par entre `ES` e `ESZ6 Index` | o par letra-do-mês + ano é removido do fim do código |
| 6 | Futuro do ADM com ISIN não casava com futuro do sistema sem ISIN (o fallback por radical só existia no sentido inverso): duas linhas "ausente" | fallback nos dois sentidos, sem casar vencimentos com ISINs diferentes |
| 7 | Leitura de números tratava ponto como milhar no fallback: `"1,500"` virava 1,5 e `"1,234.56"` virava 1,23456 | ponto decimal primeiro; milhar US e BR reconhecidos por padrão; texto inválido gera aviso |
| 8 | No extrato, dois símbolos com o mesmo ISIN: o segundo **sobrescrevia** o primeiro | quantidades somadas |
| 9 | API do broker: sem posição histórica na data, refazia a chamada sem data **em silêncio**, comparando a posição atual com a de D-1 | falha por padrão; com `aceitar_posicao_corrente: true`, usa a atual e mostra aviso |
| 10 | Front: o escape de HTML não tratava aspas e o texto ia para um atributo `title`; um separador já escapado era escapado de novo e aparecia literal na tela | escape completo, texto escapado uma única vez |
| 11 | Conexões ao banco não eram fechadas em caso de exceção; falha ao ler feriados zerava o calendário sem registro; XML sem `<header>` estourava com erro genérico | `closing()`, aviso no log, mensagem clara |
| 12 | KPIs de cota/PL testavam verdade (`if cota and nav`) em vez de ausência | `is not None` |

## Limitações conhecidas

- O broker cobre o **book de ações** (custódia e aluguel). Futuros e caixa são conferidos só ADM × sistema.
- **Títulos públicos** são comparados pelo total financeiro, não papel a papel.
- O fallback por radical agrega futuros **sem ISIN** do mesmo radical: dois vencimentos sem cadastro aparecem somados.
- O diagnóstico de **evento corporativo** é heurístico (razão inteira entre quantidades com financeiro igual):
  sugere, não confirma.
- O extrato do broker, se faltar o do dia, usa o mais recente anterior **dentro do mesmo ano** (com aviso).
- O caixa do ADM é só informativo; não há conciliação de caixa nem de provisões.
- A API não tem autenticação: é pensada para uso local ou em rede interna.
- O banco de exemplo é SQLite; em produção, outro banco entra com um adapter próprio de `FonteSistema`.
