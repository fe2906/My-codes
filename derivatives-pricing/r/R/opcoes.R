# Black-Scholes (com dividend yield) e Black-76, gregas analíticas e vol implícita, em R base.
# O script original carregava RQuantLib mas não chegava a precificar nada; aqui não há dependência externa.
#
# Black-Scholes generalizado com custo de carregamento b (b = r - q no Merton; b = 0 no Black-76):
#   d1 = [ln(S/K) + (b + sigma^2/2) T] / (sigma sqrt(T)),  d2 = d1 - sigma sqrt(T)
#   preço = phi [S e^{(b-r)T} N(phi d1) - K e^{-rT} N(phi d2)],  phi = +1 call, -1 put
# Taxas contínuas; no Brasil use T = DU/252 e r = log(1 + taxa_252).
# Vega por 1,00 de vol, theta por ano (= -dV/dT), rho por 1,00 de taxa.

sinal_tipo <- function(tipo) {
  t <- tolower(trimws(as.character(tipo)))
  s <- ifelse(t %in% c("c", "call", "compra"), 1, ifelse(t %in% c("p", "put", "v", "venda"), -1, NA))
  if (anyNA(s)) stop("tipo de opção inválido: ", paste(unique(t[is.na(s)]), collapse = ", "))
  s
}

# Recicla todas as entradas para o mesmo tamanho (ifelse devolve o tamanho do teste, então isso importa).
.reciclar <- function(...) {
  x <- list(...)
  n <- max(lengths(x))
  lapply(x, rep_len, length.out = n)
}

gregas_gbs <- function(S, K, T, r, b, sigma, tipo = "call") {
  v <- .reciclar(S = S, K = K, T = T, r = r, b = b, sigma = sigma, tipo = tipo)
  S <- v$S; K <- v$K; T <- v$T; r <- v$r; b <- v$b; sigma <- v$sigma; tipo <- v$tipo
  if (any(S <= 0) || any(K <= 0)) stop("preço do ativo e strike precisam ser positivos")
  if (any(T < 0) || any(sigma < 0)) stop("prazo e volatilidade não podem ser negativos")
  phi <- sinal_tipo(tipo)
  vol_t <- sigma * sqrt(T)
  d1 <- (log(S / K) + (b + sigma^2 / 2) * T) / vol_t
  d1[is.nan(d1) & vol_t == 0] <- 0          # forward no strike com vol_t = 0: limite com preço 0
  d2 <- d1 - vol_t
  carry <- exp((b - r) * T); desc <- exp(-r * T)
  n_d1 <- stats::dnorm(d1); N1 <- stats::pnorm(phi * d1); N2 <- stats::pnorm(phi * d2)
  positivo <- vol_t > 0
  gamma <- ifelse(positivo, carry * n_d1 / (S * vol_t), 0)
  decaimento <- ifelse(positivo, S * carry * n_d1 * sigma / (2 * sqrt(T)), 0)
  data.frame(
    preco = phi * (S * carry * N1 - K * desc * N2),
    delta = phi * carry * N1,
    gamma = gamma,
    vega  = S * carry * n_d1 * sqrt(T),
    theta = -decaimento - phi * (b - r) * S * carry * N1 - phi * r * K * desc * N2
  )
}

gbs <- function(S, K, T, r, b, sigma, tipo = "call") gregas_gbs(S, K, T, r, b, sigma, tipo)$preco

black_scholes <- function(S, K, T, r, sigma, q = 0, tipo = "call") gbs(S, K, T, r, r - q, sigma, tipo)

gregas_black_scholes <- function(S, K, T, r, sigma, q = 0, tipo = "call") {
  g <- gregas_gbs(S, K, T, r, r - q, sigma, tipo)
  v <- .reciclar(S = S, K = K, T = T, r = r, q = q, sigma = sigma, tipo = tipo)
  phi <- sinal_tipo(v$tipo)
  vol_t <- v$sigma * sqrt(v$T)
  d2 <- (log(v$S / v$K) + (v$r - v$q + v$sigma^2 / 2) * v$T) / vol_t - vol_t
  d2[is.nan(d2)] <- 0
  g$rho <- phi * v$K * v$T * exp(-v$r * v$T) * stats::pnorm(phi * d2)
  g
}

black76 <- function(F, K, T, r, sigma, tipo = "call") gbs(F, K, T, r, 0, sigma, tipo)

gregas_black76 <- function(F, K, T, r, sigma, tipo = "call") {
  g <- gregas_gbs(F, K, T, r, 0, sigma, tipo)
  g$rho <- -rep_len(T, nrow(g)) * g$preco
  g
}

# Vol implícita por Brent (uniroot), com checagem dos limites de não arbitragem. Sem solução: NA + motivo.
vol_implicita_uma <- function(preco, S, K, T, r, b, tipo, vol_min = 1e-4, vol_max = 5, tol = 1e-12) {
  falha <- function(motivo) structure(NA_real_, motivo = motivo)
  if (!is.finite(preco) || preco <= 0) return(falha("preço ausente ou não positivo"))
  if (T <= 0) return(falha("opção vencida (T <= 0)"))
  fwd_desc <- S * exp((b - r) * T); k_desc <- K * exp(-r * T)
  if (sinal_tipo(tipo) > 0) { minimo <- max(fwd_desc - k_desc, 0); maximo <- fwd_desc }
  else { minimo <- max(k_desc - fwd_desc, 0); maximo <- k_desc }
  folga <- 1e-12 * max(1, maximo)
  if (preco <= minimo + folga) return(falha(sprintf("preço no ou abaixo do valor intrínseco descontado (%.6g)", minimo)))
  if (preco >= maximo - folga) return(falha(sprintf("preço no ou acima do limite superior (%.6g)", maximo)))
  erro <- function(v) gbs(S, K, T, r, b, v, tipo) - preco
  if (erro(vol_min) > 0) return(falha(sprintf("vol abaixo de %.2f%%", 100 * vol_min)))
  if (erro(vol_max) < 0) return(falha(sprintf("vol acima de %.0f%%", 100 * vol_max)))
  structure(stats::uniroot(erro, c(vol_min, vol_max), tol = tol, maxiter = 500)$root, motivo = "ok")
}

vol_implicita <- function(preco, S, K, T, r, q = 0, tipo = "call", modelo = "black_scholes", ...) {
  if (!modelo %in% c("black_scholes", "black76")) stop("modelo desconhecido: ", modelo)
  b <- if (modelo == "black76") 0 * r else r - q
  args <- data.frame(preco = preco, S = S, K = K, T = T, r = r, b = b, tipo = tipo, stringsAsFactors = FALSE)
  vapply(seq_len(nrow(args)), function(i) {
    a <- args[i, ]
    as.numeric(vol_implicita_uma(a$preco, a$S, a$K, a$T, a$r, a$b, a$tipo, ...))
  }, numeric(1))
}
