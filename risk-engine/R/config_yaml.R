# =============================================================================
# Parser mínimo de YAML em base R (sem pacotes), para ler config/config.yaml.
#
# Suporta o subconjunto usado pelo projeto:
#   - mapas em bloco aninhados por indentação de espaços ("chave:" abre um bloco)
#   - escalares: números (inclusive 1.0e-9), true/false, null/~, texto com ou sem aspas
#   - listas inline de escalares: [a, b, c]
#   - comentários iniciados por '#' (no começo da linha ou depois de um espaço)
# Não suporta listas em bloco ("- item"), mapas inline, âncoras nem texto multilinha:
# nesses casos o parser para com erro e o número da linha, em vez de ler errado.
# =============================================================================

.yaml_escalar <- function(txt) {
  txt <- trimws(txt)
  if (txt %in% c("", "null", "Null", "NULL", "~")) return(NA)
  if (grepl('^".*"$', txt) || grepl("^'.*'$", txt)) return(substr(txt, 2, nchar(txt) - 1))
  if (txt %in% c("true", "True", "TRUE")) return(TRUE)
  if (txt %in% c("false", "False", "FALSE")) return(FALSE)
  if (grepl("^[-+]?([0-9]+\\.?[0-9]*|\\.[0-9]+)([eE][-+]?[0-9]+)?$", txt)) return(as.numeric(txt))
  txt
}

.yaml_valor <- function(txt, linha) {
  txt <- trimws(txt)
  if (startsWith(txt, "{")) stop(sprintf("config linha %d: mapas inline {..} não são suportados", linha))
  if (startsWith(txt, "[")) {
    if (!endsWith(txt, "]")) stop(sprintf("config linha %d: lista sem ']'", linha))
    miolo <- trimws(substr(txt, 2, nchar(txt) - 1))
    if (!nzchar(miolo)) return(character(0))
    itens <- lapply(strsplit(miolo, ",", fixed = TRUE)[[1]], .yaml_escalar)
    if (all(vapply(itens, is.numeric, TRUE))) return(unlist(itens))
    if (all(vapply(itens, is.logical, TRUE))) return(unlist(itens))
    return(vapply(itens, function(x) if (is.na(x)) NA_character_ else as.character(x), ""))
  }
  .yaml_escalar(txt)
}

.yaml_atribuir <- function(lista, caminho, valor) {
  if (length(caminho) == 1) {
    lista[caminho] <- list(valor)   # list() preserva NA e vetores; NULL apagaria o elemento
    return(lista)
  }
  sub <- lista[[caminho[1]]]
  if (is.null(sub) || !is.list(sub)) sub <- list()
  lista[[caminho[1]]] <- .yaml_atribuir(sub, caminho[-1], valor)
  lista
}

#' Lê o arquivo YAML (subconjunto acima) e devolve uma lista aninhada.
ler_yaml_simples <- function(arquivo) {
  linhas <- readLines(arquivo, warn = FALSE, encoding = "UTF-8")
  raiz <- list()
  pilha_ind <- -1L                 # indentação de cada bloco aberto
  pilha_cam <- list(character(0))  # caminho de chaves de cada bloco aberto
  for (i in seq_along(linhas)) {
    l <- sub("(^|[[:space:]])#.*$", "", linhas[i])
    l <- sub("[[:space:]]+$", "", l)
    if (!nzchar(trimws(l))) next
    if (grepl("^\t", l)) stop(sprintf("config linha %d: use espaços, não tabulação", i))
    ind <- nchar(l) - nchar(sub("^ +", "", l))
    conteudo <- trimws(l)
    if (startsWith(conteudo, "- ")) stop(sprintf("config linha %d: listas em bloco não são suportadas; use [a, b]", i))
    m <- regmatches(conteudo, regexec("^([^:]+):(.*)$", conteudo))[[1]]
    if (length(m) == 0) stop(sprintf("config linha %d: esperado 'chave: valor'", i))
    chave <- gsub("^[\"']|[\"']$", "", trimws(m[2]))
    valor <- trimws(m[3])
    while (length(pilha_ind) > 1 && pilha_ind[length(pilha_ind)] >= ind) {
      pilha_ind <- pilha_ind[-length(pilha_ind)]
      pilha_cam <- pilha_cam[-length(pilha_cam)]
    }
    caminho <- c(pilha_cam[[length(pilha_cam)]], chave)
    if (!nzchar(valor)) {
      raiz <- .yaml_atribuir(raiz, caminho, list())
      pilha_ind <- c(pilha_ind, ind)
      pilha_cam <- c(pilha_cam, list(caminho))
    } else {
      raiz <- .yaml_atribuir(raiz, caminho, .yaml_valor(valor, i))
    }
  }
  raiz
}

#' Busca cfg$a$b$c com erro claro se a chave não existir (ou devolve `padrao`).
cfg_obter <- function(cfg, ..., padrao) {
  chaves <- c(...)
  x <- cfg
  for (k in chaves) {
    if (!is.list(x) || is.null(x[[k]])) {
      if (!missing(padrao)) return(padrao)
      stop("chave ausente na config: ", paste(chaves, collapse = "."))
    }
    x <- x[[k]]
  }
  x
}
