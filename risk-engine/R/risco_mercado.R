# =============================================================================
# Risco de mercado (base R, sem pacotes).
#
# Convenções:
#   X: matriz T x n de retornos diários (linhas em ordem cronológica, colunas nomeadas)
#   w: vetor nomeado de exposições (fração do PL; short negativo)
#   Toda medida de perda é positiva (VaR = 2% significa perder 2% do PL).
# =============================================================================

#' Preenche retornos ausentes (ativo sem histórico, ex.: IPO recente).
#'   "zero":       ausente vira 0 (subestima o risco em janelas longas)
#'   "proxy_beta": ausente vira beta * retorno do benchmark, beta estimado nos dias em comum
preparar_retornos <- function(R, politica = c("zero", "proxy_beta"), serie_proxy = NULL, min_obs = 20) {
  politica <- match.arg(politica)
  if (politica == "zero") {
    R[is.na(R)] <- 0
    return(R)
  }
  if (!serie_proxy %in% colnames(R)) stop("série proxy '", serie_proxy, "' não está nos retornos")
  b <- R[, serie_proxy]
  for (j in which(colSums(is.na(R)) > 0)) {
    if (colnames(R)[j] == serie_proxy) next
    x <- R[, j]
    ok <- !is.na(x) & !is.na(b)
    beta <- if (sum(ok) >= min_obs) stats::cov(x[ok], b[ok]) / stats::var(b[ok]) else 1
    if (sum(ok) < min_obs) log_aviso("série ", colnames(R)[j], ": poucos dias em comum com ", serie_proxy, "; proxy com beta 1")
    falt <- is.na(x)
    R[falt, j] <- beta * b[falt]
    log_info("série ", colnames(R)[j], ": ", sum(falt), " retornos ausentes preenchidos por proxy (beta ",
             sprintf("%.3f", beta), " vs ", serie_proxy, ")")
  }
  R[is.na(R)] <- 0
  R
}

#' Retorno histórico da carteira atual: r_p,t = sum_i w_i r_i,t.
serie_carteira <- function(R, w) drop(R[, names(w), drop = FALSE] %*% w)

#' Decomposição de Euler de uma medida proporcional à vol: medida = fator * sqrt(w' S w).
#' contrib_i = fator * w_i (S w)_i / sigma_p, e sum(contrib) = medida.
decompor_risco <- function(S, w, fator = 1) {
  Sw <- drop(S %*% w)
  sig <- sqrt(sum(w * Sw))
  if (!is.finite(sig) || sig < 1e-14) {
    return(list(total = 0, vol = 0, contrib = setNames(rep(0, length(w)), names(w)),
                pct = setNames(rep(NA_real_, length(w)), names(w))))
  }
  contrib <- fator * w * Sw / sig
  list(total = fator * sig, vol = sig, contrib = contrib, pct = contrib / (fator * sig))
}

fator_gaussiano <- function(conf, medida = c("var", "es")) {
  medida <- match.arg(medida)
  if (medida == "var") stats::qnorm(conf) else stats::dnorm(stats::qnorm(conf)) / (1 - conf)
}

#' VaR ou ES gaussiano (média zero) por componente, com covariância amostral.
risco_gaussiano <- function(X, w, conf, medida = c("var", "es")) {
  medida <- match.arg(medida)
  decompor_risco(stats::cov(X[, names(w), drop = FALSE]), w, fator_gaussiano(conf, medida))
}

#' Pesos EWMA na janela: (1 - lambda) lambda^(T - t); o mais recente pesa mais.
#' normalizar = TRUE faz os pesos somarem 1 (na janela finita a soma é 1 - lambda^T).
pesos_ewma <- function(n, lambda, normalizar = TRUE) {
  p <- (1 - lambda) * lambda^((n - 1):0)
  if (normalizar) p / sum(p) else p
}

#' Covariância EWMA com média zero (convenção RiskMetrics): S = sum_t p_t r_t r_t'.
cov_ewma <- function(X, lambda, normalizar = TRUE) {
  p <- pesos_ewma(nrow(X), lambda, normalizar)
  crossprod(X * sqrt(p))   # X * sqrt(p) multiplica a linha t por sqrt(p_t)
}

#' VaR e ES históricos de uma série: q = quantil (tipo 7) de 1 - conf; ES = -média(r | r <= q).
es_historico <- function(r, conf) {
  q <- stats::quantile(r, probs = 1 - conf, type = 7, names = FALSE)
  cauda <- r[r <= q]
  list(var = -q, es = -mean(cauda), n_cauda = length(cauda), q = q)
}

#' ES histórico por componente: contrib_i = -w_i * média(r_i nos dias de cauda da carteira).
#' As contribuições somam exatamente o ES histórico da carteira.
es_historico_componente <- function(X, w, conf) {
  X <- X[, names(w), drop = FALSE]
  rp <- drop(X %*% w)
  h <- es_historico(rp, conf)
  dias <- rp <= h$q
  contrib <- -w * colMeans(X[dias, , drop = FALSE])
  c(h, list(contrib = contrib))
}

#' Pesos ativos contra um benchmark: carteira menos 1 x benchmark.
pesos_ativos <- function(w, benchmark) {
  nomes <- union(names(w), benchmark)
  a <- setNames(numeric(length(nomes)), nomes)
  a[names(w)] <- w
  a[benchmark] <- a[benchmark] - 1
  a
}

#' Betas dos ativos contra um benchmark: cov(r_i, r_b) / var(r_b).
betas <- function(X, b) drop(stats::cov(X, b)) / stats::var(b)

#' Todas as métricas de mercado de uma carteira.
#' Devolve list(resumo = vetor nomeado, componentes = data.frame, piores = data.frame).
metricas_mercado <- function(R, w, m, datas) {
  dias_ano <- m$dias_ano
  conf <- m$confianca_var
  rc <- rotulo_confianca(conf)
  jv <- m$janela_vol
  X <- janela_final(R, jv, "vol")
  ativos <- names(w)
  res <- numeric(0)
  comp <- data.frame(ativo = ativos, exposicao = unname(w), stringsAsFactors = FALSE)

  # VaR paramétrico por componente e vol por componente
  v <- risco_gaussiano(X, w, conf, "var")
  res[["vol_diaria"]] <- v$vol
  res[["vol_anual"]] <- v$vol * sqrt(dias_ano)
  res[[paste0("var_param_", rc)]] <- v$total
  comp$var_contrib <- unname(v$contrib)
  comp$var_pct <- unname(v$pct)
  comp$vol_contrib_anual <- unname(v$contrib / fator_gaussiano(conf, "var") * sqrt(dias_ano))

  # tracking error contra o benchmark (pesos ativos)
  bte <- m$benchmark_te
  a <- pesos_ativos(w, bte)
  te <- decompor_risco(stats::cov(X[, names(a), drop = FALSE]), a, sqrt(dias_ano))
  res[[paste0("te_anual_", bte)]] <- te$total
  comp$te_contrib_anual <- unname(te$contrib[ativos])

  # EWMA: vol, VaR e decomposição
  Xe <- janela_final(R, m$ewma_janela, "ewma")
  e <- decompor_risco(cov_ewma(Xe[, ativos, drop = FALSE], m$ewma_lambda, isTRUE(m$ewma_normalizar)), w,
                      fator_gaussiano(conf, "var"))
  res[["vol_ewma_diaria"]] <- e$vol
  res[["vol_ewma_anual"]] <- e$vol * sqrt(dias_ano)
  res[[paste0("var_ewma_", rc)]] <- e$total
  comp$var_ewma_contrib <- unname(e$contrib)
  comp$var_ewma_pct <- unname(e$pct)

  # ES gaussiano e histórico por cenário (janela x confiança vindos da config)
  for (k in seq_along(m$es_janelas)) {
    jan <- m$es_janelas[k]
    cf <- m$es_confiancas[k]
    nome <- nome_cenario(jan, cf, dias_ano)
    Xk <- janela_final(R, jan, nome)
    g <- risco_gaussiano(Xk, w, cf, "es")
    h <- es_historico_componente(Xk, w, cf)
    rp <- serie_carteira(Xk, w)
    res[[paste0("es_gauss_", nome)]] <- g$total
    res[[paste0("es_hist_", nome)]] <- h$es
    res[[paste0("var_hist_", nome)]] <- h$var
    res[[paste0("n_cauda_", nome)]] <- h$n_cauda
    # quantos dias da janela perderam mais que o ES gaussiano (evidência de cauda pesada)
    res[[paste0("excedencias_", nome)]] <- sum(rp <= -g$total)
    comp[[paste0("es_gauss_contrib_", nome)]] <- unname(g$contrib)
    comp[[paste0("es_hist_contrib_", nome)]] <- unname(h$contrib)
  }

  # betas, correlação com a carteira e vol individual (janela da vol)
  rp_v <- serie_carteira(X, w)
  for (b in m$benchmarks) {
    bt <- betas(X[, ativos, drop = FALSE], X[, b])
    res[[paste0("beta_", b)]] <- sum(w * bt)
    comp[[paste0("beta_", b)]] <- unname(bt)
    comp[[paste0("beta_pond_", b)]] <- unname(w * bt)
  }
  comp$correl_carteira <- unname(drop(stats::cor(X[, ativos, drop = FALSE], rp_v)))
  comp$vol_anual_ativo <- unname(apply(X[, ativos, drop = FALSE], 2, stats::sd) * sqrt(dias_ano))

  # piores N dias da janela longa, com os benchmarks no mesmo dia
  Xp <- janela_final(R, m$piores_dias_janela, "piores dias")
  rp_p <- serie_carteira(Xp, w)
  ordem <- order(rp_p)[seq_len(min(m$piores_dias_n, length(rp_p)))]
  datas_p <- utils::tail(datas, nrow(Xp))
  piores <- data.frame(posicao = seq_along(ordem), data = datas_p[ordem], retorno_carteira = rp_p[ordem],
                       stringsAsFactors = FALSE)
  for (b in m$benchmarks) piores[[b]] <- Xp[ordem, b]

  list(resumo = res, componentes = comp, piores = piores)
}
