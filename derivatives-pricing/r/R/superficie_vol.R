# Superfície de volatilidade em (DU, delta da call). Gerada de forma SINTÉTICA (o arquivo que o script
# original lia não é redistribuível), com a mesma fórmula do lado Python:
#   vol = atm(T) + inclinacao(T) (delta - 0,5) + curvatura (delta - 0,5)^2
#   atm(T) = vol_longa + (vol_curta - vol_longa) e^{-T/tau};  inclinacao(T) = inclinacao_1a / sqrt(max(T, 1/12))

gerar_superficie_sintetica <- function(dus, deltas, vol_curta = 0.34, vol_longa = 0.27, tau = 0.75,
                                       inclinacao_1a = 0.06, curvatura = 0.10) {
  g <- expand.grid(delta = deltas, du = dus)
  T <- g$du / 252
  atm <- vol_longa + (vol_curta - vol_longa) * exp(-T / tau)
  inclinacao <- inclinacao_1a / sqrt(pmax(T, 1 / 12))
  data.frame(du = g$du, delta = g$delta,
             vol = round(atm + inclinacao * (g$delta - 0.5) + curvatura * (g$delta - 0.5)^2, 6))
}

# Formato longo -> matriz (linhas = DU, colunas = delta), com eixos ORDENADOS.
# O original montava a matriz com unique() sem ordenar (a superfície "dobrava" se o arquivo viesse fora de
# ordem) e com dois loops chamando filter() a cada célula.
superficie_para_matriz <- function(df) {
  faltam <- setdiff(c("du", "delta", "vol"), names(df))
  if (length(faltam)) stop("colunas ausentes na superfície: ", paste(faltam, collapse = ", "))
  m <- tapply(df$vol, list(df$du, df$delta), mean)
  m <- m[order(as.numeric(rownames(m))), order(as.numeric(colnames(m))), drop = FALSE]
  if (anyNA(m)) stop("a superfície precisa ter todos os pares (du, delta)")
  list(du = as.numeric(rownames(m)), delta = as.numeric(colnames(m)), vol = unname(m))
}

plotar_superficie <- function(sup, arquivo_png, titulo = "Superfície de volatilidade (sintética)") {
  z <- t(sup$vol) * 100                       # persp: linhas de z = x (delta), colunas = y (DU)
  nx <- nrow(z); ny <- ncol(z)
  facetas <- (z[-1, -1] + z[-1, -ny] + z[-nx, -1] + z[-nx, -ny]) / 4
  paleta <- grDevices::colorRampPalette(c("#cde2fb", "#86b6ef", "#3987e5", "#1c5cab", "#0d366b"))(64)
  cores <- paleta[cut(facetas, 64, labels = FALSE)]
  grDevices::png(arquivo_png, width = 1000, height = 800, res = 120)
  on.exit(grDevices::dev.off())
  graphics::par(mar = c(1, 1, 3, 1))
  graphics::persp(sup$delta, sup$du, z, theta = -40, phi = 25, expand = 0.6, col = cores, border = "#ffffff80",
                  ticktype = "detailed", xlab = "delta da call", ylab = "prazo (DU)", zlab = "vol (% a.a.)",
                  main = titulo, cex.axis = 0.7, cex.lab = 0.9)
  invisible(arquivo_png)
}
