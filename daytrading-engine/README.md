# daytrading-engine

Sistema de **day trading sistemático** para futuros da B3 (mini-dólar `WDO` e mini-índice/Ibovespa `WIN`/`XBA`),
event-driven, com o mesmo código rodando em **backtest**, **paper trading** ao vivo e **execução real** via
Bloomberg EMSX. Day-trade puro: nenhuma posição passa a noite.

## Arquitetura em camadas

| Camada | Pasta | O que faz |
|---|---|---|
| 1. Ingestão | `data/ingestion/` | BLPAPI com subscriptions persistentes, agregação de ticks em barras, `MarketDataBus` (único ponto de leitura de mercado), cache local em **DuckDB** (só busca o que falta), feed mock para dev/teste sem terminal |
| 2. Features | `features/` | **Order Book Imbalance**, **VPIN** (Easley, López de Prado & O'Hara, 2012), spread de par cointegrado com half-life de Ornstein-Uhlenbeck, regime por **HMM gaussiano** e detector de mudança de regime por **TDA** (homologia persistente) |
| 3. Estratégias | `strategies/` | OBI + VPIN, Open Range Breakout, retração de Fibonacci, Bollinger + RSI e mean reversion no par WIN/WDO. Configuradas em `config/strategies.yaml` (uma instância por ticker) |
| 4. Meta-labeling | `meta/` | **Triple-barrier labeling** e meta-modelo XGBoost (López de Prado, 2018) que filtra os sinais da estratégia primária |
| 5. Risco | `risk/` | Risk overlay com a última palavra antes de qualquer ordem: kill switch por drawdown diário, teto de posição por ativo, trava por perdas consecutivas, circuit breaker de volatilidade e **flatten automático antes do fechamento** |
| 6. Execução | `execution/` | `OrderRouter` é o único ponto que conhece a flag PAPER/LIVE; modelos de custo B3 (futuros e ações) e EUA |
| 7. Análise | `analytics/`, `dashboard/` | Sharpe, Sortino, profit factor, drawdown, MFE/MAE, **walk-forward**, teste fora da amostra e dashboard Streamlit + Plotly |

Sizing (`backtest/`): contrato fixo, vol-target com multiplicador de sinal e **Kelly fracionário** com estimativa
online da taxa de acerto.

## Segurança operacional (por desenho)

- O ambiente nasce sempre em **PAPER**. LIVE exige `TRADING_ENV=LIVE` explícito.
- O módulo `execution/emsx.py` só é importado dentro do ramo LIVE do router: em paper/backtest ele nem carrega.
- Mesmo em LIVE, a execução real exige um "arm" adicional (`ArmState`) e o runner começa em dry-run.
- Os limites de risco (`config/risk_limits.yaml`) não podem ser sobrescritos por estratégia nem pelo meta-modelo.

## Como usar

```bash
pip install -r requirements.txt  # Python 3.11–3.13 (hmmlearn ainda não tem wheel para 3.14)
python -m pytest                  # 382 testes; os de Bloomberg são pulados sem o blpapi

# backtest (precisa de barras no cache DuckDB, que vêm do Bloomberg na 1ª execução)
python scripts/run_backtest.py --start 2026-02-03 --end 2026-05-02 --out backtests/exemplo
python scripts/run_walk_forward.py --start 2026-01-02 --end 2026-05-02 --out backtests/wf
python scripts/run_oos.py                       # grid no treino, mede edge no teste (config/backtest.yaml)
python scripts/train_meta_model.py --start 2026-01-02 --end 2026-04-01 --out models/meta

# paper trading ao vivo + dashboard
python scripts/run_paper.py
streamlit run dashboard/app.py
```

O `blpapi` é distribuído pelo índice da própria Bloomberg
(`pip install --index-url=https://blpapi.bloomberg.com/repository/releases/python/simple/ blpapi`).
Sem terminal Bloomberg, `python scripts/run_ingestion.py --mock` gera ticks sintéticos para ver o pipeline funcionando.

## O que não está aqui

Dados de mercado (Bloomberg, licenciados), caches, logs, modelos treinados e resultados de backtest não fazem
parte do repositório: tudo é gerado localmente.
