# Calendário de dias úteis brasileiro, gerado por regra (feriados nacionais, base da contagem DU/252).
#
# Fixos: 01/01, 21/04, 01/05, 07/09, 12/10, 02/11, 15/11, 20/11 (desde 2024, Lei 14.759/2023) e 25/12.
# Móveis (P = Páscoa): Carnaval segunda e terça (P-48, P-47), Sexta-feira Santa (P-2), Corpus Christi (P+60).
# Carnaval e Corpus Christi são ponto facultativo na lei, mas sem liquidação financeira: entram (calendário
# ANBIMA). Quarta-feira de Cinzas é dia útil. Fechamentos só de pregão (24/12, 31/12) vão em feriados_extras.
#
# O script original usava o pacote bizdays ("Brazil/ANBIMA"); esta versão não tem dependências.

pascoa <- function(ano) {
  # Algoritmo de Meeus/Jones/Butcher (calendário gregoriano), vetorizado
  a <- ano %% 19; b <- ano %/% 100; c <- ano %% 100; d <- b %/% 4; e <- b %% 4
  f <- (b + 8) %/% 25; g <- (b - f + 1) %/% 3; h <- (19 * a + b - d - g + 15) %% 30
  i <- c %/% 4; k <- c %% 4; l <- (32 + 2 * e + 2 * i - h - k) %% 7; m <- (a + 11 * h + 22 * l) %/% 451
  n <- h + l - 7 * m + 114
  as.Date(sprintf("%04d-%02d-%02d", as.integer(ano), as.integer(n %/% 31), as.integer(n %% 31 + 1)))
}

feriados_nacionais <- function(anos) {
  fixos <- data.frame(
    mes   = c(1, 4, 5, 9, 10, 11, 11, 11, 12),
    dia   = c(1, 21, 1, 7, 12, 2, 15, 20, 25),
    desde = c(0, 0, 0, 0, 0, 0, 0, 2024, 0),
    nome  = c("Confraternização Universal", "Tiradentes", "Dia do Trabalho", "Independência do Brasil",
              "Nossa Senhora Aparecida", "Finados", "Proclamação da República",
              "Dia Nacional de Zumbi e da Consciência Negra", "Natal"),
    stringsAsFactors = FALSE
  )
  moveis <- data.frame(delta = c(-48, -47, -2, 60),
                       nome = c("Carnaval (segunda-feira)", "Carnaval (terça-feira)", "Sexta-feira Santa",
                                "Corpus Christi"), stringsAsFactors = FALSE)
  partes <- lapply(anos, function(ano) {
    fx <- fixos[ano >= fixos$desde, ]
    rbind(data.frame(data = as.Date(sprintf("%04d-%02d-%02d", ano, fx$mes, fx$dia)), nome = fx$nome),
          data.frame(data = pascoa(ano) + moveis$delta, nome = moveis$nome))
  })
  out <- do.call(rbind, partes)
  out[order(out$data), , drop = FALSE]
}

criar_calendario <- function(ano_inicial = 1990, ano_final = 2100, feriados_extras = NULL) {
  fer <- feriados_nacionais(ano_inicial:ano_final)
  datas_fer <- sort(unique(c(fer$data, as.Date(feriados_extras))))
  dias <- seq(as.Date(sprintf("%d-01-01", ano_inicial)), as.Date(sprintf("%d-12-31", ano_final)), by = "day")
  util <- as.POSIXlt(dias)$wday %in% 1:5 & !(dias %in% datas_fer)
  list(ano_inicial = ano_inicial, ano_final = ano_final, feriados = fer, inicio = dias[1],
       util = util, acumulado = c(0L, cumsum(util)), uteis = dias[util])
}

.indice_dia <- function(datas, cal, folga = 0L) {
  i <- as.integer(as.Date(datas) - cal$inicio) + 1L
  if (any(is.na(i)) || any(i < 1L | i > length(cal$util) + folga))
    stop("data fora do intervalo do calendário (", cal$ano_inicial, "-", cal$ano_final, ")")
  i
}

eh_dia_util <- function(datas, cal) cal$util[.indice_dia(datas, cal)]

# Dias úteis em [inicio, fim). Com as duas datas úteis é igual a (inicio, fim], a convenção da B3 para DI1.
dias_uteis <- function(inicio, fim, cal) {
  cal$acumulado[.indice_dia(fim, cal, 1L)] - cal$acumulado[.indice_dia(inicio, cal, 1L)]
}

# n-ésimo dia útil depois (n > 0) ou antes (n < 0). Sábado + 1 = segunda; sábado - 1 = sexta; n = 0 ajusta para frente.
somar_dias_uteis <- function(datas, n, cal) {
  tam <- max(length(datas), length(n))
  d <- rep_len(as.Date(datas), tam)
  n <- rep_len(as.integer(n), tam)
  .indice_dia(d, cal)
  ate_hoje <- findInterval(as.numeric(d), as.numeric(cal$uteis))          # nº de dias úteis <= d
  antes <- findInterval(as.numeric(d) - 1, as.numeric(cal$uteis))         # nº de dias úteis < d
  pos <- ifelse(n > 0, ate_hoje + n, antes + 1L + n)
  if (any(pos < 1L | pos > length(cal$uteis))) stop("resultado fora do intervalo do calendário")
  cal$uteis[pos]
}

ultimo_dia_util <- function(ate = Sys.Date(), cal) somar_dias_uteis(ate, -1L, cal)

primeiro_dia_util_do_mes <- function(ano, mes, cal) {
  somar_dias_uteis(as.Date(sprintf("%04d-%02d-01", as.integer(ano), as.integer(mes))), 0L, cal)
}

dias_uteis_no_ano <- function(ano, cal) {
  dias_uteis(as.Date(sprintf("%d-01-01", ano)), as.Date(sprintf("%d-01-01", ano + 1)), cal)
}
