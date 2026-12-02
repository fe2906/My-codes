# lgbm-regime-portfolio

Seleção de ações da B3 com **LightGBM**, rebalanceamento a cada 5 pregões e **re-otimização anual dos
hiperparâmetros guiada por regimes de mercado** (Markov switching). Walk-forward de ponta a ponta: cada
decisão usa só dados disponíveis até a véspera.

## Como funciona

```
preços (ações + benchmarks)
   │
   ├─ features por ação: retornos 1d/5d, vol 5d/20d, momentum, correlação móvel com IBOV, dólar, S&P, DI, Treasury 10y
   ├─ rótulo: retorno nos próximos 5 pregões > 0,2%
   │
   ├─ a cada ano: regime atual do IBOV (Markov, 2 estados) ─► último período do MESMO regime
   │              └─ Optuna (TPE, AUC em TimeSeriesSplit) nesse período ─► hiperparâmetros do ano
   │
   └─ a cada 5 pregões, para cada ação: LightGBM treinado nos 252 pregões anteriores ─► P(alta)
          │
          ├─ seleção: P(alta) > 55%, no máximo 10 ações
          ├─ filtro de correlação: remove a mais correlacionada até a correlação média caber num limite
          │    que depende da volatilidade do IBOV (vol alta ► limite 0,40; normal 0,55; baixa 0,70)
          └─ pesos iguais de até 10% (o resto fica em caixa), custo por rebalanceamento
```

## Rodando

```bash
pip install -e ".[dev]"                     # Python 3.11+
python scripts/gerar_dados_sinteticos.py    # cria data/exemplo/precos_sinteticos.csv (já incluso)

# teste rápido: 20 rebalanceamentos, sem Optuna (~1 min)
python -m lgbm_regime --config config/config.yaml --ultimos 20 --sem-otimizacao

# completo (Optuna com 500 trials por ano: horas)
python -m lgbm_regime --config config/config.yaml
```

No Windows, `executar.bat [opções]` faz o mesmo e abre o relatório. Opções: `--refazer` (ignora resultados
salvos; por padrão o backtest continua de onde parou), `--trials N`, `--sem-recomendacao`.

**Entradas:** `config/config.yaml` (todos os parâmetros, comentados) e um arquivo de preços (formato em
[`data/README.md`](data/README.md)). O exemplo incluso é **sintético**, com um sinal fraco de momentum
embutido: serve para exercitar o pipeline, e o resultado com ele não diz nada sobre a estratégia.

**Saídas** (`outputs/`): `relatorio.html` (performance contra benchmarks com os regimes sombreados, métricas do
período e do ano, métricas móveis, distribuição, acerto, qualidade das previsões e parâmetros),
`carteira.csv`, `posicoes.csv`, `probabilidades.csv`, `proxima_carteira.csv`, `heatmap_correlacao.html`,
`parametros/best_params_<ano>.csv` e `execucao.log`.

## Estrutura

| Módulo | Responsabilidade |
|---|---|
| `config.py` | YAML para dataclasses tipadas, com validação (chave desconhecida é erro) |
| `dados.py` | leitura CSV/Excel, separação entre benchmarks e universo negociável |
| `features.py` | features, rótulos e base de treino, com 3 políticas de tratamento de NaN |
| `modelo.py` | treino em janela deslizante com early stopping e persistência dos hiperparâmetros |
| `otimizacao.py` | Optuna com espaço de busca vindo da config e seed opcional |
| `regimes.py` | Markov switching, suavização de blocos curtos e busca do último período do mesmo regime |
| `carteira.py` | seleção, limite de correlação dinâmico, filtro, pesos e retorno do período |
| `backtest.py` | loop walk-forward, hiperparâmetros por ano, consolidação e retomada incremental |
| `recomendacao.py` | próxima carteira, com o que entra, sai e permanece |
| `metricas.py` | CAGR, vol, Sharpe sobre zero e sobre o CDI, drawdown, VaR/ES, AUC/precisão das previsões |
| `relatorios.py` | gráficos Plotly e relatório HTML único |
| `pipeline.py` / `__main__.py` | orquestração e linha de comando |

Testes: `pytest` (22 testes: unidades de cada módulo e um fluxo de ponta a ponta com dados sintéticos).

## Da versão original para esta

O projeto nasceu como um script único de ~1.700 linhas, com parâmetros globais e caminhos fixos. A
refatoração separou responsabilidades, levou todos os parâmetros para a config e trocou `print` por `logging`.
Os resultados passaram a ser gravados em CSV "longo", sem listas serializadas dentro de células.

**Reprodutibilidade:** `config/config_original.yaml` reproduz o script original. A equivalência foi verificada
em dados reais. Bateram exatamente:
- features e rótulos;
- regimes e 420 datas de rebalanceamento;
- 4 rebalanceamentos completos (a probabilidade de cada uma das ~100 ações, a carteira, os pesos e o retorno);
- a recomendação.

**Problemas encontrados na revisão** (corrigidos em `config.yaml`):

| # | No original | Agora |
|---|---|---|
| 1 | Retornos de 5 dias anualizados com √252: **Sharpe e vol ~2,2× maiores** (√5) | 252/horizonte períodos por ano; Sharpe também sobre o CDI |
| 2 | Índices não investíveis (VIX, Nasdaq, IBX100) eram tratados como ações e entravam na carteira | lista `nao_negociaveis` |
| 3 | Sem preço futuro, os últimos dias do treino viravam rótulo 0 | rótulo desconhecido é descartado |
| 4 | Datas sem cotação (antes do IPO) entravam no treino com features zeradas e rótulo 0 | treino só com datas com preço |
| 5 | Backtest e recomendação usavam regras diferentes: limiar 0,55 vs 0,60, sem filtro de correlação e NaN tratado de outro jeito | mesma regra nos dois |
| 6 | O Markov rodava só sobre as datas simuladas, e o histórico longo era carregado e não usado | histórico completo |
| 7 | A duração mínima do regime convertia "1 ano" para 20 observações numa série de 5 em 5 dias (~0,4 ano) | 252/horizonte observações por ano |
| 8 | A "acurácia direcional" pareava datas por posição e era trivial: a previsão da carteira era sempre "alta" | taxa de acerto pareada por data, mais AUC e precisão das previsões por ação |
| 9 | Optuna sem seed; `fillna(method=)` e o preenchimento implícito do `pct_change` estão depreciados no pandas | seed configurável e semântica explícita (o resultado não muda no pandas 3) |

## Limitações conhecidas

- **Viés de sobrevivência:** o universo é o que estiver no arquivo de preços. Usar a composição atual de um
  índice para o passado inteiro favorece o backtest.
- O caixa não rende (deveria render CDI) e o custo é fixo por rebalanceamento (não depende do giro).
- Uma otimização é pulada se o período do regime tiver menos pregões que a janela de treino.
- Custo computacional: um modelo por ação por rebalanceamento (~100 × 420), mais o Optuna anual.
