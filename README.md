# Portfólio — finanças quantitativas em Python

Seleção de projetos de trading sistemático, research quantitativo e dados alternativos.
*Selected Python projects: systematic trading, quantitative research and alternative data (docs in Portuguese).*

| Projeto | O que é | Destaques técnicos |
|---|---|---|
| [**daytrading-engine**](daytrading-engine/) | Sistema de day trading sistemático para futuros da B3 (WDO/WIN): backtest, paper e execução real com o mesmo código | Arquitetura event-driven em 7 camadas, OBI + VPIN, regime por HMM e por TDA, triple-barrier + meta-modelo (López de Prado), Kelly fracionário, risk overlay com kill switch, walk-forward. **382 testes** |
| [**lgbm-regime-portfolio**](lgbm-regime-portfolio/) | Seleção de ações da B3 com LightGBM, rebalanceamento a cada 5 pregões e re-otimização anual guiada por regime de mercado | Um classificador por ação em walk-forward, Markov switching para escolher o período de otimização, Optuna com validação temporal, filtro de correlação com limite dependente da volatilidade. Refatorado a partir de um script de 1.700 linhas, com prova de equivalência e 9 correções documentadas. **22 testes** |
| [**wheat-monitor**](wheat-monitor/) | Direção esperada do trigo de Chicago em 4–13 semanas, com a evidência histórica de cada fator | Teste de fatores com IC de Spearman e erro Newey-West, validação fora da amostra, índice de clima ponderado por exportação × fase da lavoura (NASA POWER, Open-Meteo), CFTC COT, USDA PSD, imagens de satélite NDVI |
| [**edgar-13f**](edgar-13f/) | Monitor de 13F da SEC: o que cada gestora comprou, vendeu, abriu ou zerou no trimestre | Cliente EDGAR com rate limit, parser de InfoTable XML (com a mudança de unidade de 2022), diff q-o-q, cadastro de gestoras por busca de CIK, relatório HTML estático com autocomplete |
| [**polymarket-arb**](polymarket-arb/) | Scanner read-only de arbitragem e valor em mercados de previsão | Arbitragem estrutural precificada andando o order book real (YES+NO < 1, partições negRisk), interface plugável de fair value, Kelly fracionário, testes |
| [**pokemon-tcg-quant**](pokemon-tcg-quant/) | Modelo de fatores para o mercado de cartas colecionáveis | Pipeline de dados com histórico diário, fatores auditáveis (escassez, momentum, regime de tendência, liquidez, prêmio de gradação) em 3 horizontes, validação fora da amostra, relatório HTML |

## Princípios comuns

- **Nenhum número inventado.** Dado faltante vira `n/d` com aviso; fonte que falha mantém o último dado bom e sinaliza.
- **Fatores precisam passar em teste** antes de entrar num score, e os limites do teste ficam explícitos no relatório.
- **Segurança por desenho** em tudo que executa: ambiente padrão sempre em simulação, limites de risco que a estratégia não sobrescreve.
- **Credenciais só por variável de ambiente.** Nenhuma chave no código.

## Dados

Os repositórios contêm apenas código e documentação. Dados de mercado (alguns licenciados, como Bloomberg),
caches, bancos locais e relatórios gerados ficam fora: cada projeto os recria na primeira execução. A única
exceção é um arquivo de preços **sintético** no `lgbm-regime-portfolio`, para rodar o projeto sem dados licenciados.
