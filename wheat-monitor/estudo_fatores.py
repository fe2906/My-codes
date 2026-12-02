"""
estudo_fatores.py — testa, com dados históricos, quais fatores de fato se relacionam com o preço do trigo.

Pergunta: "esse fator ajuda a acertar a direção do trigo?". Três blocos de teste:

  A) Fatores de mercado (semanal, desde 1999): o sinal de hoje prevê o retorno das próximas
     4 e 13 semanas? Mede IC (correlação de Spearman sinal x retorno futuro), t-stat com erro
     Newey-West (janelas sobrepostas), taxa de acerto da direção e estabilidade em 3 subperíodos.

  B) Clima (mensal, desde 1992): a seca/calor em cada país anda junto com o preço (mesmo mês)
     e antecipa o mês seguinte? Compara o índice ponderado por EXPORTAÇÃO com o ponderado por
     PRODUÇÃO (o que o relatório antigo fazia) e com Índia e China isoladas.

  C) Combinação (semanal, fora da amostra): score com pesos fixos x pesos que se adaptam
     (correlação móvel). Mede a taxa de acerto da direção em 4 semanas.

Base dos retornos: Bloomberg Wheat Subindex (BCOMWH, excess return): retorno de quem carrega o
futuro de Chicago rolando os vencimentos, sem os saltos de rolagem do genérico W 1.

Saída: dados_hist/estudo_fatores.json (lido pelo score_engine e pelo relatório).
"""
from __future__ import annotations

import json
import os
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

warnings.filterwarnings("ignore")
ROOT = Path(os.path.abspath(__file__)).parent   # sem resolve(): ele troca L: pelo caminho UNC
sys.path.insert(0, str(ROOT))
from modules.regioes import REGIOES, PSD_PAISES  # noqa: E402

D = ROOT / "dados_hist"
H_CURTO, H_MEDIO = 4, 13          # horizontes em semanas
SUBPERIODOS = [("1999-01-01", "2007-12-31"), ("2008-01-01", "2016-12-31"), ("2017-01-01", "2026-12-31")]
EXPORTADORES = ["Russia", "EU", "Ukraine", "Kazakhstan", "USA", "Canada", "Australia", "Argentina"]


# =============================================================================== dados
SERIES_PRECOS = ["trigo_er", "trigo_kc_er", "milho_er", "petroleo_er", "bcom", "w1", "w2", "w3", "kw1", "kw2",
                 "matif1", "matif2", "c1", "cl1", "dxy", "usdrub", "eurusd", "audusd", "usdcad"]


def carregar_precos() -> pd.DataFrame:
    p = pd.read_csv(D / "precos_diarios.csv", index_col=0, parse_dates=True).sort_index()
    # série ausente vira coluna vazia: o fator que depende dela sai n/d, em vez de quebrar o relatório
    return p.reindex(columns=list(dict.fromkeys(list(p.columns) + SERIES_PRECOS)))


def semanal(p: pd.DataFrame) -> pd.DataFrame:
    return p.resample("W-FRI").last()


def carregar_cot() -> pd.DataFrame:
    if not (D / "cot_semanal.csv").exists():
        vazio = pd.DataFrame(columns=["mm_long", "mm_short", "oi", "nc_long", "nc_short", "oi_legacy"],
                             index=pd.DatetimeIndex([], name="date"), dtype=float)
        vazio["mm_net_oi"] = vazio["nc_net_oi"] = pd.Series(dtype=float)
        return vazio
    c = pd.read_csv(D / "cot_semanal.csv", index_col=0, parse_dates=True).sort_index()
    c["mm_net_oi"] = (c["mm_long"] - c["mm_short"]) / c["oi"] * 100
    c["nc_net_oi"] = (c["nc_long"] - c["nc_short"]) / c["oi_legacy"] * 100
    # Relatório de terça (T) sai na sexta T+3 depois do fechamento de Chicago: na sexta T+3 ainda
    # não se sabe. Usamos a partir da sexta seguinte (T+10) — conservador, sem look-ahead.
    c.index = c.index + pd.Timedelta(days=10)
    return c


def contrato_meses(data: pd.Timestamp) -> tuple[int, int]:
    """Meses (em número de meses) entre o 2º e o 3º vencimentos do W genérico (H,K,N,U,Z)."""
    venc = [3, 5, 7, 9, 12]
    cands = []
    for ano in (data.year, data.year + 1, data.year + 2):
        for m in venc:
            cands.append(pd.Timestamp(ano, m, 14))
    fut = [c for c in cands if c >= data]
    v1, v2, v3 = fut[0], fut[1], fut[2]
    gap = (v3.year - v2.year) * 12 + (v3.month - v2.month)
    return gap, (v2.year - v1.year) * 12 + (v2.month - v1.month)


def zroll(s: pd.Series, n: int, minp: int | None = None) -> pd.Series:
    minp = minp or max(20, n // 2)
    m = s.rolling(n, min_periods=minp).mean()
    sd = s.rolling(n, min_periods=minp).std()
    return (s - m) / sd


def _pct_ultimo(x: np.ndarray) -> float:
    # rolling.apply(raw=True) chama a função mesmo com o último valor NaN; sem esta guarda,
    # (x[:-1] < NaN) dá tudo False e o percentil sai 0 — um sinal extremo fabricado por falta de dado
    if len(x) < 2 or not np.isfinite(x[-1]):
        return np.nan
    ant = x[:-1][np.isfinite(x[:-1])]
    return float((ant < x[-1]).mean() * 100) if len(ant) else np.nan


def pctroll(s: pd.Series, n: int, minp: int | None = None) -> pd.Series:
    minp = minp or max(20, n // 2)
    return s.rolling(n, min_periods=minp).apply(_pct_ultimo, raw=True)


def nota(s: pd.Series) -> pd.Series:
    """Nota usada no score ao vivo e em todos os testes: z contra 3 anos, limitada a ±2."""
    return zroll(s, 156).clip(-2, 2)


# =============================================================================== fatores de mercado
def fatores_semanais() -> tuple[pd.DataFrame, dict]:
    """Cada fator é orientado para que valor ALTO = expectativa de ALTA do trigo (sinal esperado +)."""
    p = carregar_precos()
    w = semanal(p)
    er = w["trigo_er"]
    lr = np.log(er)
    f = pd.DataFrame(index=w.index)
    desc = {}

    f["mom_4s"] = lr - lr.shift(4)
    desc["mom_4s"] = ("Momentum 1 mês", "retorno das últimas 4 semanas (tendência curta)")
    f["mom_13s"] = lr - lr.shift(13)
    desc["mom_13s"] = ("Momentum 3 meses", "retorno das últimas 13 semanas")
    f["mom_12_1"] = lr.shift(4) - lr.shift(52)
    desc["mom_12_1"] = ("Momentum 12 meses (sem o último)", "retorno de 12 meses excluindo o último mês (time-series momentum clássico)")
    f["tendencia_40s"] = lr - np.log(er.rolling(40, min_periods=30).mean())
    desc["tendencia_40s"] = ("Tendência (preço vs média 40 sem.)", "distância à média de ~200 pregões")

    w1 = w["w1"]
    f["valor_5a"] = -(np.log(w1) - np.log(w1.rolling(260, min_periods=200).mean()))
    desc["valor_5a"] = ("Valor (preço vs média 5 anos)", "preço abaixo da média de 5 anos = barato = sinal de alta")

    gaps = pd.Series([contrato_meses(d)[0] for d in w.index], index=w.index)
    carry = np.log(w["w2"] / w["w3"]) * 12 / gaps
    f["carry"] = carry * 100
    desc["carry"] = ("Curva (carry 2º vs 3º vencimento)", "backwardation (vencimento curto mais caro) = aperto físico = sinal de alta")
    f["carry_rel"] = zroll(carry, 156)
    desc["carry_rel"] = ("Curva relativa (carry vs 3 anos)", "carry acima do normal recente")

    cot = carregar_cot()
    cw = cot.reindex(w.index, method="ffill", limit=2)
    f["cot_mm_contra"] = -pctroll(cw["mm_net_oi"], 156)
    desc["cot_mm_contra"] = ("Posicionamento fundos (contrário)", "managed money muito vendido vs 3 anos = sinal de alta (short covering)")
    f["cot_nc_contra"] = -pctroll(cw["nc_net_oi"], 156)
    desc["cot_nc_contra"] = ("Posicionamento non-commercial (contrário)", "série longa desde 1998; mesma leitura")
    f["cot_mm_fluxo"] = cw["mm_net_oi"] - cw["mm_net_oi"].shift(4)
    desc["cot_mm_fluxo"] = ("Fluxo dos fundos (4 sem.)", "fundos comprando nas últimas 4 semanas = sinal de alta")

    f["dolar_4s"] = -(np.log(w["dxy"]) - np.log(w["dxy"].shift(4)))
    desc["dolar_4s"] = ("Dólar (DXY) 1 mês, invertido", "dólar caindo = trigo americano mais competitivo = sinal de alta")
    f["rublo_4s"] = -(np.log(w["usdrub"]) - np.log(w["usdrub"].shift(4)))
    desc["rublo_4s"] = ("Rublo 1 mês", "rublo se valorizando (USDRUB caindo) = exportador russo menos agressivo = sinal de alta")
    f["euro_4s"] = np.log(w["eurusd"]) - np.log(w["eurusd"].shift(4))
    desc["euro_4s"] = ("Euro 1 mês", "euro forte = trigo europeu menos competitivo = sinal de alta para Chicago")
    f["milho_4s"] = np.log(w["milho_er"]) - np.log(w["milho_er"].shift(4))
    desc["milho_4s"] = ("Milho 1 mês", "milho subindo puxa o trigo (substituição na ração)")
    f["petroleo_4s"] = np.log(w["petroleo_er"]) - np.log(w["petroleo_er"].shift(4))
    desc["petroleo_4s"] = ("Petróleo 1 mês", "custo de produção/frete e fluxo de índices de commodities")
    ratio = np.log(w["w1"] / w["c1"])
    f["trigo_milho_rel"] = -zroll(ratio, 260)
    desc["trigo_milho_rel"] = ("Trigo vs milho (valor relativo)", "trigo caro vs milho (z 5 anos) = sinal de baixa")
    mat_usd = w["matif1"] * w["eurusd"]
    cbot_usd = w["w1"] / 100 / 0.0272155
    f["matif_premio"] = zroll(np.log(mat_usd / cbot_usd), 156)
    desc["matif_premio"] = ("Prêmio Matif sobre Chicago", "Paris caro vs Chicago (z 3 anos) = trigo americano competitivo = sinal de alta para Chicago")
    f["kc_premio"] = zroll(w["kw1"] - w["w1"], 156)
    desc["kc_premio"] = ("Prêmio KC (proteína) sobre Chicago", "HRW caro vs SRW = aperto de trigo de qualidade")

    # Hipóteses alternativas (reversão). Entram como linhas separadas para ficar visível que são a
    # leitura invertida de momentum e fluxo; o teste fora da amostra (seleção anual) mede se escolher
    # pelo histórico funcionaria de verdade.
    f["reversao_4s"] = -f["mom_4s"]
    desc["reversao_4s"] = ("Reversão de 1 mês (hipótese invertida)", "queda forte no último mês = sinal de alta (excesso que se corrige)")
    f["fluxo_contra"] = -f["cot_mm_fluxo"]
    desc["fluxo_contra"] = ("Fluxo dos fundos, contrário (hipótese invertida)", "fundos vendendo forte nas últimas 4 semanas = sinal de alta (recompra à frente)")

    # retornos futuros (alvo)
    for h in (1, H_CURTO, H_MEDIO):
        f[f"fwd_{h}"] = lr.shift(-h) - lr
    f["mes"] = f.index.month
    # sazonalidade: média histórica (só anos anteriores) do retorno de 4 sem. que começa neste mês
    saz = pd.Series(np.nan, index=f.index)
    for d in f.index:
        hist = f.loc[(f.index.year < d.year) & (f["mes"] == d.month), f"fwd_{H_CURTO}"]
        if hist.count() >= 15:
            saz[d] = hist.mean()
    f["sazonal"] = saz
    desc["sazonal"] = ("Sazonalidade", "retorno médio de 4 semanas deste mês nos anos anteriores")
    return f, desc


def _hac_t(y: pd.Series, x: pd.Series, lags: int) -> tuple[float, float]:
    import statsmodels.api as sm
    df = pd.concat([y, x], axis=1).dropna()
    if len(df) < 60:
        return np.nan, np.nan
    xs = (df.iloc[:, 1] - df.iloc[:, 1].mean()) / df.iloc[:, 1].std()
    m = sm.OLS(df.iloc[:, 0], sm.add_constant(xs)).fit(cov_type="HAC", cov_kwds={"maxlags": lags})
    return float(m.params.iloc[1]), float(m.tvalues.iloc[1])


def testar_fator(f: pd.DataFrame, col: str) -> dict:
    """Testa a NOTA do fator (z contra 3 anos, limitada a ±2), a mesma que entra no score ao vivo.
    O IC do sinal bruto fica em 'ic_bruto' só como referência."""
    out = {"fator": col}
    bruto = f[col]
    zs = nota(bruto)
    for h in (H_CURTO, H_MEDIO):
        y = f[f"fwd_{h}"]
        df = pd.concat([zs, y, zs, bruto], axis=1, keys=["s", "y", "z", "b"]).dropna()
        if len(df) < 100:
            out[f"h{h}"] = None
            continue
        ic = float(stats.spearmanr(df["s"], df["y"])[0])
        ic_bruto = float(stats.spearmanr(df["b"], df["y"])[0])
        beta, t = _hac_t(df["y"], df["s"], lags=h)
        acerto = float((np.sign(df["z"]) == np.sign(df["y"])).mean() * 100)
        forte = df[df["z"].abs() > 1]
        acerto_forte = float((np.sign(forte["z"]) == np.sign(forte["y"])).mean() * 100) if len(forte) > 30 else np.nan
        base_alta = float((df["y"] > 0).mean() * 100)
        bal = acerto_balanceado(df["z"], df["y"])
        subs = []
        for a, b in SUBPERIODOS:
            sub = df.loc[a:b]
            subs.append(float(stats.spearmanr(sub["s"], sub["y"])[0]) if len(sub) > 60 else np.nan)
        # IC dos últimos 3 anos (relação recente)
        rec = df.iloc[-156:]
        ic_rec = float(stats.spearmanr(rec["s"], rec["y"])[0]) if len(rec) > 60 else np.nan
        out[f"h{h}"] = {"n": int(len(df)), "desde": df.index[0].strftime("%Y-%m"), "ic": ic, "t_hac": t,
                        "ic_bruto": ic_bruto, "acerto": acerto, "acerto_forte": acerto_forte,
                        "n_forte": int(len(forte)), "acerto_bal": bal, "base_alta": base_alta,
                        "ic_sub": subs, "ic_3a": ic_rec}
    return out


def acerto_balanceado(sinal: pd.Series, y: pd.Series) -> float:
    """Média do acerto nas semanas de alta e nas de baixa. 50% = sem habilidade, mesmo com o
    trigo caindo na maioria das janelas (o índice perde o custo de rolagem: contango)."""
    df = pd.concat([sinal, y], axis=1, keys=["s", "y"]).dropna()
    df = df[(df["s"] != 0) & (df["y"] != 0)]
    up, dn = df[df["y"] > 0], df[df["y"] < 0]
    if len(up) < 20 or len(dn) < 20:
        return np.nan
    return float(((up["s"] > 0).mean() + (dn["s"] < 0).mean()) / 2 * 100)


def veredito_fator(r: dict) -> tuple[str, str]:
    """Critério para entrar no score: IC > 0 com t >= 2 em algum horizonte e sinal positivo em
    pelo menos 2 dos 3 subperíodos (evita fator que só funcionou numa época)."""
    melhores = []
    for h in (H_CURTO, H_MEDIO):
        x = r.get(f"h{h}")
        if not x:
            continue
        pos = sum(1 for v in x["ic_sub"] if np.isfinite(v) and v > 0)
        melhores.append((x["t_hac"], x["ic"], pos, h))
    if not melhores:
        return "sem dados", "—"
    passa = [m for m in melhores if m[0] >= 2.0 and m[1] > 0 and m[2] >= 2]
    fraco = [m for m in melhores if m[0] >= 1.3 and m[1] > 0 and m[2] >= 2]
    contra = [m for m in melhores if m[0] <= -2.0]
    if passa:
        h = max(passa)[3]
        return "aprovado", f"{h} sem."
    if contra:
        return "sinal invertido", f"{min(contra)[3]} sem."
    if fraco:
        return "fraco", f"{max(fraco)[3]} sem."
    return "reprovado", "—"


# =============================================================================== clima
def pesos_paises() -> dict:
    """Participação média nas exportações e na produção mundiais (USDA PSD, últimas 5 safras)."""
    psd = pd.read_csv(D / "psd_trigo.csv")
    anos = sorted(psd["Market_Year"].unique())
    ult5 = [a for a in anos if a <= max(anos) - 1][-5:]
    sub = psd[psd["Market_Year"].isin(ult5)]
    out = {"safras": f"{ult5[0]}/{str(ult5[0] + 1)[2:]}–{ult5[-1]}/{str(ult5[-1] + 1)[2:]}"}
    for attr, chave in (("Exports", "exportacao"), ("Production", "producao")):
        a = sub[sub["Attribute_Description"] == attr]
        mundo = a[a["Country_Name"] == "World"]["Value"].mean()
        if not np.isfinite(mundo):
            mundo = a.groupby("Market_Year")["Value"].sum().mean()
        d = {}
        for nome_psd, nome in PSD_PAISES.items():
            v = a[a["Country_Name"] == nome_psd]["Value"].mean()
            d[nome] = float(v / mundo * 100) if np.isfinite(v) else np.nan
        out[chave] = d
    return out


def pesos_por_safra() -> dict:
    """Participação de cada país na exportação e na produção mundiais, safra a safra (USDA PSD). O teste de
    clima usa o peso de cada época: aplicar o de hoje aos anos 90 exageraria Rússia e Ucrânia, que exportavam
    pouco então."""
    psd = pd.read_csv(D / "psd_trigo.csv")
    out = {}
    for attr, chave in (("Exports", "exportacao"), ("Production", "producao")):
        a = psd[psd["Attribute_Description"] == attr]
        mundo = a.groupby("Market_Year")["Value"].sum()
        tab = {}
        for nome_psd, nome in PSD_PAISES.items():
            v = a[a["Country_Name"] == nome_psd].groupby("Market_Year")["Value"].sum()
            tab[nome] = (v / mundo * 100).reindex(mundo.index)
        out[chave] = pd.DataFrame(tab)
    return out


def _z_rank(x: pd.Series, ref: pd.Series) -> pd.Series:
    """Índice padronizado por ranking contra a climatologia (estilo SPI): robusto a assimetria da chuva."""
    ref = ref.dropna().values
    if len(ref) < 20:
        return pd.Series(np.nan, index=x.index)
    p = x.apply(lambda v: ((ref < v).sum() + 0.5 * (ref == v).sum() + 0.5) / (len(ref) + 1) if np.isfinite(v) else np.nan)
    return pd.Series(stats.norm.ppf(p.astype(float)), index=x.index).clip(-2.5, 2.5)


def estresse_regional() -> pd.DataFrame:
    """Estresse seco/quente por região e mês: média de (-z chuva, +z Tmax, -z umidade do solo),
    cada z contra a climatologia 1991–2020 do mesmo mês."""
    c = pd.read_csv(D / "clima_mensal.csv")
    c = c[c["dias_validos"] >= 25]
    rows = []
    for (reg, mes), g in c.groupby(["regiao", "mes"]):
        clim = g[(g["ano"] >= 1991) & (g["ano"] <= 2020)]
        zc = _z_rank(g["chuva_mm"], clim["chuva_mm"])
        zt = _z_rank(g["tmax_c"], clim["tmax_c"])
        zs = _z_rank(g["solo_raiz"], clim["solo_raiz"])
        e = pd.concat([-zc, zt, -zs], axis=1).mean(axis=1, skipna=True)
        for i, idx in enumerate(g.index):
            rows.append({"regiao": reg, "pais": g.loc[idx, "pais"], "ano": int(g.loc[idx, "ano"]), "mes": int(mes),
                         "z_chuva": float(zc.iloc[i]), "z_tmax": float(zt.iloc[i]), "z_solo": float(zs.iloc[i]),
                         "estresse": float(e.iloc[i])})
    return pd.DataFrame(rows)


def indices_clima(est: pd.DataFrame, pesos: dict) -> pd.DataFrame:
    sens = {r.nome: r.sens for r in REGIOES}
    est = est.copy()
    est["sens"] = [sens[r][m - 1] for r, m in zip(est["regiao"], est["mes"])]
    est["est_safra"] = est["estresse"] * est["sens"]
    # variantes: só seca/calor (chuva acima do normal não conta como "bom") e extremo dos dois lados
    est["est_safra_pos"] = est["estresse"].clip(lower=0) * est["sens"]
    est["est_safra_abs"] = est["estresse"].abs() * est["sens"]
    est["data"] = pd.to_datetime(dict(year=est["ano"], month=est["mes"], day=1)) + pd.offsets.MonthEnd(0)
    # por país: média das regiões (com e sem sazonalidade)
    pais_safra = est.pivot_table(index="data", columns="pais", values="est_safra", aggfunc="mean")
    pais_bruto = est.pivot_table(index="data", columns="pais", values="estresse", aggfunc="mean")
    pais_pos = est.pivot_table(index="data", columns="pais", values="est_safra_pos", aggfunc="mean")
    pais_abs = est.pivot_table(index="data", columns="pais", values="est_safra_abs", aggfunc="mean")
    out = pd.DataFrame(index=pais_safra.index)
    for p in pais_safra.columns:
        out[f"safra_{p}"] = pais_safra[p]
        out[f"bruto_{p}"] = pais_bruto[p]
    # pesos da safra de cada mês (safra jul–jun), não os de hoje
    pps = pesos_por_safra()
    datas = pais_safra.index
    safra = [d.year if d.month >= 7 else d.year - 1 for d in datas]

    def peso_t(tab, p):
        if p not in tab:
            return pd.Series(0.0, index=datas)
        return pd.Series(tab[p].reindex(safra).values, index=datas).ffill().bfill().fillna(0.0)

    we = {p: peso_t(pps["exportacao"], p) for p in EXPORTADORES}
    wp = {p: peso_t(pps["producao"], p) for p in pais_safra.columns}
    se, sp = sum(we.values()), sum(wp.values())
    out["idx_exportacao"] = sum(pais_safra[p].fillna(0) * we[p] for p in EXPORTADORES) / se
    out["idx_exportacao_so_seca"] = sum(pais_pos[p].fillna(0) * we[p] for p in EXPORTADORES) / se
    out["idx_exportacao_extremos"] = sum(pais_abs[p].fillna(0) * we[p] for p in EXPORTADORES) / se
    out["idx_producao"] = sum(pais_safra[p].fillna(0) * wp[p] for p in pais_safra.columns) / sp
    out["idx_exportacao_sem_sazon"] = sum(pais_bruto[p].fillna(0) * we[p] for p in EXPORTADORES) / se
    # o relatório antigo: produção, sem Rússia/Ucrânia ("zonas de guerra")
    wp_sem_guerra = {p: v for p, v in wp.items() if p not in ("Russia", "Ukraine")}
    out["idx_antigo_sem_guerra"] = (sum(pais_safra[p].fillna(0) * v for p, v in wp_sem_guerra.items())
                                    / sum(wp_sem_guerra.values()))
    return out


def testar_clima(idx: pd.DataFrame) -> dict:
    p = carregar_precos()["trigo_er"].resample("ME").last()
    r = np.log(p).diff()
    df = idx.join(r.rename("ret"), how="inner")
    df["ret_prox"] = df["ret"].shift(-1)
    df = df.loc["1992-01-31":]
    res = {}
    for col in [c for c in df.columns if c.startswith(("idx_", "safra_", "bruto_"))]:
        x = df[[col, "ret", "ret_prox"]].dropna()
        x = x[x[col].abs() > 0] if col.startswith("safra_") else x
        if len(x) < 60:
            continue
        b0, t0 = _hac_t(x["ret"], x[col], lags=1)
        b1, t1 = _hac_t(x["ret_prox"], x[col], lags=1)
        top = x.sort_values(col, ascending=False).head(max(10, len(x) // 20))
        res[col] = {"n": int(len(x)), "corr_mesmo_mes": float(x[col].corr(x["ret"])), "t_mesmo_mes": t0,
                    "corr_mes_seguinte": float(x[col].corr(x["ret_prox"])), "t_mes_seguinte": t1,
                    "ret_medio_top5pct": float(top["ret"].mean() * 100),
                    "ret_medio_geral": float(x["ret"].mean() * 100)}
    return res


def maiores_eventos(idx: pd.DataFrame, n=12) -> list[dict]:
    p = carregar_precos()["trigo_er"].resample("ME").last()
    r = np.log(p).diff()
    df = idx[["idx_exportacao"]].join(r.rename("ret")).dropna()
    paises = [c for c in idx.columns if c.startswith("safra_")]
    out = []
    for d, row in df.sort_values("idx_exportacao", ascending=False).head(n).iterrows():
        contrib = {c.replace("safra_", ""): float(idx.loc[d, c]) for c in paises if np.isfinite(idx.loc[d, c])}
        princ = sorted(contrib.items(), key=lambda kv: -kv[1])[:2]
        out.append({"mes": d.strftime("%m/%Y"), "indice": float(row["idx_exportacao"]),
                    "ret_trigo_pct": float((np.exp(row["ret"]) - 1) * 100), "paises": princ})
    return out


# =============================================================================== fundamentos
def fundamentos() -> dict:
    psd = pd.read_csv(D / "psd_trigo.csv")
    piv = psd.pivot_table(index=["Market_Year", "Country_Name"], columns="Attribute_Description",
                          values="Value", aggfunc="last").reset_index()
    exp_psd = [k for k, v in PSD_PAISES.items() if v in EXPORTADORES]
    g = piv[piv["Country_Name"].isin(exp_psd)].groupby("Market_Year")[["Ending Stocks", "Domestic Consumption", "Exports"]].sum()
    g["su_exportadores"] = g["Ending Stocks"] / (g["Domestic Consumption"] + g["Exports"]) * 100
    # o CSV do PSD não traz linha "World": mundo = soma dos países (a UE vem como um bloco só)
    w = piv.groupby("Market_Year")[["Ending Stocks", "Domestic Consumption"]].sum()
    c = piv[piv["Country_Name"] == "China"].set_index("Market_Year")
    g["su_mundo_ex_china"] = (w["Ending Stocks"] - c["Ending Stocks"]) / (w["Domestic Consumption"] - c["Domestic Consumption"]) * 100
    g["su_mundo"] = w["Ending Stocks"] / w["Domestic Consumption"] * 100
    # preço médio da safra (jul–jun) do W 1, em US$/t
    px = carregar_precos()["w1"].dropna()
    pr = {}
    for ano in g.index:
        s = px.loc[f"{ano}-07-01":f"{ano + 1}-06-30"]
        if len(s) > 150:
            pr[ano] = float(s.mean() / 100 / 0.0272155)
    g["preco_medio_usd_t"] = pd.Series(pr)
    x = g.dropna(subset=["preco_medio_usd_t", "su_exportadores"]).loc[1990:]
    corr_exp = float(np.corrcoef(x["su_exportadores"], np.log(x["preco_medio_usd_t"]))[0, 1])
    xc = g.dropna(subset=["preco_medio_usd_t", "su_mundo_ex_china"]).loc[1990:]
    corr_exch = float(np.corrcoef(xc["su_mundo_ex_china"], np.log(xc["preco_medio_usd_t"]))[0, 1])
    corr_mundo = float(np.corrcoef(xc["su_mundo"], np.log(xc["preco_medio_usd_t"]))[0, 1])
    atual = int(g.index.max())
    return {
        "corr_su_exportadores_vs_log_preco": corr_exp,
        "corr_su_mundo_ex_china_vs_log_preco": corr_exch,
        "corr_su_mundo_vs_log_preco": corr_mundo,
        "n_safras": int(len(x)), "desde": int(x.index.min()),
        "serie": g[["su_exportadores", "su_mundo_ex_china", "su_mundo", "preco_medio_usd_t"]].loc[1990:].round(2)
        .reset_index().rename(columns={"Market_Year": "safra"}).to_dict("records"),
        "safra_atual": atual,
    }


# =============================================================================== combinação (fora da amostra)
def backtest_combinado(f: pd.DataFrame, fatores: list[str], inicio_oos="2010-01-01", janela=156) -> dict:
    """Score = média ponderada dos fatores padronizados (z móvel 3 anos, limitado a ±2).
    Esquemas de peso, todos sem look-ahead (só usam retornos já realizados):
      igual       pesos iguais
      ic_movel    peso ∝ max(IC móvel de 3 anos, 0) — o peso sobe quando o fator está funcionando
      multiplic   peso base igual × 2^((percentil do IC móvel − 50)/50), em [0,5; 2] (regra da prata)
    """
    h = H_CURTO
    Z = pd.DataFrame({c: zroll(f[c], 156).clip(-2, 2) for c in fatores})
    y = f[f"fwd_{h}"]
    # IC móvel realizado: correlação entre z_{t-k} e y_{t-k}, só com t-k+h <= t
    ic_roll = pd.DataFrame(index=f.index, columns=fatores, dtype=float)
    for c in fatores:
        pair = pd.concat([Z[c], y], axis=1, keys=["z", "y"])
        # na data t, o último par realizado é o de t-h
        ic_roll[c] = pair["z"].shift(h).rolling(janela, min_periods=104).corr(pair["y"].shift(h))
    ic_pct = ic_roll.expanding(min_periods=52).apply(lambda x: (x[:-1] < x[-1]).mean() * 100 if len(x) > 1 else np.nan, raw=True)

    res = {}
    esquemas = {}
    esquemas["igual"] = pd.DataFrame(1.0, index=f.index, columns=fatores)
    w_ic = ic_roll.clip(lower=0)
    w_ic = w_ic.where(w_ic.sum(axis=1) > 0, 1.0)
    esquemas["ic_movel"] = w_ic
    esquemas["multiplic"] = (2 ** ((ic_pct - 50) / 50)).clip(0.5, 2.0).fillna(1.0)
    for nome, W in esquemas.items():
        Wm = W.where(Z.notna(), 0.0)
        score = (Z.fillna(0) * Wm).sum(axis=1) / Wm.sum(axis=1).replace(0, np.nan)
        res[nome] = avaliar_score(score, f, inicio_oos)
    res["_ic_movel_atual"] = {c: (float(ic_roll[c].dropna().iloc[-1]) if ic_roll[c].notna().any() else None) for c in fatores}
    res["_ic_pct_atual"] = {c: (float(ic_pct[c].dropna().iloc[-1]) if ic_pct[c].notna().any() else None) for c in fatores}
    return res


LIMIAR_FORTE = 0.75   # o mesmo do pesos_trigo.json ("ALTA"/"BAIXA" sem o "LEVE")


def avaliar_score(score: pd.Series, f: pd.DataFrame, inicio_oos: str, limiar_forte: float = LIMIAR_FORTE) -> dict:
    """Acerto da direção (bruto e balanceado), IC e uma regra comprado/vendido só para comparar."""
    out = {}
    for h in (H_CURTO, H_MEDIO):
        y = f[f"fwd_{h}"]
        df = pd.concat([score.rename("s"), y.rename("y")], axis=1).loc[inicio_oos:].dropna()
        df = df[df["s"] != 0]
        if len(df) < 100:
            continue
        forte = df[df["s"].abs() >= limiar_forte]
        _, t = _hac_t(df["y"], df["s"], lags=h)
        subs = {}
        for a, b in (("2010-01-01", "2017-12-31"), ("2018-01-01", "2026-12-31")):
            sub = df.loc[a:b]
            subs[f"{a[:4]}-{b[:4]}"] = acerto_balanceado(sub["s"], sub["y"]) if len(sub) > 50 else np.nan
        out[f"h{h}"] = {"n": int(len(df)),
                        "acerto": float((np.sign(df["s"]) == np.sign(df["y"])).mean() * 100),
                        "acerto_bal": acerto_balanceado(df["s"], df["y"]),
                        "acerto_forte": float((np.sign(forte["s"]) == np.sign(forte["y"])).mean() * 100) if len(forte) > 30 else np.nan,
                        "acerto_forte_bal": acerto_balanceado(forte["s"], forte["y"]) if len(forte) > 60 else np.nan,
                        "n_forte": int(len(forte)),
                        "pct_alta_prevista": float((df["s"] > 0).mean() * 100),
                        "base_alta": float((df["y"] > 0).mean() * 100),
                        "ic": float(stats.spearmanr(df["s"], df["y"])[0]), "t_hac": t, "acerto_bal_sub": subs}
    # regra simples semanal: comprado se score > 0, vendido se < 0; comparada com "sempre vendido"
    df = pd.concat([score.rename("s"), f["fwd_1"].rename("r")], axis=1).loc[inicio_oos:].dropna()
    pos = np.sign(df["s"])
    rs = pos * df["r"]
    out["regra_ls"] = {"ret_anual_pct": float(rs.mean() * 52 * 100), "vol_anual_pct": float(rs.std() * np.sqrt(52) * 100),
                       "sempre_vendido_ret_anual_pct": float(-df["r"].mean() * 52 * 100)}
    return out


def regra_antiga_preco(f: pd.DataFrame) -> pd.Series:
    """Regra de preço do relatório antigo (veredito Q1): +2 rompimento (faixa 52s >= 90% e +15% em 60d),
    +1 zona alta com momentum (>= 70% e +5%), −1 preço deprimido (< 30%). É seguir tendência."""
    d = carregar_precos()["w1"].dropna()
    hi, lo = d.rolling(252, min_periods=200).max(), d.rolling(252, min_periods=200).min()
    faixa = ((d - lo) / (hi - lo) * 100).resample("W-FRI").last()
    r60 = (d / d.shift(60) - 1).resample("W-FRI").last() * 100
    s = pd.Series(0.0, index=faixa.index)
    s[(faixa >= 70) & (r60 > 5)] = 1
    s[(faixa >= 90) & (r60 > 15)] = 2
    s[faixa < 30] = -1
    return s.reindex(f.index)


def selecao_anual(f: pd.DataFrame, candidatos: list[str], inicio_oos="2010-01-01", t_min=2.0,
                  permite_inverter=True, h=H_CURTO) -> dict:
    """Teste honesto da regra "escolher fatores pelo histórico": todo janeiro, com dados até dezembro
    do ano anterior (e só pares cujo retorno futuro já se realizou), escolhe os fatores com |t| >= t_min
    (t ≈ IC x raiz(N/h), para janelas sobrepostas), no sinal que o histórico indicou. O score do ano é a
    média dos z dos escolhidos. Nada do ano avaliado entra na escolha."""
    Z = pd.DataFrame({c: zroll(f[c], 156).clip(-2, 2) for c in candidatos})
    y = f[f"fwd_{h}"]
    partes, escolhas = [], {}
    for ano in range(pd.Timestamp(inicio_oos).year, f.index[-1].year + 1):
        corte = pd.Timestamp(f"{ano - 1}-12-31") - pd.Timedelta(weeks=h)
        sel = {}
        for c in candidatos:
            df = pd.concat([f[c], y], axis=1, keys=["s", "y"]).loc[:corte].dropna()
            if len(df) < 156:
                continue
            ic = stats.spearmanr(df["s"], df["y"])[0]
            t = ic * np.sqrt(len(df) / h)
            if t >= t_min or (permite_inverter and t <= -t_min):
                sel[c] = float(np.sign(ic))
        escolhas[ano] = sel
        idx = f.loc[f"{ano}-01-01":f"{ano}-12-31"].index
        if sel:
            zz = pd.DataFrame({c: Z[c].loc[idx] * s for c, s in sel.items()})
            partes.append(zz.mean(axis=1, skipna=True))
        else:
            partes.append(pd.Series(np.nan, index=idx))
    score = pd.concat(partes)
    res = avaliar_score(score, f, inicio_oos)
    res["escolhas"] = {str(a): s for a, s in escolhas.items()}
    return res


# =============================================================================== main
def main() -> dict:
    print("[1/5] fatores de mercado ...")
    f, desc = fatores_semanais()
    cols = [c for c in desc]
    testes = []
    for c in cols:
        r = testar_fator(f, c)
        r["nome"], r["descricao"] = desc[c]
        r["veredito"], r["melhor_h"] = veredito_fator(r)
        testes.append(r)
    print("[2/5] clima ...")
    pesos = pesos_paises()
    est = estresse_regional()
    idx = indices_clima(est, pesos)
    clima = testar_clima(idx)
    eventos = maiores_eventos(idx)
    print("[3/5] fundamentos ...")
    fund = fundamentos()
    print("[4/5] combinação fora da amostra ...")
    aprovados = [t["fator"] for t in testes if t["veredito"] == "aprovado"]
    combos = {}
    if aprovados:
        combos["aprovados"] = {"fatores": aprovados, **backtest_combinado(f, aprovados)}
    originais = [t["fator"] for t in testes if t["veredito"] != "sem dados"
                 and t["fator"] not in ("sazonal", "reversao_4s", "fluxo_contra")]
    combos["todos"] = {"fatores": originais, **backtest_combinado(f, originais)}
    selecao = {
        "com_inversao": selecao_anual(f, originais, permite_inverter=True),
        "sem_inversao": selecao_anual(f, originais, permite_inverter=False),
    }
    # referências: sempre vendido e só momentum
    antiga = regra_antiga_preco(f)
    refs = {"so_momentum_13s": avaliar_score(zroll(f["mom_13s"], 156), f, "2010-01-01"),
            "so_reversao_4s": avaliar_score(zroll(f["reversao_4s"], 156), f, "2010-01-01"),
            "regra_antiga_preco": avaliar_score(antiga, f, "2010-01-01")}
    # retorno médio depois dos sinais da regra antiga (para mostrar o efeito, não só o acerto)
    df = pd.concat([antiga.rename("s"), f[f"fwd_{H_CURTO}"], f[f"fwd_{H_MEDIO}"]], axis=1).loc["2010-01-01":].dropna()
    refs["regra_antiga_preco"]["apos_sinal"] = {
        "alta_n": int((df["s"] > 0).sum()),
        "alta_ret4": float((np.exp(df.loc[df["s"] > 0, f"fwd_{H_CURTO}"]) - 1).mean() * 100),
        "alta_ret13": float((np.exp(df.loc[df["s"] > 0, f"fwd_{H_MEDIO}"]) - 1).mean() * 100),
        "baixa_n": int((df["s"] < 0).sum()),
        "baixa_ret4": float((np.exp(df.loc[df["s"] < 0, f"fwd_{H_CURTO}"]) - 1).mean() * 100),
        "baixa_ret13": float((np.exp(df.loc[df["s"] < 0, f"fwd_{H_MEDIO}"]) - 1).mean() * 100)}
    print("[5/5] gravando ...")
    # múltiplos testes: com t >= 2 (unilateral, ~2,3% por acaso) em N testes, espera-se N x 0,023 aprovações falsas
    n_testes = sum(1 for t in testes for h in (H_CURTO, H_MEDIO) if t.get(f"h{h}"))
    out = {"gerado_em": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"),
           "ultimo_dado": f["mom_4s"].dropna().index[-1].strftime("%Y-%m-%d"),
           "fatores": testes, "pesos_paises": pesos, "clima": clima, "eventos_clima": eventos,
           "fundamentos": fund, "combinado": combos, "selecao_anual": selecao, "referencias": refs,
           "multiplos_testes": {"n_testes": n_testes, "falsos_esperados": round(n_testes * 0.023, 1)},
           "limiar_forte": LIMIAR_FORTE}
    (D / "estudo_fatores.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    idx.to_csv(D / "indices_clima_mensal.csv")
    return out


def imprimir(out: dict) -> None:
    print("\n=== A) FATORES DE MERCADO (IC = corr. Spearman sinal x retorno futuro; t com Newey-West; bal = acerto balanceado) ===")
    print(f"{'fator':<16}{'desde':>8} | {'IC4s':>6}{'t':>5}{'bal%':>6} sub4 | {'IC13s':>6}{'t':>5}{'bal%':>6} | sub-períodos IC13 | 3a | veredito")
    for t in out["fatores"]:
        a, b = t.get(f"h{H_CURTO}"), t.get(f"h{H_MEDIO}")
        if not a or not b:
            print(f"{t['fator']:<16} sem dados"); continue
        subs = " ".join(f"{v:+.2f}" for v in b["ic_sub"])
        subs4 = " ".join(f"{v:+.2f}" for v in a["ic_sub"])
        print(f"{t['fator']:<16}{a['desde']:>8} | {a['ic']:+.3f}{a['t_hac']:+5.1f}{a['acerto_bal']:6.1f} {subs4} | "
              f"{b['ic']:+.3f}{b['t_hac']:+5.1f}{b['acerto_bal']:6.1f} | {subs} | {b['ic_3a']:+.2f} | {t['veredito']} {t['melhor_h']}")
    print("\n=== B) CLIMA (mensal) ===")
    print("pesos (USDA PSD,", out["pesos_paises"]["safras"], "): exportação", {k: round(v, 1) for k, v in out["pesos_paises"]["exportacao"].items()})
    print("                                   produção  ", {k: round(v, 1) for k, v in out["pesos_paises"]["producao"].items()})
    for k, v in sorted(out["clima"].items(), key=lambda kv: (not kv[0].startswith("idx"), -kv[1]["corr_mesmo_mes"])):
        if k.startswith("bruto_"):
            continue
        print(f"  {k:<28} n={v['n']:>4}  mesmo mês corr {v['corr_mesmo_mes']:+.3f} (t {v['t_mesmo_mes']:+.1f})  "
              f"mês seguinte {v['corr_mes_seguinte']:+.3f} (t {v['t_mes_seguinte']:+.1f})  ret top5% {v['ret_medio_top5pct']:+.1f}% vs {v['ret_medio_geral']:+.1f}%")
    print("  maiores meses de estresse exportador:")
    for e in out["eventos_clima"]:
        print(f"    {e['mes']}  idx {e['indice']:+.2f}  trigo {e['ret_trigo_pct']:+.1f}%  {e['paises']}")
    print("\n=== C) FUNDAMENTOS ===")
    fu = out["fundamentos"]
    print(f"  corr(S/U exportadores, log preço) = {fu['corr_su_exportadores_vs_log_preco']:+.2f}; "
          f"ex-China {fu['corr_su_mundo_ex_china_vs_log_preco']:+.2f}; mundo {fu['corr_su_mundo_vs_log_preco']:+.2f}  ({fu['n_safras']} safras desde {fu['desde']})")
    for row in fu["serie"][-6:]:
        print("   ", row)
    print("\n=== D) COMBINAÇÃO (desde 2010) ===")

    def linha(rot, x):
        partes = []
        for h in (H_CURTO, H_MEDIO):
            v = x.get(f"h{h}")
            if v:
                partes.append(f"{h}s: acerto {v['acerto']:.1f}% bal {v['acerto_bal']:.1f}% forte-bal {v['acerto_forte_bal']:.1f}% "
                              f"(n {v['n_forte']}) IC {v['ic']:+.3f} t {v['t_hac']:+.1f} prev.alta {v['pct_alta_prevista']:.0f}% base {v['base_alta']:.0f}% sub {v['acerto_bal_sub']}")
        rl = x.get("regra_ls", {})
        print(f"     {rot:<14} " + " || ".join(partes) +
              f" || L/S {rl.get('ret_anual_pct', np.nan):+.1f}% a.a. (sempre vendido {rl.get('sempre_vendido_ret_anual_pct', np.nan):+.1f}%)")

    for nome, c in out["combinado"].items():
        print(f"  [{nome}] fatores: {c['fatores']}")
        for esq in ("igual", "ic_movel", "multiplic"):
            linha(esq, c[esq])
    print("  [seleção anual fora da amostra]")
    for nome, x in out["selecao_anual"].items():
        linha(nome, x)
        print("        escolhas:", {a: list(s.items()) for a, s in list(x["escolhas"].items())[::4]})
    print("  [referências]")
    for nome, x in out["referencias"].items():
        linha(nome, x)


if __name__ == "__main__":
    o = main()
    imprimir(o)
