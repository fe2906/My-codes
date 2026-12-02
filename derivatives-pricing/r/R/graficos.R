# Gráficos em R base (o original usava ggplot2/plotly; aqui sem dependências).

COR_FF <- "#2a78d6"; COR_SPLINE <- "#eb6834"; COR_TINTA <- "#0b0b0b"; COR_GRADE <- "#e6e5e1"

plotar_curva <- function(vertices, metodo_base, arquivo_png, titulo) {
  ff <- criar_curva(vertices$du, vertices$taxa, "flat_forward")
  sp <- criar_curva(vertices$du, vertices$taxa, "spline")
  du <- seq(1, max(vertices$du), by = 2)
  grDevices::png(arquivo_png, width = 1400, height = 560, res = 120)
  on.exit(grDevices::dev.off())
  graphics::par(mfrow = c(1, 2), mar = c(4.5, 4.5, 3, 1), las = 1)

  y <- 100 * c(taxa_curva(ff, du), taxa_curva(sp, du), vertices$taxa)
  graphics::plot(du, 100 * taxa_curva(ff, du), type = "n", ylim = range(y), xlab = "prazo (dias úteis)",
                 ylab = "% a.a. (base 252)", main = paste("Taxa à vista -", titulo), cex.main = 0.95)
  graphics::grid(nx = NA, ny = NULL, col = COR_GRADE, lty = 1)
  graphics::lines(du, 100 * taxa_curva(ff, du), col = COR_FF, lwd = 2)
  graphics::lines(du, 100 * taxa_curva(sp, du), col = COR_SPLINE, lwd = 2, lty = 3)
  graphics::points(vertices$du, 100 * vertices$taxa, pch = 21, bg = COR_TINTA, col = "white", cex = 1.1)
  graphics::legend("topright", c("flat-forward 252", "spline cúbica", "vértices"), col = c(COR_FF, COR_SPLINE, COR_TINTA),
                   lty = c(1, 3, NA), pch = c(NA, NA, 16), lwd = 2, bty = "n", cex = 0.85)

  t_ff <- 100 * taxa_termo(ff, du, du + 21); t_sp <- 100 * taxa_termo(sp, du, du + 21)
  graphics::plot(du, t_ff, type = "n", ylim = range(c(t_ff, t_sp)), xlab = "início do termo (dias úteis)",
                 ylab = "% a.a. (base 252)", main = "Taxa a termo de 21 DU", cex.main = 0.95)
  graphics::grid(nx = NA, ny = NULL, col = COR_GRADE, lty = 1)
  graphics::lines(du, t_ff, col = COR_FF, lwd = 2)
  graphics::lines(du, t_sp, col = COR_SPLINE, lwd = 2, lty = 3)
  graphics::legend("topright", c("flat-forward 252", "spline cúbica"), col = c(COR_FF, COR_SPLINE),
                   lty = c(1, 3), lwd = 2, bty = "n", cex = 0.85)
  invisible(arquivo_png)
}

# Preço x strike por vencimento (o gráfico do script original, agora com os dados oficiais da B3 e sem o
# preço à vista do Yahoo, que o original buscava "na data" mas na verdade era sempre o de hoje).
plotar_premios_por_strike <- function(premios, raiz, tipo, arquivo_png) {
  sel <- premios[startsWith(premios$ativo, raiz) & premios$tipo == tipo, , drop = FALSE]
  if (nrow(sel) == 0) stop("nenhuma opção ", tipo, " com raiz ", raiz, " no arquivo de prêmios")
  sel <- sel[order(sel$vencimento, sel$strike), ]
  vencs <- sort(unique(sel$vencimento))
  if (length(vencs) > 6) {            # no máximo 6 séries; o resto é cortado (e avisado)
    message("mostrando os 6 primeiros de ", length(vencs), " vencimentos")
    vencs <- vencs[1:6]
    sel <- sel[sel$vencimento %in% vencs, ]
  }
  cores <- c("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300")[seq_along(vencs)]
  grDevices::png(arquivo_png, width = 1100, height = 650, res = 120)
  on.exit(grDevices::dev.off())
  graphics::par(mar = c(4.5, 4.5, 3, 1), las = 1)
  nome_tipo <- if (tipo == "C") "Calls" else "Puts"
  graphics::plot(sel$strike, sel$premio, type = "n", xlab = "strike", ylab = "prêmio de referência (R$)",
                 main = sprintf("%s de %s - prêmio x strike (B3, %s)", nome_tipo, raiz, format(sel$data[1], "%d/%m/%Y")))
  graphics::grid(col = COR_GRADE, lty = 1)
  for (i in seq_along(vencs)) {
    s <- sel[sel$vencimento == vencs[i], ]
    graphics::lines(s$strike, s$premio, col = cores[i], lwd = 2)
    graphics::points(s$strike, s$premio, col = cores[i], pch = 16, cex = 0.8)
  }
  graphics::legend("topright", format(vencs, "%d/%m/%Y"), col = cores, lwd = 2, pch = 16, bty = "n", cex = 0.8,
                   title = "vencimento")
  invisible(arquivo_png)
}
