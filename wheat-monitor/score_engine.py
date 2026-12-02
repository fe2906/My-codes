"""
score_engine.py — score do trigo em dois blocos.

DIREÇÃO (próximas 4 a 13 semanas): só fatores que passaram no teste histórico
  (estudo_fatores.py): reversão de 1 mês, fluxo dos fundos (contrário), posicionamento
  dos fundos (contrário) e prêmio Matif sobre Chicago. Nota de cada fator = z-score do
  sinal contra os últimos 3 anos, limitado a ±2. É o mesmo cálculo do backtest.

PRESSÃO ATUAL: o que está empurrando o preço agora.
  - clima nos exportadores: anomalia de chuva, temperatura máxima e umidade do solo
    (30 dias observados, NASA POWER + 16 dias de previsão, Open-Meteo) contra a mesma
    janela do calendário em 1991–2020, ponderada por participação na EXPORTAÇÃO (USDA PSD)
    e pela sensibilidade da lavoura no mês. Teste: anda junto com o preço no mesmo mês
    (t = 2,1); não antecipa o mês seguinte.
  - notícias: manchetes de 7 dias classificadas por direção (modules/noticias.py). Sem teste.
  - estoques dos exportadores: estoque final / (consumo + exportação) da safra atual
    (USDA PSD) contra as últimas 20 safras. Relação anual de nível com o preço: corr −0,60.

Nada aqui inventa número: série ausente ou velha vira n/d, sai do bloco (peso redistribuído)
e o relatório mostra o aviso.
"""
from __future__ import annotations

import json
import os
import sys
import warnings
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
ROOT = Path(os.path.abspath(__file__)).parent   # sem resolve(): ele troca L: pelo caminho UNC
sys.path.insert(0, str(ROOT))

import estudo_fatores as EF  # noqa: E402
from modules.regioes import REGIOES, PAISES_NOME_PT, PSD_PAISES  # noqa: E402

D = ROOT / "dados_hist"
CONFIG_PATH = ROOT / "pesos_trigo.json"
HIST_PATH = ROOT / "score_historico.csv"
BLOCOS = ("direcao", "pressao")
BU_T = 0.0272155   # 1 bushel de trigo = 27,2155 kg


# =============================================================== utilidades
def br(x, n=1, sinal=False):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return "n/d"
    if not np.isfinite(x):
        return "n/d"
    s = f"{x:+,.{n}f}" if sinal else f"{x:,.{n}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def clip2(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return np.nan
    return float(max(-2.0, min(2.0, x))) if np.isfinite(x) else np.nan


def classificar(score, regras):
    leve, forte = regras["limiar_leve"], regras["limiar_forte"]
    if score is None or not np.isfinite(score):
        return "neut", "n/d"
    if score >= forte:
        return "bull", "Altista"
    if score >= leve:
        return "bull", "Levemente altista"
    if score > -leve:
        return "neut", "Neutro"
    if score > -forte:
        return "bear", "Levemente baixista"
    return "bear", "Baixista"


def load_config():
    txt = CONFIG_PATH.read_text(encoding="utf-8")
    try:
        cfg = json.loads(txt)
    except json.JSONDecodeError as e:
        raise ValueError(f"pesos_trigo.json com erro na linha {e.lineno}, coluna {e.colno}: {e.msg}. "
                         "Dica: vírgula sobrando no último item ou número com vírgula decimal (use 0.25).") from None
    for b in BLOCOS:
        for fid, fc in cfg[b]["fatores"].items():
            pb, pm = fc.get("peso_base"), fc.get("peso_manual")
            if not isinstance(pb, (int, float)) or pb < 0:
                raise ValueError(f"pesos_trigo.json: {b}.{fid}.peso_base precisa ser número >= 0 (está {pb!r}).")
            if pm is not None and (not isinstance(pm, (int, float)) or pm < 0):
                raise ValueError(f"pesos_trigo.json: {b}.{fid}.peso_manual precisa ser null ou número >= 0.")
    return cfg


def carregar_estudo(avisos):
    p = D / "estudo_fatores.json"
    if not p.exists():
        avisos.append("Teste de fatores não encontrado (dados_hist/estudo_fatores.json): rode estudo_fatores.py. "
                      "As colunas de evidência ficaram vazias.")
        return {}
    e = json.loads(p.read_text(encoding="utf-8"))
    idade = (datetime.now() - datetime.strptime(e["gerado_em"], "%Y-%m-%d %H:%M")).days
    if idade > 45:
        avisos.append(f"O teste de fatores tem {idade} dias (de {e['gerado_em'][:10]}): rode estudo_fatores.py "
                      "para recalibrar com os dados novos.")
    return e


def aplicar_pesos(fatores, bcfg, avisos, bloco):
    """peso_manual = fatia final do bloco; os automáticos dividem o resto (mesma regra da prata)."""
    cfg_f = bcfg.get("fatores", {})
    for f in fatores:
        fc = cfg_f.get(f["id"], {"peso_base": 0.0})
        f["peso_base"] = float(fc.get("peso_base", 0.0))
        pm = fc.get("peso_manual")
        f["peso_manual"] = None if pm is None else float(pm)
        f["motivo_manual"] = fc.get("motivo_manual", "") or ""
        f["disponivel"] = bool(np.isfinite(f["nota"]))
        f["peso_final"] = 0.0
    disp = [f for f in fatores if f["disponivel"]]
    man = [f for f in disp if f["peso_manual"] is not None]
    auto = [f for f in disp if f["peso_manual"] is None]
    soma_man = sum(f["peso_manual"] for f in man)
    soma_auto = sum(f["peso_base"] for f in auto)
    if man and (soma_man > 1 or soma_auto <= 0):
        if soma_man > 1:
            avisos.append(f"Pesos manuais do bloco '{bloco}' somam {soma_man:.0%} (> 100%): reescalados para 100%.")
        for f in man:
            f["peso_final"] = f["peso_manual"] / soma_man if soma_man > 0 else 0.0
    else:
        for f in man:
            f["peso_final"] = f["peso_manual"]
        for f in auto:
            f["peso_final"] = (1 - soma_man) * f["peso_base"] / soma_auto if soma_auto > 0 else 0.0
    for f in fatores:
        f["contrib"] = f["peso_final"] * f["nota"] if f["disponivel"] else 0.0
    tot = sum(f["peso_final"] for f in fatores)
    return float(sum(f["contrib"] for f in fatores)) if tot > 0 else np.nan


# =============================================================== preços
def contratos_bbg():
    """Código do contrato por trás de cada genérico (ex.: W 1 -> W Z6). Opcional."""
    try:
        from xbbg import blp
        r = blp.bdp(["W 1 Comdty", "W 2 Comdty", "KW1 Comdty", "CA1 Comdty", "C 1 Comdty"], ["FUT_CUR_GEN_TICKER"])
        r = r.to_pandas() if hasattr(r, "to_pandas") else r
        m = {"W 1 Comdty": "w1", "W 2 Comdty": "w2", "KW1 Comdty": "kw1", "CA1 Comdty": "matif1", "C 1 Comdty": "c1"}
        return {m[t]: str(v) for t, v in zip(r["ticker"], r["value"]) if t in m and v}
    except Exception:
        return {}


def precos_tela(p, avisos, regras):
    linhas = []
    cod = contratos_bbg()
    # retorno pelo índice de excess return quando existe (sem salto de rolagem do genérico)
    defs = [("w1", "Trigo CBOT (SRW), 1º vencimento", "¢/bu", "trigo_er"),
            ("w2", "Trigo CBOT (SRW), 2º vencimento", "¢/bu", "trigo_er"),
            ("kw1", "Trigo KC (HRW), 1º vencimento", "¢/bu", "trigo_kc_er"),
            ("matif1", "Trigo Euronext/Matif, 1º vencimento", "EUR/t", None),
            ("c1", "Milho CBOT, 1º vencimento", "¢/bu", "milho_er"),
            ("dxy", "Dólar (DXY)", "", None),
            ("usdrub", "Dólar/rublo (USDRUB)", "", None),
            ("eurusd", "Euro/dólar (EURUSD)", "", None)]
    ref = p["trigo_er"].dropna().index[-1]
    for k, nome, unid, er in defs:
        if k not in p:
            continue
        s = p[k].dropna()
        if s.empty:
            continue
        ult, data = float(s.iloc[-1]), s.index[-1]
        base = p[er].dropna() if er and er in p else s
        def ret(n):
            b = base.loc[:data]
            return (b.iloc[-1] / b.iloc[-1 - n] - 1) * 100 if len(b) > n else np.nan
        janela = s.loc[data - pd.Timedelta(days=365):data]
        faixa = (ult - janela.min()) / (janela.max() - janela.min()) * 100 if janela.max() > janela.min() else np.nan
        usd_t = None
        if unid == "¢/bu" and k != "c1":
            usd_t = ult / 100 / BU_T
        elif k == "matif1" and "eurusd" in p:
            usd_t = ult * float(p["eurusd"].dropna().iloc[-1])
        velho = (ref - data).days > regras["defasagem_max_dias_precos"]
        if velho:
            avisos.append(f"Preço '{nome}' parado em {data:%d/%m/%Y} (índice de trigo em {ref:%d/%m/%Y}).")
        rets = {"r1s": ret(5), "r1m": ret(21), "r3m": ret(63), "r12m": ret(252)}
        fonte = "índice Bloomberg" if er else "preço"
        if k == "w2" and "w1" in p:
            # a variação do 2º vencimento seria a mesma do índice: mostra a curva no lugar
            curva = (ult / float(p["w1"].dropna().iloc[-1]) - 1) * 100
            rets = {kk: np.nan for kk in rets}
            fonte = f"curva: {br(curva, 1, True)}% sobre o 1º vencimento ({'contango' if curva > 0 else 'backwardation'})"
        linhas.append({"id": k, "nome": nome, "contrato": cod.get(k, ""), "unid": unid, "ultimo": ult,
                       "data": data.strftime("%d/%m/%Y"), "usd_t": usd_t, **rets, "faixa52": faixa,
                       "fonte_ret": fonte})
    return linhas


# =============================================================== direção
def _evidencia(estudo, fid):
    for t in estudo.get("fatores", []):
        if t["fator"] == fid:
            a, b = t.get("h4") or {}, t.get("h13") or {}
            return {"veredito": t.get("veredito"), "melhor_h": t.get("melhor_h"),
                    "ic4": a.get("ic"), "t4": a.get("t_hac"), "bal4": a.get("acerto_bal"),
                    "ic13": b.get("ic"), "t13": b.get("t_hac"), "bal13": b.get("acerto_bal"),
                    "ic13_3a": b.get("ic_3a"), "ic13_sub": b.get("ic_sub"), "desde": a.get("desde"),
                    "descricao": t.get("descricao")}
    return None


# séries de que cada fator depende (para a regra de defasagem contra HOJE); o resto depende do índice de trigo
DEPENDE = {"fluxo_contra": ("cot",), "cot_mm_contra": ("cot",), "cot_mm_fluxo": ("cot",), "cot_nc_contra": ("cot",),
           "matif_premio": ("matif1", "eurusd", "w1"), "trigo_milho_rel": ("w1", "c1"), "kc_premio": ("kw1", "w1"),
           "valor_5a": ("w1",), "carry": ("w2", "w3"), "carry_rel": ("w2", "w3"), "dolar_4s": ("dxy",),
           "rublo_4s": ("usdrub",), "euro_4s": ("eurusd",), "milho_4s": ("milho_er",), "petroleo_4s": ("petroleo_er",)}


def _idades(p: pd.DataFrame, cot: pd.DataFrame, hoje: pd.Timestamp) -> dict:
    """Dias corridos desde o último dado de cada série, contados até HOJE (não até o fim do próprio arquivo)."""
    idade = {}
    for c in p.columns:
        s = p[c].dropna()
        idade[c] = (hoje - s.index[-1]).days if len(s) else 10 ** 6
    s = cot["net"].dropna() if "net" in cot else pd.Series(dtype=float)
    idade["cot"] = (hoje - s.index[-1]).days if len(s) else 10 ** 6
    return idade


def direcao(cfg, estudo, avisos):
    f, desc = EF.fatores_semanais()
    regras = cfg["regras"]
    hoje = pd.Timestamp(datetime.now().date())
    ult_semana = f["mom_4s"].dropna().index[-1]
    cot_path = D / "cot_semanal.csv"
    cot = (pd.read_csv(cot_path, index_col=0, parse_dates=True).sort_index() if cot_path.exists()
           else pd.DataFrame(columns=["mm_long", "mm_short", "oi"], dtype=float))
    cot["net"] = (cot["mm_long"] - cot["mm_short"]) / cot["oi"] * 100
    cot_usado = cot["net"].dropna().loc[:ult_semana - pd.Timedelta(days=10)]
    p = EF.carregar_precos()
    idade = _idades(p, cot, hoje)
    limite = lambda serie: regras["defasagem_max_dias_cot"] if serie == "cot" else regras["defasagem_max_dias_precos"]
    avisadas = set()

    leituras = {}
    w = EF.semanal(p)
    try:
        m4 = float(np.exp(f["mom_4s"].dropna().iloc[-1]) - 1) * 100
        leituras["reversao_4s"] = f"trigo {br(m4, 1, True)}% nas últimas 4 semanas (índice Bloomberg de Chicago)"
    except (IndexError, ValueError):
        pass
    if len(cot_usado) > 5:
        net, dt_rel = float(cot_usado.iloc[-1]), cot_usado.index[-1]
        ch = net - float(cot_usado.iloc[-5])
        pct = float((cot_usado.iloc[-157:-1] < net).mean() * 100)
        leituras["fluxo_contra"] = (f"managed money mudou {br(ch, 1, True)} p.p. do open interest em 4 semanas "
                                    f"(CFTC de {dt_rel:%d/%m})")
        leituras["cot_mm_contra"] = f"net {br(net, 1, True)}% do open interest · percentil 3 anos {br(pct, 0)}% (CFTC de {dt_rel:%d/%m})"
    try:
        mat_usd = float((w["matif1"] * w["eurusd"]).dropna().iloc[-1])
        cbot_usd = float((w["w1"] / 100 / BU_T).dropna().iloc[-1])
        leituras["matif_premio"] = (f"Matif US$ {br(mat_usd, 0)}/t vs Chicago US$ {br(cbot_usd, 0)}/t: "
                                    f"prêmio {br((mat_usd / cbot_usd - 1) * 100, 1, True)}%")
    except (IndexError, ValueError, ZeroDivisionError):
        pass

    fatores = []
    Z = {}
    for fid in cfg["direcao"]["fatores"]:
        if fid not in f.columns:
            avisos.append(f"Fator '{fid}' do pesos_trigo.json não existe no estudo_fatores.py — ignorado.")
            continue
        z = EF.nota(f[fid])
        Z[fid] = z
        zv = z.dropna()
        nota = float(zv.iloc[-1]) if len(zv) else np.nan
        if len(zv) and (ult_semana - zv.index[-1]).days > 14:
            nota = np.nan
        velhas = [s for s in DEPENDE.get(fid, ("trigo_er",)) if idade.get(s, 10 ** 6) > limite(s)]
        for s in velhas:
            if s not in avisadas:
                dias = idade.get(s, 10 ** 6)
                quando = f"há {dias} dias" if dias < 10 ** 6 else "sem nenhum dado"
                avisos.append(f"Série '{s}' {quando} (limite {limite(s)} dias): fatores que dependem dela ficaram n/d.")
                avisadas.add(s)
        if velhas:
            nota = np.nan
        ev = _evidencia(estudo, fid)
        nome, regra = desc.get(fid, (fid, ""))
        fat = {"id": fid, "nome": nome, "regra": f"{regra}; nota = z-score contra 3 anos, limitado a ±2",
               "leitura": leituras.get(fid, ""), "nota": nota, "evidencia": ev}
        if ev and ev.get("veredito") not in ("aprovado",):
            avisos.append(f"O fator '{nome}' não passa mais no teste histórico (veredito: {ev.get('veredito')}). "
                          "Revise o peso no pesos_trigo.json.")
        fatores.append(fat)
    score = aplicar_pesos(fatores, cfg["direcao"], avisos, "direcao")

    # histórico do score com os pesos atuais -> acerto e o que aconteceu em situações parecidas
    pesos = {fa["id"]: fa["peso_final"] for fa in fatores if fa["disponivel"]}
    hist = None
    estat, faixa = {}, {}
    if pesos:
        ZZ = pd.DataFrame({k: Z[k] for k in pesos})
        wv = pd.Series(pesos)
        num = (ZZ * wv).sum(axis=1, min_count=1)
        den = (ZZ.notna() * wv).sum(axis=1).replace(0, np.nan)
        hist = (num / den).dropna()
        estat = EF.avaliar_score(hist, f, "2010-01-01")
        if np.isfinite(score):
            cortes = [-np.inf, -regras["limiar_forte"], -regras["limiar_leve"], regras["limiar_leve"],
                      regras["limiar_forte"], np.inf]
            b = pd.cut(pd.Series([score]), cortes).iloc[0]
            df = pd.concat([hist.rename("s"), f["fwd_4"], f["fwd_13"]], axis=1).loc["2010-01-01":].dropna()
            sel = df[(df["s"] > b.left) & (df["s"] <= b.right)]
            if len(sel) >= 20:
                # semanas seguidas com janelas de 13 semanas se sobrepõem: episódios independentes ≈ n ÷ 13
                faixa = {"de": float(b.left), "ate": float(b.right), "n": int(len(sel)),
                         "episodios": max(1, int(round(len(sel) / 13))),
                         "subiu_4s": float((sel["fwd_4"] > 0).mean() * 100),
                         "ret_4s": float((np.exp(sel["fwd_4"]) - 1).mean() * 100),
                         "subiu_13s": float((sel["fwd_13"] > 0).mean() * 100),
                         "ret_13s": float((np.exp(sel["fwd_13"]) - 1).mean() * 100),
                         "base_subiu_13s": float((df["fwd_13"] > 0).mean() * 100),
                         "base_ret_13s": float((np.exp(df["fwd_13"]) - 1).mean() * 100)}
    return {"score": score, "fatores": fatores, "ult_semana": ult_semana, "estat": estat, "faixa": faixa,
            "hist": hist}


# =============================================================== clima ao vivo
def _clim_janela(nr: pd.DataFrame, ini: pd.Timestamp, ndias: int) -> pd.DataFrame:
    rows = []
    for y in range(1991, 2021):
        try:
            s = ini.replace(year=y)
        except ValueError:
            s = ini.replace(year=y, day=28)
        e = s + pd.Timedelta(days=ndias - 1)
        sub = nr.loc[s:e]
        if len(sub) < ndias * 0.8:
            continue
        rows.append({"chuva": sub["PRECTOTCORR"].sum(), "tmax": sub["T2M_MAX"].mean(), "solo": sub["GWETROOT"].mean()})
    return pd.DataFrame(rows)


def _z(valor, ref):
    if valor is None or not np.isfinite(valor) or ref is None or len(ref.dropna()) < 20:
        return np.nan
    return float(EF._z_rank(pd.Series([valor]), ref).iloc[0])


def previsao_open_meteo(avisos):
    from modules.http import get_json
    out = {}
    for i in range(0, len(REGIOES), 10):
        lote = REGIOES[i:i + 10]
        params = {"latitude": ",".join(str(r.lat) for r in lote), "longitude": ",".join(str(r.lon) for r in lote),
                  "daily": "precipitation_sum,temperature_2m_max", "forecast_days": 16, "timezone": "UTC"}
        js = get_json("https://api.open-meteo.com/v1/forecast", params=params, ttl=6 * 3600)
        if js is None:
            continue
        js = js if isinstance(js, list) else [js]
        for r, item in zip(lote, js):
            d = (item or {}).get("daily") or {}
            if not d.get("time"):
                continue
            out[r.nome] = pd.DataFrame({"date": pd.to_datetime(d["time"]),
                                        "chuva": pd.to_numeric(pd.Series(d.get("precipitation_sum")), errors="coerce"),
                                        "tmax": pd.to_numeric(pd.Series(d.get("temperature_2m_max")), errors="coerce")})
    # o cache HTTP devolve a resposta antiga quando a API cai: previsão que não começa hoje (ou ontem) é velha
    hoje = pd.Timestamp(datetime.now().date())
    velhas = [k for k, v in out.items() if v["date"].min() < hoje - pd.Timedelta(days=1)]
    for k in velhas:
        out.pop(k)
    if velhas:
        avisos.append(f"Previsão Open-Meteo velha (cache) em {len(velhas)} regiões: descartada, elas usam só o observado.")
    if len(out) < len(REGIOES) and len(out) + len(velhas) < len(REGIOES):
        avisos.append(f"Previsão Open-Meteo veio para {len(out)} de {len(REGIOES)} regiões; as demais usam só o observado.")
    return out


def clima_ao_vivo(cfg, estudo, avisos):
    ccfg = cfg["clima"]
    a, b = ccfg["peso_observado_30d"], ccfg["peso_previsao_16d"]
    hoje = pd.Timestamp(datetime.now().date())
    norm = pd.read_csv(D / "clima_normal_diario.csv.gz", parse_dates=["date"])
    rec = pd.read_csv(D / "clima_diario_recente.csv", parse_dates=["date"])
    prev = previsao_open_meteo(avisos)
    fonte_pesos = (estudo.get("pesos_paises") or {}).get("exportacao") or {}
    if not fonte_pesos:
        fonte_pesos = EF.pesos_paises()["exportacao"]
    pesos_exp = {}
    for pais in {r.pais for r in REGIOES}:
        try:
            v = float(fonte_pesos.get(pais))
        except (TypeError, ValueError):
            v = np.nan
        pesos_exp[pais] = v if np.isfinite(v) else np.nan
    sem_peso = [p_ for p_ in EF.EXPORTADORES if not np.isfinite(pesos_exp.get(p_, np.nan))]
    if sem_peso:
        avisos.append(f"Clima: sem participação na exportação de {', '.join(sem_peso)} no USDA PSD — fator de clima n/d.")
    n_reg = Counter(r.pais for r in REGIOES)
    linhas, ult_obs = [], None
    for r in REGIOES:
        nr = norm[norm["regiao"] == r.nome].set_index("date").sort_index()
        rr = rec[rec["regiao"] == r.nome].set_index("date").sort_index().dropna(subset=["PRECTOTCORR", "T2M_MAX"])
        lin = {"regiao": r.nome, "pais": r.pais, "pais_pt": PAISES_NOME_PT.get(r.pais, r.pais),
               "lat": r.lat, "lon": r.lon, "sens_mes": r.sens_mes(hoje.month),
               "fase": f"{r.fase_mes(hoje.month)} · sens. {br(r.sens_mes(hoje.month), 1)}"}
        e_obs = e_fc = np.nan
        sens_obs = sens_fc = r.sens_mes(hoje.month)
        if not rr.empty:
            fim = rr.index.max()
            ini = fim - pd.Timedelta(days=29)
            win = rr.loc[ini:fim]
            if len(win) >= 25 and (hoje - fim).days <= cfg["regras"]["defasagem_max_dias_clima"]:
                ult_obs = fim if ult_obs is None else max(ult_obs, fim)
                cl = _clim_janela(nr, ini, 30)
                p30, t30, s30 = float(win["PRECTOTCORR"].sum()), float(win["T2M_MAX"].mean()), float(win["GWETROOT"].mean())
                zc, zt, zs = _z(p30, cl.get("chuva")), _z(t30, cl.get("tmax")), _z(s30, cl.get("solo"))
                e_obs = float(np.nanmean([-zc, zt, -zs])) if np.isfinite([zc, zt, zs]).any() else np.nan
                sens_obs = r.sens_mes((ini + pd.Timedelta(days=15)).month)
                normal_p = float(cl["chuva"].median()) if not cl.empty else np.nan
                lin.update({"chuva_30d": p30, "chuva_30d_normal": normal_p,
                            "chuva_30d_pct": (p30 / normal_p * 100) if normal_p and normal_p > 0 else np.nan,
                            "tmax_30d_anom": t30 - float(cl["tmax"].mean()) if not cl.empty else np.nan,
                            "z_chuva": zc, "z_tmax": zt, "z_solo": zs, "obs_ate": fim.strftime("%d/%m")})
        pv = prev.get(r.nome)
        if pv is not None and len(pv.dropna()) >= 12:
            ini_f = pv["date"].min()
            cl = _clim_janela(nr, ini_f, len(pv))
            p16, t16 = float(pv["chuva"].sum()), float(pv["tmax"].mean())
            zc, zt = _z(p16, cl.get("chuva")), _z(t16, cl.get("tmax"))
            e_fc = float(np.nanmean([-zc, zt])) if np.isfinite([zc, zt]).any() else np.nan
            sens_fc = r.sens_mes((ini_f + pd.Timedelta(days=8)).month)
            normal_p = float(cl["chuva"].median()) if not cl.empty else np.nan
            lin.update({"chuva_16d_prev": p16, "chuva_16d_normal": normal_p,
                        "chuva_16d_pct": (p16 / normal_p * 100) if normal_p and normal_p > 0 else np.nan,
                        "tmax_16d_anom": t16 - float(cl["tmax"].mean()) if not cl.empty else np.nan,
                        "z_chuva_prev": zc, "z_tmax_prev": zt})
        partes, pesos = [], []
        if np.isfinite(e_obs):
            partes.append(a * sens_obs * e_obs); pesos.append(a)
        if np.isfinite(e_fc):
            partes.append(b * sens_fc * e_fc); pesos.append(b)
        est_comb = float(np.nansum([a * e_obs if np.isfinite(e_obs) else 0, b * e_fc if np.isfinite(e_fc) else 0])
                         / max(sum(pesos), 1e-9)) if pesos else np.nan
        w_r = pesos_exp.get(r.pais, np.nan) / n_reg[r.pais]
        w_r = w_r if np.isfinite(w_r) else 0.0
        exportador = r.pais in EF.EXPORTADORES
        lin.update({"e_obs": e_obs, "e_prev": e_fc, "estresse": est_comb, "peso_exp_regiao": w_r,
                    "exportador": exportador, "valida": bool(pesos),
                    "parte": (sum(partes) / max(sum(pesos), 1e-9)) if pesos else np.nan,
                    "relevancia": (w_r * max(sens_obs, sens_fc) * (1 + abs(est_comb if np.isfinite(est_comb) else 0)))
                    if exportador else 0.0})
        linhas.append(lin)
    tab = pd.DataFrame(linhas)
    # índice = média ponderada (peso de exportação) das regiões COM dado; região sem dado sai do denominador
    exp_ = tab[tab["exportador"]]
    peso_total = float(exp_["peso_exp_regiao"].sum())
    peso_valido = float(exp_.loc[exp_["valida"], "peso_exp_regiao"].sum())
    cobertura = peso_valido / peso_total if peso_total > 0 else 0.0
    tab["contrib"] = np.where(tab["exportador"] & tab["valida"],
                              tab["peso_exp_regiao"] * tab["parte"].fillna(0) / (peso_valido if peso_valido > 0 else np.nan), 0.0)
    idx = float(tab["contrib"].sum()) if peso_valido > 0 else np.nan
    if sem_peso:
        idx = np.nan
    elif cobertura < 0.6:
        avisos.append(f"Clima: só {cobertura:.0%} do peso de exportação com dado — fator de clima n/d.")
        idx = np.nan
    elif cobertura < 0.85:
        avisos.append(f"Clima: {cobertura:.0%} do peso de exportação com dado (faltam regiões); índice calculado com as demais.")
    sem_obs = int((exp_["e_obs"].isna()).sum())
    if sem_obs > 0.2 * len(exp_):
        avisos.append(f"Clima: sem 30 dias observados (NASA POWER atrasada ou virada de ano) em {sem_obs} de {len(exp_)} "
                      "regiões exportadoras; nelas o índice usa só a previsão.")
    sig = np.nan
    p_idx = D / "indices_clima_mensal.csv"
    if p_idx.exists():
        s = pd.read_csv(p_idx, index_col=0)["idx_exportacao"].dropna()
        if len(s) > 60:
            sig = float(s.std())
    if not np.isfinite(sig) and np.isfinite(idx):
        avisos.append("Clima: sem o histórico do índice (dados_hist/indices_clima_mensal.csv) para padronizar a nota — "
                      "rode estudo_fatores.py. Fator de clima n/d.")
    nota = clip2(idx / sig) if (np.isfinite(idx) and np.isfinite(sig) and sig > 0) else np.nan
    # peso de cada país neste mês = participação na exportação x sensibilidade média das regiões
    paises = []
    for pais in list(EF.EXPORTADORES) + ["India", "China"]:
        sub = tab[tab["pais"] == pais]
        if sub.empty:
            continue
        sens_m = float(sub["sens_mes"].mean())
        paises.append({"pais": pais, "pais_pt": PAISES_NOME_PT.get(pais, pais),
                       "export_pct": float(pesos_exp.get(pais, 0) or 0), "sens_mes": sens_m,
                       "estresse_medio": float(sub["estresse"].mean()) if sub["estresse"].notna().any() else np.nan,
                       "contrib": float(sub["contrib"].sum()), "exportador": pais in EF.EXPORTADORES})
    pdf = pd.DataFrame(paises)
    if not pdf.empty:
        bruto = pdf["export_pct"] * pdf["sens_mes"] * pdf["exportador"]
        pdf["peso_agora_pct"] = bruto / bruto.sum() * 100 if bruto.sum() > 0 else np.nan
    # imagens: regiões mais relevantes agora (máx. N por país)
    cand = tab[(tab["exportador"]) & (tab["relevancia"] > 0)].sort_values("relevancia", ascending=False)
    escolha, por_pais = [], Counter()
    for _, row in cand.iterrows():
        if por_pais[row["pais"]] >= ccfg["max_imagens_por_pais"]:
            continue
        escolha.append(row["regiao"])
        por_pais[row["pais"]] += 1
        if len(escolha) >= ccfg["n_imagens"]:
            break
    top = tab.sort_values("contrib", key=lambda s: s.abs(), ascending=False)
    princ = [f"{r['regiao']} ({r['pais_pt']}, estresse {br(r['estresse'], 1, True)})"
             for _, r in top.head(3).iterrows() if abs(r["contrib"]) > 0]
    if np.isfinite(idx) and np.isfinite(sig) and sig > 0:
        z = idx / sig
        estado = ("perto do normal" if abs(z) < 0.25 else
                  "mais seco/quente que o normal" if z > 0 else "mais úmido/ameno que o normal (bom para a lavoura)")
        leitura = (f"índice {br(idx, 2, True)} (desvio histórico {br(sig, 2)}): {estado} nas regiões exportadoras "
                   f"em fase sensível" + (f"; maiores contribuições: {'; '.join(princ)}" if princ else ""))
    else:
        leitura = "n/d"
    return {"indice": idx, "sigma": sig, "nota": nota, "tabela": tab, "paises": pdf, "imagens": escolha,
            "leitura": leitura, "obs_ate": ult_obs.strftime("%d/%m/%Y") if ult_obs is not None else "n/d",
            "n_prev": len(prev)}


# =============================================================== estoques (USDA PSD)
def estoques_exportadores(avisos):
    psd = pd.read_csv(D / "psd_trigo.csv")
    piv = psd.pivot_table(index=["Market_Year", "Country_Name"], columns="Attribute_Description",
                          values="Value", aggfunc="last").reset_index()
    exp_psd = [k for k, v in PSD_PAISES.items() if v in EF.EXPORTADORES]
    sub = piv[piv["Country_Name"].isin(exp_psd)]
    cont = sub.groupby("Market_Year")["Ending Stocks"].count()
    anos_ok = cont[cont == len(exp_psd)].index
    g = sub[sub["Market_Year"].isin(anos_ok)].groupby("Market_Year")[["Ending Stocks", "Domestic Consumption", "Exports", "Production"]].sum()
    g["su"] = g["Ending Stocks"] / (g["Domestic Consumption"] + g["Exports"]) * 100
    atual = int(g.index.max())
    hist = g["su"].loc[atual - 20:atual - 1]
    su = float(g.loc[atual, "su"])
    pct = float((hist < su).mean() * 100)
    nota = clip2((50 - pct) / 25)
    rev = psd[psd["Market_Year"] == atual][["Calendar_Year", "Month"]].drop_duplicates().sort_values(["Calendar_Year", "Month"]).iloc[-1]
    revisao = f"{int(rev['Month']):02d}/{int(rev['Calendar_Year'])}"
    tab = []
    for nome_psd in exp_psd + ["India", "China"]:
        d = piv[piv["Country_Name"] == nome_psd].set_index("Market_Year")
        if atual not in d.index:
            continue
        lin = {"pais": PAISES_NOME_PT.get(PSD_PAISES[nome_psd], nome_psd)}
        # o PSD vem em MIL toneladas: divide por 1.000 para mostrar em milhões de t
        for col, k in (("Production", "prod"), ("Exports", "exp"), ("Ending Stocks", "est")):
            lin[f"{k}_atual"] = float(d.loc[atual, col]) / 1000 if col in d else np.nan
            lin[f"{k}_ant"] = float(d.loc[atual - 1, col]) / 1000 if (atual - 1) in d.index and col in d else np.nan
        tab.append(lin)
    w = piv.groupby("Market_Year")[["Ending Stocks", "Domestic Consumption"]].sum()
    c = piv[piv["Country_Name"] == "China"].set_index("Market_Year")
    su_exch = float((w.loc[atual, "Ending Stocks"] - c.loc[atual, "Ending Stocks"]) /
                    (w.loc[atual, "Domestic Consumption"] - c.loc[atual, "Domestic Consumption"]) * 100)
    china_pct_estoque = float(c.loc[atual, "Ending Stocks"] / w.loc[atual, "Ending Stocks"] * 100)
    safra = f"{atual}/{str(atual + 1)[2:]}"
    leitura = (f"estoque/uso dos 8 exportadores {br(su, 1)}% na safra {safra} (USDA, revisão {revisao}) · "
               f"percentil nas 20 safras anteriores {br(pct, 0)}% · mediana {br(hist.median(), 1)}%")
    serie = g[["su", "Production", "Exports", "Ending Stocks"]].loc[atual - 20:].copy()
    serie[["Production", "Exports", "Ending Stocks"]] = serie[["Production", "Exports", "Ending Stocks"]] / 1000
    serie = serie.reset_index().rename(columns={"Market_Year": "safra"})
    return {"nota": nota, "su": su, "pct": pct, "mediana": float(hist.median()), "safra": safra, "revisao": revisao,
            "tabela": tab, "su_mundo_ex_china": su_exch, "china_pct_estoque_mundial": china_pct_estoque,
            "leitura": leitura, "serie": serie.to_dict("records"),
            "su_anterior": float(g.loc[atual - 1, "su"]) if (atual - 1) in g.index else np.nan}


# =============================================================== tudo
def veredito(sd, sp, regras):
    leve, forte = regras["limiar_leve"], regras["limiar_forte"]
    if sd is None or not np.isfinite(sd):
        return "neut", "INDEFINIDO", "Sem dados suficientes para o score de direção."
    ptxt = "n/d" if not np.isfinite(sp) else ("baixista" if sp <= -leve else "altista" if sp >= leve else "neutra")
    if sd >= leve:
        if np.isfinite(sp) and sp <= -leve:
            return "bull", "REPIQUE DE ALTA (contra a pressão)", (
                "Os fatores testados apontam alta nas próximas 4 a 13 semanas, mas clima, notícias e estoques "
                "empurram para baixo: leitura de repique, não de virada de tendência.")
        return "bull", "ALTA" if sd >= forte else "LEVE ALTA", f"Fatores testados apontam alta; pressão atual {ptxt}."
    if sd <= -leve:
        if np.isfinite(sp) and sp >= leve:
            return "bear", "CORREÇÃO DE BAIXA (contra a pressão)", (
                "Os fatores testados apontam queda nas próximas 4 a 13 semanas, mas clima, notícias e estoques "
                "empurram para cima: leitura de correção, não de virada.")
        return "bear", "BAIXA" if sd <= -forte else "LEVE BAIXA", f"Fatores testados apontam queda; pressão atual {ptxt}."
    return "neut", "NEUTRO", f"Sem sinal tático claro; pressão atual {ptxt}."


def compute_all(cfg=None, com_noticias=True):
    cfg = cfg or load_config()
    regras = cfg["regras"]
    avisos = []
    st = json.loads((D / "_asof.json").read_text(encoding="utf-8")) if (D / "_asof.json").exists() else {}
    for k, v in st.items():
        if not v.get("ok"):
            avisos.append(f"Fonte '{k}' falhou na última atualização ({v.get('quando')}): {v.get('msg')}")
    estudo = carregar_estudo(avisos)
    p = EF.carregar_precos()
    res = {"gerado_em": datetime.now(), "avisos": avisos, "regras": regras, "estudo": estudo, "fontes": st}
    res["precos"] = precos_tela(p, avisos, regras)
    res["direcao"] = direcao(cfg, estudo, avisos)

    clima = clima_ao_vivo(cfg, estudo, avisos)
    nt = {"manchetes": [], "n": 0, "alta": None, "baixa": None, "neutras": None, "nota": np.nan,
          "dias": regras["dias_noticias"], "ok": False}
    if com_noticias:
        from modules import noticias
        try:
            nt = {**noticias.coletar(dias=regras["dias_noticias"]), "ok": True}
        except Exception as e:
            avisos.append(f"Notícias: erro ao coletar ({str(e)[:100]}) — fator de notícias n/d.")
        else:
            falhas, total = nt["consultas_sem_resposta"], nt["n_consultas"]
            if falhas == total:
                avisos.append("Google News não respondeu: fator de notícias n/d.")
                nt.update(nota=np.nan, alta=None, baixa=None, neutras=None, ok=False)
            elif falhas:
                avisos.append(f"Google News: {falhas} de {total} consultas sem resposta; a nota de notícias usa só as demais.")
    est = estoques_exportadores(avisos)
    ev_clima = (estudo.get("clima") or {}).get("idx_exportacao") or {}
    fund = estudo.get("fundamentos") or {}
    pres = [
        {"id": "clima_exportadores", "nome": "Clima nos exportadores (fase da lavoura × exportação)",
         "regra": "índice do mês ÷ desvio histórico do índice, limitado a ±2; seco/quente = alta",
         "leitura": clima["leitura"], "nota": clima["nota"],
         "evidencia_txt": (f"índice observado (pesos de exportação de cada safra) x preço no mesmo mês: corr "
                           f"{br(ev_clima.get('corr_mesmo_mes'), 2, True)} (t {br(ev_clima.get('t_mesmo_mes'), 1, True)}); "
                           f"mês seguinte {br(ev_clima.get('corr_mes_seguinte'), 2, True)}. A previsão de 16 dias "
                           "(metade do índice ao vivo) não tem teste") if ev_clima else "n/d"},
        {"id": "noticias", "nome": "Notícias de comércio (7 dias)",
         "regra": "nota = 2 × (alta − baixa) ÷ (alta + baixa + 3), limitada a ±2",
         "leitura": (f"{nt['alta']} manchetes de alta, {nt['baixa']} de baixa e {nt['neutras']} neutras "
                     f"em {nt['n']} (Google News, {nt['dias']} dias)") if (nt.get("ok") and nt["n"]) else "n/d",
         "nota": nt["nota"], "evidencia_txt": "sem teste histórico (sem base gratuita de manchetes): gravado no histórico para testar"},
        {"id": "estoques_exportadores", "nome": "Estoques dos exportadores (USDA)",
         "regra": "nota = (50 − percentil do estoque/uso em 20 safras) ÷ 25; estoque alto = baixa",
         "leitura": est["leitura"], "nota": est["nota"],
         "evidencia_txt": (f"relação anual de nível com o preço: corr {br(fund.get('corr_su_exportadores_vs_log_preco'), 2, True)} "
                           f"em {fund.get('n_safras', 'n/d')} safras; não é sinal de timing") if fund else "n/d"},
    ]
    sp = aplicar_pesos(pres, cfg["pressao"], avisos, "pressao")
    res["pressao"] = {"score": sp, "fatores": pres}
    res["clima"] = clima
    res["noticias"] = nt
    res["estoques"] = est
    sd = res["direcao"]["score"]
    for k, s in (("direcao", sd), ("pressao", sp)):
        res[k]["cls"], res[k]["classe"] = classificar(s, regras)
    res["veredito"] = veredito(sd, sp, regras)
    res["data_ref"] = res["direcao"]["ult_semana"]
    return res


def append_history(res):
    """Uma linha por dia de execução (rodar de novo no mesmo dia substitui). ; e vírgula decimal (Excel pt-BR)."""
    hoje = res["gerado_em"]
    row = {"data": hoje.strftime("%Y-%m-%d"), "gerado_em": hoje.strftime("%Y-%m-%d %H:%M")}
    for pz in res["precos"]:
        if pz["id"] in ("w1", "kw1", "matif1"):
            row[f"preco_{pz['id']}"] = round(pz["ultimo"], 2)
    row["indice_bcomwh"] = round(float(EF.carregar_precos()["trigo_er"].dropna().iloc[-1]), 4)
    row["score_direcao"] = round(res["direcao"]["score"], 3) if np.isfinite(res["direcao"]["score"]) else None
    row["score_pressao"] = round(res["pressao"]["score"], 3) if np.isfinite(res["pressao"]["score"]) else None
    row["veredito"] = res["veredito"][1]
    for b in BLOCOS:
        for f in res[b]["fatores"]:
            row[f"nota_{f['id']}"] = round(f["nota"], 3) if f["disponivel"] else None
            row[f"peso_{f['id']}"] = round(f["peso_final"], 4)
    row["clima_indice"] = round(res["clima"]["indice"], 4) if np.isfinite(res["clima"]["indice"]) else None
    # notícia desligada ou fora do ar grava vazio (não zero), para não contaminar o teste futuro
    row["noticias_alta"] = res["noticias"].get("alta")
    row["noticias_baixa"] = res["noticias"].get("baixa")
    new = pd.DataFrame([row])
    aviso_bak = ""
    try:
        out = new
        if HIST_PATH.exists():
            try:
                old = pd.read_csv(HIST_PATH, sep=";", decimal=",", encoding="utf-8-sig", dtype={"data": str})
                # o Excel pode ter regravado a data como 13/11/2026: normaliza antes de comparar
                old["data"] = pd.to_datetime(old["data"], dayfirst=True, errors="coerce").dt.strftime("%Y-%m-%d")
                old = old[old["data"].notna() & (old["data"] != row["data"])]
                out = pd.concat([old, new], ignore_index=True, sort=False)
            except PermissionError:
                raise
            except Exception as e:
                bak = HIST_PATH.with_name(f"score_historico_ilegivel_{hoje:%Y%m%d_%H%M%S}.csv")
                os.replace(HIST_PATH, bak)
                aviso_bak = f" (o arquivo antigo estava ilegível: {str(e)[:80]}; guardado como {bak.name})"
        out = out.sort_values("data")
        tmp = str(HIST_PATH) + ".tmp"
        out.to_csv(tmp, sep=";", decimal=",", index=False, encoding="utf-8-sig")
        os.replace(tmp, HIST_PATH)
        return (not aviso_bak), f"{HIST_PATH} ({len(out)} linhas){aviso_bak}"
    except PermissionError:
        return False, f"não consegui gravar {HIST_PATH} (aberto no Excel?): a linha de hoje NÃO entrou no histórico."
    except Exception as e:
        return False, f"não consegui gravar {HIST_PATH} ({str(e)[:100]}): a linha de hoje NÃO entrou no histórico."


if __name__ == "__main__":
    r = compute_all()
    print("AVISOS:", *r["avisos"], sep="\n  ")
    print("\nVEREDITO:", r["veredito"])
    for b in BLOCOS:
        print(f"\n{b.upper()}: score {br(r[b]['score'], 2, True)} ({r[b]['classe']})")
        for f in r[b]["fatores"]:
            print(f"  {f['nome'][:48]:<48} nota {br(f['nota'], 2, True):>6} peso {f['peso_final']:.0%} "
                  f"contrib {br(f['contrib'], 2, True):>6} | {f['leitura'][:120]}")
    print("\nestat:", {k: (v.get("acerto_bal") if isinstance(v, dict) else v) for k, v in r["direcao"]["estat"].items()})
    print("faixa:", r["direcao"]["faixa"])
    print("clima imagens:", r["clima"]["imagens"])
    print(r["clima"]["paises"].round(2).to_string())
