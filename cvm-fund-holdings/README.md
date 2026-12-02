# cvm-fund-holdings

Estima a **carteira atual** dos maiores fundos de ações brasileiros (FIAs) a partir dos **dados abertos da
CVM**. A carteira que os fundos divulgam chega com meses de defasagem, mas a cota sai todo dia: o pipeline
parte da última carteira divulgada e usa a cota diária para inferir o que mudou desde então, com uma
regressão restrita (pesos não negativos que somam 1) regularizada em direção à carteira divulgada. Um
backtest walk-forward mede se a estimativa ganha de simplesmente repetir a carteira anterior.

```
dados.cvm.gov.br (públicos)                         preços (Yahoo Finance ou CSV próprio)
  ├─ cadastro CVM 175 ──► universo: top N FIAs por PL          │
  ├─ CDA mensal ────────► carteiras por fundo (B3 + exterior)  │
  │                        └─ look-through de FIC: V/PL × posição do fundo investido
  └─ informe diário ────► cota diária (1 subclasse por fundo)  │
                                     │                         │
                                     ▼                         ▼
                 r_cota[t] = Σ w_i · r_i[t] + ε   desde a última carteira divulgada
                 min ‖r_cota − Xw‖² + λ‖w − w₀‖²   s.a. w ≥ 0, Σw = 1     (SLSQP)
                                     │
             confiança por R² → mistura com w₀ → variações < 1 pp voltam a w₀
                                     │
                 ┌───────────────────┴────────────────────┐
         carteira estimada hoje                 backtest walk-forward vs. naïve
                 └──────────► relatório HTML (por fundo, por ativo, backtest) ◄┘
```

## Rodando

```bash
pip install -r requirements.txt          # Python 3.10+ (ou: pip install -e ".[yahoo,dev]")

# demonstração offline com dados SINTÉTICOS (~10 s)
python -m cvm_holdings --config config/exemplo.yaml

# dados reais: CVM (~600 MB de zips na primeira vez, alguns GB descompactados; depois é incremental)
# e preços do Yahoo Finance
python -m cvm_holdings --config config/config.yaml
python -m cvm_holdings --config config/config.yaml --top-n 20 --sem-backtest
python -m cvm_holdings --config config/config.yaml --cnpj 00.000.000/0000-00 --cnpj 11.111.111/1111-11
python -m cvm_holdings --config config/config.yaml --etapas estimar relatorio   # reaproveita o que já foi baixado
```

No Windows, `executar.bat` roda a demonstração e abre o relatório; `executar.bat real [opções]` roda com
dados reais. Sem instalar o pacote, defina `PYTHONPATH=src` (o `.bat` já faz isso).

**Entradas:** `config/config.yaml` (todos os parâmetros, comentados) e, para preços próprios, um CSV no formato
descrito em [`exemplos/README.md`](exemplos/README.md). O exemplo sintético incluso imita o layout exato dos
arquivos da CVM, então a demonstração passa pelo mesmo código da execução real.

**Saídas** (`saida/`): `relatorio.html` (três abas: por fundo, por ativo e backtest), `carteiras_estimadas.csv`,
`backtest.csv` e `execucao.log`. Os intermediários ficam em `data/processado/*.parquet`; cada etapa lê da
anterior, então dá para rodar só uma delas.

## Método

1. **Universo:** classes com classificação "Ações" em funcionamento no cadastro CVM 175, ordenadas pelo PL
   mais recente da CDA (ou do cadastro, na falta dele).
2. **Carteira divulgada:** ações, units e BDRs da B3 (bloco 4 da CDA) e ações/DRs no exterior (bloco 7, com
   o código normalizado para `SÍMBOLO PAÍS`). Fundos que aplicam em outros fundos (FIC, bloco 2) recebem as
   posições dos fundos investidos na proporção `valor aplicado / PL do fundo investido`, até 3 níveis, somadas
   às posições diretas.
3. **Cota:** informe diário, com **uma** subclasse por fundo (a com mais observações): subclasses diferentes
   têm cotas em escalas diferentes e não podem ser misturadas.
4. **Estimação:** regressão dos retornos diários da cota sobre os retornos das ações da última carteira
   divulgada, com `w ≥ 0`, `Σw = 1` e penalidade ridge `λ‖w − w₀‖²`. O resultado passa por três travas
   conservadoras: peso do modelo (α) dado por uma parábola do R² (zero com R² baixo, sem sinal, ou altíssimo,
   sobreajuste), mistura `α·w* + (1−α)·w₀` e esparsidade (variações menores que 1 pp voltam ao peso
   divulgado). Sem dados suficientes, a estimativa é a própria carteira divulgada, com o motivo registrado.
5. **Backtest:** para cada par de carteiras consecutivas, estima a segunda só com cotas e preços do
   intervalo e compara com a que o fundo divulgou. Métricas: erro absoluto médio de peso contra o naïve
   (repetir a carteira anterior), acerto de direção e precisão top-k **só entre as variações que o modelo
   previu**, cobertura (com que frequência ele prevê algo), correlação dos Δ e R².

## Estrutura

| Módulo | Responsabilidade |
|---|---|
| `config.py` | YAML para dataclasses tipadas, com validação (chave desconhecida é erro) e caminhos relativos ao projeto |
| `download.py` | download incremental da CVM (HTTP com `If-Modified-Since` ou espelho local), revalidação dos meses recentes, gravação atômica |
| `universo.py` | seleção dos FIAs, PL mais recente, gestor/administrador |
| `carteiras.py` | leitura dos blocos da CDA, filtros de tipo de ativo, look-through de FIC, posições sob sigilo |
| `cotas.py` | informe diário e escolha de uma subclasse por fundo |
| `precos/` | fontes plugáveis (`FontePrecos`): `csv_local.py`, `yahoo.py`; cache incremental por ticker |
| `estimador.py` | regressão restrita (SLSQP), R², confiança, mistura, esparsidade e reescala para a carteira inteira |
| `backtest.py` | walk-forward e métricas contra o naïve |
| `relatorio.py` + `templates/relatorio.html` | payload JSON e relatório HTML (DataTables + Plotly) |
| `pipeline.py` / `__main__.py` | orquestração por etapas, log e linha de comando |
| `scripts/gerar_exemplo_sintetico.py` | mundo sintético no layout da CVM (testes e demonstração) |

Testes: `pytest` (35 testes: unidades de cada módulo, os casos de borda corrigidos e um fluxo de ponta a
ponta com o exemplo sintético, inclusive a segunda execução incremental).

## Destaques técnicos

- **Fonte de preço plugável:** o estimador só conhece um DataFrame `ticker, data, preco`. Trocar de provedor
  é implementar um método (`FontePrecos.baixar`); há uma fonte pública (Yahoo Finance, preço ajustado por
  proventos) e uma por arquivo CSV.
- **Download incremental e idempotente:** meses antigos são baixados uma vez; os recentes são revalidados
  com requisição condicional, porque a CVM republica esses arquivos. Zip corrompido é descartado e baixado de novo.
- **Look-through de FIC em reais:** a exposição de um FIC é calculada na escala do próprio FIC, o que permite
  somar posições diretas e indiretas e agregar por ativo sem contar duas vezes um fundo investido que também
  está no universo.
- **Sem vazamento no backtest:** a carteira da data-alvo nunca é usada para estimá-la (`data_corte`).
- **Reprodutível:** `data_referencia` fixa o "hoje" da execução; o exemplo sintético tem seed fixa.
- **Relatório seguro:** todo texto vindo dos dados é escapado antes de ir para o HTML.

## Da versão original para esta

O projeto nasceu como um conjunto de scripts com caminhos fixos, parâmetros espalhados no código e preços de
um terminal de dados proprietário. A refatoração levou todos os parâmetros para a config, trocou a fonte de
preços por uma interface com implementação pública, separou responsabilidades e acrescentou testes. A
metodologia de estimação foi mantida; `config/config.yaml` usa a calibração original.

**Problemas encontrados na revisão** (corrigidos):

| # | No original | Agora |
|---|---|---|
| 1 | Arquivos já baixados nunca eram atualizados: o informe diário do mês corrente e as CDAs recentes (que a CVM completa e retifica depois) ficavam congelados na primeira versão | os últimos `meses_reprocessar` meses são revalidados (`If-Modified-Since`) e os CSVs extraídos são substituídos |
| 2 | Download gravado direto no destino: uma queda no meio deixava um zip truncado no cache, que quebrava todas as execuções seguintes | gravação atômica; zip corrompido é apagado e baixado de novo |
| 3 | Informe diário com várias subclasses por classe (CVM 175): ficava uma linha qualquer por data, e a série de cota alternava entre subclasses com escalas diferentes (saltos falsos de retorno) | uma subclasse fixa por fundo |
| 4 | Fundo com ações diretas **e** cotas de outros fundos: a parte via fundos investidos era ignorada | posições diretas e indiretas somadas |
| 5 | Look-through de FIC multiplicava a fração do FIC em cada fundo investido pelo valor em reais das posições **desse fundo**: com dois fundos investidos de tamanhos diferentes, os pesos ficavam distorcidos, e o "valor" do FIC era o do fundo investido | exposição = valor aplicado / PL do fundo investido × posição, na escala do FIC |
| 6 | Filtro de ações por `TP_APLIC` começando com "Aç" descartava units e BDRs | tipos configuráveis; units e BDRs incluídos |
| 7 | Preços buscados só para os ativos da última carteira de cada fundo: no backtest, ativos vendidos antes ficavam sem preço; ações no exterior informadas sem país nunca tinham preço | todos os ativos de todas as datas; código do exterior normalizado (`HSY UN` → `HSY US`, `QCOM` + EUA → `QCOM US`) |
| 8 | Cache de preços sobrescrito inteiro e só renovado quando "velho": ativo novo no universo ficava sem preço até o cache vencer | cache incremental por ativo (ativo novo, janela maior ou dado vencido) |
| 9 | Depois de "zerar" as variações pequenas, a renormalização global devolvia variação aos ativos que deveriam ficar inalterados | só as variações mantidas são reescaladas; as demais ficam exatamente no peso divulgado |
| 10 | Acerto de direção contava "sem previsão" (Δ estimado = 0) como erro | calculado só entre as variações previstas, mais a métrica de cobertura |
| 11 | Precisão top-5 escolhia arbitrariamente entre ativos com Δ estimado = 0 e dividia sempre por 5: havia "acerto" mesmo sem previsão | só Δ estimado ≠ 0; indefinida quando não há previsão |
| 12 | Universo podia ter fundos repetidos (merges sem deduplicar) e usava o PL só do último arquivo mensal da CDA, que costuma estar incompleto | deduplicação e PL mais recente de cada fundo |
| 13 | Total em reais por ativo somava o FIC e o fundo investido quando os dois estavam no universo (dupla contagem) | posições detidas só via outro fundo do universo ficam fora do total |
| 14 | Requisição de preços sem fixar o ajuste por proventos: o resultado dependia da configuração do terminal | a interface exige preço ajustado; a fonte Yahoo usa `auto_adjust` |
| 15 | Nomes de fundos inseridos no HTML sem escape, e JSON embutido sem escapar `</`: um nome com `</script>` quebraria o relatório | texto escapado no JavaScript e no JSON |
| 16 | Estado carregado com cópia rasa do padrão (listas compartilhadas entre cargas) | cópia profunda |

Também saíram: o download de blocos da CDA que o pipeline não usa (o maior deles tem dezenas de MB por
mês), a coleta de séries de índices que nunca eram usadas e o CPF/CNPJ do gestor (dado pessoal quando o
gestor é pessoa física), que era carregado e não servia para nada.

## Limitações conhecidas

- **Calibração conservadora:** com a config padrão (a do original), λ = 1 domina a soma de quadrados de
  retornos diários e o α máximo é 10%; na prática a estimativa quase sempre fica na carteira divulgada. Isso
  é deliberado (o estimador "nunca perde muito" do naïve), mas significa que o valor está mais nos sinais de
  direção do que nos pesos. `escala_lambda: relativa` expressa λ em unidades da variância dos retornos;
  `config/exemplo.yaml` usa essa opção para que o modelo apareça na demonstração. Calibre pelo backtest.
- **Janelas curtas:** entre duas carteiras mensais há ~21 cotas para dezenas de ações; a regressão é mal
  condicionada por natureza, e o backtest sintético mostra que acertar a direção não garante errar menos o peso.
- A soma dos pesos é forçada a 1 nas ações da última carteira: caixa, derivativos, ações compradas depois da
  última divulgação e posições sob sigilo não entram no modelo (aparecem como ruído).
- Ações no exterior entram com preço na moeda local, sem conversão cambial; a cota do fundo está em reais.
- Calendário: as datas comuns entre cota e preço são a interseção das duas séries, sem calendário de
  feriados explícito.
- Yahoo Finance é gratuito e sem garantia de qualidade (ajustes, ativos deslistados, mudanças de ticker);
  confira os termos de uso antes de redistribuir dados.

## Dados

Os dados da CVM são públicos (Portal de Dados Abertos, `dados.cvm.gov.br`). Nenhum dado é versionado aqui
além do exemplo sintético; downloads, cache e resultados ficam em `data/` e `saida/`, ignorados pelo git.
