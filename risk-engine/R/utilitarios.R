# =============================================================================
# Utilitários do núcleo R: log, leitura/gravação de CSV, rótulos e janelas.
# =============================================================================

.log_estado <- new.env()
.log_estado$arquivo <- NULL

log_iniciar <- function(arquivo) {
  dir.create(dirname(arquivo), showWarnings = FALSE, recursive = TRUE)
  cat("", file = arquivo)
  .log_estado$arquivo <- arquivo
  invisible(arquivo)
}

log_msg <- function(nivel, ...) {
  linha <- sprintf("%s [%s] %s", format(Sys.time(), "%Y-%m-%d %H:%M:%S"), nivel, paste0(...))
  cat(linha, "\n", sep = "")
  if (!is.null(.log_estado$arquivo)) cat(linha, "\n", sep = "", file = .log_estado$arquivo, append = TRUE)
  invisible(linha)
}
log_info <- function(...) log_msg("INFO", ...)
log_aviso <- function(...) log_msg("AVISO", ...)
log_erro <- function(...) log_msg("ERRO", ...)

ler_csv <- function(arquivo) {
  if (!file.exists(arquivo)) stop("arquivo não encontrado: ", arquivo)
  utils::read.csv(arquivo, stringsAsFactors = FALSE, check.names = FALSE, na.strings = c("", "NA"))
}

gravar_csv <- function(df, arquivo) {
  dir.create(dirname(arquivo), showWarnings = FALSE, recursive = TRUE)
  utils::write.csv(df, arquivo, row.names = FALSE, na = "")
  log_info("gravado ", basename(arquivo), " (", nrow(df), " linhas)")
  invisible(arquivo)
}

# --- rótulos gerados a partir dos parâmetros (mesmas regras de src/risk_engine/rotulos.py) ---
rotulo_confianca <- function(conf) sub("\\.?0+$", "", sprintf("%.3f", conf * 100))
rotulo_janela <- function(janela, dias_ano = 252) {
  ifelse(janela %% dias_ano == 0, paste0(janela %/% dias_ano, "a"), paste0(janela, "d"))
}
nome_cenario <- function(janela, conf, dias_ano = 252) {
  paste0("es_", rotulo_janela(janela, dias_ano), "_", rotulo_confianca(conf))
}
rotulo_participacao <- function(part) sprintf("%g", part * 100)

#' Últimas `n` linhas de uma matriz; avisa se o histórico for mais curto que a janela pedida.
janela_final <- function(X, n, contexto = "") {
  if (n > nrow(X)) {
    log_aviso("janela de ", n, " pregões pedida", if (nzchar(contexto)) paste0(" (", contexto, ")"),
              ", só há ", nrow(X), ": usando todo o histórico")
    n <- nrow(X)
  }
  X[(nrow(X) - n + 1):nrow(X), , drop = FALSE]
}

#' Pasta do script em execução (Rscript --file=...), para achar os outros arquivos do núcleo.
pasta_do_script <- function() {
  arg <- grep("^--file=", commandArgs(trailingOnly = FALSE), value = TRUE)
  if (length(arg)) return(dirname(normalizePath(sub("^--file=", "", arg[1]))))
  getwd()
}
