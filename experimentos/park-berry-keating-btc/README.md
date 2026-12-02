# Bitcoin e a conjectura de Berry-Keating (experimento)

Experimento visual que aplica ao preço do Bitcoin uma analogia com a física-matemática da **conjectura de
Berry-Keating**: a ideia de que os zeros da função zeta de Riemann seriam autovalores de um operador do tipo
*xp*.

1. O log-preço dos últimos 12 meses é centrado e deslocado para 0,5, a "linha crítica" da hipótese de Riemann.
2. O script desenha uma banda de meia-largura `sqrt(E1(1/T)) / 15` em volta dessa linha, onde `E1` é a integral
   exponencial e `T = 252` é o ciclo anual em dias úteis.

> **Não é um modelo de previsão.** As escalas (`0,1` no estado e `15` na banda) são escolhas visuais e não há
> teste estatístico de que a banda tenha poder preditivo. Está aqui como exercício de curiosidade: ciência de
> dados também é saber dizer o que um gráfico *não* prova.

```bash
pip install yfinance numpy scipy matplotlib
python park_berry_keating.py                 # BTC-USD, últimos 365 dias -> btc_estabilidade.png
python park_berry_keating.py --ticker ETH-USD --T 504
pytest                                       # testes das funções puras (sem rede)
```

O que o código mostra: coleta resiliente de dados (novas tentativas com espera crescente e fallback entre APIs do
yfinance), funções puras testáveis separadas da coleta e do gráfico, e parâmetros por linha de comando.

Um próximo passo honesto seria testar a hipótese: medir se a saída da banda antecede algum movimento, por exemplo
retornos ou volatilidade dos dias seguintes, contra uma referência aleatória.
