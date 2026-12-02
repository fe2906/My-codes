# Etapas do pipeline (usadas por r/main.R).

log_info  <- function(...) cat(format(Sys.time(), "%H:%M:%S"), " INFO  ", sprintf(...), "\n", sep = "")
log_aviso <- function(...) cat(format(Sys.time(), "%H:%M:%S"), " AVISO ", sprintf(...), "\n", sep = "")

# Curva pré: TaxaSwap da B3 (tentando dias úteis anteriores) ou, se falhar, a curva sintética.
obter_vertices <- function(config, cal, data_base, raiz) {
  cc <- config$curva
  if (identical(cc$fonte, "b3")) {
    data <- data_base
    for (i in seq_len(cc$tentativas)) {
      res <- tryCatch({
        arq <- baixar_taxa_swap(data, file.path(raiz, cc$pasta_cache), config$url_b3, cc$timeout_s)
        v <- curva_pre_b3(ler_taxa_swap(arq), "PRE", cc$vertices_b3)
        if (v$data[1] != data) stop("arquivo com data ", v$data[1], ", pedida ", data)
        list(vertices = v, data = data,
             fonte = sprintf("B3, TaxaSwap de %s (PRE, vértices %s)", format(data, "%d/%m/%Y"), cc$vertices_b3))
      }, error = function(e) {
        log_aviso("TaxaSwap indisponível em %s: %s", format(data), conditionMessage(e))
        NULL
      })
      if (!is.null(res)) return(res)
      data <- somar_dias_uteis(data, -1L, cal)
    }
    log_aviso("B3 indisponível: usando a curva SINTÉTICA")
  }
  s <- cc$sintetica
  list(vertices = gerar_curva_sintetica(s$vertices_du, s$beta0, s$beta1, s$beta2, s$tau), data = data_base,
       fonte = "curva SINTÉTICA (Nelson-Siegel)")
}

tabela_curva <- function(vertices, passo = 5) {
  ff <- criar_curva(vertices$du, vertices$taxa, "flat_forward")
  sp <- criar_curva(vertices$du, vertices$taxa, "spline")
  du <- seq(1, max(vertices$du), by = passo)
  data.frame(du = du, taxa_flat_forward = taxa_curva(ff, du), taxa_spline = taxa_curva(sp, du),
             termo21_flat_forward = taxa_termo(ff, du, du + 21), termo21_spline = taxa_termo(sp, du, du + 21),
             fator_desconto = fator_desconto(ff, du))
}

# Preço, gregas e vol implícita de cada opção do CSV, com a taxa da curva no prazo de cada uma.
precificar_opcoes <- function(opcoes, curva) {
  linhas <- lapply(seq_len(nrow(opcoes)), function(i) {
    o <- opcoes[i, ]
    T <- o$du / 252
    taxa <- taxa_curva(curva, o$du)
    r <- log1p(taxa)
    if (o$modelo == "black_scholes") {
      g <- gregas_black_scholes(o$subjacente, o$strike, T, r, o$vol, o$dividend_yield, o$tipo)
      s_iv <- o$subjacente; b <- r - o$dividend_yield
    } else if (o$modelo %in% c("black76", "idi")) {
      fwd <- if (o$modelo == "black76") o$subjacente else o$subjacente * (1 + taxa)^(o$du / 252)
      g <- gregas_black76(fwd, o$strike, T, r, o$vol, o$tipo)
      s_iv <- fwd; b <- 0
    } else {
      stop("modelo desconhecido no CSV de opções: ", o$modelo)
    }
    iv <- if (is.na(o$premio_observado)) structure(NA_real_, motivo = "")
          else vol_implicita_uma(o$premio_observado, s_iv, o$strike, T, r, b, o$tipo)
    data.frame(id = o$id, modelo = o$modelo, tipo = o$tipo, du = o$du, taxa_pre = taxa, preco = g$preco,
               delta = g$delta, gamma = g$gamma, vega_1pp = g$vega / 100, theta_du = g$theta / 252,
               rho_1pp = g$rho / 100, premio_observado = o$premio_observado, vol_implicita = as.numeric(iv),
               obs_vol_implicita = attr(iv, "motivo"), stringsAsFactors = FALSE)
  })
  do.call(rbind, linhas)
}
