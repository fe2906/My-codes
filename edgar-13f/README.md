# edgar13f — Monitor de 13F das gestoras US

Baixa relatórios 13F-HR da SEC EDGAR para uma lista curada de gestoras,
detecta o que cada uma **aumentou, reduziu, abriu ou zerou** trimestre-a-trimestre,
e gera um **relatório HTML único** com 3 abas: visão geral, por gestora, por ativo.

- **Incremental**: só baixa filings que ainda não estão no DB.
- **Diário**: pode ser agendado no Task Scheduler do Windows.
- **Seleção**: roda todas, uma só, ou um subconjunto.
- **Cadastro inteligente**: comando `add` busca a SEC pelo nome e te mostra
  os candidatos com CIK pra escolher — não precisa caçar CIK manualmente.

## Instalação

```bash
cd edgar-13f
python -m pip install -r requirements.txt
export SEC_USER_AGENT="Seu Nome seu.email@exemplo.com"   # PowerShell: $env:SEC_USER_AGENT = "..."
python edgar13f.py init
```

## Comandos da CLI

```powershell
# Status & cadastro
python edgar13f.py list                          # gestoras cadastradas
python edgar13f.py verify                        # valida cada CIK contra a SEC
python edgar13f.py add --name "berkshire"        # busca SEC + interativo
python edgar13f.py remove --slug berkshire

# Análise
python edgar13f.py run                                  # todas as gestoras
python edgar13f.py run --manager berkshire              # uma só
python edgar13f.py run --managers "berkshire,citadel"   # várias

# Relatório (re-gera HTML a partir do DB sem ir na SEC)
python edgar13f.py report
python edgar13f.py report --n-top-assets 80   # mais ativos na aba "Por ativo"
```

## Setup inicial

1. **User-Agent SEC**: defina a variável de ambiente `SEC_USER_AGENT` com seu nome/e-mail,
   ou passe `--user-agent "Seu Nome seu@email.com"` em cada comando.

2. **Cadastre as gestoras** (a lista curada inicial está em `managers.yaml`,
   carregada automaticamente no `init`). Pra adicionar novas:

   ```powershell
   python edgar13f.py add --name "tudor"
   ```

   Vai mostrar uma lista numerada com nome, CIK, nº de 13Fs e slug sugerido.
   Você escolhe o número, confirma o slug, e a gestora entra no DB.

3. **Valide os CIKs**:
   ```powershell
   python edgar13f.py verify
   ```

## Relatório HTML

Cada run (ou `report`) gera um arquivo único em `reports/YYYY-MM-DD_HHMMSS.html`
com 3 abas navegáveis:

- **Visão geral** — cards de totais (gestoras, filings, mudanças), resumo do
  último run, tabela dos filings mais recentes.
- **Por gestora** — selecionador de gestora; pra cada uma:
  - Cards de header (período, # posições, portfolio 13F, data filed).
  - Top 30 posições com barra de % portfólio e Δ q-o-q.
  - Subabas de movimentos: Novas / Aumentos / Reduções / Exits, ordenados
    por |Δ valor|, mostrando Δ shares, Δ %, Δ valor e Δ % do portfólio.
- **Por ativo** — selecionador com os top 50 ativos por número de gestoras detendo;
  pra cada um, lista todas as gestoras com posição naquele CUSIP, ranking por
  % portfólio, com gráficos de barra e agregados de Long / Calls / Puts.

Não precisa de servidor — é um único arquivo HTML estático, abre em qualquer
browser, pode ser enviado por email ou versionado.

## Agendar diariamente (Windows Task Scheduler)

```powershell
# use o python.exe (com caminho explícito) do ambiente que tem as dependências
$dir     = "C:\caminho\para\edgar-13f"
$action  = New-ScheduledTaskAction -Execute "python.exe" `
    -Argument "$dir\edgar13f.py run" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -Daily -At 09:00
Register-ScheduledTask -TaskName "edgar13f-daily" -Action $action -Trigger $trigger
```

## Estrutura

```
edgar13f/
├── edgar13f.py          # CLI (init/list/verify/add/remove/run/report)
├── pipeline.py          # Núcleo do run
├── db.py                # SQLite schema + queries
├── edgar.py             # Cliente SEC EDGAR (rate limit 8 req/s)
├── sec_search.py        # Busca CIK por nome / ticker → empresa
├── analytics.py         # Agregações: portfolio_snapshot, cross_manager_exposure
├── parser.py            # Parse InfoTable XML
├── diff.py              # Comparação q-o-q
├── report.py            # Geração HTML consolidado (3 abas)
├── managers.yaml        # Lista inicial de gestoras
├── requirements.txt
├── 13f.db               # SQLite (criado no init)
├── cache/               # XMLs baixados + cache de buscas SEC (TTL 7 dias)
└── reports/             # HTML por run
```

## Notas técnicas

- **Rate limit SEC**: limita a 8 req/s (margem sob o teto de 10).
- **Unidades**: até 2022 a SEC reportava `value` em milhares de USD; depois
  mudou para USD inteiro. `parser.py` detecta pelo `filed_date`.
- **Amendments (13F-HR/A)**: tratados como filings separados; o q-o-q usa só
  filings não-amendment como base.
- **NET % é "% do portfólio 13F"**, não AUM real: o 13F só reporta US equities
  + opções listadas + ADRs + warrants. Para gestoras predominantemente long
  em US equities (Berkshire, Baupost, Pershing, Coatue, Tiger), bate bem.
  Para multi-strategy / quant / macro (Bridgewater, Renaissance, Citadel),
  o "total 13F" é uma fração pequena do AUM real — interprete com cuidado.
- **`index.json` da SEC dá 404 em alguns filings publicados** (intermitente
  ou persistente: o 13G/A do BNY de 22/10/2026 seguia 404 em 24/11). Por isso
  `sec_filings.find_xml_doc` usa direto o XML do primary document (vem no feed
  `submissions`; o caminho `xsl.../primary_doc.xml` é a versão renderizada, e o
  XML cru fica na raiz com o mesmo nome), e `edgar.filing_index` recorre ao
  `<accession>-index.htm` quando o `index.json` dá 404.
- **Comentários XML**: no lxml, comentários têm `.tag` = função, não string.
  `_strip_ns` (em `parser.py` e `sec_filings.py`) ignora esses nós. Antes do
  guard, ~100 filings 13D/G quebravam com `cython_function_or_method is not
  ... iterable`.
- **Filings que falham não são gravados**, então o próximo run tenta de novo
  sozinho (o incremental compara com o que já está no DB).
- **CIKs errados no cadastro**: em 24/11/2026, **25 das 102 gestoras nunca
  tiveram filing no DB**. Quatro dão 404 na SEC (`gmo`, `moore_capital`,
  `ontario_teachers`, `ruane_cunniff`); as outras apontam para entidades sem
  13F-HR. **Não rode `auto-fix-ciks` sem `--dry-run`**: das 8 propostas de
  24/11, 6 eram outra empresa (Brown Advisory → Brown Brothers Harriman 2009,
  PIMCO → PIMCO Advisors 2001, Glenview → Glenview State Bank...). Só
  `brevan_howard` → 1512857 e `schonfeld` → 1665241 pareciam certas (13F de
  16/11/2026). Corrigir à mão, conferindo nome e data do último 13F.
- **CUSIP → ticker**: o 13F traz CUSIP + nome do issuer; ticker não vem.
  A busca "por ativo" funciona via nome do issuer (substring) ou ticker
  reverso usando `company_tickers.json` da SEC.
