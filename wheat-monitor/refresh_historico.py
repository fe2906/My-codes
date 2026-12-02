"""
refresh_historico.py — baixa as séries históricas usadas no teste de fatores e no score.

Saídas em dados_hist/:
  precos_diarios.csv       Bloomberg: trigo, milho, petróleo, moedas (desde 1990; depois só os dias novos)
  cot_semanal.csv          CFTC: managed money (desde 2006) e non-commercial (desde 1998), trigo CBOT 001602
  clima_mensal.csv         NASA POWER: chuva, Tmax e umidade do solo (raiz) por região, mensal desde 1991
  clima_diario_recente.csv NASA POWER diário dos últimos ~150 dias (janela observada do score)
  clima_normal_diario.csv.gz  climatologia diária 1991–2020 (baixada uma vez)
  psd_trigo.csv            USDA PSD (FAS): balanço de trigo por país e safra
  _asof.json               data/hora e status de cada fonte

Se uma fonte falhar, o arquivo anterior é mantido e o status registra a falha (o relatório mostra
o aviso). Nada é inventado.

Uso:  python refresh_historico.py            (tudo)
      python refresh_historico.py --so precos,cot
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ROOT = Path(os.path.abspath(__file__)).parent   # sem resolve(): ele troca L: pelo caminho UNC
sys.path.insert(0, str(ROOT))
from modules.regioes import REGIOES  # noqa: E402

OUT = ROOT / "dados_hist"
OUT.mkdir(exist_ok=True)
UA = {"User-Agent": "WheatMonitor/2.0"}
ASOF = OUT / "_asof.json"

# --------------------------------------------------------------------------- Bloomberg
# trigo_er = Bloomberg Wheat Subindex (excess return): retorno de quem carrega o futuro de
# Chicago rolando os vencimentos. É a base dos retornos (o genérico W 1 tem saltos de rolagem).
# W 1/2/3 servem para nível, curva e valor. Tickers conferidos com BDP NAME/EXCH_CODE em 13/11/2026.
BBG_DIARIO = {
    "trigo_er":    "BCOMWH Index",
    "trigo_kc_er": "BCOMKW Index",
    "milho_er":    "BCOMCN Index",
    "petroleo_er": "BCOMCL Index",
    "bcom":        "BCOM Index",
    "w1":          "W 1 Comdty",
    "w2":          "W 2 Comdty",
    "w3":          "W 3 Comdty",
    "kw1":         "KW1 Comdty",
    "kw2":         "KW2 Comdty",
    "matif1":      "CA1 Comdty",      # Euronext Milling Wheat (EUR/t). NÃO usar 'CA A' (é um ETF) nem 'BL2' (MCX Índia)
    "matif2":      "CA2 Comdty",
    "c1":          "C 1 Comdty",
    "cl1":         "CL1 Comdty",
    "dxy":         "DXY Curncy",
    "usdrub":      "RUB Curncy",
    "eurusd":      "EUR Curncy",
    "audusd":      "AUD Curncy",
    "usdcad":      "CAD Curncy",
}
INICIO_HIST = "1990-01-01"
REBAIXAR_DIAS = 15     # na carga incremental, rebaixa os últimos 15 dias (revisões e feriados)


def _status(nome: str, ok: bool, msg: str) -> None:
    st = {}
    if ASOF.exists():
        try:
            st = json.loads(ASOF.read_text(encoding="utf-8"))
        except Exception:
            st = {}
    st[nome] = {"ok": ok, "msg": msg, "quando": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
    ASOF.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  [{'ok' if ok else 'AVISO'}] {nome}: {msg}")


def _pandas(x) -> pd.DataFrame:
    if hasattr(x, "to_pandas"):
        x = x.to_pandas()
    return x if isinstance(x, pd.DataFrame) else pd.DataFrame(x)


def _bdh(tickers: list[str], ini: str, fim: str) -> pd.DataFrame:
    from xbbg import blp
    raw = _pandas(blp.bdh(tickers, ["PX_LAST"], ini, fim))
    cols = {c.lower(): c for c in raw.columns}
    raw = raw.rename(columns={cols.get("ticker", "ticker"): "ticker", cols.get("date", "date"): "date",
                              cols.get("value", "value"): "value"})
    raw["value"] = pd.to_numeric(raw["value"], errors="coerce")
    raw["date"] = pd.to_datetime(raw["date"], errors="coerce")
    raw = raw.dropna(subset=["date", "value"])
    inv = {v: k for k, v in BBG_DIARIO.items()}
    raw["serie"] = raw["ticker"].map(inv)
    return raw.pivot_table(index="date", columns="serie", values="value", aggfunc="last").sort_index()


def precos() -> None:
    """Carga incremental: se o arquivo já tem todas as séries, só pede os últimos dias (economiza a cota
    do Terminal, que é dividido com outros bots). Grava em temporário e só substitui o arquivo bom se a
    carga nova não perdeu série nem data."""
    destino = OUT / "precos_diarios.csv"
    fim = dt.date.today().isoformat()
    antigo = pd.read_csv(destino, index_col=0, parse_dates=True).sort_index() if destino.exists() else None
    completo = antigo is not None and all(k in antigo.columns for k in BBG_DIARIO)
    ini = ((antigo.index.max() - pd.Timedelta(days=REBAIXAR_DIAS)).date().isoformat() if completo else INICIO_HIST)
    try:
        novo = _bdh(list(BBG_DIARIO.values()), ini, fim)
    except Exception as e:
        _status("precos", False, f"Bloomberg indisponível ({str(e)[:120]}) — mantido o arquivo anterior"
                + ("" if destino.exists() else "; NÃO existe arquivo anterior"))
        return
    if novo.empty or "trigo_er" not in novo.columns:
        _status("precos", False, "Bloomberg não devolveu o índice de trigo — mantido o arquivo anterior")
        return
    faltam = [k for k in BBG_DIARIO if k not in novo.columns or novo[k].dropna().empty]
    # dias novos substituem os antigos; série ou dia que não veio continua com o histórico anterior
    # (combine_first faz a união de colunas e datas: a carga nova nunca apaga o que já havia)
    df = novo.combine_first(antigo) if antigo is not None else novo
    df = df.sort_index()
    df.index.name = "date"
    tmp = destino.with_suffix(".tmp")
    df.to_csv(tmp)
    os.replace(tmp, destino)
    msg = (f"Bloomberg ({'incremental desde ' + ini if completo else 'histórico completo'}), {len(df)} dias, "
           f"{df.index[0].date()} a {df.index[-1].date()}")
    if faltam:
        _status("precos", False, msg + f"; sem dado novo de: {', '.join(faltam)} (mantido o histórico anterior delas)")
    else:
        _status("precos", True, msg)


# --------------------------------------------------------------------------- CFTC
def cot() -> None:
    destino = OUT / "cot_semanal.csv"
    base = "https://publicreporting.cftc.gov/resource/"
    try:
        u1 = (base + "72hh-3qpy.json?cftc_contract_market_code=001602&$order=report_date_as_yyyy_mm_dd&$limit=10000"
              "&$select=report_date_as_yyyy_mm_dd,m_money_positions_long_all,m_money_positions_short_all,"
              "prod_merc_positions_long,prod_merc_positions_short,open_interest_all")
        d1 = pd.DataFrame(requests.get(u1, headers=UA, timeout=90).json())
        d1 = d1.rename(columns={"report_date_as_yyyy_mm_dd": "date", "m_money_positions_long_all": "mm_long",
                                "m_money_positions_short_all": "mm_short", "prod_merc_positions_long": "pm_long",
                                "prod_merc_positions_short": "pm_short", "open_interest_all": "oi"})
        u2 = (base + "6dca-aqww.json?cftc_contract_market_code=001602&$order=report_date_as_yyyy_mm_dd&$limit=10000"
              "&$select=report_date_as_yyyy_mm_dd,noncomm_positions_long_all,noncomm_positions_short_all,"
              "open_interest_all")
        d2 = pd.DataFrame(requests.get(u2, headers=UA, timeout=90).json())
        d2 = d2.rename(columns={"report_date_as_yyyy_mm_dd": "date", "noncomm_positions_long_all": "nc_long",
                                "noncomm_positions_short_all": "nc_short", "open_interest_all": "oi_legacy"})
        for d in (d1, d2):
            d["date"] = pd.to_datetime(d["date"]).dt.normalize()
            for c in d.columns:
                if c != "date":
                    d[c] = pd.to_numeric(d[c], errors="coerce")
        df = d2.set_index("date").join(d1.set_index("date"), how="outer").sort_index()
        if destino.exists():
            antigo = pd.read_csv(destino, index_col=0, parse_dates=True)
            if df.index.max() < antigo.index.max() or len(df) < len(antigo) * 0.95:
                _status("cot", False, "CFTC devolveu menos dados que o arquivo atual — mantido o anterior")
                return
        tmp = destino.with_suffix(".tmp")
        df.to_csv(tmp)
        os.replace(tmp, destino)
        _status("cot", True, f"CFTC, {len(df)} semanas, {df.index[0].date()} a {df.index[-1].date()} "
                             f"(managed money desde {d1['date'].min().date()})")
    except Exception as e:
        _status("cot", False, f"CFTC indisponível ({str(e)[:120]}) — mantido o arquivo anterior")


# --------------------------------------------------------------------------- NASA POWER
POWER_M = "https://power.larc.nasa.gov/api/temporal/monthly/point"
POWER_D = "https://power.larc.nasa.gov/api/temporal/daily/point"
PARAMS = "PRECTOTCORR,T2M_MAX,GWETROOT"
MAX_FALHAS_SEGUIDAS = 3   # NASA fora: para de tentar depois de 3 regiões seguidas sem resposta


def _power_get(url: str, params: dict) -> dict | None:
    for tent in range(2):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=60)
            if r.status_code == 200:
                return r.json()["properties"]["parameter"]
        except Exception:
            pass
        time.sleep(2 + 3 * tent)
    return None


def _diario_df(p: dict, regiao: str) -> pd.DataFrame:
    d = pd.DataFrame({k: pd.Series(v) for k, v in p.items()})
    d.index = pd.to_datetime(d.index, format="%Y%m%d")
    d = d.where(d > -900)
    d.index.name = "date"
    d = d.reset_index()
    d["regiao"] = regiao
    return d


def clima() -> None:
    """Mensal 1991..(ano − 2) pelo endpoint mensal; do 1º de janeiro do ano anterior até hoje pelo diário
    (agrega os meses e guarda os últimos ~150 dias para o score). Assim dezembro do ano anterior é sempre
    refeito com o mês completo. PRECTOTCORR mensal vem em mm/dia: guardamos o total do mês em mm."""
    dest_m, dest_d = OUT / "clima_mensal.csv", OUT / "clima_diario_recente.csv"
    hoje = dt.date.today()
    ano_hist = hoje.year - 2
    antigo_m = pd.read_csv(dest_m) if dest_m.exists() else pd.DataFrame()
    antigo_d = pd.read_csv(dest_d, parse_dates=["date"]) if dest_d.exists() else pd.DataFrame()
    linhas, diarios, falhas = [], [], []
    seguidas = 0
    for r in REGIOES:
        if seguidas >= MAX_FALHAS_SEGUIDAS:
            falhas.append(r.nome)
            if not antigo_m.empty:
                linhas += antigo_m[antigo_m["regiao"] == r.nome].to_dict("records")
            if not antigo_d.empty:
                diarios.append(antigo_d[antigo_d["regiao"] == r.nome])
            continue
        ok_regiao = True
        a = antigo_m[antigo_m["regiao"] == r.nome] if not antigo_m.empty else pd.DataFrame()
        tem_hist = (not a.empty) and int(a["ano"].min()) <= 1991 and \
            (a[a["ano"] == ano_hist]["mes"].nunique() == 12)
        if tem_hist:
            linhas += a[a["ano"] <= ano_hist].to_dict("records")
        else:
            p = _power_get(POWER_M, {"parameters": PARAMS, "community": "AG", "longitude": r.lon,
                                     "latitude": r.lat, "start": 1991, "end": ano_hist, "format": "JSON"})
            if p is None:
                ok_regiao = False
                if not a.empty:
                    linhas += a[a["ano"] <= ano_hist].to_dict("records")
            else:
                for k in p["PRECTOTCORR"]:
                    ano, mes = int(k[:4]), int(k[4:])
                    if mes == 13:
                        continue
                    dias = pd.Period(f"{ano}-{mes:02d}").days_in_month
                    pr, tx, sm = p["PRECTOTCORR"][k], p["T2M_MAX"][k], p["GWETROOT"][k]
                    linhas.append({"regiao": r.nome, "pais": r.pais, "ano": ano, "mes": mes,
                                   "chuva_mm": pr * dias if pr is not None and pr > -900 else np.nan,
                                   "tmax_c": tx if tx is not None and tx > -900 else np.nan,
                                   "solo_raiz": sm if sm is not None and sm > -900 else np.nan,
                                   "dias_validos": dias})
        p = _power_get(POWER_D, {"parameters": PARAMS, "community": "AG", "longitude": r.lon, "latitude": r.lat,
                                 "start": f"{hoje.year - 1}0101", "end": hoje.strftime("%Y%m%d"), "format": "JSON"})
        if p is not None:
            d = _diario_df(p, r.nome)
            dd = d.set_index("date")
            for (ano, mes), g in dd.groupby([dd.index.year, dd.index.month]):
                n = int(g["PRECTOTCORR"].notna().sum())
                linhas.append({"regiao": r.nome, "pais": r.pais, "ano": int(ano), "mes": int(mes),
                               "chuva_mm": float(g["PRECTOTCORR"].sum()) if n else np.nan,
                               "tmax_c": float(g["T2M_MAX"].mean()) if n else np.nan,
                               "solo_raiz": float(g["GWETROOT"].mean()) if n else np.nan,
                               "dias_validos": n})
            diarios.append(d[d["date"] >= pd.Timestamp(hoje) - pd.Timedelta(days=150)])
        else:
            ok_regiao = False
            if not antigo_m.empty:   # mantém os meses recentes antigos dessa região
                linhas += antigo_m[(antigo_m["regiao"] == r.nome) & (antigo_m["ano"] > ano_hist)].to_dict("records")
            if not antigo_d.empty:
                diarios.append(antigo_d[antigo_d["regiao"] == r.nome])
        if ok_regiao:
            seguidas = 0
        else:
            seguidas += 1
            falhas.append(r.nome)
        time.sleep(0.3)
    if not linhas:
        _status("clima", False, "NASA POWER sem resposta — mantidos os arquivos anteriores")
        return
    dm = pd.DataFrame(linhas).drop_duplicates(subset=["regiao", "ano", "mes"], keep="last").sort_values(["regiao", "ano", "mes"])
    tmp = dest_m.with_suffix(".tmp")
    dm.to_csv(tmp, index=False)
    os.replace(tmp, dest_m)
    if diarios:
        dd = pd.concat(diarios, ignore_index=True).drop_duplicates(subset=["regiao", "date"], keep="last")
        tmp = dest_d.with_suffix(".tmp")
        dd.sort_values(["regiao", "date"]).to_csv(tmp, index=False)
        os.replace(tmp, dest_d)
    _status("clima", not falhas, f"NASA POWER, {dm['regiao'].nunique()} regiões, {len(dm)} meses-região"
            + (f"; sem resposta (mantido o anterior): {', '.join(falhas)}" if falhas else ""))


def clima_normal_diario() -> None:
    """Climatologia DIÁRIA 1991–2020 por região (baixa uma vez; ~47 chamadas). Serve para comparar
    a janela de 30 dias observados e a de 16 dias de previsão com a MESMA janela do calendário nos
    30 anos (sem escalar total mensal, que exageraria os extremos de janelas curtas)."""
    destino = OUT / "clima_normal_diario.csv.gz"
    antigo = pd.read_csv(destino) if destino.exists() else pd.DataFrame()
    feitos = set(antigo["regiao"].unique()) if not antigo.empty else set()
    faltam = [r for r in REGIOES if r.nome not in feitos]
    if not faltam:
        _status("clima_normal", True, f"climatologia diária 1991–2020 completa ({len(feitos)} regiões)")
        return
    partes = [antigo] if not antigo.empty else []
    falhas, seguidas = [], 0
    for r in faltam:
        if seguidas >= MAX_FALHAS_SEGUIDAS:
            falhas.append(r.nome)
            continue
        p = _power_get(POWER_D, {"parameters": PARAMS, "community": "AG", "longitude": r.lon, "latitude": r.lat,
                                 "start": "19910101", "end": "20201231", "format": "JSON"})
        if p is None:
            falhas.append(r.nome)
            seguidas += 1
            continue
        seguidas = 0
        partes.append(_diario_df(p, r.nome))
        time.sleep(0.3)
    if partes:
        df = pd.concat(partes, ignore_index=True)
        tmp = OUT / "clima_normal_diario.tmp.gz"
        df.to_csv(tmp, index=False, compression="gzip")
        os.replace(tmp, destino)
    _status("clima_normal", not falhas, f"climatologia diária 1991–2020: {len(feitos) + len(faltam) - len(falhas)} regiões"
            + (f"; faltam: {', '.join(falhas)}" if falhas else ""))


# --------------------------------------------------------------------------- USDA PSD
def psd() -> None:
    destino = OUT / "psd_trigo.csv"
    try:
        r = requests.get("https://apps.fas.usda.gov/psdonline/downloads/psd_grains_pulses_csv.zip",
                         headers=UA, timeout=180)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        df = pd.read_csv(z.open(z.namelist()[0]))
        df = df[df["Commodity_Description"].str.strip().str.lower() == "wheat"]
        attrs = ["Production", "Exports", "Imports", "Ending Stocks", "Domestic Consumption",
                 "Beginning Stocks", "Area Harvested", "Yield"]
        df = df[df["Attribute_Description"].isin(attrs)]
        df = df[["Country_Name", "Market_Year", "Calendar_Year", "Month", "Attribute_Description", "Value",
                 "Unit_Description"]]
        if df.empty:
            raise RuntimeError("arquivo do PSD sem linhas de trigo")
        tmp = destino.with_suffix(".tmp")
        df.to_csv(tmp, index=False)
        os.replace(tmp, destino)
        ult = df[["Calendar_Year", "Month"]].drop_duplicates().sort_values(["Calendar_Year", "Month"]).iloc[-1]
        _status("psd", True, f"USDA PSD, {len(df)} linhas, safras {df['Market_Year'].min()}–{df['Market_Year'].max()}, "
                             f"última revisão {int(ult['Month']):02d}/{int(ult['Calendar_Year'])}")
    except Exception as e:
        _status("psd", False, f"USDA PSD indisponível ({str(e)[:120]}) — mantido o arquivo anterior")


ETAPAS = {"precos": precos, "cot": cot, "clima": clima, "clima_normal": clima_normal_diario, "psd": psd}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--so", default="", help="lista separada por vírgula: precos,cot,clima,clima_normal,psd")
    a = ap.parse_args()
    escolha = [x.strip() for x in a.so.split(",") if x.strip()] or list(ETAPAS)
    for i, k in enumerate(escolha, 1):
        print(f"[{i}/{len(escolha)}] {k} ...")
        try:
            ETAPAS[k]()
        except Exception as e:
            _status(k, False, f"erro inesperado ({str(e)[:150]}) — mantido o arquivo anterior")
    if not (OUT / "precos_diarios.csv").exists():
        print("ERRO: sem dados_hist/precos_diarios.csv (Bloomberg nunca respondeu).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
