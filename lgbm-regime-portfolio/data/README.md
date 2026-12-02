# Dados de entrada

Um único arquivo de preços (`.csv` ou `.xlsx`), configurado em `dados.arquivo` no `config/config.yaml`:

| coluna | conteúdo |
|---|---|
| 1ª coluna | data (dias úteis, uma linha por pregão) |
| benchmarks | `IBOV`, `USD`, `S&P 500`, `CDI` (níveis/índices) e `DI`, `USTY2Y`, `USTY5Y`, `USTY10Y` (taxas em %) |
| não negociáveis | índices que estão na planilha mas não são investíveis (`VIX`, `Nasdaq`, `IBX100`...) |
| demais colunas | preço de fechamento ajustado de cada ação do universo |

- Célula vazia = sem cotação (antes do IPO, suspensão). O modelo só treina e só compra em datas com preço.
- `CDI` deve ser o índice acumulado (base qualquer): o Sharpe sobre o CDI usa a variação dele em cada período.
- Os nomes das colunas de benchmark e das séries de correlação são configuráveis (`dados.benchmarks`, `features.correlacoes`).

`exemplo/precos_sinteticos.csv` é **sintético** (gerado por `scripts/gerar_dados_sinteticos.py`, seed fixa):
serve para rodar o projeto de ponta a ponta sem dados licenciados. Os resultados com ele não dizem nada
sobre a estratégia em dados reais.
