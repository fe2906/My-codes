# Portfólio: finanças quantitativas, risco e engenharia de dados

Projetos de risco, derivativos, trading sistemático, research quantitativo e automação de back office, em
**Python** e **R**.
*Selected projects in quantitative finance, risk, derivatives and back-office engineering (docs in Portuguese).*

## Risco e derivativos

| Projeto | O que é | Destaques técnicos |
|---|---|---|
| [**risk-engine**](risk-engine/) | Motor de risco de mercado e de liquidez para carteiras long/short: núcleo em R e extensões em Python | VaR e ES por componente (Euler), EWMA, cenários de stress, ES por t-Student e EVT/GPD, prazo de liquidação por ADV, curva de liquidação, simulação de AUM, controle de limites com máquina de estados de rompimentos, matriz de resgate ANBIMA. R e Python batem em 3.712 valores. **47 + 14 testes** |
| [**derivatives-pricing**](derivatives-pricing/) | Precificação com as convenções do mercado brasileiro, em Python e R | Calendário B3 gerado por regra (sem diferenças contra a ANBIMA de 2001 a 2078), DU/252, curva pré flat-forward, spline e Nelson-Siegel, DI1, Black-Scholes, Black-76, gregas, vol implícita e superfície de vol. Usa dados públicos da B3 e é validado contra Hull, Haug e RQuantLib. **175 + 23 testes** |

## Trading sistemático e machine learning

| Projeto | O que é | Destaques técnicos |
|---|---|---|
| [**lgbm-regime-portfolio**](lgbm-regime-portfolio/) | Seleção de ações da B3 com LightGBM, rebalanceamento a cada 5 pregões e re-otimização anual guiada por regime de mercado | Um classificador por ação em walk-forward, Markov switching para escolher o período de otimização, Optuna com validação temporal, filtro de correlação com limite que depende da volatilidade. Refatorado de um script de 1.700 linhas, com prova de equivalência e 9 correções documentadas. **22 testes** |
| [**daytrading-engine**](daytrading-engine/) | Day trading sistemático em futuros da B3 (WDO/WIN): backtest, paper e execução real com o mesmo código | Arquitetura event-driven em 7 camadas, OBI + VPIN, regime por HMM e por TDA, triple-barrier + meta-modelo (López de Prado), Kelly fracionário, risk overlay com kill switch, walk-forward. **382 testes** |
| [**polymarket-arb**](polymarket-arb/) | Scanner read-only de arbitragem e valor em mercados de previsão | Arbitragem estrutural precificada andando o order book real (YES+NO < 1, partições negRisk), interface plugável de fair value, Kelly fracionário |

## Research com dados públicos e alternativos

| Projeto | O que é | Destaques técnicos |
|---|---|---|
| [**cvm-fund-holdings**](cvm-fund-holdings/) | Estima a carteira atual dos maiores fundos de ações a partir dos dados abertos da CVM | Download incremental, look-through de FIC, regressão restrita (w ≥ 0, Σw = 1, ridge em direção à carteira divulgada), backtest walk-forward contra o naïve, fonte de preços plugável. **35 testes** |
| [**edgar-13f**](edgar-13f/) | Monitor de 13F da SEC: o que cada gestora comprou, vendeu, abriu ou zerou no trimestre | Cliente EDGAR com rate limit, parser de InfoTable XML (com a mudança de unidade de 2022), diff trimestral, cadastro de gestoras por busca de CIK, relatório HTML estático |
| [**wheat-monitor**](wheat-monitor/) | Direção esperada do trigo de Chicago em 4 a 13 semanas, com a evidência histórica de cada fator | IC de Spearman com erro Newey-West, validação fora da amostra, clima ponderado por exportação × fase da lavoura (NASA POWER, Open-Meteo), CFTC COT, USDA PSD, imagens NDVI |
| [**pokemon-tcg-quant**](pokemon-tcg-quant/) | Modelo de fatores para o mercado de cartas colecionáveis | Histórico diário, fatores auditáveis (escassez, momentum, regime, liquidez, prêmio de gradação) em 3 horizontes, validação fora da amostra |

## Back office e engenharia

| Projeto | O que é | Destaques técnicos |
|---|---|---|
| [**recon-system**](recon-system/) | Conciliação de carteiras em 3 vias: administrador × sistema interno × broker | FastAPI com front sem build e adapters atrás de interfaces (XML ANBIMA 4.01, banco, API, extrato estilo IBKR). Regras de casamento por ticker, ISIN e radical de futuro; motivo de cada divergência, inclusive diagnóstico de evento corporativo. **94 testes** |
| [**service-supervisor**](service-supervisor/) | Supervisor 24h de bots Python no Windows | PM2 + vigia de batimentos (detecta processo vivo e travado) + guardião no Agendador. Regras de incidente, notificadores plugáveis, painel web somente leitura. **95 testes** |

## Experimentos

| Projeto | O que é |
|---|---|
| [**park-berry-keating-btc**](experimentos/park-berry-keating-btc/) | Analogia visual entre o preço do Bitcoin e a conjectura de Berry-Keating, documentada como **não preditiva** |

## Princípios comuns

- **Nenhum número inventado.** Dado faltante vira `n/d` com aviso; fonte que falha mantém o último dado bom e sinaliza.
- **Testes e validação independente.** Fórmulas conferidas contra valores de livro, implementações em R e Python comparadas
  entre si e refatorações provadas equivalentes ao código original.
- **Segurança por desenho.** Ambiente padrão sempre em simulação, limites de risco que a estratégia não sobrescreve,
  credenciais só por variável de ambiente.

## Dados

Os repositórios trazem código, documentação e **exemplos sintéticos** gerados por script com seed fixa. Dados de mercado
(alguns licenciados), caches, bancos locais e relatórios gerados ficam fora: cada projeto os recria na primeira execução.
