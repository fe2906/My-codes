# =============================================================================
# Risco de liquidez (base R).
#
# Hipótese central: por dia é possível negociar `participacao` x ADV (volume médio
# diário de 30 dias, em quantidade) de cada ação sem impacto relevante. Classes
# listadas em `classes_liquidez_imediata` (ETF de índice, futuros, câmbio) são
# consideradas liquidadas no 1o dia.
# =============================================================================

#' Posições de uma carteira, com a coluna `quantidade_vendida` (módulo das posições short).
#' "CONSOLIDADO" soma os fundos listados em `consolidado`. No consolidado as quantidades
#' entram em módulo: um fundo comprado e outro vendido no mesmo papel disputam o mesmo
#' volume, não se compensam.
posicoes_carteira <- function(cart, nome, consolidado = character(0)) {
  if (nome != "CONSOLIDADO") {
    p <- cart[cart$carteira == nome, , drop = FALSE]
    if (!nrow(p)) stop("carteira '", nome, "' não encontrada")
    p$quantidade_vendida <- pmax(-p$quantidade, 0)
    return(p)
  }
  p <- cart[cart$carteira %in% consolidado, , drop = FALSE]
  if (!nrow(p)) stop("nenhum fundo do consolidado encontrado: ", paste(consolidado, collapse = ", "))
  q <- rowsum(abs(p$quantidade), p$ativo)
  qv <- rowsum(pmax(-p$quantidade, 0), p$ativo)
  n <- rowsum(abs(p$notional), p$ativo)
  base <- p[!duplicated(p$ativo), , drop = FALSE]
  base <- base[match(rownames(q), base$ativo), , drop = FALSE]
  base$carteira <- "CONSOLIDADO"
  base$quantidade <- q[, 1]
  base$quantidade_vendida <- qv[, 1]
  base$notional <- n[, 1]
  rownames(base) <- NULL
  base
}

#' Pregões para zerar a posição negociando `part` x ADV por dia.
dias_para_zerar <- function(q, adv, part) {
  d <- abs(q) / (part * adv)
  d[is.na(adv) | adv <= 0] <- Inf
  d
}

.filtrar_liquidaveis <- function(pos, classes_acoes, classes_imediatas) {
  pos[pos$classe %in% c(classes_acoes, classes_imediatas), , drop = FALSE]
}

#' % do short interest do mercado tomado pelas posições vendidas (NA para quem não está vendido).
.pct_short_interest <- function(pos) {
  ifelse(pos$quantidade_vendida > 0, pos$quantidade_vendida / pos$short_interest, NA)
}

#' Curva de liquidação dia a dia (1..H): fração de cada posição e % da carteira (bruta) liquidada.
curva_liquidacao <- function(pos, part, H, classes_acoes, classes_imediatas) {
  pos <- .filtrar_liquidaveis(pos, classes_acoes, classes_imediatas)
  q_abs <- abs(pos$quantidade)
  not_abs <- abs(pos$notional)
  vol_dia <- part * pos$adv_30d
  vol_dia[is.na(vol_dia) | vol_dia < 0] <- 0
  acum <- outer(vol_dia, seq_len(H))                       # volume negociável acumulado em d dias
  frac <- pmin(acum, q_abs) / q_abs                        # matriz primeiro (preserva dim); q_abs recicla por linha
  frac[q_abs == 0, ] <- 1
  frac[pos$classe %in% classes_imediatas, ] <- 1
  dimnames(frac) <- list(pos$ativo, paste0("d", seq_len(H)))
  notional_liq <- colSums(frac * not_abs)
  list(frac = frac, notional_liq = unname(notional_liq), pct = unname(notional_liq / sum(not_abs)),
       total = sum(not_abs))
}

#' Tabela por posição: dias para zerar em cada participação, % do free float e do short interest.
tabela_liquidez <- function(pos, liq) {
  pos <- .filtrar_liquidaveis(pos, liq$classes_acoes, liq$classes_liquidez_imediata)
  out <- data.frame(ativo = pos$ativo, classe = pos$classe, quantidade = pos$quantidade,
                    notional = pos$notional, adv_30d = pos$adv_30d, stringsAsFactors = FALSE)
  e_acao <- pos$classe %in% liq$classes_acoes
  for (p in liq$participacoes_adv) {
    d <- dias_para_zerar(pos$quantidade, pos$adv_30d, p)
    d[!e_acao] <- 1
    out[[paste0("dias_", rotulo_participacao(p))]] <- d
  }
  out$pct_free_float <- ifelse(e_acao, abs(pos$quantidade) / pos$free_float, NA)
  out$pct_short_interest <- ifelse(e_acao, .pct_short_interest(pos), NA)
  out
}

#' Resumo de liquidez de um conjunto de posições (usado por carteira e em cada AUM simulado).
resumo_liquidez <- function(pos, liq) {
  acoes <- pos[pos$classe %in% liq$classes_acoes, , drop = FALSE]
  res <- numeric(0)
  for (p in liq$participacoes_adv) {
    d <- dias_para_zerar(acoes$quantidade, acoes$adv_30d, p)
    res[[paste0("dias_max_", rotulo_participacao(p))]] <- if (length(d)) max(d) else 0
  }
  d_curva <- dias_para_zerar(acoes$quantidade, acoes$adv_30d, liq$participacao_curva)
  pesos <- abs(acoes$notional)
  res[["dias_medio_pond"]] <- if (sum(pesos) > 0) sum(pesos * d_curva) / sum(pesos) else 0
  curva <- curva_liquidacao(pos, liq$participacao_curva, max(liq$horizontes_resumo),
                            liq$classes_acoes, liq$classes_liquidez_imediata)
  for (h in liq$horizontes_resumo) res[[paste0("pct_liq_", h, "d")]] <- curva$pct[h]
  ff <- abs(acoes$quantidade) / acoes$free_float
  si <- .pct_short_interest(acoes)
  res[["pct_free_float_max"]] <- if (any(is.finite(ff))) max(ff[is.finite(ff)]) else 0
  res[["pct_short_interest_max"]] <- if (any(is.finite(si))) max(si[is.finite(si)]) else 0
  res
}

#' Grade de AUM a partir de início, fim e passo (sem tamanhos repetidos).
grade_aum <- function(inicio, fim, passo) {
  if (passo <= 0) stop("aum_passo deve ser positivo")
  n <- round((fim - inicio) / passo)
  g <- inicio + (0:n) * passo
  if (anyDuplicated(g)) stop("grade de AUM com tamanhos repetidos")
  g
}

#' Simulação de AUM: escala as posições por AUM / PL da própria carteira escalada.
#' Um laço sobre a grade, sem cópias manuais: cada tamanho aparece uma única vez.
simular_aum <- function(pos, pl_base, grade, liq) {
  if (!is.finite(pl_base) || pl_base <= 0) stop("PL base inválido para a simulação de AUM")
  linhas <- lapply(grade, function(aum) {
    f <- aum / pl_base
    p <- pos
    for (col in c("quantidade", "quantidade_vendida", "notional")) p[[col]] <- p[[col]] * f
    c(aum = aum, fator = f, resumo_liquidez(p, liq))
  })
  as.data.frame(do.call(rbind, linhas))
}
