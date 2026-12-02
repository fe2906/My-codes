"""Paridade R x Python: as duas implementações precisam dar o mesmo número.

    python python/scripts/paridade_r_python.py [--rscript CAMINHO] [--n 2000]

1. Sorteia N opções (Black-Scholes com dividend yield e Black-76, calls e puts, de muito dentro a muito fora
   do dinheiro), precifica em Python e em R (r/paridade.R) e compara preço, 5 gregas e vol implícita.
2. Interpola a curva de exemplo nos dois métodos (flat-forward e spline) numa grade de DU e compara.

Sai com status 1 se alguma diferença passar da tolerância. Sem R instalado, avisa e sai com status 0.
"""
from __future__ import annotations

import argparse
import glob
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "python" / "src"))

from derivbr import CurvaPre, gregas_black76, gregas_black_scholes, vol_implicita  # noqa: E402


def achar_rscript(explicito: str | None) -> str | None:
    if explicito:
        return explicito
    if os.environ.get("RSCRIPT"):
        return os.environ["RSCRIPT"]
    if shutil.which("Rscript"):
        return shutil.which("Rscript")
    candidatos = []
    for base in (os.environ.get("ProgramFiles", ""), os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        candidatos += glob.glob(os.path.join(base, "R", "R-*", "bin", "Rscript.exe"))
    return sorted(candidatos)[-1] if candidatos else None


def grade_opcoes(n: int, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    S = rng.uniform(20, 200, n)
    return pd.DataFrame({
        "modelo": rng.choice(["black_scholes", "black76"], n),
        "tipo": rng.choice(["call", "put"], n),
        "S": S, "K": S * np.exp(rng.normal(0, 0.25, n)),
        "T": rng.uniform(0.02, 3.0, n), "r": rng.uniform(0.0, 0.20, n),
        "sigma": rng.uniform(0.05, 1.0, n), "q": rng.uniform(0.0, 0.08, n),
    })


def python_opcoes(g: pd.DataFrame) -> pd.DataFrame:
    bs = (g["modelo"] == "black_scholes").to_numpy()
    cols = ["preco", "delta", "gamma", "vega", "theta", "rho"]
    out = pd.DataFrame(index=g.index, columns=cols, dtype=float)
    a = gregas_black_scholes(g.S[bs].values, g.K[bs].values, g["T"][bs].values, g.r[bs].values, g.sigma[bs].values,
                             g.q[bs].values, g.tipo[bs].values)
    b = gregas_black76(g.S[~bs].values, g.K[~bs].values, g["T"][~bs].values, g.r[~bs].values, g.sigma[~bs].values,
                       g.tipo[~bs].values)
    for c in cols:
        out.loc[bs, c], out.loc[~bs, c] = a[c], b[c]
    out["vol_implicita"] = np.nan
    out.loc[bs, "vol_implicita"] = vol_implicita(out.preco[bs].values, g.S[bs].values, g.K[bs].values,
                                                 g["T"][bs].values, g.r[bs].values, g.q[bs].values, g.tipo[bs].values)
    out.loc[~bs, "vol_implicita"] = vol_implicita(out.preco[~bs].values, g.S[~bs].values, g.K[~bs].values,
                                                  g["T"][~bs].values, g.r[~bs].values, 0.0, g.tipo[~bs].values,
                                                  modelo="black76")
    return out


def comparar(nome: str, a: np.ndarray, b: np.ndarray, tol_rel: float, tol_abs: float) -> tuple[bool, str]:
    a, b = np.asarray(a, float), np.asarray(b, float)
    ambos_nan = np.isnan(a) & np.isnan(b)
    so_um_nan = np.isnan(a) ^ np.isnan(b)
    dif = np.where(ambos_nan, 0.0, np.abs(a - b))
    lim = tol_abs + tol_rel * np.abs(np.nan_to_num(b))
    ok = not so_um_nan.any() and bool(np.all(dif[~so_um_nan] <= lim[~so_um_nan]))
    nome = f"{nome} ({int(ambos_nan.sum())} NaN nos dois)" if ambos_nan.any() else nome
    return ok, f"{nome:<34} máx |dif| = {np.nanmax(dif):.2e}   NaN só de um lado: {int(so_um_nan.sum())}   {'ok' if ok else 'FALHOU'}"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--rscript")
    p.add_argument("--n", type=int, default=2000)
    args = p.parse_args()
    rscript = achar_rscript(args.rscript)
    if not rscript or not Path(rscript).exists():
        print("[aviso] Rscript não encontrado: paridade R x Python pulada (defina RSCRIPT ou use --rscript)")
        return 0

    pasta = RAIZ / "outputs" / "paridade"
    pasta.mkdir(parents=True, exist_ok=True)
    g = grade_opcoes(args.n)
    g.to_csv(pasta / "grade_opcoes.csv", index=False)
    subprocess.run([rscript, str(RAIZ / "r" / "paridade.R"), "opcoes", str(pasta / "grade_opcoes.csv"),
                    str(pasta / "opcoes_r.csv")], check=True)
    r_ = pd.read_csv(pasta / "opcoes_r.csv")
    py = python_opcoes(g)

    linhas, tudo_ok = [], True
    for c in ["preco", "delta", "gamma", "vega", "theta", "rho"]:
        ok, txt = comparar(c, py[c], r_[c], tol_rel=1e-10, tol_abs=1e-10)
        tudo_ok &= ok
        linhas.append(txt)
    # vol implícita: tolerância do solver (os dois usam Brent, com critérios de parada diferentes)
    ok, txt = comparar("vol_implicita", py["vol_implicita"], r_["vol_implicita"], tol_rel=0, tol_abs=1e-7)
    tudo_ok &= ok
    linhas.append(txt)

    curva_csv = RAIZ / "exemplos" / "curva_pre_sintetica.csv"
    du = pd.DataFrame({"du": np.arange(0, 3001, 1)})
    du.to_csv(pasta / "du.csv", index=False)
    subprocess.run([rscript, str(RAIZ / "r" / "paridade.R"), "curva", str(curva_csv), str(pasta / "du.csv"),
                    str(pasta / "curva_r.csv")], check=True)
    rc = pd.read_csv(pasta / "curva_r.csv")
    v = pd.read_csv(curva_csv, comment="#")
    for metodo, sufixo in (("flat_forward", "ff"), ("spline", "spline")):
        c = CurvaPre(v.du.values, v.taxa_aa.values / 100, metodo)
        for nome, py_v, r_v in ((f"taxa {metodo}", c.taxa(du.du.values), rc[f"taxa_{sufixo}"]),
                                (f"desconto {metodo}", c.fator_desconto(du.du.values), rc[f"fd_{sufixo}"])):
            ok, txt = comparar(nome, py_v, r_v, tol_rel=1e-12, tol_abs=1e-13)
            tudo_ok &= ok
            linhas.append(txt)

    resumo = [f"Paridade R x Python: {args.n} opções sorteadas + curva de exemplo em {len(du)} prazos", *linhas,
              "RESULTADO: " + ("OK" if tudo_ok else "FALHOU")]
    (pasta / "resumo.txt").write_text("\n".join(resumo) + "\n", encoding="utf-8")
    print("\n".join(resumo))
    return 0 if tudo_ok else 1


if __name__ == "__main__":
    sys.exit(main())
