# Testes da parte R, só com R base:  Rscript r/tests/testar.R
# Sai com status 1 se algum teste falhar. Se o pacote RQuantLib estiver instalado, compara também com ele.

args <- commandArgs(trailingOnly = FALSE)
arq <- sub("^--file=", "", args[grep("^--file=", args)])
source(file.path(if (length(arq)) dirname(dirname(arq[1])) else "r", "carregar.R"), encoding = "UTF-8")

.res <- new.env()
.res$ok <- 0L
.res$falhas <- character()

teste <- function(nome, expr) {
  r <- tryCatch({ force(expr); TRUE }, error = function(e) conditionMessage(e))
  if (isTRUE(r)) { .res$ok <- .res$ok + 1L; cat("  ok    ", nome, "\n") }
  else { .res$falhas <- c(.res$falhas, nome); cat("  FALHA ", nome, ":", r, "\n") }
}
perto <- function(obtido, esperado, tol = 1e-10) {
  if (length(obtido) != length(esperado) && length(esperado) != 1) stop("tamanhos diferentes")
  if (!isTRUE(all(abs(obtido - esperado) <= tol)))
    stop(sprintf("esperado %s, obtido %s (tol %g)", paste(signif(esperado, 10), collapse = ", "),
                 paste(signif(obtido, 10), collapse = ", "), tol))
}
verdade <- function(x, msg = "condição falsa") if (!isTRUE(all(x))) stop(msg)
erro_esperado <- function(expr) {
  r <- tryCatch({ force(expr); FALSE }, error = function(e) TRUE)
  if (!r) stop("era esperado um erro")
}

cat("Opções\n")
teste("Hull: S=42, K=40, r=10%, vol=20%, T=0,5 -> c=4,76 e p=0,81", {
  perto(black_scholes(42, 40, 0.5, 0.10, 0.20), 4.7594, 1e-4)
  perto(black_scholes(42, 40, 0.5, 0.10, 0.20, tipo = "put"), 0.8086, 1e-4)
})
teste("Hull: índice com dividend yield -> 51,83", perto(black_scholes(930, 900, 2 / 12, 0.08, 0.20, 0.03), 51.83, 5e-3))
teste("Hull: Black-76 put sobre futuro -> 1,1166", perto(black76(20, 20, 4 / 12, 0.09, 0.25, "put"), 1.1166, 1e-4))
teste("Haug: Black-76 1,7011 e Merton put 2,4648", {
  perto(black76(19, 19, 0.75, 0.10, 0.28), 1.7011, 1e-4)
  perto(black_scholes(100, 95, 0.5, 0.10, 0.20, 0.05, "put"), 2.4648, 1e-4)
})
teste("Hull: gregas (S=49, K=50, T=20 semanas)", {
  g <- gregas_black_scholes(49, 50, 20 / 52, 0.05, 0.20)
  perto(g$delta, 0.522, 5e-4); perto(g$gamma, 0.066, 5e-4); perto(g$vega, 12.1, 0.05)
  perto(g$theta, -4.31, 5e-3); perto(g$rho, 8.91, 5e-3)
})
teste("paridade put-call (Black-Scholes com q e Black-76)", {
  S <- c(50, 50, 50, 100); K <- c(50, 40, 65, 100); T <- c(0.25, 1, 2, 0.01); r <- c(0.12, 0.10, 0.13, 0.05)
  q <- c(0, 0.04, 0.02, 0.08); s <- c(0.3, 0.45, 0.2, 0.8)
  perto(black_scholes(S, K, T, r, s, q, "call") - black_scholes(S, K, T, r, s, q, "put"),
        S * exp(-q * T) - K * exp(-r * T), 1e-10)
  perto(black76(130000, 132000, 0.4, 0.12, 0.22, "call") - black76(130000, 132000, 0.4, 0.12, 0.22, "put"),
        exp(-0.12 * 0.4) * (130000 - 132000), 1e-8)
})
teste("gregas x diferenças finitas", {
  for (tp in c("call", "put")) for (cs in list(c(50, 50, 0.25, 0.12, 0, 0.3), c(50, 42, 0.8, 0.10, 0.03, 0.4))) {
    S <- cs[1]; K <- cs[2]; T <- cs[3]; r <- cs[4]; q <- cs[5]; s <- cs[6]
    g <- gregas_black_scholes(S, K, T, r, s, q, tp)
    v <- function(S. = S, T. = T, r. = r, s. = s) black_scholes(S., K, T., r., s., q, tp)
    hS <- 1e-5 * S; h <- 1e-5
    perto(g$delta, (v(S. = S + hS) - v(S. = S - hS)) / (2 * hS), 1e-8)
    perto(g$gamma, (v(S. = S + hS) - 2 * v() + v(S. = S - hS)) / hS^2, 1e-6)
    perto(g$vega, (v(s. = s + h) - v(s. = s - h)) / (2 * h), 1e-6)
    perto(g$rho, (v(r. = r + h) - v(r. = r - h)) / (2 * h), 1e-6)
    perto(g$theta, -(v(T. = T + h) - v(T. = T - h)) / (2 * h), 1e-5)
    g76 <- gregas_black76(S, K, T, r, s, tp)
    w <- function(F. = S, T. = T, r. = r) black76(F., K, T., r., s, tp)
    perto(g76$delta, (w(F. = S + hS) - w(F. = S - hS)) / (2 * hS), 1e-8)
    perto(g76$rho, (w(r. = r + h) - w(r. = r - h)) / (2 * h), 1e-6)
    perto(g76$theta, -(w(T. = T + h) - w(T. = T - h)) / (2 * h), 1e-5)
  }
})
teste("vencimento e vol zero dão valor intrínseco", {
  perto(black_scholes(55, 50, 0, 0.1, 0.3), 5); perto(black_scholes(45, 50, 0, 0.1, 0.3), 0)
  perto(black_scholes(50, 45, 1, 0.10, 0, 0.02), 50 * exp(-0.02) - 45 * exp(-0.10))
})
teste("notação da B3 (V = put) e vetorização", {
  perto(black_scholes(50, 50, 0.5, 0.1, 0.3, tipo = "V"), black_scholes(50, 50, 0.5, 0.1, 0.3, tipo = "put"), 0)
  verdade(length(black_scholes(50, c(40, 50, 60), 0.5, 0.1, 0.3)) == 3)
  erro_esperado(black_scholes(50, 50, 0.5, 0.1, 0.3, tipo = "x"))
})
teste("vol implícita: ida e volta e limites de não arbitragem", {
  for (tp in c("call", "put")) for (K in c(40, 50, 60)) for (s in c(0.15, 0.4, 1.1)) {
    p <- black_scholes(50, K, 0.5, 0.12, s, 0.03, tp)
    perto(vol_implicita(p, 50, K, 0.5, 0.12, 0.03, tp), s, 1e-8)
  }
  perto(vol_implicita(black76(100, 110, 0.3, 0.1, 0.25), 100, 110, 0.3, 0.1, modelo = "black76"), 0.25, 1e-8)
  r <- vol_implicita_uma(50 - 40 * exp(-0.01) - 0.5, 50, 40, 0.1, 0.1, 0.1, "call")
  verdade(is.na(r) && grepl("intrínseco", attr(r, "motivo")), "abaixo do intrínseco deveria ser NA")
  verdade(is.na(vol_implicita(51, 50, 40, 0.5, 0.1)), "acima do limite superior deveria ser NA")
})
if (requireNamespace("RQuantLib", quietly = TRUE)) {
  teste("igual ao RQuantLib::EuropeanOption (pacote opcional)", {
    for (tp in c("call", "put")) for (cs in list(c(50, 50, 0.5, 0.12, 0.03, 0.3), c(100, 90, 0.25, 0.05, 0, 0.2))) {
      ql <- RQuantLib::EuropeanOption(tp, cs[1], cs[2], cs[5], cs[4], cs[3], cs[6])
      g <- gregas_black_scholes(cs[1], cs[2], cs[3], cs[4], cs[6], cs[5], tp)
      perto(g$preco, ql$value, 1e-8); perto(g$delta, ql$delta, 1e-8); perto(g$gamma, ql$gamma, 1e-8)
      perto(g$vega, ql$vega, 1e-6); perto(g$rho, ql$rho, 1e-6); perto(g$theta, ql$theta, 1e-6)
    }
  })
} else {
  cat("  (RQuantLib não instalado: comparação opcional pulada)\n")
}

cat("Calendário\n")
cal <- criar_calendario()
teste("Páscoa em anos conhecidos", {
  verdade(pascoa(c(2000, 2008, 2019, 2024, 2025, 2026, 2038, 1818, 2285)) ==
            as.Date(c("2000-04-23", "2008-03-23", "2019-04-21", "2024-03-31", "2025-04-20", "2026-04-05",
                      "2038-04-25", "1818-03-22", "2285-03-22")))
})
teste("feriados móveis de 2024 e 20/11 só a partir de 2024", {
  f <- feriados_nacionais(2024)$data
  verdade(all(as.Date(c("2024-02-12", "2024-02-13", "2024-03-29", "2024-05-30", "2024-11-20")) %in% f))
  verdade(!as.Date("2023-11-20") %in% feriados_nacionais(2023)$data)
})
teste("dias úteis por ano (conferido contra o calendário ANBIMA)", {
  verdade(sapply(c(2019, 2023, 2024, 2025, 2026), dias_uteis_no_ano, cal = cal) == c(253, 249, 253, 252, 249))
})
teste("quarta de cinzas é útil; soma de dias úteis a partir de fim de semana", {
  verdade(eh_dia_util(as.Date("2026-02-18"), cal) && !eh_dia_util(as.Date("2026-02-17"), cal))
  verdade(somar_dias_uteis(as.Date("2026-02-13"), 1, cal) == as.Date("2026-02-18"))
  verdade(somar_dias_uteis(as.Date("2026-03-07"), c(1, -1, 0), cal) == as.Date(c("2026-03-09", "2026-03-06", "2026-03-09")))
  verdade(dias_uteis(as.Date("2026-04-02"), as.Date("2026-04-06"), cal) == 1)
  verdade(primeiro_dia_util_do_mes(2027, 1, cal) == as.Date("2027-01-04"))
  erro_esperado(dias_uteis(as.Date("1980-01-01"), as.Date("2020-01-01"), cal))
})

cat("Curva pré e DI1\n")
DU <- c(1, 21, 63, 126, 252, 504, 1008, 2520)
TX <- c(0.1365, 0.1370, 0.1380, 0.1360, 0.1310, 0.1250, 0.1200, 0.1180)
teste("os dois métodos reproduzem os vértices", {
  for (m in c("flat_forward", "spline")) {
    c1 <- criar_curva(DU, TX, m)
    perto(taxa_curva(c1, DU), TX, 1e-13); perto(fator_desconto(c1, DU), (1 + TX)^(-DU / 252), 1e-13)
  }
})
teste("flat-forward: taxa a termo constante entre vértices e pontas", {
  c1 <- criar_curva(DU, TX)
  for (i in seq_len(length(DU) - 1)) {
    meio <- seq(DU[i] + 1, DU[i + 1] - 1, length.out = 4)
    perto(taxa_termo(c1, DU[i], meio), taxa_termo(c1, DU[i], DU[i + 1]), 1e-13)
  }
  c2 <- criar_curva(DU[-1], TX[-1])
  perto(taxa_curva(c2, c(0, 5)), TX[2], 1e-13)
  perto(taxa_termo(c2, 2520, 3000), taxa_termo(c2, 1008, 2520), 1e-13)
  erro_esperado(criar_curva(c(21, 21), c(0.1, 0.1)))
})
teste("DI1: PU <-> taxa", {
  perto(pu_di1(0.10, 252), 1e5 / 1.1, 1e-8)
  perto(taxa_di1(pu_di1(TX, DU), DU), TX, 1e-12)
})
teste("curva sintética em R = exemplos/curva_pre_sintetica.csv (gerado pelo Python)", {
  s <- config$curva$sintetica
  r_ <- gerar_curva_sintetica(s$vertices_du, s$beta0, s$beta1, s$beta2, s$tau)
  py <- utils::read.csv(file.path(RAIZ, "exemplos", "curva_pre_sintetica.csv"), comment.char = "#")
  verdade(all(py$du == r_$du)); perto(py$taxa_aa / 100, r_$taxa, 1e-10)
})

cat("Arquivo TaxaSwap da B3 (linhas sintéticas no layout oficial)\n")
linha <- function(i, cod, desc, dc, du, taxa, fm = "F") {
  sprintf("%06d00101%sT1%-5s%-15s%05d%05d%s%014.0f%s%05d", i, "20261130", cod, desc, dc, du,
          if (taxa < 0) "-" else "+", abs(taxa) * 1e7, fm, dc)
}
L <- c(linha(1, "PRE", "DIxPRE", 1, 1, 12.5), linha(2, "PRE", "DIxPRE", 30, 21, 12.6),
       linha(3, "PRE", "DIxPRE", 33, 23, 12.61, "M"), linha(4, "PRE", "DIxPRE", 360, 252, 12.0),
       linha(5, "ACC", "DIxDOL Aj. Cupo", 1, 1, -2.7793))
teste("layout de 72 colunas e sinal da taxa (o original perdia o sinal)", {
  verdade(all(nchar(L) == 72))
  d <- ler_taxa_swap(L)
  verdade(d$data[1] == as.Date("2026-11-30") && d$du[2] == 21 && d$dc[2] == 30)
  perto(d$taxa[5], -2.7793, 1e-12)
  v <- curva_pre_b3(d, "PRE", "F")
  verdade(all(v$du == c(1, 21, 252))); perto(v$taxa, c(0.125, 0.126, 0.12), 1e-12)
  verdade(nrow(curva_pre_b3(d, "PRE", "todos")) == 4)
})
teste("zip vazio da B3 (dia sem arquivo) vira erro claro", {
  pasta <- tempfile("b3fake_"); dir.create(pasta)
  writeBin(as.raw(c(0x50, 0x4b, 0x05, 0x06, rep(0, 18))), file.path(pasta, "TS261130.ex_"))
  url <- paste0("file:///", normalizePath(pasta, winslash = "/"), "/%s")
  r <- tryCatch(baixar_taxa_swap(as.Date("2026-11-30"), file.path(pasta, "cache"), url), error = function(e) conditionMessage(e))
  verdade(grepl("zip vazio", r), paste("mensagem inesperada:", r))
})

cat("Superfície de volatilidade\n")
teste("matriz com eixos ordenados mesmo com o arquivo embaralhado; skew de ações", {
  p <- config$superficie$parametros
  df <- do.call(gerar_superficie_sintetica, p)
  set.seed(1)
  m <- superficie_para_matriz(df[sample(nrow(df)), ])
  verdade(all(diff(m$du) > 0) && all(diff(m$delta) > 0))
  verdade(all(m$vol[, ncol(m$vol)] > m$vol[, 1]), "vol deveria ser maior nos strikes baixos")
  erro_esperado(superficie_para_matriz(df[-1, ]))
})
teste("superfície sintética em R = exemplos/superficie_vol_sintetica.csv (gerado pelo Python)", {
  p <- config$superficie$parametros
  r_ <- do.call(gerar_superficie_sintetica, p)
  py <- utils::read.csv(file.path(RAIZ, "exemplos", "superficie_vol_sintetica.csv"), comment.char = "#")
  r_ <- r_[order(r_$du, r_$delta), ]; py <- py[order(py$du, py$delta), ]
  perto(py$vol, r_$vol, 1e-12)
})

cat("Pipeline\n")
teste("opções de exemplo com a curva sintética", {
  s <- config$curva$sintetica
  v <- gerar_curva_sintetica(s$vertices_du, s$beta0, s$beta1, s$beta2, s$tau)
  op <- utils::read.csv(file.path(RAIZ, config$opcoes$arquivo), comment.char = "#", stringsAsFactors = FALSE)
  pr <- precificar_opcoes(op, criar_curva(v$du, v$taxa))
  rownames(pr) <- pr$id
  perto(pr["acao_call_atm", "vol_implicita"], 0.32, 5e-4)
  verdade(is.na(pr["acao_call_arbitragem", "vol_implicita"]))
  verdade(grepl("intrínseco", pr["acao_call_arbitragem", "obs_vol_implicita"]))
})

cat(sprintf("\n%d testes ok, %d falha(s)\n", .res$ok, length(.res$falhas)))
if (length(.res$falhas)) quit(status = 1)
