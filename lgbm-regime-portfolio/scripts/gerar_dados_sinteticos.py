"""Gera um arquivo de preços SINTÉTICO no mesmo formato da planilha real (para rodar sem dados licenciados).

Mercado com 2 regimes (bull/bear) por cadeia de Markov, ações com beta + componente idiossincrático
e um pouco de momentum de curto prazo, benchmarks (IBOV, dólar, S&P, juros, CDI) e índices não
negociáveis (VIX, Nasdaq, IBX100) para exercitar a exclusão do universo.

Uso: python scripts/gerar_dados_sinteticos.py [--saida data/exemplo/precos_sinteticos.csv] [--ativos 20]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


def gerar(n_ativos: int = 20, inicio: str = "2015-01-01", fim: str = "2025-12-31", seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    datas = pd.bdate_range(inicio, fim)
    n = len(datas)

    # regimes do mercado: matriz de transição diária (bull persistente, bear mais curto)
    p_fica = {0: 0.985, 1: 0.995}
    regime = np.empty(n, dtype=int)
    regime[0] = 1
    for t in range(1, n):
        regime[t] = regime[t - 1] if rng.random() < p_fica[regime[t - 1]] else 1 - regime[t - 1]
    mu = np.where(regime == 1, 0.0007, -0.0012)
    sigma = np.where(regime == 1, 0.010, 0.022)
    mercado = rng.normal(mu, sigma)

    df = pd.DataFrame(index=datas)
    df.index.name = "data"
    df["IBOV"] = 60_000 * np.exp(np.cumsum(mercado))
    df["IBX100"] = 25_000 * np.exp(np.cumsum(mercado * 0.98 + rng.normal(0, 0.002, n)))
    sp = rng.normal(0.0004, 0.011, n) + 0.3 * mercado
    df["S&P 500"] = 2_000 * np.exp(np.cumsum(sp))
    df["Nasdaq"] = 4_500 * np.exp(np.cumsum(sp * 1.2 + rng.normal(0, 0.004, n)))
    df["VIX"] = np.clip(15 + np.cumsum(rng.normal(0, 0.6, n)) * 0.2 - 400 * sp, 9, 80)
    df["USD"] = 2.6 * np.exp(np.cumsum(rng.normal(0.0001, 0.008, n) - 0.25 * mercado))
    di = 12 + np.cumsum(rng.normal(0, 0.03, n)) - 20 * np.cumsum(mercado) * 0.05
    df["DI"] = np.clip(di, 2, 16)
    for nome, base in [("USTY2Y", 1.0), ("USTY5Y", 1.6), ("USTY10Y", 2.2)]:
        df[nome] = np.clip(base + np.cumsum(rng.normal(0, 0.03, n)), 0.1, 6)
    df["CDI"] = 100 * np.cumprod(1 + df["DI"].shift(1).bfill() / 100 / 252)

    for i in range(1, n_ativos + 1):
        beta = rng.uniform(0.6, 1.5)
        idio = rng.normal(0, rng.uniform(0.012, 0.025), n)
        r = beta * mercado + idio
        # momentum fraco: parte do retorno de 5 dias passados se repete (sinal para o modelo aprender)
        r[5:] += 0.10 * pd.Series(r).rolling(5).sum().shift(1).fillna(0).to_numpy()[5:]
        preco = rng.uniform(8, 80) * np.exp(np.cumsum(r))
        serie = pd.Series(preco, index=datas)
        if i % 5 == 0:                                   # alguns ativos estreiam depois (IPO)
            serie.iloc[: rng.integers(300, 1200)] = np.nan
        if i % 7 == 0:                                   # e alguns têm buracos de cotação
            buracos = rng.choice(n, size=15, replace=False)
            serie.iloc[buracos] = np.nan
        df[f"ACAO{i:02d}"] = serie
    return df.round(4)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--saida", default="data/exemplo/precos_sinteticos.csv")
    p.add_argument("--ativos", type=int, default=20)
    p.add_argument("--seed", type=int, default=7)
    args = p.parse_args()
    df = gerar(n_ativos=args.ativos, seed=args.seed)
    saida = Path(args.saida)
    saida.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(saida)
    print(f"{saida}: {df.shape[0]} datas x {df.shape[1]} colunas ({df.index.min().date()} a {df.index.max().date()})")


if __name__ == "__main__":
    main()
