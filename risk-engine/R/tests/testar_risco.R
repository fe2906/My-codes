# =============================================================================
# Testes do núcleo R (base R + stopifnot, sem testthat).
# Uso: Rscript R/tests/testar_risco.R      (sai com código 1 se algum teste falhar)
# =============================================================================

.pasta_r <- local({
  arg <- grep("^--file=", commandArgs(trailingOnly = FALSE), value = TRUE)
  if (length(arg)) normalizePath(file.path(dirname(sub("^--file=", "", arg[1])), "..")) else normalizePath("R")
})
source(file.path(.pasta_r, "calcular_risco.R"), encoding = "UTF-8")   # não executa (sys.nframe() > 0)

testes <- list()
teste <- function(nome, codigo) testes[[nome]] <<- codigo
quase <- function(a, b, tol = 1e-10) isTRUE(all.equal(unname(a), unname(b), tolerance = tol))

# ------------------------------------------------------------------ config
teste("parser YAML: tipos, aninhamento, listas, null e comentários", function() {
  f <- tempfile(fileext = ".yaml")
  writeLines(c("# comentário", "a:", "  b: 1.5   # fim de linha", "  c:", "    d: [1, 2, 3]",
               "    e: texto", "  f: null", "g: true", "h: \"com aspas\"", "i: [x, y]", "j: 1.0e-9"), f)
  y <- ler_yaml_simples(f)
  stopifnot(identical(y$a$b, 1.5), identical(y$a$c$d, c(1, 2, 3)), identical(y$a$c$e, "texto"),
            is.na(y$a$f), isTRUE(y$g), identical(y$h, "com aspas"), identical(y$i, c("x", "y")),
            quase(y$j, 1e-9))
})

teste("parser YAML: lista em bloco é erro explícito", function() {
  f <- tempfile(fileext = ".yaml")
  writeLines(c("a:", "  - 1", "  - 2"), f)
  stopifnot(inherits(tryCatch(ler_yaml_simples(f), error = function(e) e), "error"))
})

teste("config do projeto é lida pelo parser R", function() {
  cfg <- ler_yaml_simples(file.path(.pasta_r, "..", "config", "config.yaml"))
  m <- cfg$mercado
  stopifnot(length(m$es_janelas) == length(m$es_confiancas), m$confianca_var == 0.95,
            is.list(cfg$limites$perfis), is.na(cfg$limites$perfis$retorno_absoluto$gross_min))
})

# ------------------------------------------------------------------ rótulos
teste("rótulos gerados a partir dos parâmetros", function() {
  stopifnot(nome_cenario(1764, 0.99) == "es_7a_99", nome_cenario(90, 0.95) == "es_90d_95",
            nome_cenario(3024, 0.99966) == "es_12a_99.966", nome_cenario(504, 0.999) == "es_2a_99.9",
            rotulo_participacao(0.25) == "25", rotulo_participacao(1) == "100")
})

# ------------------------------------------------------------------ mercado
set.seed(1)
X <- matrix(rnorm(500 * 4, sd = 0.01), 500, 4, dimnames = list(NULL, c("A", "B", "C", "IDX")))
X[, "A"] <- X[, "A"] + 0.8 * X[, "IDX"]
w <- c(A = 0.5, B = -0.2, C = 0.3)

teste("Euler: contribuições somam o VaR e o ES gaussianos", function() {
  v <- risco_gaussiano(X, w, 0.95, "var")
  e <- risco_gaussiano(X, w, 0.975, "es")
  sig <- sd(drop(X[, names(w)] %*% w))
  stopifnot(quase(sum(v$contrib), v$total), quase(sum(v$pct), 1), quase(v$total, qnorm(0.95) * sig),
            quase(sum(e$contrib), e$total), quase(e$total, sig * dnorm(qnorm(0.975)) / 0.025))
})

teste("EWMA: pesos somam 1, o mais recente pesa mais e a covariância bate com o laço", function() {
  p <- pesos_ewma(90, 0.94)
  stopifnot(quase(sum(p), 1), which.max(p) == 90, quase(p[89] / p[90], 0.94),
            quase(sum(pesos_ewma(90, 0.94, normalizar = FALSE)), 1 - 0.94^90))
  Xa <- X[1:90, 1:3]
  S <- matrix(0, 3, 3)
  for (t in 1:90) S <- S + p[t] * tcrossprod(Xa[t, ])
  stopifnot(quase(cov_ewma(Xa, 0.94), S))
})

teste("ES histórico: média das perdas além do quantil e componentes somando o total", function() {
  r <- c(-0.05, -0.04, -0.03, -0.02, -0.01, 0, 0.01, 0.02, 0.03, 0.04)
  h <- es_historico(r, 0.8)   # quantil 20% (tipo 7) = -0.032 -> cauda {-0.05, -0.04}
  stopifnot(quase(h$var, 0.032), quase(h$es, 0.045), h$n_cauda == 2)
  hc <- es_historico_componente(X, w, 0.95)
  stopifnot(quase(sum(hc$contrib), hc$es))
})

teste("tracking error: zero para o próprio benchmark; beta da carteira = soma ponderada", function() {
  a <- pesos_ativos(c(IDX = 1), "IDX")
  stopifnot(identical(a, c(IDX = 0)), decompor_risco(cov(X[, "IDX", drop = FALSE]), a)$total == 0)
  a2 <- pesos_ativos(w, "IDX")
  stopifnot(quase(a2, c(w, IDX = -1)))
  b <- betas(X[, names(w)], X[, "IDX"])
  rp <- drop(X[, names(w)] %*% w)
  stopifnot(quase(sum(w * b), cov(rp, X[, "IDX"]) / var(X[, "IDX"])))
})

teste("faltantes: 'zero' zera; 'proxy_beta' usa beta x benchmark e não toca no resto", function() {
  Y <- X
  Y[1:100, "A"] <- NA
  z <- preparar_retornos(Y, "zero")
  p <- preparar_retornos(Y, "proxy_beta", "IDX")
  beta <- cov(Y[101:500, "A"], Y[101:500, "IDX"]) / var(Y[101:500, "IDX"])
  stopifnot(all(z[1:100, "A"] == 0), quase(p[1:100, "A"], beta * Y[1:100, "IDX"]),
            identical(p[101:500, ], Y[101:500, ]), !anyNA(p))
})

# ------------------------------------------------------------------ liquidez
liq <- list(classes_acoes = "acao", classes_liquidez_imediata = c("futuro_indice"),
            participacoes_adv = c(0.25, 1), participacao_curva = 0.25, horizontes_resumo = c(1, 5))
pos <- data.frame(carteira = "F", ativo = c("X", "Y", "FUT"), classe = c("acao", "acao", "futuro_indice"),
                  quantidade = c(1000, -400, -10), notional = c(10000, -8000, -5000), adv_30d = c(400, 1000, 1e5),
                  free_float = c(1e5, 1e5, NA), short_interest = c(1e4, 2e3, NA), stringsAsFactors = FALSE)
pos$quantidade_vendida <- pmax(-pos$quantidade, 0)

teste("dias para zerar: 100% do ADV leva 1/4 do prazo de 25%", function() {
  d25 <- dias_para_zerar(pos$quantidade[1:2], pos$adv_30d[1:2], 0.25)
  d100 <- dias_para_zerar(pos$quantidade[1:2], pos$adv_30d[1:2], 1)
  stopifnot(quase(d25, c(10, 1.6)), quase(d100, d25 / 4), is.infinite(dias_para_zerar(1, NA, 0.25)))
})

teste("curva de liquidação: monótona, chega a 100% e derivativo líquido no 1o dia", function() {
  cv <- curva_liquidacao(pos, 0.25, 20, liq$classes_acoes, liq$classes_liquidez_imediata)
  stopifnot(all(diff(cv$pct) >= 0), quase(utils::tail(cv$pct, 1), 1), all(cv$frac["FUT", ] == 1),
            quase(cv$frac["X", 1], 0.1), quase(cv$frac["Y", 1], 0.625),
            quase(cv$pct[1], (0.1 * 10000 + 0.625 * 8000 + 5000) / 23000))
})

teste("simulação de AUM: um laço, tamanhos únicos, prazo cresce linearmente com o AUM", function() {
  g <- grade_aum(1e8, 5e8, 1e8)
  s <- simular_aum(pos, 1e8, g, liq)
  stopifnot(nrow(s) == 5, !anyDuplicated(s$aum), quase(s$dias_max_25, 10 * (1:5)),
            all(diff(s$pct_liq_5d) <= 0), quase(s$fator, 1:5))
  stopifnot(inherits(tryCatch(grade_aum(1, 2, 0), error = function(e) e), "error"))
})

teste("consolidado soma posições em módulo (comprado num fundo e vendido no outro não se anulam)", function() {
  cart <- rbind(pos, transform(pos, carteira = "G", quantidade = -quantidade, notional = -notional,
                               quantidade_vendida = pmax(quantidade, 0)))
  cart$quantidade_vendida <- NULL
  c2 <- posicoes_carteira(cart, "CONSOLIDADO", c("F", "G"))
  stopifnot(quase(c2$quantidade[c2$ativo == "X"], 2000), quase(c2$quantidade_vendida[c2$ativo == "X"], 1000))
})

# ------------------------------------------------------------------ ponta a ponta
teste("núcleo completo sobre os dados de exemplo", function() {
  saida <- file.path(tempdir(), "risk_engine_teste_r")
  unlink(saida, recursive = TRUE)
  executar_nucleo(file.path(.pasta_r, "..", "config", "config.yaml"), saida)
  res <- read.csv(file.path(saida, "risco_resumo.csv"))
  aum <- read.csv(file.path(saida, "liquidez_aum.csv"))
  stopifnot(all(c("FUNDO_A", "FUNDO_B", "IDX_AMPLO") %in% res$carteira), !anyNA(res$valor),
            !anyDuplicated(aum$aum), all(diff(aum$dias_max_25) > 0))
  te_idx <- res$valor[res$carteira == "IDX_AMPLO" & grepl("^te_anual_", res$metrica)]
  stopifnot(te_idx == 0)
})

# ------------------------------------------------------------------ execução
falhas <- 0
for (nome in names(testes)) {
  r <- tryCatch({ testes[[nome]](); NULL }, error = function(e) conditionMessage(e))
  if (is.null(r)) cat("[ok]    ", nome, "\n", sep = "") else { cat("[FALHA] ", nome, ": ", r, "\n", sep = ""); falhas <- falhas + 1 }
}
cat(sprintf("\n%d testes, %d falha(s)\n", length(testes), falhas))
quit(save = "no", status = if (falhas) 1 else 0)
