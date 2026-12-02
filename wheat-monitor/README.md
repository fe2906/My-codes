# Monitor de Trigo (v2)

Relatório HTML com a direção esperada do trigo de Chicago nas **próximas 4 a 13 semanas**, o que está movendo o preço agora (clima nos países que exportam, notícias de comércio, estoques), fotos de satélite das regiões que mais pesam e a evidência histórica de cada fator. Roda sob demanda ou agendado (semanal). O JSON de auditoria gerado a cada rodada (`reports/relatorio_trigo_*.json`: `veredito`, `direcao.score`, `pressao.score`, `precos`, `avisos`) permite consumir o resultado em outros sistemas (ex.: um resumo automático enviado por mensagem).

Reconstruído em 13/11/2026. A versão anterior errava a leitura de tendência: o motivo e o teste estão em "Por que a v1 foi substituída".

## Como rodar

```bash
pip install -r requirements.txt   # pandas 2.2+, xbbg (Bloomberg), matplotlib, requests...
python main.py --abrir
```

O `main.py`:
1. atualiza os dados (`refresh_historico.py`): Bloomberg (só os dias novos), CFTC, NASA POWER, USDA PSD;
2. refaz o teste de fatores (`estudo_fatores.py`) se ele tiver mais de 30 dias;
3. calcula o score (`score_engine.py`), baixa notícias, previsão do tempo e imagens de satélite;
4. grava uma linha no `score_historico.csv`, gera `reports/relatorio_trigo_AAAAMMDD_HHMMSS.html` (+ `.json`) e, com `--abrir`, abre o HTML.

Leva ~2,5 min (as imagens ficam em cache por 3 dias). Opções: `--estudo` (força o teste), `--sem-imagens`, `--sem-noticias`, `--sem-atualizar` (usa o que já está em `dados_hist/`).

> Os dados (`dados_hist/`, `data/`, `reports/`) não estão no repositório: são gerados na primeira execução. Preços vêm do Bloomberg (licenciado) e não são redistribuídos.

Precisa do Terminal Bloomberg logado para atualizar preços (fim de semana e antes de ~08:40 ele fica deslogado: o relatório sai com os preços do último refresh e, se passarem de 5 dias, os fatores viram n/d com aviso).

## Arquivos

| Arquivo | O que é |
|---|---|
| `main.py` | Orquestrador. Cada etapa é protegida: falha de uma fonte vira aviso no topo do relatório |
| `refresh_historico.py` | Baixa as séries para `dados_hist/` (tabela em "Fontes") |
| `estudo_fatores.py` | **O teste.** Mede, com histórico, se cada fator acerta a direção. Grava `dados_hist/estudo_fatores.json` |
| `score_engine.py` | Notas, pesos, score de direção e de pressão, clima ao vivo, estoques, histórico |
| `pesos_trigo.json` | **Editável.** Pesos-base, pesos manuais com motivo, limiares, defasagem máxima |
| `score_historico.csv` | Uma linha por dia: preços, scores, nota e peso de cada fator (`;` e vírgula decimal, abre no Excel) |
| `modules/regioes.py` | 47 regiões (lat/lon) e o perfil de calendário de cada uma (sensibilidade e nome da fase por mês) |
| `modules/noticias.py` | Google News + classificação de cada manchete por direção (`python -m modules.noticias` testa as regras) |
| `modules/relatorio.py` | Gera o HTML (gráficos matplotlib embutidos) |
| `modules/satellite_imagery.py` | NASA Worldview: NDVI 8 dias e cor real (escolhe a data com menos nuvem, VIIRS ou MODIS) |
| `modules/http.py` | GET com cache em `data/http_cache/` |
| `reports/` | Relatórios datados (os `wheat_report_*` são da v1) |

**Legado (não usado pela v2):** `modules/report.py`, `weather.py`, `geopolitics.py`, `deep_dive.py`, `satellite.py`, `supply.py`, `prices.py`, `bloomberg.py`, `charts.py`. Ficaram para consulta.

## O modelo

### Bloco 1 — Direção (próximas 4 a 13 semanas): só fatores testados

Nota de cada fator = z-score do sinal contra os últimos 3 anos, limitado a ±2 (a mesma nota é a que o teste mede). Score = média ponderada (pesos iguais). Veredito: ±0,25 leve, ±0,75 forte.

| Fator | Leitura | Por que |
|---|---|---|
| Fluxo dos fundos, contrário | managed money vendendo forte em 4 semanas = sinal de alta | a recompra costuma vir depois |
| Posicionamento dos fundos, contrário | net muito vendido vs. 3 anos = sinal de alta | idem; funcionou forte em 2009–16, fraco nos últimos 3 anos |
| Prêmio Matif sobre Chicago | Paris caro vs. Chicago (z 3 anos) = sinal de alta para Chicago | o trigo americano fica competitivo e a demanda migra |

### Bloco 2 — Pressão atual (contexto, não é previsão)

| Fator | Peso | Evidência |
|---|---|---|
| Clima nos exportadores | 40% | índice observado anda junto com o preço no mesmo mês, mas fraco (corr +0,08, t 1,4); não antecipa o mês seguinte. A previsão de 16 dias (metade do índice ao vivo) não tem teste |
| Notícias de comércio (7 dias) | 25% | **sem teste** (não há base gratuita de manchetes antigas): a nota fica no histórico para medir |
| Estoques dos exportadores (USDA) | 35% | relação anual de nível com o preço: corr −0,60 em 36 safras; não é sinal de timing |

**Veredito:** vem do score de direção. Se a pressão aponta o lado oposto, vira "repique de alta (contra a pressão)" ou "correção de baixa (contra a pressão)". Está em `score_engine.veredito()`.

### Clima: como o índice é montado

Para cada uma das 47 regiões:
- **observado:** 30 dias até a última data da NASA POWER (2–3 dias de atraso): chuva, Tmax e umidade do solo na raiz;
- **previsão:** 16 dias da Open-Meteo (descartada se o cache for de outro dia): chuva e Tmax;
- cada variável vira z-score por ranking contra **a mesma janela do calendário em 1991–2020** (climatologia diária da NASA POWER, baixada uma vez em `clima_normal_diario.csv.gz`);
- estresse = média de (−z chuva, +z Tmax, −z solo). Positivo = mais seco/quente que o normal;
- índice = média ponderada das regiões com dado, peso = participação do país na exportação ÷ nº de regiões do país × sensibilidade da lavoura no mês. Região sem dado sai do denominador; com menos de 85% do peso coberto há aviso, com menos de 60% o fator vira n/d.

Nota = índice ÷ desvio histórico do índice (de `indices_clima_mensal.csv`, gerado pelo teste), limitada a ±2. Sem esse histórico, a nota é n/d. **Índia e China aparecem só para comparação** (exportam 1,3% e 0,5% do mundo).

Participação na exportação (USDA PSD, média 2021/22–2025/26): Rússia 21,2%, UE 15,2%, Austrália 11,6%, Canadá 11,6%, EUA 10,0%, Ucrânia 7,8%, Argentina 5,6%, Cazaquistão 4,5%. Recalculada a cada refresh.

**Fotos de satélite (seção 4.2):** saem das regiões de maior relevância agora (peso na exportação × sensibilidade × anomalia, no máximo 2 por país), com NDVI e cor real "antes / depois". Em novembro: Austrália, Argentina e sul da Rússia.

### Como os pesos mudam

- **Clima:** sozinho, todo mês, pela fase da lavoura. Em maio–junho pesam Rússia, UE e Ucrânia; em outubro–novembro, Argentina e Austrália. No teste, sem a fase da lavoura a correlação com o preço é zero (−0,003); com ela, +0,08.
- **Fatores de direção:** pesos iguais. Pesos móveis pela correlação recente (e o multiplicador 0,5×–2× da prata) foram testados e não melhoraram de forma consistente. O teste é refeito todo mês pelo `.bat`; se um fator deixar de passar, o relatório avisa no topo.
- **Manual:** `peso_manual` no `pesos_trigo.json`, com `motivo_manual` (aparece no placar). O fator fica com exatamente aquela fatia do bloco e os outros dividem o resto. Volte para `null` para desligar. Para tirar um fator, apague a linha dele.

Use **ponto** decimal (`0.25`) e não deixe vírgula depois do último item. Se o JSON quebrar, o programa diz a linha e a coluna.

## O teste (`estudo_fatores.py`), resultado de 13/11/2026

Retorno de referência: **Bloomberg Wheat Subindex (BCOMWH)**, excess return: o que ganha quem fica comprado no futuro de Chicago rolando os vencimentos (sem os saltos de rolagem do genérico `W 1`). Como o trigo quase sempre está em contango, o índice cai em ~56% das janelas de 4 semanas; por isso o acerto é **balanceado** (média do acerto nas altas e nas baixas; 50% = moeda).

**A) Fatores de mercado** (semanal; IC = correlação de Spearman da nota com o retorno futuro; t com erro Newey-West; critério: t ≥ 2 e IC positivo em 2 de 3 períodos). Foram 42 testes: só por acaso, ~1 passaria.

| Fator | IC 4 sem. (t) | IC 13 sem. (t) | Resultado |
|---|---|---|---|
| Fluxo dos fundos, contrário | +0,06 (0,8) | +0,18 (3,1) | aprovado |
| Posicionamento contrário | +0,13 (2,8) | +0,20 (2,6) | aprovado (fraco nos últimos 3 anos) |
| Prêmio Matif/Chicago | +0,11 (2,5) | +0,12 (2,3) | aprovado (fraco nos últimos 3 anos) |
| Curva (carry 2º vs 3º vencimento) | +0,02 | +0,12 (2,0) | fraco |
| Reversão de 1 mês | +0,04 | +0,07 (1,3) | reprovado (forte só depois de 2008) |
| Momentum 1, 3 e 12 meses, tendência, valor 5 anos, dólar, rublo, euro, milho, petróleo, trigo/milho, prêmio KC | ~0 | ~0 | reprovados |
| Sazonalidade (média do mês nos anos anteriores) | −0,07 (−2,2) | | invertido: não use |

**B) Clima** (mensal desde 1992, correlação com o retorno do mesmo mês; pesos de exportação de **cada safra**, não os de hoje):

| Índice | Corr. (t) |
|---|---|
| Exportação × fase da lavoura (usado) | +0,08 (1,4) |
| Produção × fase (inclui Índia/China) | +0,05 (0,9) |
| Exportação sem fase | −0,00 (−0,1) |
| **Como a v1: produção, sem Rússia/Ucrânia** | **+0,02 (0,4)** |
| Por país: Ucrânia +0,13 (t 2,3) · Canadá +0,10 · Rússia +0,10 · Argentina +0,06 · EUA +0,04 · UE +0,03 · Austrália −0,01 · **China −0,02 · Índia −0,02** | |

Nenhum índice antecipa o mês seguinte: o mercado precifica o clima na hora. Com os pesos de hoje aplicados a 1992–2026 o índice dava +0,11 (t 2,1), mas isso exagerava Rússia e Ucrânia nos anos 90.

**C) Combinação, desde 2010** (acerto balanceado 4 / 13 semanas):

| Regra | 4 sem. | 13 sem. |
|---|---|---|
| Score de direção (3 fatores, pesos iguais) | 56,3% | 56,5% (58% com score ≥ 0,75) |
| Mesmos fatores, pesos móveis | 56,7% | 56,1% |
| **Escolha anual só com dados do passado (fora da amostra)** | **53,0%** | **51,2%** |
| Só momentum de 3 meses | 42,0% | 46,9% |
| Regra de preço da v1 | 47,1% | 48,9% |

Com score ≥ +0,75 (136 semanas desde 2010, ≈ 10 episódios independentes), o índice rendeu em média +2,5% nas 13 semanas seguintes, contra −1,4% na média de todas as semanas.

**Limites (o relatório mostra todos):** os 3 fatores foram escolhidos olhando o histórico inteiro; escolhendo só com o passado o acerto cai para ~51–53%, perto de moeda. O índice de clima não pega 2010 (seca no Volga/Sibéria em julho) nem 2024 (excesso de chuva na França: só seca conta como problema), e chuva forte na colheita (prejuízo de qualidade) também conta como "bom".

## Por que a v1 foi substituída (diagnóstico de 13/11/2026)

- Pesos por **produção**: Índia e China tinham 40% do índice de clima global e 50% do índice "ex-guerra" usado no veredito (24,5 de 61,7 e de 48,7 pontos de peso no `config.REGIONS`), mas quase não exportam: seca lá não chega a Chicago. Rússia e Ucrânia, os maiores exportadores, eram **excluídas** do clima como "zona de guerra".
- Limiares absolutos de chuva: marcava Punjab "em seca" em novembro (estação seca normal, trigo irrigado) e Alberta com estresse 67 sem lavoura no campo. As fotos de satélite saíam dessas regiões.
- O veredito dizia "SIM, o preço continua subindo" com o trigo −15% em 60 dias. A regra de preço seguia tendência: depois dos sinais de "rompimento/alta" (151 semanas desde 2010) o índice caiu em média 1,8% em 4 semanas e 2,1% em 13.
- Notícias contadas por volume, não por direção; as buscas do GDELT traziam ruído (o "sinal de guerra = 7" vinha de artigos sem relação com grãos).
- **Tickers errados:** o "Matif" (195,45) era o `BL2 Comdty`, um contrato da MCX indiana em INR (`CA A Comdty` é um ETF). O 1º candidato do KC (`KEA Comdty`) é um futuro de título coreano; os do MGEX eram ações. Corrigido em `modules/bloomberg.py` (legado) e no v2 (`CA1`, `KW1`, `W 1/2/3`).
- WASDE digitado de dez/2025 com valores "ilustrativos"; textos fixos errados (ex.: "Punjab/Haryana/UP em colheita" em novembro); cenários com probabilidades fixas.

## Fontes e falhas

| Fonte | O quê | Arquivo em `dados_hist/` |
|---|---|---|
| Bloomberg (xbbg) | `BCOMWH/BCOMKW/BCOMCN/BCOMCL/BCOM Index`, `W 1/2/3`, `KW1/2`, `CA1/2`, `C 1`, `CL1`, `DXY`, `RUB`, `EUR`, `AUD`, `CAD Curncy`, desde 1990. Depois da 1ª carga, só os últimos 15 dias | `precos_diarios.csv` |
| CFTC (Socrata, sem chave) | disaggregated `72hh-3qpy` (managed money desde 2006) e legacy `6dca-aqww` (desde 1998), código 001602 | `cot_semanal.csv` |
| NASA POWER (sem chave) | mensal 1991–(ano − 2) + diário de 1º/jan do ano anterior até hoje; climatologia diária 1991–2020 | `clima_mensal.csv`, `clima_diario_recente.csv`, `clima_normal_diario.csv.gz` |
| USDA FAS PSD (zip público) | balanço de trigo por país e safra (em mil t), revisão mensal (WASDE) | `psd_trigo.csv` |
| Open-Meteo (sem chave) | previsão 16 dias (cache 6 h em `data/http_cache/`) | — |
| Google News RSS | manchetes de 7 dias, 11 consultas por tema | — |
| NASA Worldview | imagens NDVI e cor real (cache 3 dias em `data/img_cache/`) | — |

Regras de falha:
- Fonte que falha: o arquivo anterior é mantido (a carga nova só substitui o arquivo se vier completa), `_asof.json` registra a falha e o relatório mostra o aviso no topo.
- **Defasagem contra hoje** (`pesos_trigo.json`): preços > 5 dias, CFTC > 21 dias, clima observado > 10 dias. Passou disso, o fator vira **n/d**, sai do bloco (peso redistribuído) e aparece aviso. Nada é inventado.
- NASA, Worldview e Google News param de insistir depois de 3 a 6 falhas seguidas (cada tentativa pode custar até 60 s).
- Etapa que quebra (teste, imagens, gráfico) não derruba o relatório: vira aviso, e o teste usa o resultado anterior.

## Armadilhas conhecidas

- **Não usar `Path.resolve()`** nos scripts: em drive de rede mapeado no Windows ele devolve o caminho UNC (`\\servidor\compartilhamento\...`). Os arquivos usam `os.path.abspath`.
- **xbbg 1.5** devolve DataFrame do narwhals em formato longo (ticker, field, value): converter com `.to_pandas()` e pivotar.
- **`rolling().apply(raw=True)` chama a função mesmo com o último valor NaN.** Sem guarda, o percentil do CFTC saía 0 (sinal contrário máximo) quando o dado ficava velho. Corrigido em `estudo_fatores._pct_ultimo`.
- **GDELT** bloqueia consultas seguidas (HTTP 429, "uma a cada 5 s") e só cobre desde 2017: não serve para teste histórico. Por isso as notícias vêm do Google News.
- **CFTC:** o relatório de terça sai na sexta depois do fechamento de Chicago. O score usa o da semana anterior (como no teste), então na sexta à tarde ainda aparece o de 10 dias antes.
- **`modules/http.py`** tem o mesmo nome do pacote `http` da biblioteca padrão: rodar um módulo de dentro de `modules/` quebra o `requests`. Use `python -m modules.noticias` a partir da raiz.
- **Classificador de notícias:** as regras foram ajustadas em 47 manchetes (incluindo as de 09–13/11/2026), então o acerto real em manchetes novas é menor. Confira a lista no relatório.
- **Previsão vs. normal:** a previsão é da Open-Meteo e o normal da NASA POWER (fontes diferentes): a "% do normal" da previsão é aproximada e o viés não foi medido.
- **`score_historico.csv` aberto no Excel** bloqueia a gravação: o relatório sai com aviso no topo dizendo que a linha do dia não entrou.

## Pendências

- Medir o acerto das notícias e da pressão quando o `score_historico.csv` tiver ~6 meses.
- Medir o viés da previsão Open-Meteo contra a NASA POWER (ou testar a previsão com previsões arquivadas) antes de manter metade do índice de clima nela.
- Condição das lavouras dos EUA (USDA Crop Progress, % bom/excelente, semanal desde os anos 1980): precisa de chave grátis do NASS (`USDA_NASS_KEY`). Bom candidato a fator.
- Surpresa do WASDE (precisa das edições antigas, não só a revisão atual) e vendas de exportação dos EUA (USDA ESR, chave grátis).
- Preço FOB do trigo russo (referência do comércio mundial): não há fonte gratuita com histórico.
- Classificar manchetes com um LLM (ex.: Claude Agent SDK) em vez de regras.

## Histórico de mudanças

- **13/11/2026 — v2 + revisão.** Diagnóstico e teste da v1 (acima). Novo: `refresh_historico.py`, `estudo_fatores.py`, `score_engine.py`, `pesos_trigo.json`, `score_historico.csv`, `modules/regioes.py`, `modules/noticias.py`, `modules/relatorio.py`; fotos de satélite na seção 4.2 com escolha da data menos nublada; Clima reponderado por exportação × fase da lavoura (Rússia e Ucrânia voltaram); balanço do USDA real (PSD); tickers do Bloomberg corrigidos; User-Agent sem e-mail. Na revisão de código (mesmo dia): teste passou a medir a nota usada no score (a reversão de 1 mês caiu e saiu do score), pesos de clima por safra no teste, guarda contra percentil falso com dado velho, defasagem contada até hoje, carga incremental e validada do Bloomberg, tabela do USDA em milhões de t, histórico robusto ao Excel, cada etapa protegida contra falha.
- 12/05/2026 — v1 (Markdown/HTML, GDELT, Open-Meteo, NASA POWER, WASDE manual).
