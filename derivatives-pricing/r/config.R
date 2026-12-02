# Parâmetros do pipeline em R (r/main.R). Caminhos relativos à raiz do projeto.
config <- list(
  # NULL = último dia útil antes de hoje; ou "AAAA-MM-DD"
  data_base = NULL,

  curva = list(
    # "b3" (TaxaSwap público) ou "sintetica". A variável de ambiente DERIVBR_OFFLINE=1 força a sintética.
    fonte       = if (nzchar(Sys.getenv("DERIVBR_OFFLINE"))) "sintetica" else "b3",
    tentativas  = 5,           # dias úteis para trás se o arquivo da data ainda não saiu (sai à noite)
    vertices_b3 = "F",         # "F" = vértices fixos (como no script original) ou "todos"
    pasta_cache = "data/b3",   # fora do git (dados da B3 não são redistribuídos)
    timeout_s   = 60,
    metodo      = "flat_forward",   # "flat_forward" (padrão de mercado) ou "spline"
    # Curva SINTÉTICA de reserva (Nelson-Siegel), usada se a B3 falhar ou com fonte = "sintetica".
    # Os mesmos parâmetros geram exemplos/curva_pre_sintetica.csv no lado Python.
    sintetica = list(
      vertices_du = c(1, 21, 42, 63, 126, 189, 252, 378, 504, 756, 1008, 1260, 1764, 2520),
      beta0 = 0.115, beta1 = 0.025, beta2 = -0.020, tau = 1.5
    )
  ),

  # Serviço "Pesquisa por pregão" da B3 (substituiu o ftp://ftp.bmf.com.br, que não responde mais)
  url_b3 = "https://www.b3.com.br/pesquisapregao/download?filelist=%s,",

  opcoes = list(arquivo = "exemplos/opcoes_exemplo.csv"),

  superficie = list(
    # A superfície do script original vinha de um arquivo externo; aqui ela é SINTÉTICA.
    parametros = list(
      dus = c(21, 42, 63, 126, 189, 252, 378, 504),
      deltas = c(0.10, 0.25, 0.35, 0.50, 0.65, 0.75, 0.90),
      vol_curta = 0.34, vol_longa = 0.27, tau = 0.75, inclinacao_1a = 0.06, curvatura = 0.10
    )
  ),

  # Opcional: prêmios de referência de opções de ações publicados pela B3 (arquivo PEaammdd),
  # o gráfico preço x strike do script original. NULL desliga; ex.: list(raiz = "VALE", tipo = "C").
  premios_b3 = NULL,

  saida = list(pasta = "outputs/r")
)
