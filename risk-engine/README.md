# risk-engine

Motor de **risco de mercado e de liquidez** para carteiras de ações long/short. O núcleo é em **R, só com base R**:
VaR e ES por componente, EWMA, cenários de stress, betas, prazo de liquidação e simulação de AUM. As
extensões são em **Python**: ES por t-Student e por EVT, controle de limites com uma máquina de estados para os
rompimentos e matriz de probabilidade de resgate no estilo ANBIMA. Um **espelho Python independente** recalcula
o núcleo R, e os dois lados batem em 3.712 valores (maior diferença relativa ~2e-15).

Reescrevi do zero, de forma genérica, a metodologia de um sistema de risco em produção com o qual trabalhei.
Código, dados, carteiras e limites são novos e **100% sintéticos**.

## Como funciona

```
gerador sintético (seed) ─► exemplos/*.csv  (retornos t-multivariados com regime de stress, carteiras,
                                             ADV/free float/short interest, cota/PL, fluxos de cotistas)
        │
        ├─► núcleo R (R/calcular_risco.R) ─────────► outputs/r/       VaR/ES/TE/EWMA/betas/piores dias,
        │                                                              liquidez, curva 1..252, AUM
        ├─► espelho Python (mercado.py, liquidez.py) ► outputs/python/  as mesmas métricas ─┐
        │                                                                                  ├─► paridade.csv
        ├─► cauda.py      ES gaussiano x histórico x t-Student x EVT; contribuição de cauda ─┘
        ├─► limites.py    vol, VaR EWMA (bps), net/gross com netting, liquidez, drawdown, modo stop
        │     └─► rompimentos.py  pendente → justificado → aprovado / vencido / resolvido (JSON + trilha)
        ├─► resgates.py   permanência FIFO, matriz por vértice (1 a 63 du), cobertura de liquidez
        └─► relatorio.py  outputs/relatorio.html (Plotly)
```

## Metodologia

Retornos diários simples. Exposições `w` em fração do PL (short negativo). Perdas são positivas.

| Medida | Fórmula |
|---|---|
| Série da carteira atual | `r_p,t = Σ_i w_i r_i,t` (pesos de hoje aplicados ao histórico) |
| VaR paramétrico por componente | `σ_p = √(wᵀΣw)`, `VaR = z_α σ_p`, `c_i = z_α w_i (Σw)_i / σ_p` (Euler: `Σ c_i = VaR`) |
| Tracking error | pesos ativos `a = w − e_bench`; `TE = √(aᵀΣa) · √252` |
| EWMA (RiskMetrics, média zero) | `Σ = Σ_t p_t r_t r_tᵀ`, `p_t ∝ (1−λ) λ^(T−t)`, normalizados na janela; mesma decomposição de Euler |
| ES gaussiano | `ES = σ_p φ(z_α) / (1−α)`, com contribuições por componente |
| ES histórico | `q = quantil_(1−α)(r_p)` (tipo 7), `ES = −média(r_p | r_p ≤ q)`; `c_i = −w_i · média(r_i | dias de cauda)` |
| Cenários | listas paralelas de janela × confiança na config (90d/95%, …, 12a/99,966%); rótulos derivados dos números |
| Betas | `β_i = cov(r_i, r_b) / var(r_b)`, `β_p = Σ w_i β_i`; correlação de cada ativo com a carteira |
| t-Student | MLE de `(ν, μ, s)`; `ES = −μ + s · f_ν(t_q)/(1−α) · (ν + t_q²)/(ν − 1)` |
| EVT (Peaks-Over-Threshold) | GPD `(ξ, β)` nos excessos acima de `u` (quantil 90% das perdas); `VaR = u + β/ξ · [(n/N_u · (1−α))^(−ξ) − 1]`, `ES = VaR/(1−ξ) + (β − ξu)/(1−ξ)` |
| Prazo para zerar | `dias = |Q| / (p · ADV30)`, para cada participação `p` da config (25% e 100%) |
| Curva de liquidação | `f_i(d) = min(|Q_i|, p · ADV_i · d) / |Q_i|`; `% carteira(d) = Σ|N_i| f_i(d) / Σ|N_i|`; ETF/futuro/câmbio = 1 no 1º dia |
| Simulação de AUM | `Q' = Q · AUM / PL_base`, com `PL_base` = PL da própria carteira escalada (consolidado dos fundos) |
| VaR EWMA do limite | `σ²_t = λ σ²_(t−1) + (1−λ) r_t²`, semente = variância amostral dos primeiros N dias; `VaR = z_α σ_t · 10⁴` bps |
| Exposição | `net = Σ ações + Σ saldo dos grupos`; `gross = Σ|ações| + Σ|saldo dos grupos|` (ETF comprado + futuro vendido se compensam) |
| Resgates | casamento FIFO por cotas; `resgate(h) = Σ resgates em h pregões / PL do dia anterior`; índice de liquidez = `% liquidável em h / quantil 95% do resgate em h` |

## Rodando

```bash
pip install -r requirements.txt          # Python 3.11+ (pandas, numpy, scipy, plotly, pyyaml, pytest)
executar.bat                             # Windows: pipeline completo + abre outputs/relatorio.html
```

O R é opcional (4.x, **nenhum pacote do CRAN**). Sem R, o pipeline usa o espelho Python e pula a paridade.
O `executar.bat` acha o Rscript no PATH, na variável `RSCRIPT` ou nas pastas padrão de instalação.

```bash
export PYTHONPATH=src                    # ou: pip install -e .
python -m risk_engine tudo               # dados -> R -> Python -> paridade -> relatório
python -m risk_engine tudo --sem-r       # só Python
Rscript R/calcular_risco.R config/config.yaml        # só o núcleo R (saída em outputs/r)

# workflow dos rompimentos (alçadas genéricas da config)
python -m risk_engine rompimentos listar
python -m risk_engine rompimentos justificar FUNDO_A__gross --por gestor_1 \
       --texto "hedge reduzido temporariamente" --reenquadramento 2026-07-15
python -m risk_engine rompimentos aprovar FUNDO_A__gross --por risco_1
```

Outros comandos: `gerar-dados --forcar`, `nucleo-r`, `espelho`, `cauda`, `limites [--data AAAA-MM-DD]`,
`resgates`, `paridade`, `relatorio`.

**Entradas** (`config/config.yaml` comenta todos os parâmetros; os CSVs de `exemplos/` são sintéticos, gerados por
`scripts/gerar_dados_sinteticos.py` com a seed da config):

| Arquivo | Colunas |
|---|---|
| `retornos.csv` | `data`, uma coluna de retorno diário por série (vazio = sem histórico) |
| `carteira.csv` | `carteira, ativo, classe, setor, preco, quantidade, notional, exposicao, adv_30d, free_float, short_interest` |
| `nav.csv` | `data, carteira, cota, pl` |
| `exposicoes_hist.csv` | `data, carteira, long_acoes, short_acoes, net_<grupo de netting>` |
| `movimentacoes.csv` | `data, fundo, cotista, tipo (APLICACAO/RESGATE), cotas, valor` |

**Saídas** (`outputs/`): `relatorio.html`; `r/` e `python/` com `risco_resumo`, `risco_componentes`, `piores_dias`,
`liquidez_posicoes`, `liquidez_curva`, `liquidez_resumo` e `liquidez_aum`; `cauda_comparativo`,
`cauda_contribuicao`, `limites_status`, `limites_historico`, `estado_rompimentos.json`, `pendencias_<data>.txt`
(no lugar do e-mail), `resgates_*`, `paridade.csv` e os logs `execucao.log` e `r/execucao_r.log`.

## Estrutura

| Arquivo | Responsabilidade |
|---|---|
| `R/config_yaml.R` | parser mínimo de YAML em base R (a mesma config serve aos dois lados) |
| `R/risco_mercado.R` | faltantes, série da carteira, Euler, VaR/ES gaussiano, EWMA, ES histórico, TE, betas, piores dias |
| `R/risco_liquidez.R` | posições/consolidado, prazo, curva 1..252, resumo e simulação de AUM em laço |
| `R/calcular_risco.R` | orquestração do núcleo, log e CSVs |
| `R/tests/testar_risco.R` | 14 testes com `stopifnot` (inclui uma execução de ponta a ponta) |
| `src/risk_engine/config.py` | YAML para dataclasses, com validação (chave desconhecida é erro) |
| `dados_sinteticos.py` | gerador: t multivariada, regimes de Markov, IPO, carteiras, liquidez, cota/PL e fluxos |
| `mercado.py`, `liquidez.py` | espelho Python do núcleo (mesmas fórmulas e nomes de métricas) |
| `cauda.py` | ES t-Student e EVT/GPD, comparação de métodos e contribuição de cauda por ativo |
| `limites.py`, `rompimentos.py` | métricas, status e modo stop; máquina de estados com trilha de auditoria |
| `resgates.py` | FIFO por cotas, distribuição de permanência, matriz por vértice e cobertura |
| `paridade.py`, `nucleo_r.py` | comparação R x Python; localização e execução do Rscript |
| `relatorio.py`, `pipeline.py`, `__main__.py` | relatório Plotly, orquestração e linha de comando |

**Testes:** `pytest` roda 47 testes: fórmulas fechadas (Euler, ES gaussiano, ES da t por integração numérica, EVT
sobre uma GPD conhecida), as decisões de desenho da tabela abaixo, transições da máquina de estados, um fluxo de
ponta a ponta e, se houver R, a paridade e os testes do núcleo R. `testar.bat` roda tudo no Windows.

## Destaques

- **Validação independente:** o núcleo R e o espelho Python são implementações separadas das mesmas fórmulas. A
  paridade compara cada métrica, contribuição, ponto da curva e linha da simulação de AUM.
- **R sem dependências:** sem PerformanceAnalytics nem RiskPortfolios. As fórmulas estão escritas e testadas.
- **Rótulos derivados dos parâmetros:** o nome `es_7a_99` sai de `janela=1764, confiança=0,99` e não tem como
  divergir do cálculo.
- **Cauda além do gaussiano:** a tabela mostra a razão ES histórico/gaussiano e quando a EVT pode ou não extrapolar.
  O histórico com poucas observações na cauda é sinalizado.
- **Controles auditáveis:** cada transição de um rompimento grava quem, quando e o quê. Há segregação de funções e
  o rompimento volta a exigir justificativa quando o prazo de reenquadramento vence.

## Decisões de desenho

Escolhas feitas para evitar erros clássicos em motores de risco, cada uma coberta por teste:

| Tema | Decisão |
|---|---|
| Liquidez | Participações no ADV explícitas na config (volume negociável = participação × ADV); ETF, futuros e câmbio liquidados no 1º dia, para a curva agregada fechar em 100%; no consolidado as quantidades somam em módulo, porque os fundos disputam o mesmo volume |
| Simulação de AUM | Grade `aum_inicio/fim/passo` gerada por laço, com tamanhos únicos garantidos por teste; fator = AUM ÷ PL da própria carteira escalada, sem variáveis globais |
| Rótulos | O nome de cada cenário (`es_7a_99`) é derivado de janela e confiança e não tem como divergir do cálculo; todos os cenários vão para a saída |
| EWMA | λ na config, um por finalidade; no VaR do limite, a recursão começa depois da janela da semente; `ddof=1` nos dois lados |
| Histórico curto | Política configurável para retornos ausentes: `zero` ou `proxy_beta` (beta × benchmark), já que zerar subestima o ES de janelas longas |
| Tracking error | Calculado com pesos ativos contra um benchmark configurável (não confundir com a vol da carteira) |
| Stress | N piores dias da janela, com os benchmarks do dia, mais a contagem de excedências por cenário |
| Limites e rompimentos | Modo stop com faixas próprias; aprovação só depois da justificativa, com segregação de funções; nova justificativa zera aprovações; prazo vencido reabre o rompimento |
| Resgates | Casamento FIFO por cotas (parciais incluídos), faixa que inclui resgates no mesmo dia, probabilidade por número e por valor, matriz por vértice e cobertura |
| Dados | O núcleo ordena por data e recusa datas repetidas; colunas lidas por nome; nenhuma credencial (entradas por arquivo; uma conexão futura leria variável de ambiente) |

## Limitações conhecidas

- **Hipóteses do paramétrico:** o VaR/ES gaussiano assume normalidade e média zero. A seção de cauda existe para
  mostrar o quanto isso subestima, e o ES histórico com poucas observações na cauda (99,9%+) é pouco confiável.
- **Pesos de hoje no passado:** a série da carteira não reproduz o histórico real de posições. Opções seriam tratadas
  só pelo delta (não há não linearidade).
- **Liquidez simplificada:** participação constante no ADV, sem modelo de impacto de mercado, ADV estacionário e
  derivativos assumidos líquidos no 1º dia. A simulação de AUM escala tudo linearmente.
- **Índice de liquidez dos resgates** aproximado: compara a fração bruta liquidável com o resgate esperado, sem
  exigir liquidação pro rata. A permanência é contada em dias corridos e os vértices em dias úteis.
- **Limites** usam métricas realizadas da cota; o histórico de exposição vem agregado (não posição a posição).
- O estado dos rompimentos é um JSON local (sem controle de concorrência, pensado para um operador).
- O parser YAML do R lê só o subconjunto usado na config e falha com mensagem clara fora dele.
