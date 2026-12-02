# Exemplo sintético

Tudo nesta pasta é **fictício** e foi gerado por `scripts/gerar_exemplo_sintetico.py` (seed fixa, bytes
idênticos a cada geração). Serve para rodar o pipeline e os testes sem internet. O resultado não diz nada
sobre fundos reais.

| Arquivo | Conteúdo |
|---|---|
| `precos_sinteticos.csv` | preços diários de 13 ativos fictícios (formato largo) |
| `cvm/registro_fundo_classe.zip` | cadastro no layout CVM 175 (`registro_classe.csv`, `registro_fundo.csv`) |
| `cvm/cda_fi_AAAAMM.zip` | carteiras mensais (blocos 2, 4, 7, CONFID e PL), jul/2024 a abr/2025 |
| `cvm/inf_diario_fi_AAAAMM.zip` | cotas diárias, jun/2024 a jun/2025 |

Os zips têm os mesmos nomes, colunas, separador (`;`) e codificação (latin1) dos arquivos de
`dados.cvm.gov.br`, então o pipeline usa exatamente o mesmo código da execução real (`cvm.origem: local`).

**O que o mundo simulado exercita:** FIC aplicado em dois fundos de tamanhos diferentes, fundo misto (ações +
cotas), classe com duas subclasses de cotas em escalas diferentes no informe diário, posições sob sigilo
(CONFID), unit, BDR, ação no exterior informada com código de bolsa (`ZZZZ UN`), ativo sem preço, linhas que
precisam ser descartadas (debênture, opção, aluguel tomado, fundo offshore), um mês de CDA parcial e
"outros ativos" que deixam a cota com ruído em relação à cesta de ações.

**Para não confundir com dados reais:** os tickers terminam em `XX` (`AXXA3`, `KXXK11`...), os CNPJs têm o
dígito verificador propositalmente errado (não existem na Receita) e nomes e gestoras são genéricos.

## Formato do arquivo de preços (`precos.fonte: csv`)

Qualquer provedor pode ser usado exportando para um destes formatos (separador `,` ou `;`, decimal com ponto,
datas `AAAA-MM-DD`). Os códigos devem ser iguais aos das carteiras da CVM: `PETR4`, `TAEE11`, `AAPL34`, e
ações no exterior como `SÍMBOLO PAÍS` (`AAPL US`, `RIO LN`).

```text
largo                          longo
data,PETR4,VALE3,AAPL US       data,ticker,preco
2025-01-02,37.10,55.20,243.8   2025-01-02,PETR4,37.10
2025-01-03,37.45,,244.1        2025-01-02,VALE3,55.20
```

Use preços **ajustados por proventos e desdobramentos**: a cota do fundo incorpora os dividendos recebidos,
e com preço sem ajuste a data ex vira um retorno negativo que a cota não teve.
