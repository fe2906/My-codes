"""Demonstração de ponta a ponta: curva pré (B3 ou sintética), DI1, opções, gregas, vol implícita e superfície.

Cada etapa usa só a biblioteca; o relatório HTML fica em ``relatorio.py``.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from .black_scholes import gregas_black76, gregas_black_scholes
from .calendario import CalendarioBR
from .curva import CurvaPre
from .di1 import dv01_di1, proximos_contratos
from .fonte_b3 import ArquivoIndisponivel, baixar_taxa_swap, curva_pre_b3, ler_taxa_swap
from .idi import idi_a_termo
from .superficie import SuperficieVol
from .vol_implicita import vol_implicita_detalhada

log = logging.getLogger("derivbr")


@dataclass
class ResultadoCurva:
    curva: CurvaPre
    data_curva: date
    fonte: str


def carregar_config(caminho) -> tuple[dict, Path]:
    caminho = Path(caminho).resolve()
    with open(caminho, encoding="utf-8") as f:
        return yaml.safe_load(f), caminho.parent


def definir_data_base(valor, cal: CalendarioBR) -> date:
    if valor in (None, "auto"):
        return cal.ultimo_dia_util(date.today())
    d = pd.Timestamp(str(valor)).date()
    if not cal.eh_dia_util(d):
        raise ValueError(f"data_base {d} não é dia útil")
    return d


def ler_curva_csv(caminho, data_base: date, cal: CalendarioBR, metodo: str) -> CurvaPre:
    """CSV com colunas ``du`` e ``taxa_aa`` (% a.a., exponencial 252)."""
    df = pd.read_csv(caminho, comment="#")
    return CurvaPre(df["du"].to_numpy(float), df["taxa_aa"].to_numpy(float) / 100.0, metodo, data_base, cal)


def obter_curva(cfg: dict, base: Path, cal: CalendarioBR, data_base: date, offline: bool) -> ResultadoCurva:
    c = cfg["curva"]
    metodo = c.get("metodo", "flat_forward")
    if c.get("fonte", "b3") == "b3" and not offline:
        data = data_base
        motivos = []
        for _ in range(int(c.get("tentativas", 5))):
            try:
                arq = baixar_taxa_swap(data, base / c["pasta_cache"], timeout=float(c.get("timeout_s", 60)))
                data_arq, du, tx = curva_pre_b3(ler_taxa_swap(arq), "PRE", c.get("vertices_b3", "F"))
                if data_arq != data:
                    raise ArquivoIndisponivel(f"arquivo com data {data_arq}, pedida {data}")
                log.info("curva PRE da B3 de %s: %d vértices (%s)", data, len(du), arq.name)
                return ResultadoCurva(CurvaPre(du, tx, metodo, data, cal), data,
                                      f"B3, arquivo TaxaSwap de {data:%d/%m/%Y} (curva PRE, vértices {c.get('vertices_b3', 'F')})")
            except (ArquivoIndisponivel, ValueError) as e:
                motivos.append(f"{data}: {e}")
                log.warning("TaxaSwap indisponível em %s: %s", data, e)
                data = cal.somar_dias_uteis(data, -1)
        fonte_extra = " (B3 indisponível: " + "; ".join(motivos[-1:]) + ")"
    else:
        fonte_extra = " (modo offline)" if offline else ""
    caminho = base / c["arquivo"]
    log.info("usando a curva do arquivo %s%s", caminho.name, fonte_extra)
    return ResultadoCurva(ler_curva_csv(caminho, data_base, cal, metodo), data_base,
                          f"arquivo {caminho.name} (SINTÉTICO){fonte_extra}")


def tabela_curva(curva: CurvaPre, passo_du: int = 5) -> pd.DataFrame:
    """Taxas à vista e a termo (21 DU) nos dois métodos, numa grade de DU."""
    du = np.arange(1, int(curva.du[-1]) + 1, passo_du, dtype=float)
    spline = curva.com_metodo("spline") if curva.du.size >= 2 else curva
    ff = curva.com_metodo("flat_forward")
    return pd.DataFrame({
        "du": du.astype(int),
        "taxa_flat_forward": ff.taxa(du), "taxa_spline": spline.taxa(du),
        "termo21_flat_forward": ff.taxa_termo(du, du + 21), "termo21_spline": spline.taxa_termo(du, du + 21),
        "fator_desconto": curva.fator_desconto(du),
    })


def tabela_di1(curva: CurvaPre, cal: CalendarioBR, data_base: date, n: int) -> pd.DataFrame:
    linhas = []
    for codigo, venc, du in proximos_contratos(data_base, n, cal):
        taxa = curva.taxa(du)
        linhas.append({"contrato": f"DI1{codigo}", "vencimento": venc, "du": du, "taxa": taxa,
                       "pu": curva.pu_di1(du), "dv01": dv01_di1(taxa, du)})
    return pd.DataFrame(linhas)


def precificar_opcoes(opcoes: pd.DataFrame, curva: CurvaPre) -> pd.DataFrame:
    """Preço, gregas e vol implícita de cada linha do CSV de opções (taxa da curva no prazo da opção)."""
    saida = []
    for _, o in opcoes.iterrows():
        du = float(o["du"])
        T, taxa_pre = du / 252.0, curva.taxa(du)
        r = np.log1p(taxa_pre)
        modelo, q = o["modelo"], float(o.get("dividend_yield", 0) or 0)
        if modelo == "black_scholes":
            g = gregas_black_scholes(o["subjacente"], o["strike"], T, r, o["vol"], q, o["tipo"])
            s_iv, b = float(o["subjacente"]), r - q
        elif modelo in ("black76", "idi"):
            fwd = float(o["subjacente"]) if modelo == "black76" else float(idi_a_termo(o["subjacente"], du, taxa_pre))
            g = gregas_black76(fwd, o["strike"], T, r, o["vol"], o["tipo"])
            s_iv, b = fwd, 0.0
        else:
            raise ValueError(f"modelo desconhecido no CSV de opções: {modelo}")
        premio = o.get("premio_observado")
        if pd.notna(premio):
            iv = vol_implicita_detalhada(float(premio), s_iv, float(o["strike"]), T, r, b, o["tipo"])
        else:
            iv = None
        saida.append({
            "id": o["id"], "modelo": modelo, "tipo": o["tipo"], "subjacente": o["subjacente"], "strike": o["strike"],
            "du": int(du), "taxa_pre": taxa_pre, "vol": o["vol"], "preco": g["preco"], "delta": g["delta"],
            "gamma": g["gamma"], "vega_1pp": g["vega"] / 100, "theta_du": g["theta"] / 252, "rho_1pp": g["rho"] / 100,
            "premio_observado": premio, "vol_implicita": iv.vol if iv else np.nan,
            "obs_vol_implicita": iv.motivo if iv else "",
        })
    return pd.DataFrame(saida)


def smile_por_strike(sup: SuperficieVol, curva: CurvaPre, du: int, spot: float, strikes) -> pd.DataFrame:
    r = float(np.log1p(curva.taxa(du)))
    return pd.DataFrame({"strike": strikes, "vol": [sup.vol_por_strike(spot, k, du, r) for k in strikes]})


def executar(caminho_config, offline: bool = False, data: str | None = None) -> Path:
    cfg, base = carregar_config(caminho_config)
    cal = CalendarioBR()
    data_base = definir_data_base(data or cfg.get("data_base", "auto"), cal)
    log.info("data-base: %s", data_base)

    rc = obter_curva(cfg, base, cal, data_base, offline)
    curva_tab = tabela_curva(rc.curva)
    di1 = tabela_di1(rc.curva, cal, rc.data_curva, int(cfg["di1"]["n_contratos"]))
    opcoes = precificar_opcoes(pd.read_csv(base / cfg["opcoes"]["arquivo"], comment="#"), rc.curva)
    sup = SuperficieVol(pd.read_csv(base / cfg["superficie"]["arquivo"], comment="#"))
    s = cfg["superficie"]
    smile = smile_por_strike(sup, rc.curva, int(s["smile_du"]), float(s["smile_spot"]), s["smile_strikes"])
    feriados = cal.feriados(rc.data_curva.year)

    pasta = (base / cfg["saida"]["pasta"]).resolve()
    pasta.mkdir(parents=True, exist_ok=True)
    curva_tab.to_csv(pasta / "curva_interpolada.csv", index=False)
    di1.to_csv(pasta / "di1.csv", index=False)
    opcoes.to_csv(pasta / "opcoes_precificadas.csv", index=False)

    from .relatorio import gerar_relatorio

    arquivo = gerar_relatorio(pasta / "relatorio.html", rc, curva_tab, di1, opcoes, sup, smile, feriados, s)
    log.info("relatório: %s", arquivo)
    return arquivo
