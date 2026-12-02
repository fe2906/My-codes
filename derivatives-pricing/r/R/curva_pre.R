# Curva pré (DI x pré): taxa exponencial base 252, fator (1 + taxa)^(DU/252).
#
# flat_forward (padrão do mercado): ln(fator) linear em DU entre vértices = taxa a termo constante entre eles.
#   Antes do 1º vértice vale a taxa do 1º vértice; depois do último, mantém a última taxa a termo.
# spline: spline cúbica natural nas taxas (stats::splinefun), com taxa constante fora dos vértices.
#   O script original usava spline() (método "fmm") em dias corridos e extrapolava o polinômio.

nelson_siegel <- function(du, beta0, beta1, beta2, tau) {
  x <- pmax(du / 252 / tau, 1e-12)
  carga <- -expm1(-x) / x
  beta0 + beta1 * carga + beta2 * (carga - exp(-x))
}

# Curva SINTÉTICA (Nelson-Siegel), reserva quando a B3 não responde. Mesmo resultado do gerador em Python.
gerar_curva_sintetica <- function(vertices_du, beta0 = 0.115, beta1 = 0.025, beta2 = -0.020, tau = 1.5) {
  data.frame(du = vertices_du, taxa = round(nelson_siegel(vertices_du, beta0, beta1, beta2, tau), 8))
}

criar_curva <- function(du, taxa, metodo = c("flat_forward", "spline")) {
  metodo <- match.arg(metodo)
  du <- as.numeric(du); taxa <- as.numeric(taxa)
  if (length(du) == 0 || length(du) != length(taxa)) stop("du e taxa precisam ter o mesmo tamanho")
  if (any(du <= 0) || any(diff(du) <= 0)) stop("DU dos vértices precisam ser positivos e estritamente crescentes")
  if (any(!is.finite(taxa)) || any(taxa <= -1)) stop("taxas inválidas")
  if (metodo == "spline" && length(du) < 2) stop("spline precisa de pelo menos 2 vértices")
  structure(list(du = du, taxa = taxa, metodo = metodo,
                 du0 = c(0, du), lnf0 = c(0, du / 252 * log1p(taxa)),
                 spline = if (metodo == "spline") stats::splinefun(du, taxa, method = "natural") else NULL),
            class = "curva_pre")
}

.taxa_spline <- function(curva, du) curva$spline(pmin(pmax(du, curva$du[1]), curva$du[length(curva$du)]))

ln_fator <- function(curva, du) {
  if (any(du < 0)) stop("prazo negativo")
  if (curva$metodo == "spline") return(du / 252 * log1p(.taxa_spline(curva, du)))
  n <- length(curva$du0)
  lnf <- stats::approx(curva$du0, curva$lnf0, xout = pmin(du, curva$du0[n]))$y
  inclinacao <- (curva$lnf0[n] - curva$lnf0[n - 1]) / (curva$du0[n] - curva$du0[n - 1])
  ifelse(du > curva$du0[n], curva$lnf0[n] + inclinacao * (du - curva$du0[n]), lnf)
}

fator_desconto <- function(curva, du) exp(-ln_fator(curva, du))

taxa_curva <- function(curva, du) {
  if (curva$metodo == "spline") return(.taxa_spline(curva, du))
  r <- expm1(ln_fator(curva, du) * 252 / du)
  ifelse(du == 0, curva$taxa[1], r)
}

taxa_termo <- function(curva, du1, du2) {
  if (any(du2 <= du1)) stop("du2 precisa ser maior que du1")
  expm1((ln_fator(curva, du2) - ln_fator(curva, du1)) * 252 / (du2 - du1))
}

# DI1: PU = 100.000 / (1 + taxa)^(DU/252)
pu_di1 <- function(taxa, du, valor_face = 1e5) valor_face / (1 + taxa)^(du / 252)
taxa_di1 <- function(pu, du, valor_face = 1e5) (valor_face / pu)^(252 / du) - 1
