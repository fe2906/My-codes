# =============================================================================
# Núcleo R do risk-engine: risco de mercado e de liquidez.
#
# Uso:  Rscript R/calcular_risco.R [config.yaml] [pasta_saida]
#   config.yaml  padrão: config/config.yaml
#   pasta_saida  padrão: <saida.pasta>/r  (os testes usam uma pasta temporária)
#
# Saídas (CSV): risco_resumo, risco_componentes, piores_dias, liquidez_posicoes,
#               liquidez_curva, liquidez_aum, liquidez_resumo e execucao_r.log.
# Só base R: nenhum pacote do CRAN é necessário.
# =============================================================================

# pasta dos fontes R: quem dá source() neste arquivo (os testes) pode definir .pasta_r antes
if (!exists(".pasta_r")) {
  .arg_file <- grep("^--file=", commandArgs(trailingOnly = FALSE), value = TRUE)
  .pasta_r <- if (length(.arg_file)) dirname(normalizePath(sub("^--file=", "", .arg_file[1]))) else file.path(getwd(), "R")
}
for (.f in c("config_yaml.R", "utilitarios.R", "risco_mercado.R", "risco_liquidez.R")) {
  source(file.path(.pasta_r, .f), encoding = "UTF-8")
}

executar_nucleo <- function(arquivo_config, pasta_saida = NULL) {
  t0 <- Sys.time()
  cfg <- ler_yaml_simples(arquivo_config)
  raiz <- normalizePath(file.path(dirname(normalizePath(arquivo_config)), ".."))
  caminho <- function(p) if (grepl("^([A-Za-z]:|/|\\\\)", p)) p else file.path(raiz, p)
  if (is.null(pasta_saida)) pasta_saida <- file.path(caminho(cfg_obter(cfg, "saida", "pasta")), "r")
  dir.create(pasta_saida, showWarnings = FALSE, recursive = TRUE)
  log_iniciar(file.path(pasta_saida, "execucao_r.log"))
  log_info("núcleo R: ", R.version.string, " | config ", basename(arquivo_config))

  d <- cfg_obter(cfg, "dados")
  m <- cfg_obter(cfg, "mercado")
  liq <- cfg_obter(cfg, "liquidez")
  entrada <- function(chave) file.path(caminho(d$pasta), d[[chave]])

  # ---------------------------------------------------------------- dados
  ret <- ler_csv(entrada("retornos"))
  ret <- ret[order(ret$data), , drop = FALSE]
  if (anyDuplicated(ret$data)) stop("datas repetidas em ", d$retornos, ": ", ret$data[duplicated(ret$data)][1])
  datas <- as.character(ret$data)
  R <- as.matrix(ret[, setdiff(names(ret), "data"), drop = FALSE])
  storage.mode(R) <- "double"
  log_info("retornos: ", nrow(R), " pregões x ", ncol(R), " séries (", datas[1], " a ", utils::tail(datas, 1), ")")
  cart <- ler_csv(entrada("carteira"))
  nav <- ler_csv(entrada("nav"))

  usadas <- unique(cart$ativo[cart$carteira %in% m$carteiras])
  faltam <- setdiff(c(usadas, m$benchmarks, m$benchmark_te), colnames(R))
  if (length(faltam)) stop("séries sem histórico de retorno cadastrado: ", paste(sort(faltam), collapse = ", "))
  R <- preparar_retornos(R, d$tratamento_faltantes, d$serie_proxy)

  # ---------------------------------------------------------------- mercado
  resumo <- list()
  componentes <- list()
  piores <- list()
  for (nome in m$carteiras) {
    pc <- cart[cart$carteira == nome, , drop = FALSE]
    w <- tapply(pc$exposicao, pc$ativo, sum)
    w <- setNames(as.numeric(w), names(w))
    r <- metricas_mercado(R, w, m, datas)
    resumo[[nome]] <- data.frame(carteira = nome, metrica = names(r$resumo), valor = unname(r$resumo),
                                 stringsAsFactors = FALSE)
    componentes[[nome]] <- cbind(carteira = nome, r$componentes, stringsAsFactors = FALSE)
    piores[[nome]] <- cbind(carteira = nome, r$piores, stringsAsFactors = FALSE)
    rc <- rotulo_confianca(m$confianca_var)
    log_info(sprintf("%-10s vol anual %.2f%% | VaR %s%% 1d %.2f%% | VaR EWMA %.2f%% | stress %s %.2f%%",
                     nome, 100 * r$resumo[["vol_anual"]], rc, 100 * r$resumo[[paste0("var_param_", rc)]],
                     100 * r$resumo[[paste0("var_ewma_", rc)]],
                     utils::tail(nome_cenario(m$es_janelas, m$es_confiancas, m$dias_ano), 1),
                     100 * utils::tail(r$resumo[grepl("^es_gauss_", names(r$resumo))], 1)))
  }
  gravar_csv(do.call(rbind, resumo), file.path(pasta_saida, "risco_resumo.csv"))
  gravar_csv(do.call(rbind, componentes), file.path(pasta_saida, "risco_componentes.csv"))
  gravar_csv(do.call(rbind, piores), file.path(pasta_saida, "piores_dias.csv"))

  # ---------------------------------------------------------------- liquidez
  ult <- nav[order(nav$data), , drop = FALSE]
  ult <- ult[!duplicated(ult$carteira, fromLast = TRUE), , drop = FALSE]
  pl <- setNames(ult$pl, ult$carteira)
  tab <- list()
  curvas <- list()
  resumos <- list()
  for (nome in liq$carteiras) {
    pos <- posicoes_carteira(cart, nome, liq$consolidado)
    tab[[nome]] <- cbind(carteira = nome, tabela_liquidez(pos, liq), stringsAsFactors = FALSE)
    cv <- curva_liquidacao(pos, liq$participacao_curva, liq$horizonte_max,
                           liq$classes_acoes, liq$classes_liquidez_imediata)
    curvas[[nome]] <- data.frame(carteira = nome, dia = seq_along(cv$pct), pct_liquidado = cv$pct,
                                 notional_liquidado = cv$notional_liq, stringsAsFactors = FALSE)
    rl <- resumo_liquidez(pos, liq)
    resumos[[nome]] <- data.frame(carteira = nome, metrica = names(rl), valor = unname(rl), stringsAsFactors = FALSE)
    log_info(sprintf("%-11s liquidez: %.1f%% da carteira em 1 dia, %.1f%% em 5 dias; maior posição leva %.1f pregões",
                     nome, 100 * cv$pct[1], 100 * cv$pct[min(5, length(cv$pct))],
                     rl[[paste0("dias_max_", rotulo_participacao(liq$participacao_curva))]]))
  }
  gravar_csv(do.call(rbind, tab), file.path(pasta_saida, "liquidez_posicoes.csv"))
  gravar_csv(do.call(rbind, curvas), file.path(pasta_saida, "liquidez_curva.csv"))
  gravar_csv(do.call(rbind, resumos), file.path(pasta_saida, "liquidez_resumo.csv"))

  # simulação de AUM sobre o consolidado, com o PL do próprio consolidado como base
  faltam_pl <- setdiff(liq$consolidado, names(pl))
  if (length(faltam_pl)) stop("sem PL para: ", paste(faltam_pl, collapse = ", "))
  pl_base <- sum(pl[liq$consolidado])
  grade <- grade_aum(liq$aum_inicio, liq$aum_fim, liq$aum_passo)
  aum <- simular_aum(posicoes_carteira(cart, "CONSOLIDADO", liq$consolidado), pl_base, grade, liq)
  aum <- cbind(pl_base = pl_base, aum)
  gravar_csv(aum, file.path(pasta_saida, "liquidez_aum.csv"))
  log_info("simulação de AUM: ", length(grade), " tamanhos, PL base do consolidado ",
           format(round(pl_base), big.mark = ".", decimal.mark = ","))

  log_info(sprintf("núcleo R concluído em %.1f s", as.numeric(difftime(Sys.time(), t0, units = "secs"))))
  invisible(pasta_saida)
}

if (sys.nframe() == 0L) {
  args <- commandArgs(trailingOnly = TRUE)
  arquivo_config <- if (length(args) >= 1) args[1] else file.path(.pasta_r, "..", "config", "config.yaml")
  pasta_saida <- if (length(args) >= 2) args[2] else NULL
  ok <- tryCatch({
    executar_nucleo(arquivo_config, pasta_saida)
    TRUE
  }, error = function(e) {
    log_erro(conditionMessage(e))
    FALSE
  })
  quit(save = "no", status = if (ok) 0 else 1)
}
