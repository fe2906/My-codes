"""Gera os arquivos SINTÉTICOS de exemplo em exemplos/ (determinístico: rodar de novo dá o mesmo resultado).

    python python/scripts/gerar_exemplos.py

- curva_pre_sintetica.csv: vértices de uma curva Nelson-Siegel (os mesmos parâmetros do gerador em R);
- superficie_vol_sintetica.csv: superfície paramétrica em (DU, delta da call);
- opcoes_exemplo.csv: opções hipotéticas para a demonstração. Os prêmios "observados" foram calculados
  com uma vol diferente da coluna ``vol`` (para a vol implícita ter o que recuperar), e a última linha
  viola de propósito o limite de não arbitragem.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "python" / "src"))

from derivbr import CurvaPre, black76, black_scholes, curva_sintetica, opcao_idi, superficie_sintetica  # noqa: E402
from derivbr.idi import idi_a_termo  # noqa: E402


def main() -> None:
    pasta = RAIZ / "exemplos"
    pasta.mkdir(exist_ok=True)

    du, taxas = curva_sintetica()
    curva = CurvaPre(du, taxas)
    with open(pasta / "curva_pre_sintetica.csv", "w", encoding="utf-8", newline="\n") as f:
        f.write("# Curva pre SINTETICA (Nelson-Siegel: beta0=0.115, beta1=0.025, beta2=-0.020, tau=1.5 anos)\n")
        f.write("# du = dias uteis; taxa_aa = % a.a. exponencial base 252\n")
        pd.DataFrame({"du": du.astype(int), "taxa_aa": np.round(taxas * 100, 6)}).to_csv(f, index=False)

    sup = superficie_sintetica()
    with open(pasta / "superficie_vol_sintetica.csv", "w", encoding="utf-8", newline="\n") as f:
        f.write("# Superficie de vol SINTETICA; du = dias uteis, delta = delta da call, vol = decimal ao ano\n")
        sup.to_csv(f, index=False)

    def r(d):
        return float(np.log1p(curva.taxa(d)))

    idi, du_idi = 10_000.0, 63
    k_idi = round(float(idi_a_termo(idi, du_idi, curva.taxa(du_idi))) * 1.001, 2)
    linhas = [
        # id, modelo, tipo, subjacente, strike, du, vol, q, vol usada no prêmio "observado" (None = sem prêmio)
        ("acao_call_atm", "black_scholes", "call", 50.0, 50.0, 63, 0.30, 0.00, 0.32),
        ("acao_put_otm", "black_scholes", "put", 50.0, 45.0, 63, 0.34, 0.00, 0.36),
        ("acao_call_div", "black_scholes", "call", 50.0, 55.0, 126, 0.28, 0.04, 0.29),
        ("acao_put_itm_div", "black_scholes", "put", 50.0, 55.0, 126, 0.28, 0.04, None),
        ("futuro_indice_call", "black76", "call", 130_000.0, 132_000.0, 42, 0.22, 0.00, 0.24),
        ("futuro_cambio_put", "black76", "put", 5.50, 5.40, 21, 0.15, 0.00, 0.14),
        ("idi_call", "idi", "call", idi, k_idi, du_idi, 0.010, 0.00, None),
        ("acao_call_arbitragem", "black_scholes", "call", 50.0, 40.0, 21, 0.30, 0.00, "abaixo"),
    ]
    registros = []
    for id_, modelo, tipo, s, k, d, vol, q, vol_premio in linhas:
        T = d / 252
        if vol_premio is None:
            premio = None
        elif vol_premio == "abaixo":
            premio = round((s - k * np.exp(-r(d) * T)) - 0.50, 2)  # 50 centavos abaixo do intrínseco descontado
        elif modelo == "black_scholes":
            premio = round(black_scholes(s, k, T, r(d), vol_premio, q, tipo), 2)
        elif modelo == "black76":
            premio = round(black76(s, k, T, r(d), vol_premio, tipo), 4 if s < 100 else 2)
        else:
            premio = round(opcao_idi(s, k, d, curva.taxa(d), vol_premio, tipo), 2)
        registros.append({"id": id_, "modelo": modelo, "tipo": tipo, "subjacente": s, "strike": k, "du": d,
                          "vol": vol, "dividend_yield": q, "premio_observado": premio})
    with open(pasta / "opcoes_exemplo.csv", "w", encoding="utf-8", newline="\n") as f:
        f.write("# Opcoes HIPOTETICAS. modelo: black_scholes | black76 (subjacente = futuro) | idi (subjacente = IDI)\n")
        f.write("# du = dias uteis; vol e dividend_yield em decimal ao ano; premio_observado vazio = sem vol implicita\n")
        pd.DataFrame(registros).to_csv(f, index=False)
    print("exemplos gerados em", pasta)


if __name__ == "__main__":
    main()
