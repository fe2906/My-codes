# Carrega config e funções: source("r/carregar.R") a partir da raiz, ou via main.R / testes / paridade.
# Define DIR_R (pasta r/) e RAIZ (raiz do projeto).
local({
  base <- NULL
  # caminho deste arquivo, guardado por source() na variável "ofile" do seu quadro de execução
  for (i in rev(seq_len(sys.nframe()))) {
    of <- get0("ofile", envir = sys.frame(i), inherits = FALSE)
    if (is.character(of) && grepl("carregar\\.R$", of)) { base <- dirname(normalizePath(of)); break }
  }
  if (is.null(base)) base <- file.path(getwd(), "r")
  assign("DIR_R", base, envir = globalenv())
  assign("RAIZ", dirname(base), envir = globalenv())
})
for (.f in sort(list.files(file.path(DIR_R, "R"), pattern = "\\.R$", full.names = TRUE))) source(.f, encoding = "UTF-8")
source(file.path(DIR_R, "config.R"), encoding = "UTF-8")
rm(.f)
