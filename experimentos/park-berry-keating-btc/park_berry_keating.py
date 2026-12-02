"""Bitcoin sob a ótica da conjectura de Berry-Keating: um experimento visual.

Projeta o log-preço do BTC (últimos 12 meses) numa escala centrada em 0,5 - a "linha crítica" da
hipótese de Riemann - e desenha uma banda de largura proporcional a sqrt(E1(beta)), com beta = 1/T.

É uma ANALOGIA matemática, não um modelo preditivo: as escalas (`escala`, `divisor_banda`) são
escolhas visuais e não há teste estatístico de que a banda tenha poder de previsão.

Uso: python park_berry_keating.py [--ticker BTC-USD] [--dias 365] [--T 252] [--saida btc_estabilidade.png]
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import time

import numpy as np
from scipy.special import exp1

log = logging.getLogger(__name__)
LINHA_CRITICA = 0.5


def baixar_precos(ticker: str, inicio: dt.date, fim: dt.date, tentativas: int = 3) -> np.ndarray:
    """Fechamentos diários do Yahoo Finance (yfinance), com novas tentativas e espera crescente."""
    import yfinance as yf  # import tardio: os testes não precisam de rede nem do pacote

    for n in range(1, tentativas + 1):
        try:
            dados = yf.download(ticker, start=inicio.isoformat(), end=fim.isoformat(), progress=False, threads=False)
            if dados.empty:
                dados = yf.Ticker(ticker).history(start=inicio.isoformat(), end=fim.isoformat())
            if not dados.empty:
                fechamento = dados["Close"]
                fechamento = fechamento.iloc[:, 0] if fechamento.ndim > 1 else fechamento   # yfinance >= 0.2 pode devolver MultiIndex
                return fechamento.dropna().to_numpy(dtype=float)
        except Exception as e:  # erro de rede/limite do Yahoo: tenta de novo
            log.warning("tentativa %d de %d falhou: %s", n, tentativas, e)
        time.sleep(2 * n)
    raise RuntimeError(f"não foi possível obter preços de {ticker}")


def estado_de_energia(precos: np.ndarray, escala: float = 0.1) -> np.ndarray:
    """Log-preço relativo ao primeiro dia, centrado na média e deslocado para a linha crítica (0,5)."""
    log_precos = np.log(precos / precos[0])
    return LINHA_CRITICA + (log_precos - log_precos.mean()) * escala


def meia_largura_banda(T: int = 252, divisor: float = 15.0) -> float:
    """Meia-largura da banda: sqrt(E1(1/T)) / divisor, onde E1 é a integral exponencial."""
    return float(np.sqrt(exp1(1.0 / T)) / divisor)


def plotar(estado: np.ndarray, banda: float, T: int, titulo_periodo: str, saida: str) -> None:
    import matplotlib.pyplot as plt

    plt.figure(figsize=(12, 7))
    plt.plot(estado, label="Estado de energia (log-preço normalizado)", color="black", lw=1.5)
    plt.axhline(LINHA_CRITICA, color="blue", linestyle="--", label="Linha crítica (0,5)")
    plt.fill_between(range(len(estado)), LINHA_CRITICA - banda, LINHA_CRITICA + banda, color="cyan", alpha=0.3,
                     label=f"Banda sqrt(E1(β))/15, β = 1/{T}")
    plt.title(f"Bitcoin sob a ótica da conjectura de Berry-Keating (experimento)\n{titulo_periodo}")
    plt.xlabel("dias")
    plt.ylabel("projeção (escala arbitrária)")
    plt.legend()
    plt.grid(True, alpha=0.2)
    plt.savefig(saida, dpi=200, bbox_inches="tight")
    log.info("gráfico salvo em %s", saida)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--ticker", default="BTC-USD")
    p.add_argument("--dias", type=int, default=365)
    p.add_argument("--T", type=int, default=252, help="ciclo em dias úteis (beta = 1/T)")
    p.add_argument("--saida", default="btc_estabilidade.png")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    fim = dt.date.today()
    inicio = fim - dt.timedelta(days=args.dias)
    precos = baixar_precos(args.ticker, inicio, fim)
    estado = estado_de_energia(precos)
    banda = meia_largura_banda(args.T)
    fora = np.mean(np.abs(estado - LINHA_CRITICA) > banda)
    log.info("%d dias; %.0f%% dos dias fora da banda", len(precos), 100 * fora)
    plotar(estado, banda, args.T, f"{args.ticker}, {inicio} a {fim}", args.saida)


if __name__ == "__main__":
    main()
