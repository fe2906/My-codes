# Lado R da checagem de paridade R x Python (chamado por python/scripts/paridade_r_python.py).
#   Rscript r/paridade.R opcoes <entrada.csv> <saida.csv>
#     entrada: modelo (black_scholes|black76), tipo, S, K, T, r, sigma, q
#     saída: preco, delta, gamma, vega, theta, rho e vol implícita do próprio preço
#   Rscript r/paridade.R curva <vertices.csv> <du.csv> <saida.csv>
#     vertices: du, taxa_aa (% a.a.); du.csv: coluna du. Saída: taxas e fatores nos dois métodos.

args_todos <- commandArgs(trailingOnly = FALSE)
arq <- sub("^--file=", "", args_todos[grep("^--file=", args_todos)])
source(file.path(if (length(arq)) dirname(arq[1]) else "r", "carregar.R"), encoding = "UTF-8")
a <- commandArgs(trailingOnly = TRUE)

if (a[1] == "opcoes") {
  g <- utils::read.csv(a[2], stringsAsFactors = FALSE)
  bs <- g$modelo == "black_scholes"
  out <- data.frame(preco = NA_real_, delta = NA_real_, gamma = NA_real_, vega = NA_real_, theta = NA_real_,
                    rho = NA_real_)[rep(1, nrow(g)), ]
  if (any(bs)) out[bs, ] <- gregas_black_scholes(g$S[bs], g$K[bs], g$T[bs], g$r[bs], g$sigma[bs], g$q[bs], g$tipo[bs])
  if (any(!bs)) out[!bs, ] <- gregas_black76(g$S[!bs], g$K[!bs], g$T[!bs], g$r[!bs], g$sigma[!bs], g$tipo[!bs])
  out$vol_implicita <- NA_real_
  if (any(bs)) out$vol_implicita[bs] <- vol_implicita(out$preco[bs], g$S[bs], g$K[bs], g$T[bs], g$r[bs], g$q[bs],
                                                      g$tipo[bs], "black_scholes")
  if (any(!bs)) out$vol_implicita[!bs] <- vol_implicita(out$preco[!bs], g$S[!bs], g$K[!bs], g$T[!bs], g$r[!bs], 0,
                                                        g$tipo[!bs], "black76")
  utils::write.csv(out, a[3], row.names = FALSE)
} else if (a[1] == "curva") {
  v <- utils::read.csv(a[2], comment.char = "#")
  du <- utils::read.csv(a[3])$du
  ff <- criar_curva(v$du, v$taxa_aa / 100, "flat_forward")
  sp <- criar_curva(v$du, v$taxa_aa / 100, "spline")
  out <- data.frame(du = du, taxa_ff = taxa_curva(ff, du), taxa_spline = taxa_curva(sp, du),
                    fd_ff = fator_desconto(ff, du), fd_spline = fator_desconto(sp, du))
  utils::write.csv(out, a[4], row.names = FALSE)
} else {
  stop("modo desconhecido: use 'opcoes' ou 'curva'")
}
