# PokemonTCG_Quant

Monitor quantitativo do mercado de cartas Pokémon TCG. Puxa o catálogo inteiro,
constrói séries históricas de preço, calcula um **modelo de fatores auditável** e
gera um **relatório HTML** com o ranking de maior potencial em **curto, médio e
longo prazo (5 anos)**. Feito para rodar **1×/semana** automático no Windows.

> **Não é conselho financeiro nem previsão de preço.** É um ranking de fatores
> (escassez, momentum, regime de tendência, liquidez, prêmio de gradação) com
> pesos 100% visíveis e editáveis. Colecionáveis são ilíquidos, voláteis e
> sujeitos a reimpressão/fraude. Faça sua diligência.

---

## Por que este desenho (fontes verificadas em jul/2026)

Dentro do orçamento de **R$50/mês**, foram testadas 6 fontes ao vivo. Conclusão:

| Camada | Fonte | Custo | O que dá |
|---|---|---|---|
| **Backbone (padrão)** | **tcgcsv.com** | **R$0** | catálogo + raridade + datas/tamanho das coleções + preço raw TCGplayer + **histórico diário real desde fev/2024** |
| Enriquecimento (opcional) | pokemontcg.io | R$0 | preços Cardmarket (EUR) como sinal auxiliar |
| **Upgrade (opcional)** | PokemonPriceTracker | ~US$9,99 (~R$54) | **preços graded PSA/CGC/BGS/SGC + liquidez real do eBay** (volume/velocidade) |
| População PSA (opt-in) | Apify scraper | ~US$0–6 | **população PSA por nota** — ⚠️ *provavelmente viola o ToS da PSA* |

O que **não cabe** em R$50: população PSA "limpa" (só no plano de US$99 do
PokemonPriceTracker ou na API GemRate enterprise) e o PriceCharting (US$49). Por
isso a população é um módulo **opt-in desligado por padrão** e, quando ausente, o
modelo usa **proxies de escassez** (idade/tamanho do set, raridade, força de IP).

---

## Instalação

```powershell
cd pokemon-tcg-quant
python -m venv .venv                # opcional, recomendado
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env              # ajuste se for usar tiers pagos/opt-in
```

## Primeiro uso (uma vez)

```powershell
# 1) cria o banco, baixa o catálogo e faz o backfill do histórico semanal
#    (~130 snapshots desde fev/2024; pode levar alguns minutos)
python -m pokequant.main init --backfill --step 7

# 2) primeira rodada + relatório
python -m pokequant.main run
```

O relatório sai em `reports\pokemon_quant_AAAA-MM-DD.html` (e `reports\latest.html`).

## Rodada semanal automática

Agende `python -m pokequant.main run` 1×/semana (Agendador de Tarefas do Windows ou
cron), com o `.env` carregado e o `.venv` ativo. A coleta completa leva ~10-20 min;
`python -m pokequant.main report` só regera os relatórios (~5 min).

---

## Comandos

| Comando | O que faz |
|---|---|
| `init [--backfill --step N --max M]` | cria DB, baixa catálogo, (opcional) backfill histórico |
| `backfill --step 7` | baixa/atualiza histórico (arquivos .7z do tcgcsv) |
| `collect` | só coleta (catálogo + preços de hoje + tiers ligados) |
| `run` | **rodada semanal completa**: coleta → features → score → **gera os 3 relatórios** (principal + ciclo de vida + fatores/dormentes) |
| `report` | regera os 3 relatórios do estado atual do banco (sem coletar) |
| `lifecycle [--top N]` | só o relatório de ciclo de vida (padrão pico→crash→recuperação) |
| `factors [--top N]` | só o relatório de fatores de valorização + oportunidades dormentes |
| `status` | contagens do banco e últimas rodadas |
| `ppt-probe` | imprime uma amostra do JSON do PokemonPriceTracker (debug do tier pago) |

A rodada semanal (`run`) gera, em `reports/`: **`index.html`/`latest.html`** (painel principal),
**`lifecycle.html`** (padrão gráfico) e **`factors.html`** (fatores + dormentes). Os três se
linkam entre si (ex.: `python -m http.server 8080 -d reports`).

---

## Ligando os tiers opcionais (edite `.env`)

**pokemontcg.io (grátis):** `PQ_ENABLE_POKEMONTCG_IO=1` e, opcional,
`POKEMONTCG_API_KEY` (chave grátis em dev.pokemontcg.io → 20k req/dia).

**PokemonPriceTracker (US$9,99/mês → graded + liquidez):** assine em
pokemonpricetracker.com, cole `PPT_API_KEY=...`. Liga sozinho. Rode
`python -m pokequant.main ppt-probe` na 1ª vez para conferir o formato do JSON;
se algum campo graded não casar, ajuste `_extract_graded()` em
`pokequant/sources/pokemonpricetracker.py`.

**População PSA (opt-in):** `APIFY_TOKEN=...` + `PQ_ENABLE_PSA_POP=1`.
⚠️ Raspar o pop report **provavelmente viola o ToS da PSA**. O módulo opera em
baixo volume (só as top-N do ranking longo) e não redistribui nada — decisão sua.

---

## O modelo de fatores

Cada fator vira **z-score winsorizado** na amostra. O score de cada horizonte é a
**soma ponderada** (pesos em `config.py → SCORING_WEIGHTS`, editáveis). Fator
ausente conta como **0 (neutro)** — a carta não é premiada nem punida por falta de dado.

- **Longo (5 anos):** escassez estrutural, era vintage, raridade, força de IP,
  (pop PSA se houver), prêmio de gradação. *Comprar e guardar.*
- **Médio (6–18m):** momentum 3–6m, limpeza do regime (R²), liquidez, escassez.
- **Curto (1–3m):** momentum 1–3m, inclinação da tendência, liquidez, proximidade do topo.

O relatório mostra, por carta, os fatores que mais pesaram e uma barra de
**confiança** (profundidade da série + presença de dados graded/liquidez).

### Ajustes rápidos
- Pesos e horizontes: `SCORING_WEIGHTS` em `config.py`.
- Raridades / personagens chase / eras: dicionários no topo do `config.py`.
- Filtros de universo (preço mínimo, mínimo de observações): `config.py`.
- Câmbio de exibição BRL: `PQ_USD_BRL` no `.env`.

---

## Estrutura

```
pokemon-tcg-quant/
├── pokequant/
│   ├── config.py          # tudo configurável (pesos, tiers, filtros)
│   ├── db.py              # SQLite (catálogo, preços, graded, população, scores)
│   ├── http.py           # cliente HTTP com retry/backoff
│   ├── features.py       # engenharia de features (séries + escassez + liquidez)
│   ├── scoring.py        # z-scores + score por horizonte + breakdown auditável
│   ├── report.py         # relatório HTML self-contained (sparklines SVG inline)
│   ├── main.py           # CLI
│   └── sources/
│       ├── tcgcsv.py               # BACKBONE grátis (catálogo + histórico)
│       ├── pokemontcg.py           # enriquecimento Cardmarket (grátis, opcional)
│       ├── pokemonpricetracker.py  # graded + liquidez (US$9,99, opcional)
│       └── population.py           # população PSA (Apify, opt-in, ⚠️ ToS)
├── data/                 # pokequant.db, logs (gerado)
├── reports/              # relatórios HTML (gerado)
├── requirements.txt
└── .env.example
```

## Limitações conhecidas
- Histórico do backbone grátis começa em **fev/2024** (limite do arquivo tcgcsv).
- Preço = mercado **raw** TCGplayer (USD), atraso de até ~24h; não é preço de venda fechada.
- Sem população PSA / graded / liquidez real sem os tiers opcionais (usa proxies).
- Não modela reimpressões futuras, mudanças de regra competitiva ou fraude.
- tcgcsv é projeto de um mantenedor (sem SLA); dados são do TCGplayer — **uso pessoal, não redistribuir**.
