# polymarket-arb

Scanner **read-only** de oportunidades em Polymarket. Ingere dados públicos,
detecta inconsistências e gera um relatório com as melhores oportunidades.
**Não envia ordens** — você executa manualmente.

## Dois trilhos (perfis de risco distintos)

| Engine | O que faz | Risco |
|--------|-----------|-------|
| **A — Arbitragem estrutural** | Inconsistências de preço travadas: `YES+NO < $1` (intra-mercado) e soma de `YES` exaustivos `< $1` (partição negRisk). Precificado **andando o order book** real. | Risk-free de preço. Resta risco de oráculo (UMA) e de partição incompleta. |
| **B — Fair value / valor** | Estima P(resultado) de forma independente (odds de casa *sharp* ou agente de pesquisa LLM) e compara ao preço. | **Risco de modelo.** Lucro é *esperado*, não garantido. |

O relatório mantém os dois **separados** e ranqueia o Top-N por **lucro esperado em USDC**
(arb = lucro garantido com confiança 1.0; valor = stake Kelly fracionário × EV × confiança).

## Arquitetura

```
ingestion/   Gamma (eventos/mercados) + CLOB (order books)   — read-only, sem auth
models.py    Event, Market, OrderBook (com walk de book), Opportunity
engines/
  structural.py          Engine A (arb risk-free)
  fair_value/base.py     Engine B: interface ResearchBackend + comparador de edge
scoring.py   Kelly fracionário, lucro esperado, ranqueamento
report.py    relatório Top-N em Markdown
cli.py       orquestra: eventos -> books -> scan -> rank -> relatório
```

### Engine B — backends plugáveis (roadmap)

`ResearchBackend.estimate(market) -> FairValueEstimate` (P(YES) + banda + confiança + fontes):

- **Fase 2 — `SharpOddsBackend`**: de-vig de Pinnacle/Betfair. Fair value de alta
  qualidade quase de graça p/ esportes e parte de política. (O "jogo de basquete" cai aqui.)
- **Fase 3 — `ClaudeCodeBackend`**: agente de pesquisa via **Claude Max headless**
  (`claude -p`), p/ eventos sem mercado de referência — busca fontes primárias,
  projeta, cita (estilo "entrar na ONPE e projetar região a região").
- **Fase 4 — calibração/backtest**: Brier score + curva de calibração p/ validar o Engine B.

## Uso

```bash
python -m venv .venv
./.venv/Scripts/python -m pip install -e ".[dev]"

# scan de arbitragem estrutural (Engine A) — já funciona contra dados reais
./.venv/Scripts/python -m polymarket_arb.cli --top 10 --out relatorio.md

# filtros
./.venv/Scripts/python -m polymarket_arb.cli --min-liquidity 20000 --max-pages 5
```

Config via env (`POLYARB_*`): `MIN_LIQUIDITY`, `MIN_ARB_EDGE`, `MAX_NOTIONAL`,
`BANKROLL_USD`, `KELLY_CAP`, `TOP_N`, etc. Ver `config.py`.

## Ressalvas (leia antes de operar valor real)

- **Mid mente.** Toda oportunidade é precificada contra a profundidade do book; ainda
  assim janelas de arb fecham em segundos. O relatório é foto do momento do scan.
- **Capital travado** em USDC na Polygon até a resolução → ROI é **anualizado**.
- **Risco de oráculo (UMA):** resolução pode ser disputada/ambígua.
- **Partição negRisk:** sem outcome "Other" explícito, um resultado fora da lista
  (cancelamento/"campo") quebra a garantia — sinalizado nos riscos da oportunidade.
- **Engine B carrega risco de modelo.** Sem a Fase 4 (calibração), trate como hipótese.

## Testes

```bash
./.venv/Scripts/python -m pytest
```
