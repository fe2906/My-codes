# Arquivos públicos da B3: TaxaSwap (curvas referenciais) e PE (prêmios de referência de opções de ações).
#
# O script original baixava de ftp://ftp.bmf.com.br/..., que não responde mais (a conexão abre, mas o servidor
# não manda o cabeçalho FTP). Os mesmos arquivos saem hoje pelo serviço "Pesquisa por pregão" (HTTPS):
#   https://www.b3.com.br/pesquisapregao/download?filelist=TSaammdd.ex_,
# A resposta é um zip com o .ex_, um executável autoextraível do Windows que contém um zip. O unzip() do R lê
# esse zip interno direto, SEM executar nada. Sem arquivo para a data (feriado, fim de semana, antes da
# publicação no fim do dia) a B3 responde HTTP 200 com um zip vazio de 22 bytes.
# A superfície de vol de ações (VEaammdd), que o script original também lia, não é mais publicada (zip vazio).

baixar_arquivo_b3 <- function(prefixo, data, destino, url_modelo, timeout = 60) {
  if (file.exists(destino) && file.size(destino) > 0) return(destino)   # cache
  nome <- sprintf("%s%s.ex_", prefixo, format(as.Date(data), "%y%m%d"))
  url <- sprintf(url_modelo, nome)
  zip_tmp <- tempfile(fileext = ".zip")
  dir_tmp <- tempfile("b3_")
  dir.create(dir_tmp)
  on.exit(unlink(c(zip_tmp, dir_tmp), recursive = TRUE), add = TRUE)
  op <- options(timeout = timeout)
  on.exit(options(op), add = TRUE)
  tryCatch(utils::download.file(url, zip_tmp, mode = "wb", quiet = TRUE),
           error = function(e) stop("falha ao baixar ", url, ": ", conditionMessage(e), call. = FALSE),
           warning = function(w) stop("falha ao baixar ", url, ": ", conditionMessage(w), call. = FALSE))
  conteudo <- tryCatch(utils::unzip(zip_tmp, list = TRUE), error = function(e) NULL)
  if (is.null(conteudo) || nrow(conteudo) == 0)
    stop("a B3 não tem ", nome, " (zip vazio: fim de semana, feriado ou arquivo ainda não publicado)", call. = FALSE)
  utils::unzip(zip_tmp, files = conteudo$Name[1], exdir = dir_tmp)
  ex <- file.path(dir_tmp, conteudo$Name[1])
  internos <- utils::unzip(ex, list = TRUE)            # zip embutido no autoextraível
  txt <- internos$Name[grepl("\\.txt$", internos$Name, ignore.case = TRUE)][1]
  if (is.na(txt)) stop("arquivo ", nome, " sem .txt dentro", call. = FALSE)
  utils::unzip(ex, files = txt, exdir = dir_tmp)
  dir.create(dirname(destino), recursive = TRUE, showWarnings = FALSE)
  file.copy(file.path(dir_tmp, txt), destino, overwrite = TRUE)
  destino
}

baixar_taxa_swap <- function(data, pasta, url_modelo, timeout = 60) {
  destino <- file.path(pasta, sprintf("TaxaSwap_%s.txt", format(as.Date(data), "%Y%m%d")))
  baixar_arquivo_b3("TS", data, destino, url_modelo, timeout)
}

# Layout de largura fixa (72 colunas). A taxa tem sinal na coluna 52: o script original o ignorava, o que
# transformava taxas negativas (cupom cambial, por exemplo) em positivas.
ler_taxa_swap <- function(arquivo_ou_linhas) {
  linhas <- if (length(arquivo_ou_linhas) == 1 && file.exists(arquivo_ou_linhas))
    readLines(arquivo_ou_linhas, encoding = "latin1", warn = FALSE) else arquivo_ou_linhas
  linhas <- linhas[nzchar(trimws(linhas))]
  if (any(nchar(linhas, type = "bytes") < 72)) stop("linha com menos de 72 caracteres: não parece um TaxaSwap")
  campo <- function(a, b) trimws(substring(linhas, a, b))
  sinal <- campo(52, 52)
  if (!all(sinal %in% c("+", "-"))) stop("campo de sinal inesperado no TaxaSwap")
  data.frame(
    data        = as.Date(campo(12, 19), "%Y%m%d"),
    cod_curva   = campo(20, 21),
    cod_taxa    = campo(22, 26),
    descricao   = campo(27, 41),
    dc          = as.integer(campo(42, 46)),
    du          = as.integer(campo(47, 51)),
    taxa        = ifelse(sinal == "-", -1, 1) * as.numeric(campo(53, 66)) / 1e7,   # % a.a.
    fixo_movel  = campo(67, 67),
    cod_vertice = as.integer(campo(68, 72)),
    stringsAsFactors = FALSE
  )
}

# Vértices da curva (taxa em decimal). A DI x pré do TaxaSwap é exponencial base 252.
curva_pre_b3 <- function(dados, codigo = "PRE", vertices = "F") {
  sel <- dados[dados$cod_taxa == codigo, , drop = FALSE]
  if (vertices == "F") sel <- sel[sel$fixo_movel == "F", , drop = FALSE]
  else if (vertices != "todos") stop("vertices deve ser 'F' ou 'todos'")
  if (nrow(sel) == 0) stop("curva ", codigo, " não encontrada no arquivo")
  sel <- sel[sel$du > 0, , drop = FALSE]
  sel <- sel[order(sel$du), , drop = FALSE]
  sel <- sel[!duplicated(sel$du), , drop = FALSE]
  if (length(unique(sel$data)) != 1) stop("arquivo com mais de uma data")
  data.frame(data = sel$data, du = sel$du, dc = sel$dc, taxa = sel$taxa / 100)
}

# ---- Prêmios de referência de opções de ações (arquivo PEaammdd), usados no gráfico do script original ----
baixar_premios_referencia <- function(data, pasta, url_modelo, timeout = 60) {
  destino <- file.path(pasta, sprintf("PE_%s.txt", format(as.Date(data), "%Y%m%d")))
  baixar_arquivo_b3("PE", data, destino, url_modelo, timeout)
}

ler_premios_referencia <- function(arquivo) {
  linhas <- readLines(arquivo, warn = FALSE)
  data_arq <- as.Date(trimws(linhas[1]), "%Y%m%d")
  df <- utils::read.table(text = linhas[-1], sep = ";", stringsAsFactors = FALSE,
                          col.names = c("ativo", "tipo", "estilo", "vencimento", "strike", "premio", "vol"))
  df$vencimento <- as.Date(as.character(df$vencimento), "%Y%m%d")
  df$data <- data_arq
  df
}
