# derivatives-pricing

Precificação de derivativos com as **convenções do mercado brasileiro**: calendário de dias úteis gerado por
regra, contagem DU/252, curva pré da B3 com interpolação flat-forward, futuro de DI1, Black-Scholes com
dividend yield, Black-76, gregas, volatilidade implícita e superfície de volatilidade.

Duas partes:
- **`python/`**: biblioteca nova (`derivbr`), escrita do zero, com 175 testes.
- **`r/`**: reorganização de três scripts meus de 2019 (curva da BM&F, opções e superfície de vol), agora
  em R base, sem dependências, com 23 testes e 10 problemas do original documentados e corrigidos.

As duas implementações são conferidas uma contra a outra: em 2.000 opções sorteadas, preço e gregas batem
até 5e-13.

## Destaques

- **Validado contra referências externas:** valores de livro (Hull e Haug) para Black-Scholes, Black-76,
  dividend yield e gregas; gregas analíticas contra diferenças finitas; implementação em R igual ao
  `RQuantLib::EuropeanOption` até 1e-8 (teste opcional, roda se o pacote estiver instalado).
- **Calendário sem lista de feriados no código:** fixos + móveis a partir da Páscoa. Conferido contra o
  calendário da ANBIMA: nenhuma diferença em dias de semana de 2001 a 2078, incluindo o 20/11, que é
  feriado nacional só a partir de 2024.
- **Dados públicos da B3, com as pegadinhas tratadas:** o FTP antigo da BM&F morreu. O serviço atual
  responde HTTP 200 com um zip vazio quando não há arquivo, e o arquivo vem dentro de um executável
  autoextraível, cujo zip interno é lido **sem executar nada**. Se a B3 não responde, o projeto usa uma curva
  sintética e avisa.
- **Nenhum número inventado:** quando não existe vol que explique um prêmio (fora dos limites de não
  arbitragem), a vol implícita sai como `n/d`, com o motivo.

## Rodando

```bat
executar.bat            :: Windows: testes Python e R, demonstrações, paridade R x Python; abre o relatório
executar.bat --offline  :: idem, sem baixar a curva da B3 (usa a curva sintética)
```

Ou, passo a passo (Python 3.10+ e R 4.x, só o R base):

```bash
pip install -e "python[dev]"                       # ou: pip install -r python/requirements.txt
pytest python/tests                                # 175 testes
python -m derivbr --config python/config.yaml      # demonstração -> outputs/python/relatorio.html
Rscript r/tests/testar.R                           # 23 testes em R base
Rscript r/main.R                                   # pipeline R -> outputs/r/ (curva, opções, superfície)
python python/scripts/paridade_r_python.py         # R x Python: 2.000 opções + curva em 3.001 prazos
```

O relatório HTML traz a curva pré nos dois métodos de interpolação, as taxas a termo, PU e DV01 dos próximos
DI1, as opções de exemplo com gregas e vol implícita, a superfície de vol em 3D, o smile por strike e os
feriados do ano.

### Uso da biblioteca

```python
from datetime import date
from derivbr import CalendarioBR, CurvaPre, black_scholes, gregas_black_scholes, vol_implicita

cal = CalendarioBR()
hoje = date(2026, 12, 1)
curva = CurvaPre.de_di1(hoje, ["F27", "N27", "F28", "F29"], [0.1350, 0.1340, 0.1300, 0.1250],
                        cal, taxa_curta=0.1365)            # taxas hipotéticas
du = cal.dias_uteis(hoje, date(2027, 3, 1))                # 60 DU
r = curva.taxa_continua(du)                                # ln(1 + taxa pré no prazo)
preco = black_scholes(S=50, K=52, T=du / 252, r=r, sigma=0.30, q=0.02, tipo="call")
gregas = gregas_black_scholes(50, 52, du / 252, r, 0.30, 0.02, "call")
vol_implicita(preco, 50, 52, du / 252, r, q=0.02)          # 0.30
```

## Convenções e fórmulas

| Tema | Convenção |
|---|---|
| Prazo | dias úteis (DU) entre a data-base (exclusive) e o vencimento (inclusive); `T = DU/252` |
| Taxa pré | exponencial base 252: fator `(1 + taxa)^(DU/252)`; nas fórmulas de opção, `r = ln(1 + taxa)`, de modo que `e^(-rT)` é exatamente o desconto da curva |
| DI1 | `PU = 100.000 / (1 + taxa)^(DU/252)`; vencimento no 1º dia útil do mês (F27 = 04/01/2027); DV01 pela derivada analítica |
| Flat-forward 252 | `ln f` linear em DU entre vértices, ou seja, taxa a termo constante entre eles. Antes do 1º vértice vale a taxa dele; depois do último, a última taxa a termo |
| Spline (alternativa) | spline cúbica natural nas taxas, taxa constante fora dos vértices. É suave na taxa à vista, mas a taxa a termo oscila (o relatório mostra) |
| Opções | Black-Scholes generalizado com custo de carregamento `b`: `b = r - q` (Merton, dividend yield contínuo) e `b = 0` (Black-76, opção sobre futuro) |
| Gregas | analíticas. Vega por 1,00 de vol, theta por ano (`-dV/dT`), rho por 1,00 de taxa. No relatório: vega e rho por 1 p.p., theta por DU |
| Vol implícita | Brent em [0,01%, 500%], depois de checar `max(intrínseco descontado, 0) < prêmio < limite superior` |
| Calendário | feriados fixos (01/01, 21/04, 01/05, 07/09, 12/10, 02/11, 15/11, 20/11 desde 2024, 25/12) + Carnaval (P-48, P-47), Sexta-feira Santa (P-2) e Corpus Christi (P+60), com P = Páscoa (Meeus/Jones/Butcher) |

Casos especiais do calendário: Carnaval e Corpus Christi são ponto facultativo na lei, mas sem liquidação
financeira, então entram (é o calendário da ANBIMA). A Quarta-feira de Cinzas é dia útil. Feriado em fim de
semana não é transferido (em 2019 a Páscoa caiu em 21/04). O calendário de **pregão** da B3 tem fechamentos
que não mudam a contagem de DU (24/12 e o último dia útil do ano): passe essas datas em `feriados_extras`.

## Estrutura

```
derivatives-pricing/
├── executar.bat              tudo em 1 clique
├── exemplos/                 entradas SINTÉTICAS: curva pré, superfície de vol, opções hipotéticas
├── python/
│   ├── config.yaml           parâmetros da demonstração (comentados)
│   ├── src/derivbr/          a biblioteca
│   ├── scripts/              gerar_exemplos.py, paridade_r_python.py
│   └── tests/                pytest
└── r/
    ├── config.R  main.R  carregar.R  paridade.R
    ├── R/                    funções: calendario, fonte_b3, curva_pre, opcoes, superficie_vol, graficos, pipeline
    └── tests/testar.R        testes em R base
```

| Módulo (`derivbr`) | Responsabilidade |
|---|---|
| `calendario.py` | feriados por regra, dias úteis, somar DU, ajustes (seguinte, anterior, seguinte modificado) |
| `di1.py` | PU <-> taxa, DV01, código <-> vencimento, próximos contratos |
| `curva.py` | `CurvaPre`: flat-forward e spline, fator de desconto, taxa a termo, montagem por DI1, Nelson-Siegel |
| `black_scholes.py` | Black-Scholes-Merton e Black-76 com gregas analíticas, vetorizados |
| `vol_implicita.py` | Brent com limites de não arbitragem; devolve o motivo quando não há solução |
| `superficie.py` | superfície em (DU, delta): sintética, interpolação, vol por strike (ponto fixo no delta), gráfico 3D |
| `idi.py` | opção sobre IDI num modelo simples (ver limitações) |
| `fonte_b3.py` | download e parser do arquivo TaxaSwap da B3 |
| `demo.py`, `relatorio.py` | demonstração de ponta a ponta e relatório HTML |

## Dados

- **Curva:** arquivo público TaxaSwap da B3, baixado na hora pelo serviço *Pesquisa por pregão*
  (`https://www.b3.com.br/pesquisapregao/download?filelist=TSaammdd.ex_,`) para `data/b3/`, que fica fora do
  git. O arquivo do dia só sai à noite, então o código tenta até 5 dias úteis para trás. A curva usada é a
  DI x pré (`PRE`), cotada em % a.a., base 252.
- **O FTP antigo** (`ftp://ftp.bmf.com.br/TaxasSwap/`, usado pelo script de 2019) não responde mais: a
  conexão abre, mas o servidor não envia o cabeçalho FTP.
- **Superfície de vol:** a B3 publicava uma superfície de vol de ações (arquivo `VE`), que hoje volta vazia.
  O projeto usa uma superfície **sintética** paramétrica.
- **`exemplos/`:** só dados sintéticos, gerados por `python/scripts/gerar_exemplos.py` (determinístico). Os
  testes em R conferem que o gerador em R produz a mesma curva e a mesma superfície.

## Da versão original (R, 2019) para esta

Os três scripts originais baixavam arquivos da bolsa por FTP, interpolavam a curva com `spline()` e plotavam
prêmios de opções e uma superfície de vol lida de um arquivo local, com caminhos fixos e funções misturadas
a código solto. A versão
nova separa configuração, funções e script principal, troca as dependências (tidyverse, plotly, bizdays,
quantmod, RQuantLib) por R base e acrescenta testes.

**Problemas encontrados na revisão:**

| # | Original | Problema | Agora |
|---|---|---|---|
| 1 | `curvasbmf.R:43-44` | o sinal da taxa é lido e nunca aplicado: taxas negativas (comuns no cupom cambial) viram positivas | sinal aplicado, com teste |
| 2 | `curvasbmf.R:134` | `read.opt.eq` baixa o arquivo de **vol** (`get.sup.vol.eq`) quando a data não bate e chama a si mesma: o arquivo de prêmios nunca é atualizado e a recursão não termina | download genérico por prefixo de arquivo |
| 3 | `curvasbmf.R:25, 55, 75, 94, 115` | os downloads (`download.file`, linhas 15, 67 e 107) rodam fora do `try`: arquivo inexistente derruba o script com erro cru (a mensagem da linha 30 quase nunca aparece). As recursões das linhas 56, 95 e 135 não param se a bolsa devolver outra data | erro claro, cache, até N dias úteis para trás e curva sintética de reserva |
| 4 | `curvasbmf.R:77, 117` | se a segunda leitura falha, `colnames<-` roda sobre o objeto de erro e falha antes do tratamento previsto | leitura validada |
| 5 | `options_Pricing.R:10-12` | `getQuote` devolve a cotação corrente (`from`/`to` são argumentos do `getSymbols` e aqui são ignorados), então o "preço na data" era sempre o de agora. Além disso, `as.numeric` de um erro vira `NA` numérico, e o `NULL` de falha nunca acontece | sem cotação externa |
| 6 | `options_Pricing.R:21` | curva interpolada com `spline()` (método "fmm") em dias corridos, extrapolando o polinômio. O mercado usa flat-forward em DU/252 | flat-forward 252 (padrão) ou spline natural com taxa constante nas pontas |
| 7 | `options_Pricing.R:1` | carrega RQuantLib, mas nada é precificado (o script só plota prêmios) | Black-Scholes, Black-76, gregas e vol implícita em R base, iguais ao RQuantLib |
| 8 | `options_Pricing.R:44` | `scale_fill_brewer` aplicado a uma estética de cor (`colour`): não tem efeito | paleta fixa por vencimento |
| 9 | `VolSurface.R:19-28` | eixos com `unique()` sem ordenar (a superfície "dobra" se o arquivo vier fora de ordem), dois loops com `filter` por célula, e par ausente vira `NA` em silêncio | `tapply`, eixos ordenados, erro se faltar par |
| 10 | todos | caminhos absolutos de rede, pacotes carregados sem uso (`VolSurface.R:1-3`), `print` como log | caminhos relativos à raiz, `config.R`, só R base |

O gráfico de prêmio x strike do `options_Pricing.R` continua disponível (`premios_b3` em `r/config.R`), lendo
o arquivo público de prêmios de referência da B3, que segue publicado.

## Testes

- **Python (175):** valores do Hull e do Haug; paridade put-call (Black-Scholes com dividend yield e
  Black-76); as 5 gregas contra diferenças finitas nos dois modelos; ida e volta da vol implícita numa grade
  (dentro, no e fora do dinheiro, prazos de 0,05 a 2 anos, vol de 8% a 120%) e os casos sem solução;
  Páscoa e feriados de anos conhecidos, DU por ano, ajustes e somas de dias úteis; a curva reproduz os
  vértices nos dois métodos e tem termo constante entre vértices no flat-forward; DI1; parser do TaxaSwap e
  leitura do autoextraível com dados sintéticos, sem rede; e o fluxo completo da demonstração, offline.
- **R (23):** a mesma lógica em R base, mais a comparação opcional com o RQuantLib.
- **Paridade R x Python:** diferença máxima de 5e-13 em preço e gregas, 2e-10 na vol implícita (tolerância
  dos solvers) e 6e-16 na curva.

## Limitações

- Só opções europeias. Parte das opções de ações da B3 é americana, e dividendos entram como yield
  contínuo, sem dividendos discretos.
- A opção sobre IDI usa a vol do **nível** do índice num Black-76 simples. O mercado cota vol de taxa e a B3
  usa modelo próprio; a conversão não está implementada.
- A superfície de vol é interpolada bilinearmente na própria vol, sem checagem de arbitragem de calendário ou
  de borboleta.
- A curva vem pronta da B3 (não há bootstrap de DI1 com ajuste de convexidade). Além disso, a base 252 da
  curva `PRE` segue a convenção documentada da B3 e não foi conferida contra uma segunda fonte.
- O calendário segue as regras atuais. Para datas antigas (antes de 1980, por exemplo) a lista de feriados
  era outra.
- A fonte da B3 é pública e gratuita, mas sem garantia de formato ou endereço. Por isso o projeto tem
  fallback sintético e o modo `--offline`.
