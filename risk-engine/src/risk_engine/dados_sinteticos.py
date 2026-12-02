"""Gerador de dados sintéticos (determinístico pela seed da config).

Nada aqui vem de dados reais: o universo, os preços, as posições, o volume, o PL
e os cotistas são inventados. O objetivo é ter dados com as propriedades que
importam para risco:

- caudas pesadas (t multivariada) e agrupamento de volatilidade (cadeia de Markov
  com um regime de stress de vol mais alta);
- estrutura de fatores (mercado, small caps, global, câmbio), então betas e
  correlações fazem sentido;
- um ativo com histórico curto (IPO), para exercitar o tratamento de faltantes;
- carteiras long/short com hedge de índice (ETF comprado + futuro vendido) para o netting;
- liquidez heterogênea (alguns papéis ilíquidos) e fluxos de cotistas com resgates
  parciais, no mesmo dia e grandes resgates.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Config

log = logging.getLogger(__name__)

SETORES = ["Financeiro", "Consumo", "Utilidades", "Materiais", "Energia", "Tecnologia", "Saude", "Industrial"]
BENCHMARKS = ["IDX_AMPLO", "IDX_SMALL", "IDX_GLOBAL", "USDBRL"]


# ---------------------------------------------------------------------------
# retornos
# ---------------------------------------------------------------------------
def _regimes(rng: np.random.Generator, n: int, p_entrar: float, p_sair: float) -> np.ndarray:
    """Cadeia de Markov de 2 estados: 0 = calmo, 1 = stress."""
    u = rng.random(n)
    reg = np.zeros(n, dtype=int)
    for t in range(1, n):
        reg[t] = int(u[t] < p_entrar) if reg[t - 1] == 0 else int(u[t] >= p_sair)
    return reg


def _t_multivariada(rng: np.random.Generator, n: int, corr: np.ndarray, df: float) -> np.ndarray:
    """Amostras t multivariadas com variância unitária: z / sqrt(chi2/df) * sqrt((df-2)/df)."""
    z = rng.standard_normal((n, corr.shape[0])) @ np.linalg.cholesky(corr).T
    w = rng.chisquare(df, size=(n, 1)) / df
    return z / np.sqrt(w) * np.sqrt((df - 2) / df)


def gerar_retornos(cfg: Config, rng: np.random.Generator) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Devolve (retornos, atributos dos ativos)."""
    s = cfg.sinteticos
    n, df = s.n_dias, s.df_t
    datas = pd.bdate_range(end=s.data_final, periods=n)
    reg = _regimes(rng, n, s.prob_entrar_stress, s.prob_sair_stress)
    mult = np.where(reg == 1, s.mult_vol_stress, 1.0)

    # fatores: mercado local, spread small caps, bolsa global, câmbio
    corr = np.array([[1.00, 0.00, 0.45, -0.45],
                     [0.00, 1.00, 0.00, 0.00],
                     [0.45, 0.00, 1.00, -0.20],
                     [-0.45, 0.00, -0.20, 1.00]])
    vols = np.array([0.0115, 0.0055, 0.0090, 0.0075])
    f = _t_multivariada(rng, n, corr, df) * vols * mult[:, None]
    mkt, small, glob, fx = f.T

    r: dict[str, np.ndarray] = {
        "IDX_AMPLO": mkt + 0.00025,
        "IDX_SMALL": 1.05 * mkt + small + 0.00020,
        "IDX_GLOBAL": glob + 0.00030,
        "USDBRL": fx + 0.00008,
    }
    r["ETF_IDX"] = r["IDX_AMPLO"] - 0.000004 + rng.normal(0, 0.0004, n)   # tracking error do ETF
    r["FUT_IDX"] = r["IDX_AMPLO"] + rng.normal(0, 0.0007, n)              # ruído de base do futuro

    attrs = []
    for i in range(s.n_acoes):
        nome = f"ACAO{i + 1:02d}"
        b_m, b_s, b_fx = rng.uniform(0.6, 1.4), rng.uniform(-0.2, 0.9), rng.uniform(-0.25, 0.25)
        vol_idio = rng.uniform(0.010, 0.022)
        e = rng.standard_t(df, n) * np.sqrt((df - 2) / df) * vol_idio * np.sqrt(mult)
        r[nome] = np.clip(b_m * mkt + b_s * small + b_fx * fx + e + rng.normal(0.0002, 0.0001), -0.45, 0.60)
        attrs.append({"ativo": nome, "setor": SETORES[i % len(SETORES)], "beta_mercado": b_m})

    ret = pd.DataFrame(r, index=datas)
    ret.index.name = "data"
    ipo = f"ACAO{s.n_acoes:02d}"
    ret.loc[ret.index[: n - s.dias_ipo], ipo] = np.nan          # sem histórico antes do IPO
    cols = sorted(c for c in ret.columns if c.startswith("ACAO")) + ["ETF_IDX", "FUT_IDX"] + BENCHMARKS
    return ret[cols], pd.DataFrame(attrs)


# ---------------------------------------------------------------------------
# carteiras
# ---------------------------------------------------------------------------
def _pesos(rng: np.random.Generator, k: int, total: float, lo: float, hi: float) -> np.ndarray:
    w = rng.uniform(lo, hi, k)
    return w / w.sum() * total


def definir_pesos(cfg: Config, rng: np.random.Generator) -> dict[str, dict[str, float]]:
    """Exposições-alvo (fração do PL) de cada carteira."""
    acoes = np.array([f"ACAO{i + 1:02d}" for i in range(cfg.sinteticos.n_acoes)])
    ipo = acoes[-1]

    # FUNDO_A: long/short com hedge de índice (retorno absoluto)
    perm = rng.permutation(acoes[:-1])
    longs_a, shorts_a = perm[:10], perm[10:15]
    a = dict(zip(longs_a, _pesos(rng, 10, 0.90, 0.05, 0.12)))
    a.update(zip(shorts_a, -_pesos(rng, 5, 0.30, 0.03, 0.07)))
    a.update({"ETF_IDX": 0.08, "FUT_IDX": -0.45, "USDBRL": 0.06})

    # FUNDO_B: direcional (comprado), com parte das posições em comum com o A e o IPO
    perm_b = rng.permutation(acoes[:-1])
    longs_b = list(perm_b[:13]) + [ipo]
    b = dict(zip(longs_b, _pesos(rng, 14, 1.00, 0.04, 0.12)))
    shorts_b = [x for x in perm_b[13:] if x not in b][:2]
    b.update(zip(shorts_b, -_pesos(rng, 2, 0.06, 0.02, 0.04)))
    b["FUT_IDX"] = -0.10
    return {"FUNDO_A": a, "FUNDO_B": b}


def montar_carteira(pesos: dict[str, dict[str, float]], pl: dict[str, float], attrs: pd.DataFrame,
                    rng: np.random.Generator) -> pd.DataFrame:
    """Converte exposições em posições (quantidade, preço, notional) e anexa a liquidez de cada ativo."""
    todos = sorted({a for p in pesos.values() for a in p})
    setor = dict(zip(attrs["ativo"], attrs["setor"]))
    info: dict[str, dict] = {}
    for at in todos:
        if at.startswith("ACAO"):
            preco = round(float(rng.uniform(8, 90)), 2)
            adv_fin = float(np.exp(rng.uniform(np.log(12e6), np.log(500e6))))   # volume financeiro médio/dia
            info[at] = {"classe": "acao", "setor": setor[at], "preco": preco, "lote": 100,
                        "adv_30d": round(adv_fin / preco), "giro": float(rng.uniform(120, 500)),
                        "si": float(rng.uniform(0.005, 0.08))}
        elif at == "ETF_IDX":
            info[at] = {"classe": "etf_indice", "setor": "Indice", "preco": 118.40, "lote": 10,
                        "adv_30d": 9_000_000, "giro": 50.0, "si": 0.02}
        elif at == "FUT_IDX":
            info[at] = {"classe": "futuro_indice", "setor": "Indice", "preco": 25_000.0, "lote": 1,
                        "adv_30d": 400_000, "giro": np.nan, "si": np.nan}
        else:  # câmbio
            info[at] = {"classe": "fx", "setor": "Moeda", "preco": 250_000.0, "lote": 1,
                        "adv_30d": 300_000, "giro": np.nan, "si": np.nan}
    # dois papéis deliberadamente ilíquidos: o IPO e o maior long do FUNDO_A
    ipo = max(a for a in todos if a.startswith("ACAO"))
    maior_a = max((a for a in pesos["FUNDO_A"] if a.startswith("ACAO")), key=lambda a: pesos["FUNDO_A"][a])
    for at in sorted({ipo, maior_a}):
        info[at]["adv_30d"] = round(float(rng.uniform(1.5e6, 3e6)) / info[at]["preco"])

    linhas = []
    for nome, p in pesos.items():
        for at, w in p.items():
            i = info[at]
            q = np.round(w * pl[nome] / i["preco"] / i["lote"]) * i["lote"]
            notional = q * i["preco"]
            ff = i["adv_30d"] * i["giro"] if i["classe"] in ("acao", "etf_indice") else np.nan
            linhas.append({
                "carteira": nome, "ativo": at, "classe": i["classe"], "setor": i["setor"],
                "preco": i["preco"], "quantidade": q, "notional": notional,
                "exposicao": notional / pl[nome], "adv_30d": i["adv_30d"],
                "free_float": round(ff) if np.isfinite(ff) else np.nan,
                "short_interest": round(ff * i["si"]) if np.isfinite(ff) else np.nan,
            })
    # o próprio benchmark como carteira de 1 ativo (para comparar o risco das carteiras com o dele)
    linhas.append({"carteira": "IDX_AMPLO", "ativo": "IDX_AMPLO", "classe": "indice", "setor": "Indice",
                   "preco": np.nan, "quantidade": np.nan, "notional": np.nan, "exposicao": 1.0,
                   "adv_30d": np.nan, "free_float": np.nan, "short_interest": np.nan})
    return pd.DataFrame(linhas)


# ---------------------------------------------------------------------------
# cota, PL, fluxos e exposições históricas
# ---------------------------------------------------------------------------
def _fluxos(rng: np.random.Generator, datas: pd.DatetimeIndex, cota: np.ndarray, fundo: str,
            pl0: float, taxa_chegada: float) -> pd.DataFrame:
    """Aplicações e resgates por cotista. Cotas FIFO são casadas depois em `resgates.py`."""
    n = len(datas)
    mov: list[tuple[int, str, str, float]] = []   # (índice do dia, cotista, tipo, cotas)

    # cotistas âncora: entram no 1o dia com o PL inicial; alguns fazem grandes resgates
    ancoras = _pesos(rng, 5, pl0, 0.5, 1.5)
    for k, v in enumerate(ancoras):
        c = f"{fundo[-1]}A{k + 1:02d}"
        cotas = v / cota[0]
        mov.append((0, c, "APLICACAO", cotas))
        if rng.random() < 0.6:
            d = int(rng.integers(60, n - 5))
            mov.append((d, c, "RESGATE", cotas * rng.uniform(0.3, 0.7)))

    # varejo/institucional: chegada Poisson, permanência de uma mistura de exponenciais
    j = 0
    for t in range(1, n):
        for _ in range(rng.poisson(taxa_chegada)):
            j += 1
            c = f"{fundo[-1]}{j:04d}"
            perm = int(rng.exponential(rng.choice([8.0, 120.0, 500.0], p=[0.25, 0.45, 0.30])))
            v = float(np.exp(rng.normal(np.log(400_000), 1.1)))
            eventos = [(t, "APLICACAO", v / cota[t])]
            if perm > 5 and rng.random() < 0.20:                       # segundo aporte, antes do resgate final
                t2 = t + int(rng.integers(1, perm))
                if t2 < n:
                    eventos.append((t2, "APLICACAO", float(np.exp(rng.normal(np.log(200_000), 0.8))) / cota[t2]))
            if rng.random() < 0.35:                                    # resgate parcial no meio
                tp = t + int(perm * rng.uniform(0.2, 0.7))
                saldo_tp = sum(q for d, tp_, q in eventos if tp_ == "APLICACAO" and d <= tp)
                eventos.append((tp, "RESGATE", saldo_tp * rng.uniform(0.2, 0.6)))
            saldo = sum(q if tp_ == "APLICACAO" else -q for _, tp_, q in eventos)
            eventos.append((t + perm, "RESGATE", saldo))                # resgate do saldo (perm = 0: mesmo dia)
            mov.extend((d, c, tp_, q) for d, tp_, q in eventos if d < n)

    df = pd.DataFrame(mov, columns=["i", "cotista", "tipo", "cotas"])
    df["data"] = datas[df["i"].to_numpy()]
    df["valor"] = df["cotas"] * cota[df["i"].to_numpy()]
    df["fundo"] = fundo
    return df.sort_values(["data", "cotista", "tipo"])[["data", "fundo", "cotista", "tipo", "cotas", "valor", "i"]]


def gerar_nav_fluxos(cfg: Config, ret: pd.DataFrame, pesos: dict[str, dict[str, float]],
                     rng: np.random.Generator) -> tuple[pd.DataFrame, pd.DataFrame, pd.Series]:
    """Cota (retorno da carteira com exposição variando no tempo + ruído), fluxos e PL."""
    s = cfg.sinteticos
    hist = ret.iloc[-s.dias_nav:].fillna(0.0)         # o fundo não tinha o IPO antes da listagem
    datas = hist.index
    navs, movs, k_final = [], [], {}
    pl0 = {"FUNDO_A": s.pl_inicial_fundo_a, "FUNDO_B": s.pl_inicial_fundo_b}
    chegada = {"FUNDO_A": 0.35, "FUNDO_B": 0.45}
    for fundo, p in pesos.items():
        w = pd.Series(p)
        rp = hist[w.index].to_numpy() @ w.to_numpy()
        k = np.empty(len(rp))
        k[0] = 1.0
        for t in range(1, len(rp)):                     # alavancagem AR(1) em torno de 1
            k[t] = np.clip(1 + 0.985 * (k[t - 1] - 1) + rng.normal(0, 0.02), 0.6, 1.35)
        r_cota = k * rp + rng.normal(0.00012, 0.0018, len(rp)) - 0.015 / 252
        cota = 100 * np.cumprod(1 + r_cota)
        mov = _fluxos(rng, datas, cota, fundo, pl0[fundo], chegada[fundo])
        sinal = np.where(mov["tipo"] == "APLICACAO", 1.0, -1.0)
        liq = pd.Series(sinal * mov["cotas"].to_numpy()).groupby(mov["i"].to_numpy()).sum()
        cotas_em_circ = liq.reindex(range(len(datas)), fill_value=0.0).cumsum().to_numpy()
        if (cotas_em_circ <= 0).any():
            raise RuntimeError("fluxos sintéticos zeraram o fundo; ajuste a seed")
        navs.append(pd.DataFrame({"data": datas, "carteira": fundo, "cota": cota, "pl": cotas_em_circ * cota,
                                  "k": k}))
        movs.append(mov.drop(columns="i"))
        k_final[fundo] = k[-1]
    return pd.concat(navs, ignore_index=True), pd.concat(movs, ignore_index=True), pd.Series(k_final)


def gerar_exposicoes(nav: pd.DataFrame, carteira: pd.DataFrame, grupos: dict[str, list[str]],
                     rng: np.random.Generator) -> pd.DataFrame:
    """Agregados diários de exposição. O último dia bate com a carteira atual."""
    linhas = []
    for fundo, g in nav.groupby("carteira"):
        c = carteira[carteira["carteira"] == fundo]
        acoes = c[c["classe"] == "acao"]
        long0 = acoes.loc[acoes["notional"] > 0, "notional"].sum()
        short0 = -acoes.loc[acoes["notional"] < 0, "notional"].sum()
        nets0 = {gr: c.loc[c["ativo"].isin(ativos), "notional"].sum() for gr, ativos in grupos.items()}
        escala = (g["k"] / g["k"].iloc[-1]) * (g["pl"] / g["pl"].iloc[-1])
        ruido_l = np.exp(np.cumsum(rng.normal(0, 0.004, len(g))))
        ruido_s = np.exp(np.cumsum(rng.normal(0, 0.006, len(g))))
        ruido_l, ruido_s = ruido_l / ruido_l[-1], ruido_s / ruido_s[-1]
        df = pd.DataFrame({"data": g["data"].to_numpy(), "carteira": fundo,
                           "long_acoes": long0 * escala.to_numpy() * ruido_l,
                           "short_acoes": short0 * escala.to_numpy() * ruido_s})
        for gr, v in nets0.items():
            df[f"net_{gr}"] = v * escala.to_numpy()
        linhas.append(df)
    return pd.concat(linhas, ignore_index=True)


# ---------------------------------------------------------------------------
# orquestração
# ---------------------------------------------------------------------------
def gerar_tudo(cfg: Config) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(cfg.sinteticos.seed)
    ret, attrs = gerar_retornos(cfg, rng)
    pesos = definir_pesos(cfg, rng)
    nav, mov, _ = gerar_nav_fluxos(cfg, ret, pesos, rng)
    pl = nav.sort_values("data").groupby("carteira")["pl"].last().to_dict()
    carteira = montar_carteira(pesos, pl, attrs, rng)
    expo = gerar_exposicoes(nav, carteira, cfg.limites.grupos_netting, rng)
    return {"retornos": ret, "carteira": carteira, "nav": nav.drop(columns="k"),
            "exposicoes": expo, "movimentacoes": mov}


def salvar(cfg: Config, dados: dict[str, pd.DataFrame], pasta: Path | None = None) -> dict[str, Path]:
    pasta = Path(pasta) if pasta else cfg.caminho(cfg.dados.pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    nomes = {"retornos": cfg.dados.retornos, "carteira": cfg.dados.carteira, "nav": cfg.dados.nav,
             "exposicoes": cfg.dados.exposicoes, "movimentacoes": cfg.dados.movimentacoes}
    caminhos = {}
    for chave, df in dados.items():
        p = pasta / nomes[chave]
        df.to_csv(p, index=(chave == "retornos"), float_format="%.10g", date_format="%Y-%m-%d")
        caminhos[chave] = p
        log.info("dados sintéticos: %s (%d linhas)", p.name, len(df))
    return caminhos
