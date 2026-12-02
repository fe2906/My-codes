# Pipeline em R: curva pré (B3 ou sintética) -> interpolação -> opções de exemplo (preço, gregas, vol
# implícita) -> superfície de vol sintética. Saídas em outputs/r/.
#
# Uso:  Rscript r/main.R            (de qualquer pasta; só R base, sem pacotes extras)
#
# Reorganização dos scripts curvasbmf.R, options_Pricing.R e VolSurface.R (2019). O que mudou está no README.

args <- commandArgs(trailingOnly = FALSE)
arq <- sub("^--file=", "", args[grep("^--file=", args)])
source(file.path(if (length(arq)) dirname(arq[1]) else "r", "carregar.R"), encoding = "UTF-8")

options(width = 160)
cal <- criar_calendario()
data_base <- if (is.null(config$data_base)) ultimo_dia_util(Sys.Date(), cal) else as.Date(config$data_base)
log_info("data-base: %s", format(data_base))
saida <- file.path(RAIZ, config$saida$pasta)
dir.create(saida, recursive = TRUE, showWarnings = FALSE)

# 1. Curva pré
rc <- obter_vertices(config, cal, data_base, RAIZ)
log_info("curva: %s, %d vértices", rc$fonte, nrow(rc$vertices))
curva <- criar_curva(rc$vertices$du, rc$vertices$taxa, config$curva$metodo)
plotar_curva(rc$vertices, config$curva$metodo, file.path(saida, "curva_pre.png"), rc$fonte)
utils::write.csv(tabela_curva(rc$vertices), file.path(saida, "curva_interpolada.csv"), row.names = FALSE)
du_ex <- c(21, 63, 126, 252, 504, 1008)
print(data.frame(du = du_ex, taxa_pct = round(100 * taxa_curva(curva, du_ex), 4),
                 fator_desconto = round(fator_desconto(curva, du_ex), 6), pu_di1 = round(pu_di1(taxa_curva(curva, du_ex), du_ex), 2)),
      row.names = FALSE)

# 2. Opções de exemplo
opcoes <- utils::read.csv(file.path(RAIZ, config$opcoes$arquivo), comment.char = "#", stringsAsFactors = FALSE)
precos <- precificar_opcoes(opcoes, curva)
utils::write.csv(precos, file.path(saida, "opcoes_precificadas.csv"), row.names = FALSE)
log_info("opções precificadas: %d", nrow(precos))
mostra <- precos[, c("id", "modelo", "tipo", "du", "preco", "delta", "gamma", "vega_1pp", "theta_du", "vol_implicita")]
mostra[, 5:10] <- lapply(mostra[, 5:10], function(x) signif(x, 5))
print(mostra, row.names = FALSE)

# 3. Superfície de vol sintética
p <- config$superficie$parametros
sup_df <- do.call(gerar_superficie_sintetica, p)
sup <- superficie_para_matriz(sup_df)
plotar_superficie(sup, file.path(saida, "superficie_vol.png"))
log_info("superfície: %d prazos x %d deltas", length(sup$du), length(sup$delta))

# 4. (opcional) prêmios de referência da B3: preço x strike, como no options_Pricing.R original
if (!is.null(config$premios_b3)) {
  tryCatch({
    arq_pe <- baixar_premios_referencia(rc$data, file.path(RAIZ, config$curva$pasta_cache), config$url_b3,
                                        config$curva$timeout_s)
    pe <- ler_premios_referencia(arq_pe)
    png_pe <- file.path(saida, sprintf("premios_%s_%s.png", config$premios_b3$raiz, config$premios_b3$tipo))
    plotar_premios_por_strike(pe, config$premios_b3$raiz, config$premios_b3$tipo, png_pe)
    log_info("prêmios de referência: %s", basename(png_pe))
  }, error = function(e) log_aviso("prêmios de referência indisponíveis: %s", conditionMessage(e)))
}

log_info("saídas em %s", config$saida$pasta)
