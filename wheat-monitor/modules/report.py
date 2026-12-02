"""
Relatório de especialista — combina preços, clima, satélite, geopolítica e oferta.
Saída: HTML (visual, com gráficos e imagens) + JSON (auditoria/automação).
"""
from __future__ import annotations
import datetime as dt
import html as _html
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd

from config import REPORT_DIR, FUTURES, REGIONS, WAR_AFFECTED_COUNTRIES
from modules import prices, weather, satellite, geopolitics, supply, charts, satellite_imagery, deep_dive


# ============================================================================
# Coleta
# ============================================================================
def collect(use_bloomberg: bool = False, with_imagery: bool = True,
            imagery_top_n: int = 6) -> dict:
    print("[report] coletando preços ...")
    px = prices.fetch_all(period="2y", use_bloomberg=use_bloomberg)
    px_summary = prices.summarize(px)
    px_regime  = prices.price_regime(px_summary)

    print("[report] coletando clima por região ...")
    wx_df = weather.scan_all_regions()
    wx_global = weather.weighted_global_stress(wx_df)

    print("[report] coletando proxy satélite (NASA POWER) ...")
    sat_df = satellite.scan_all_regions(days=60)

    print("[report] coletando sinais geopolíticos (GDELT) ...")
    geo_signals = geopolitics.scan_signals(hours=72)
    geo_idx     = geopolitics.risk_index(geo_signals)

    print("[report] coletando oferta global ...")
    sup = supply.supply_snapshot()

    # Stress climático global excluindo zonas de guerra (sinal "puro" de seca)
    wx_climate_only = weather.weighted_climate_stress_excluding(wx_df, WAR_AFFECTED_COUNTRIES) \
        if isinstance(wx_df, pd.DataFrame) and not wx_df.empty else float("nan")

    imagery = {}
    if with_imagery and isinstance(wx_df, pd.DataFrame) and not wx_df.empty:
        # Imagens focadas em regiões REALMENTE climáticas (exclui guerra)
        candidates = wx_df.dropna(subset=["stress_score"]).copy()
        candidates = candidates[~candidates["country"].isin(WAR_AFFECTED_COUNTRIES)]
        top = candidates.sort_values("stress_score", ascending=False).head(imagery_top_n)
        regions_by_name = {r.name: r for r in REGIONS}
        if not top.empty:
            print(f"[report] baixando imagens NDVI + True Color das top-{len(top)} regiões em estresse (ex-guerra) ...")
        for _, row in top.iterrows():
            region = regions_by_name.get(row["region"])
            if region is None:
                continue
            ndvi = satellite_imagery.before_after_ndvi(region)
            tc   = satellite_imagery.before_after_truecolor(region)
            print(f"  - {region.name}: NDVI now={ndvi.get('date_now')}, TC now={tc.get('date_now')}")
            imagery[region.name] = {"ndvi": ndvi, "truecolor": tc}

    # Deep dive: USA, Índia (foco clima) + Rússia, Ucrânia (foco guerra)
    print("[report] análise aprofundada por país ...")
    deep = deep_dive.run_all(wx_df, sup,
                             countries=("USA", "India", "Russia", "Ukraine"))

    return {
        "timestamp":         dt.datetime.utcnow().isoformat() + "Z",
        "prices_raw":        px,
        "prices":            px_summary,
        "price_regime":      px_regime,
        "weather_df":        wx_df,
        "weather_global":    wx_global,
        "weather_climate_only_ex_war": wx_climate_only,
        "satellite_df":      sat_df,
        "geopolitics":       {"signals": geo_signals, "index": geo_idx},
        "supply":            sup,
        "imagery":           imagery,
        "deep_dive":         deep,
    }


# ============================================================================
# Veredicto — responde 3 perguntas centrais com nível de confiança
# ============================================================================
def verdict(data: dict) -> dict:
    """
    Q1: Preço continuará subindo (por seca E/OU guerra)?
    Q2: A seca vai persistir? (cálculo exclui zonas de guerra)
    Q3: Fazendeiros vão deixar de plantar trigo?
    """
    px       = data["prices"].get("CBOT_W") or {}
    pct_band = px.get("pct_of_range") or 0
    ret60    = px.get("ret_60d_pct") or 0

    wx_df    = data["weather_df"]
    # Stress climático puro (ex-guerra) — usado para Q2 e parte de Q1
    wx_climate = data.get("weather_climate_only_ex_war") or 0
    geo_idx  = (data["geopolitics"]["index"] or {}).get("score", 0)
    sup_t    = data["supply"]["tightness"]
    stocks_excl_china = sup_t.get("stocks_use_excl_china_pct", 25)

    # Sinais específicos de guerra a partir do deep dive
    war_signal = 0
    war_reasons_one_liner = []
    dd = data.get("deep_dive") or {}
    for war_country in ("Russia", "Ukraine"):
        dc = dd.get(war_country) or {}
        nb = dc.get("news_buckets") or []
        for bucket in nb:
            n_arts = bucket.get("n_articles") or 0
            if n_arts >= 15:
                war_signal += 2
                war_reasons_one_liner.append(f"{war_country}/{bucket['label']}: {n_arts} artigos em 96h")
            elif n_arts >= 5:
                war_signal += 1

    # Contagem de regiões críticas EM FASE crítica — exclui zonas de guerra
    critical_in_phase = 0
    critical_regions_list = []
    drought_persisting = 0
    plant_regions_dry  = 0
    if isinstance(wx_df, pd.DataFrame) and not wx_df.empty:
        for _, row in wx_df.iterrows():
            if row.get("country") in WAR_AFFECTED_COUNTRIES:
                continue
            score = row.get("stress_score")
            phase = row.get("phase", "")
            if score is None: continue
            if score >= 50 and phase in ("florescimento/enchimento", "plantio"):
                critical_in_phase += 1
                critical_regions_list.append(f"{row['region']} ({row.get('country','?')}, {phase}, score {int(score)})")
            dry_run = row.get("max_dry_run_fc")
            precip_fc = row.get("precip_fc_16d_mm")
            sm_root = row.get("soil_moist_root")
            if dry_run is not None and precip_fc is not None and (
                (dry_run >= 10 and precip_fc < 20) or
                (sm_root is not None and sm_root < 0.20 and precip_fc < 25)
            ):
                drought_persisting += 1
            if phase == "plantio" and sm_root is not None and sm_root < 0.25:
                plant_regions_dry += 1

    # ----- Q1: preço continuará subindo? (seca E/OU guerra) -----
    q1_score = 0
    q1_reasons = []
    if pct_band >= 90 and ret60 > 15:
        q1_score += 2; q1_reasons.append(f"preço já em rompimento (pct_band={pct_band:.0f}%, +{ret60:.0f}% em 60d)")
    elif pct_band >= 70 and ret60 > 5:
        q1_score += 1; q1_reasons.append(f"preço em zona alta ({pct_band:.0f}%) com momentum positivo")
    elif pct_band < 30:
        q1_score -= 1; q1_reasons.append(f"preço deprimido (pct_band={pct_band:.0f}%) — qualquer alta seria recuperação")

    # Driver SECA (usa stress climático puro, sem Rússia/Ucrânia)
    if wx_climate >= 45:
        q1_score += 2; q1_reasons.append(f"DRIVER SECA: estresse climático ex-guerra elevado ({wx_climate:.0f}/100)")
    elif wx_climate >= 30:
        q1_score += 1; q1_reasons.append(f"DRIVER SECA: estresse climático ex-guerra moderado ({wx_climate:.0f}/100)")
    else:
        q1_score -= 1; q1_reasons.append(f"DRIVER SECA fraco: estresse climático ex-guerra apenas {wx_climate:.0f}/100")

    # Driver GUERRA (separado do clima)
    if war_signal >= 6:
        q1_score += 2; q1_reasons.append(f"DRIVER GUERRA: sinal forte de eventos em Rússia/Ucrânia ({war_signal} pts)")
    elif war_signal >= 3:
        q1_score += 1; q1_reasons.append(f"DRIVER GUERRA: sinal moderado em Rússia/Ucrânia ({war_signal} pts)")
    else:
        q1_reasons.append(f"DRIVER GUERRA quieto na janela 96h ({war_signal} pts)")

    if critical_in_phase >= 3:
        q1_score += 2; q1_reasons.append(f"{critical_in_phase} regiões em fase crítica em estresse (ex-guerra)")
    elif critical_in_phase >= 1:
        q1_score += 1; q1_reasons.append(f"{critical_in_phase} região(ões) em fase crítica em estresse (ex-guerra)")

    if stocks_excl_china < 18:
        q1_score += 1; q1_reasons.append(f"estoques apertados ex-China ({stocks_excl_china:.1f}%) amplificam qualquer choque")
    elif stocks_excl_china > 22:
        q1_score -= 1; q1_reasons.append(f"estoques confortáveis ({stocks_excl_china:.1f}%) absorvem oferta perdida")

    q1_answer, q1_conf = _verdict_label(q1_score, threshold_yes=3, threshold_no=-2)

    # ----- Q2: SECA persistirá? (exclui zonas de guerra) -----
    q2_score = 0
    q2_reasons = []
    q2_reasons.append("Cálculo exclui Rússia e Ucrânia (clima não é o driver dominante).")
    if drought_persisting >= 5:
        q2_score += 2; q2_reasons.append(f"{drought_persisting} regiões (ex-guerra) com forecast 16d seco e/ou solo comprometido")
    elif drought_persisting >= 2:
        q2_score += 1; q2_reasons.append(f"{drought_persisting} região(ões) (ex-guerra) com sinal de persistência")
    else:
        q2_score -= 1; q2_reasons.append("forecast 16d aponta para chuvas suficientes na maioria das regiões secas")

    if isinstance(wx_df, pd.DataFrame) and not wx_df.empty:
        worst = wx_df[~wx_df["country"].isin(WAR_AFFECTED_COUNTRIES)]
        worst = worst.dropna(subset=["stress_score"]).sort_values("stress_score", ascending=False).head(5)
        if not worst.empty and "precip_fc_16d_mm" in worst:
            avg_fc = float(worst["precip_fc_16d_mm"].dropna().mean()) if not worst["precip_fc_16d_mm"].dropna().empty else None
            if avg_fc is not None:
                if avg_fc < 15:
                    q2_score += 2; q2_reasons.append(f"top-5 regiões secas (ex-guerra) com forecast médio 16d de apenas {avg_fc:.0f} mm")
                elif avg_fc > 40:
                    q2_score -= 2; q2_reasons.append(f"top-5 regiões secas (ex-guerra) com forecast médio 16d de {avg_fc:.0f} mm (alívio)")

    q2_answer, q2_conf = _verdict_label(q2_score, threshold_yes=2, threshold_no=-1)

    # ----- Q3: fazendeiros abandonarão o trigo? -----
    q3_score = 0
    q3_reasons = []
    # Caso documentado: Ucrânia, -30% área desde 2022 — é uma RESPOSTA AFIRMATIVA real para uma geografia específica
    dd_ua = (dd.get("Ukraine") or {}).get("context") or {}
    area_drop = dd_ua.get("area_planted_change_since_2022")
    if area_drop is not None and area_drop <= -15:
        q3_score += 1
        q3_reasons.append(f"UCRÂNIA: área plantada caiu {area_drop}% desde 2022 — abandono documentado (estrutural, não cíclico)")

    yields = data["supply"].get("yield_trends", {})
    declining_yield = sum(1 for c, t in yields.items() if t.get("cagr_pct", 0) < 0)
    if declining_yield >= 2:
        q3_score += 1; q3_reasons.append(f"{declining_yield} países top com CAGR de produtividade negativo em 15 anos")

    if pct_band >= 80 and ret60 > 15:
        q3_score -= 2; q3_reasons.append("preço em zona alta + momentum forte: incentiva mais plantio nos países sem guerra (EUA, Canadá, Austrália, Índia, Argentina)")

    if plant_regions_dry >= 2:
        q3_score += 1; q3_reasons.append(f"{plant_regions_dry} regiões em plantio com solo seco — pode reduzir área marginalmente")

    prod_signal = next((s for s in data["geopolitics"]["signals"] if s["category"] == "production"), None)
    if prod_signal and (prod_signal.get("avg_tone") or 0) < -1 and (prod_signal.get("n_articles") or 0) > 20:
        q3_score += 1; q3_reasons.append("manchetes 'production' com tom negativo (custos altos, área reduzida em produtores marginais)")

    q3_answer, q3_conf = _verdict_label(q3_score, threshold_yes=2, threshold_no=-1)

    return {
        "q1": {"question": "O preço do trigo continuará subindo (seca e/ou guerra)?",
               "answer": q1_answer, "confidence": q1_conf, "score": q1_score, "reasons": q1_reasons},
        "q2": {"question": "A SECA vai persistir nas próximas semanas? (ex-guerra)",
               "answer": q2_answer, "confidence": q2_conf, "score": q2_score, "reasons": q2_reasons},
        "q3": {"question": "Os fazendeiros vão deixar de plantar trigo?",
               "answer": q3_answer, "confidence": q3_conf, "score": q3_score, "reasons": q3_reasons},
        "critical_regions": critical_regions_list,
    }


def _verdict_label(score: int, threshold_yes: int, threshold_no: int) -> tuple[str, str]:
    if score >= threshold_yes + 2:
        return "SIM", "alta"
    if score >= threshold_yes:
        return "SIM", "média"
    if score <= threshold_no - 2:
        return "NÃO", "alta"
    if score <= threshold_no:
        return "NÃO", "média"
    return "INCERTO", "baixa"


# ============================================================================
# Postura geral (mantida para retrocompatibilidade do JSON)
# ============================================================================
def overall_balance(data: dict) -> dict:
    wx_global = data.get("weather_global") or 0
    geo = (data["geopolitics"]["index"] or {}).get("score", 0)
    sup = data["supply"]["tightness"]
    px = data["prices"].get("CBOT_W") or {}
    ret60 = px.get("ret_60d_pct") or 0
    pct_band = px.get("pct_of_range")

    score = 0
    rationale = []
    if wx_global > 55:   score += 2; rationale.append(f"estresse climático global elevado ({wx_global:.0f}/100)")
    elif wx_global > 40: score += 1; rationale.append(f"estresse climático moderado ({wx_global:.0f}/100)")
    elif wx_global < 25: score -= 1; rationale.append(f"clima benigno ({wx_global:.0f}/100)")
    if geo > 60:    score += 2; rationale.append(f"risco geopolítico alto ({geo}/100)")
    elif geo > 35:  score += 1; rationale.append(f"risco geopolítico moderado ({geo}/100)")
    elif geo < 15:  score -= 1; rationale.append(f"ruído geopolítico baixo ({geo}/100)")
    if sup["stocks_use_excl_china_pct"] < 18:   score += 2; rationale.append(f"estoques apertados ex-China ({sup['stocks_use_excl_china_pct']:.1f}%)")
    elif sup["stocks_use_excl_china_pct"] < 22: score += 1; rationale.append(f"estoques equilibrados ({sup['stocks_use_excl_china_pct']:.1f}%)")
    else:                                       score -= 1; rationale.append(f"estoques confortáveis ({sup['stocks_use_excl_china_pct']:.1f}%)")
    if pct_band is not None:
        if pct_band > 85 and ret60 > 8:   score += 1; rationale.append("preço em rompimento de topo")
        elif pct_band < 15 and ret60 < -8: score -= 1; rationale.append("preço comprimido perto do piso 52w")

    if score >= 4:    view = "altamente construtiva (bullish)"
    elif score >= 2:  view = "construtiva (viés altista)"
    elif score <= -3: view = "defensiva (viés baixista)"
    elif score <= -1: view = "cautelosa (viés baixista leve)"
    else:             view = "neutra"
    return {"score": score, "view": view, "rationale": rationale}


# ============================================================================
# Helpers
# ============================================================================
def _fmt(v, fmt=".2f"):
    if v is None: return "n/d"
    if isinstance(v, float) and (v != v):  # NaN
        return "n/d"
    try: return format(v, fmt)
    except Exception: return str(v)


def _color_score(score: float, scale: str = "stress") -> str:
    """Devolve cor de fundo CSS para um score 0-100."""
    if score is None: return "#bdc3c7"
    if scale == "stress":
        if score >= 60: return "#c0392b"
        if score >= 40: return "#e67e22"
        if score >= 25: return "#f39c12"
        return "#27ae60"
    return "#34495e"


def _e(s) -> str:
    return _html.escape(str(s)) if s is not None else "n/d"


# ============================================================================
# Renderização HTML
# ============================================================================
HTML_CSS = """
<style>
  :root {
    --bg:#0f1419; --panel:#1c2430; --panel2:#222e3e; --text:#e8eef5;
    --muted:#8a9aaf; --accent:#3498db; --green:#27ae60; --orange:#e67e22;
    --red:#c0392b; --yellow:#f1c40f; --border:#2c3e50;
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--text);
       font-family:"Segoe UI",-apple-system,sans-serif;font-size:14px;line-height:1.5}
  .wrap{max-width:1280px;margin:0 auto;padding:24px}
  h1{font-size:28px;margin:0 0 6px;color:#fff;font-weight:600}
  h2{font-size:20px;margin:32px 0 12px;color:#fff;border-bottom:2px solid var(--accent);
     padding-bottom:6px;font-weight:600}
  h3{font-size:16px;margin:20px 0 10px;color:#dce4ee}
  .timestamp{color:var(--muted);font-size:13px;margin-bottom:24px}
  .panel{background:var(--panel);border:1px solid var(--border);
         border-radius:8px;padding:20px;margin:16px 0}
  .panel.callout{border-left:4px solid var(--accent)}
  .verdict-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:14px 0}
  @media(max-width:880px){.verdict-grid{grid-template-columns:1fr}}
  .verdict-card{background:var(--panel2);border-radius:8px;padding:16px;border:1px solid var(--border)}
  .verdict-q{color:var(--muted);font-size:13px;margin-bottom:10px;min-height:36px}
  .verdict-a{font-size:34px;font-weight:700;margin:4px 0}
  .verdict-a.sim{color:var(--red)}
  .verdict-a.nao{color:var(--green)}
  .verdict-a.incerto{color:var(--yellow)}
  .verdict-conf{display:inline-block;padding:2px 8px;border-radius:12px;font-size:11px;
                background:var(--panel);color:var(--muted);text-transform:uppercase}
  .verdict-reasons{margin-top:12px;padding-left:18px;color:#cbd5e1;font-size:13px}
  .verdict-reasons li{margin:4px 0}
  table{border-collapse:collapse;width:100%;margin:10px 0;font-size:13px}
  th,td{padding:7px 10px;text-align:left;border-bottom:1px solid var(--border)}
  th{background:var(--panel2);color:#cbd5e1;font-weight:600;font-size:12px;text-transform:uppercase}
  td.num{text-align:right;font-variant-numeric:tabular-nums}
  tr:hover td{background:#26344a}
  .pill{display:inline-block;padding:2px 10px;border-radius:12px;font-size:11px;
        font-weight:600;color:#fff}
  .stat{display:inline-block;margin:0 12px 6px 0;padding:6px 12px;background:var(--panel2);
        border-radius:6px;font-size:13px}
  .stat .v{font-weight:600;color:#fff;margin-left:6px}
  img.chart{max-width:100%;border:1px solid var(--border);border-radius:6px;
            background:#fff;margin:8px 0}
  .satgrid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:8px 0}
  .satgrid figure{margin:0;background:var(--panel2);padding:8px;border-radius:6px}
  .satgrid img{width:100%;display:block;border-radius:4px}
  .satgrid figcaption{font-size:12px;color:var(--muted);margin-top:6px;text-align:center}
  .news-item{margin:6px 0;font-size:13px}
  .news-item a{color:#7fb3ff;text-decoration:none}
  .news-item a:hover{text-decoration:underline}
  .footer{margin-top:40px;padding-top:16px;border-top:1px solid var(--border);
          color:var(--muted);font-size:12px;text-align:center}
  .small{font-size:11px;color:var(--muted)}
  details summary{cursor:pointer;color:var(--accent);padding:6px 0}
</style>
"""


def render_html(data: dict) -> str:
    ts = data["timestamp"]
    v   = verdict(data)
    bal = overall_balance(data)

    parts = []
    A = parts.append
    A("<!doctype html><html lang='pt-BR'><head><meta charset='utf-8'>")
    A("<title>Wheat Monitor</title>")
    A(HTML_CSS)
    A("</head><body><div class='wrap'>")

    A(f"<h1>Relatório de Trigo</h1>")
    A(f"<div class='timestamp'>Gerado: {_e(ts)} · Postura geral: <b>{_e(bal['view'])}</b> (score {bal['score']:+d})</div>")

    # -------- Veredicto: 3 perguntas centrais --------
    A("<div class='panel callout'>")
    A("<h2 style='margin-top:0;border:0;padding:0'>Veredicto — três perguntas, três respostas</h2>")
    A("<div class='verdict-grid'>")
    for q in ("q1", "q2", "q3"):
        item = v[q]
        cls = {"SIM":"sim","NÃO":"nao","INCERTO":"incerto"}[item["answer"]]
        A("<div class='verdict-card'>")
        A(f"<div class='verdict-q'>{_e(item['question'])}</div>")
        A(f"<div class='verdict-a {cls}'>{item['answer']}</div>")
        A(f"<span class='verdict-conf'>confiança {_e(item['confidence'])}</span>")
        A("<ul class='verdict-reasons'>")
        for r in item["reasons"]:
            A(f"<li>{_e(r)}</li>")
        A("</ul>")
        A("</div>")
    A("</div>")
    if v["critical_regions"]:
        A(f"<div class='small' style='margin-top:8px'>Regiões em fase crítica monitoradas: " +
          ", ".join(_e(r) for r in v["critical_regions"]) + "</div>")
    A("</div>")

    # -------- Preços --------
    A("<h2>1. Mercado de Futuros</h2>")
    A(f"<div class='stat'>Regime CBOT: <span class='v'>{_e(data['price_regime'])}</span></div>")
    if data.get("prices_raw"):
        chart = charts.price_chart(data["prices_raw"])
        if chart:
            A(f"<img class='chart' src='{chart}' alt='Preços CBOT/KC'/>")
    A("<table>")
    A("<tr><th>Contrato</th><th>Último</th><th>USD/t</th><th>5d</th><th>20d</th><th>60d</th><th>252d</th><th>Vol 30d (% aa)</th><th>% banda 52w</th></tr>")
    for k, s in data["prices"].items():
        if not isinstance(s, dict): continue
        A("<tr>")
        A(f"<td>{_e(s['desc'])}</td>")
        A(f"<td class='num'>{_fmt(s.get('last'))} {_e(s.get('unit',''))}</td>")
        A(f"<td class='num'>{_fmt(s.get('usd_per_ton'),'.1f')}</td>")
        for col in ("ret_5d_pct","ret_20d_pct","ret_60d_pct","ret_252d_pct"):
            val = s.get(col)
            color = "#27ae60" if (val or 0) > 0 else "#c0392b"
            A(f"<td class='num' style='color:{color}'>{_fmt(val,'+.2f')}%</td>")
        A(f"<td class='num'>{_fmt(s.get('vol_30d_ann'),'.1f')}</td>")
        A(f"<td class='num'>{_fmt(s.get('pct_of_range'),'.0f')}</td>")
        A("</tr>")
    A("</table>")
    if "_spread_KC_minus_CBOT_cents" in data["prices"]:
        A(f"<p><b>Spread KC-CBOT (HRW-SRW):</b> {data['prices']['_spread_KC_minus_CBOT_cents']} ¢/bu — "
          "prêmio positivo indica aperto em alta-proteína.</p>")

    # -------- Clima (geral) --------
    A("<h2>2. Clima nas Regiões Produtoras</h2>")
    wx_df = data["weather_df"]
    wx_global = data.get("weather_global")
    if wx_global is not None:
        color = _color_score(wx_global)
        A(f"<div class='stat'>Stress score global ponderado: "
          f"<span class='pill' style='background:{color}'>{wx_global:.1f}/100</span></div>")
    # Charts
    sb = charts.stress_bar(wx_df) if isinstance(wx_df, pd.DataFrame) else None
    if sb:
        A(f"<img class='chart' src='{sb}' alt='Stress score por região'/>")
    sm = charts.soil_moisture_chart(wx_df) if isinstance(wx_df, pd.DataFrame) else None
    if sm:
        A(f"<img class='chart' src='{sm}' alt='Soil moisture'/>")
    pf = charts.precip_forecast_chart(wx_df) if isinstance(wx_df, pd.DataFrame) else None
    if pf:
        A(f"<img class='chart' src='{pf}' alt='Precip 30d vs forecast 16d'/>")

    # Tabela top estresse
    if isinstance(wx_df, pd.DataFrame) and not wx_df.empty:
        cols = ["region","country","phase","precip_30d_mm","deficit_30d_mm",
                "tmean_30d_c","tmean_anom_c","precip_anom_pct","hot_days_30d",
                "soil_moist_root","precip_fc_16d_mm","stress_score"]
        cols = [c for c in cols if c in wx_df.columns]
        d = wx_df[cols].dropna(subset=["stress_score"]).sort_values("stress_score", ascending=False).head(15)
        d = d.dropna(axis=1, how="all")
        A("<h3>2.1 Top 15 regiões em estresse</h3>")
        A(_df_to_html(d, score_col="stress_score"))

    # -------- Plantio em andamento --------
    A("<h2>3. Plantio em Andamento — Janela Crítica</h2>")
    A("<p>Quando o solo está seco na hora da semeadura, a germinação falha e o produtor "
      "reduz área ou troca de cultura. Estas são as regiões em fase de plantio agora:</p>")
    plant_df = _filter_phase(wx_df, "plantio")
    if isinstance(plant_df, pd.DataFrame) and not plant_df.empty:
        cols = ["region","country","precip_30d_mm","soil_moist_top","soil_moist_root",
                "precip_fc_16d_mm","tmean_30d_c","stress_score"]
        cols = [c for c in cols if c in plant_df.columns]
        A(_df_to_html(plant_df[cols].sort_values("stress_score", ascending=False),
                      score_col="stress_score"))
        # Verdict adicional para plantio
        seco = plant_df[plant_df.get("soil_moist_root", 1) < 0.25] if "soil_moist_root" in plant_df else pd.DataFrame()
        if not seco.empty:
            A("<p><b>Atenção:</b> ")
            A(", ".join(f"<b>{_e(r['region'])} ({_e(r['country'])})</b>" for _, r in seco.iterrows()))
            A(" estão semeando com soil moisture root-zone < 0.25 m³/m³. "
              "Risco real de redução de área plantada ou ressemeadura.</p>")
    else:
        A("<p><i>Nenhuma região no calendário de plantio neste momento.</i></p>")

    # -------- Florescimento/enchimento --------
    A("<h2>4. Florescimento / Enchimento — Maior Sensibilidade a Estresse</h2>")
    A("<p>Esta é a fase em que cada °C acima do normal ou cada semana sem chuva "
      "subtrai diretamente do yield final.</p>")
    fl_df = _filter_phase(wx_df, "florescimento/enchimento")
    if isinstance(fl_df, pd.DataFrame) and not fl_df.empty:
        cols = ["region","country","precip_30d_mm","deficit_30d_mm","tmax_30d_c",
                "hot_days_30d","soil_moist_root","precip_fc_16d_mm","stress_score"]
        cols = [c for c in cols if c in fl_df.columns]
        A(_df_to_html(fl_df[cols].sort_values("stress_score", ascending=False),
                      score_col="stress_score"))

    # -------- Imagens de satélite antes/depois --------
    if data.get("imagery"):
        A("<h2>5. Satélite — Antes vs Depois (NDVI 8-day + True Color diária)</h2>")
        A("<p>Imagens reais via NASA Worldview / MODIS Terra. "
          "<b>NDVI</b>: verde = vegetação saudável, marrom/amarelo = solo nu/estressado (atualiza a cada 8 dias). "
          "<b>True Color</b>: cor real visível (atualiza ~diariamente).</p>")
        for region_name, layers in data["imagery"].items():
            A(f"<h3>{_e(region_name)}</h3>")
            # NDVI
            ndvi = layers.get("ndvi") or {}
            ndvi_now_uri    = satellite_imagery.b64_data_uri(ndvi.get("now_path"))
            ndvi_before_uri = satellite_imagery.b64_data_uri(ndvi.get("before_path"))
            if ndvi_now_uri and ndvi_before_uri:
                A(f"<p class='small'><b>NDVI MODIS 8-day</b> · lat {ndvi.get('lat')}, lon {ndvi.get('lon')}</p>")
                A("<div class='satgrid'>")
                A(f"<figure><img src='{ndvi_before_uri}' alt='NDVI antes'/>"
                  f"<figcaption>ANTES (NDVI) — {_e(ndvi.get('date_before'))}</figcaption></figure>")
                A(f"<figure><img src='{ndvi_now_uri}' alt='NDVI depois'/>"
                  f"<figcaption>DEPOIS (NDVI) — {_e(ndvi.get('date_now'))}</figcaption></figure>")
                A("</div>")
            # True Color
            tc = layers.get("truecolor") or {}
            tc_now_uri    = satellite_imagery.b64_data_uri(tc.get("now_path"))
            tc_before_uri = satellite_imagery.b64_data_uri(tc.get("before_path"))
            if tc_now_uri and tc_before_uri:
                A(f"<p class='small'><b>True Color diária</b></p>")
                A("<div class='satgrid'>")
                A(f"<figure><img src='{tc_before_uri}' alt='TC antes'/>"
                  f"<figcaption>ANTES (TC) — {_e(tc.get('date_before'))}</figcaption></figure>")
                A(f"<figure><img src='{tc_now_uri}' alt='TC depois'/>"
                  f"<figcaption>DEPOIS (TC) — {_e(tc.get('date_now'))}</figcaption></figure>")
                A("</div>")

    # -------- Deep dive: USA & Índia (clima) --------
    A("<h2>6. Deep Dive — EUA e Índia (driver climático)</h2>")
    A("<p>Estes dois países concentram o sinal real de seca para o trigo agora.</p>")
    for c in ("USA", "India"):
        dd = data.get("deep_dive", {}).get(c)
        if dd:
            A(_render_country_deep(dd))

    # -------- Deep dive: Rússia & Ucrânia (guerra) --------
    A("<h2>7. Deep Dive — Rússia e Ucrânia (driver geopolítico, NÃO climático)</h2>")
    A("<p class='callout-text'><b>Atenção analítica:</b> nestes países o motor de preço é a guerra "
      "(área plantada estrutural na Ucrânia; logística e export tax na Rússia). "
      "O clima é secundário e seu peso no agregado climático global foi descontado.</p>")
    for c in ("Russia", "Ukraine"):
        dd = data.get("deep_dive", {}).get(c)
        if dd:
            A(_render_country_deep(dd))

    # -------- Satélite proxy --------
    A("<h2>8. Proxy de Vigor da Lavoura (NASA POWER, 60 dias)</h2>")
    sat = data["satellite_df"]
    if isinstance(sat, pd.DataFrame) and not sat.empty:
        cols = ["region","country","gdd_accumulated","soil_moist_root",
                "precip_total_mm","radiation_avg","vigor_proxy"]
        cols = [c for c in cols if c in sat.columns]
        d = sat[cols].dropna(subset=["vigor_proxy"]).sort_values("vigor_proxy").head(15)
        A("<p>Vigor proxy combina umidade root-zone, radiação e precipitação. "
          "Valores < 35 = lavoura em situação ruim.</p>")
        A(_df_to_html(d, score_col="vigor_proxy", scale_inverse=True))

    # -------- Geopolítica --------
    A("<h2>9. Risco Geopolítico e Comercial — visão agregada</h2>")
    geo = data["geopolitics"]
    color = _color_score(geo["index"]["score"])
    A(f"<div class='stat'>Índice composto: "
      f"<span class='pill' style='background:{color}'>{geo['index']['score']}/100</span></div>")
    A("<details><summary>Decomposição por categoria</summary><ul>")
    for k, val in geo["index"]["breakdown"].items():
        A(f"<li>{_e(k)}: {val}</li>")
    A("</ul></details>")
    A("<h3>7.1 Manchetes (72h)</h3>")
    for cat in geo["signals"]:
        if not cat["samples"]: continue
        A(f"<details><summary><b>{_e(cat['category'])}</b> — {cat['n_articles']} artigos, tom médio {cat.get('avg_tone')}</summary>")
        for s in cat["samples"][:5]:
            title = s.get("title","")[:200]
            url = s.get("url","")
            src = s.get("source","")
            A(f"<div class='news-item'>· <a href='{_e(url)}' target='_blank'>{_e(title)}</a> <span class='small'>({_e(src)})</span></div>")
        A("</details>")

    # -------- Oferta --------
    A("<h2>10. Balanço Global de Oferta e Demanda</h2>")
    sup = data["supply"]; base = sup["baseline"]; t = sup["tightness"]
    A(f"<p class='small'>Baseline: {_e(base['as_of'])}</p>")
    A(f"<div class='stat'>Produção <span class='v'>{base['world_prod']:.1f} Mt</span></div>")
    A(f"<div class='stat'>Consumo <span class='v'>{base['world_use']:.1f} Mt</span></div>")
    A(f"<div class='stat'>Estoques finais <span class='v'>{base['world_stocks_ending']:.1f} Mt</span></div>")
    A(f"<div class='stat'>Stocks/use <span class='v'>{t['stocks_use_pct']:.1f}%</span></div>")
    A(f"<div class='stat'>Stocks/use ex-China <span class='v'>{t['stocks_use_excl_china_pct']:.1f}%</span> ({t['verdict']})</div>")

    if sup.get("yield_trends"):
        A("<h3>8.1 Produtividade de cereais — CAGR 15 anos (World Bank)</h3>")
        A("<table><tr><th>País</th><th>Período</th><th class='num'>Yield inicial</th>"
          "<th class='num'>Yield final</th><th class='num'>CAGR</th></tr>")
        for c, tt in sup["yield_trends"].items():
            color = "#27ae60" if tt["cagr_pct"] > 0 else "#c0392b"
            A(f"<tr><td>{_e(c)}</td><td>{tt['years']}–{tt['to']}</td>"
              f"<td class='num'>{tt['yield_first']:.0f}</td>"
              f"<td class='num'>{tt['yield_last']:.0f}</td>"
              f"<td class='num' style='color:{color}'>{tt['cagr_pct']:+.2f}%</td></tr>")
        A("</table>")

    # -------- Cenários --------
    A("<h2>11. Cenários para os Próximos 3 Meses</h2>")
    A("<ul>")
    for line in _scenarios_lines(data):
        A(f"<li>{line}</li>")
    A("</ul>")

    # -------- Implicações risk book --------
    A("<h2>12. Implicações para o Risk Book</h2>")
    A("""<ol>
    <li><b>Reconhecer regimes:</b> postura altamente construtiva (≥+4) → compras em pullback intradiário.</li>
    <li><b>Gatilhos de exit:</b> spreads KC-CBOT acima de 100 ¢/bu sinalizam squeeze de proteína.</li>
    <li><b>Calibrar vol esperada</b> do dia (ATR-implícita) com base em vol 30d realizada de CBOT.</li>
    <li><b>Janelas de notícia:</b> WASDE (dia 10 do mês) e crop progress USDA (segundas) abrem vol.</li>
    <li><b>Flatten EOD invariante:</b> sem overnight, independente do call macro.</li>
    </ol>""")

    A("<div class='footer'>"
      "Relatório gerado automaticamente. Valida ao final do dia.</div>")
    A("</div></body></html>")
    return "\n".join(parts)


def _render_country_deep(dd: dict) -> str:
    """Renderiza um bloco HTML para o deep dive de um país."""
    country = dd.get("country", "?")
    pol_risk = dd.get("political_risk", 0)
    ctx = dd.get("context", {}) or {}
    clim = dd.get("climate_summary", {}) or {}
    nar = dd.get("narrative", []) or []
    news = dd.get("news_buckets", []) or []
    yt = dd.get("yield_trend") or {}

    parts = []
    P = parts.append
    pol_color = "#c0392b" if pol_risk >= 70 else ("#e67e22" if pol_risk >= 40 else
                ("#f1c40f" if pol_risk >= 20 else "#27ae60"))
    P(f"<div class='panel'>")
    P(f"<h3 style='margin-top:0'>{_e(country)} "
      f"<span class='pill' style='background:{pol_color};margin-left:8px'>risco político {pol_risk}/100</span></h3>")

    # Stats line
    stats = []
    if ctx.get("production_share_pct") is not None:
        stats.append(f"prod. mundial <span class='v'>{ctx['production_share_pct']}%</span>")
    if ctx.get("export_share_pct") is not None:
        stats.append(f"export mundial <span class='v'>{ctx['export_share_pct']}%</span>")
    if clim.get("stress_weighted") is not None:
        c = _color_score(clim["stress_weighted"])
        stats.append(f"clima stress <span class='pill' style='background:{c}'>{clim['stress_weighted']:.0f}/100</span>")
    if clim.get("precip_fc_16d_avg") is not None:
        stats.append(f"forecast 16d <span class='v'>{clim['precip_fc_16d_avg']:.0f} mm</span>")
    if clim.get("soil_moist_root_avg") is not None:
        stats.append(f"soil moist root <span class='v'>{clim['soil_moist_root_avg']:.2f}</span>")
    if ctx.get("area_planted_change_since_2022") is not None:
        v = ctx['area_planted_change_since_2022']
        stats.append(f"área plantada vs 2022 <span class='v' style='color:#c0392b'>{v:+}%</span>")
    if yt.get("cagr_pct") is not None:
        col = "#27ae60" if yt["cagr_pct"] > 0 else "#c0392b"
        stats.append(f"CAGR yield 15a <span class='v' style='color:{col}'>{yt['cagr_pct']:+.2f}%</span>")
    if stats:
        P("<div>" + " · ".join(f"<span class='stat'>{s}</span>" for s in stats) + "</div>")

    # Narrative
    if nar:
        P("<h4 style='margin:14px 0 6px'>Leitura</h4><ul style='margin-top:0'>")
        for line in nar:
            P(f"<li>{_e(line)}</li>")
        P("</ul>")

    # Context notes
    if ctx.get("context_notes"):
        P("<details><summary>Notas de contexto</summary><ul>")
        for n in ctx["context_notes"]:
            P(f"<li>{_e(n)}</li>")
        P("</ul></details>")

    # Tabela de regiões (para deep dive climático)
    regions = clim.get("regions") or []
    if regions:
        rdf = pd.DataFrame(regions)
        if not rdf.empty:
            P("<details open><summary>Regiões monitoradas neste país</summary>")
            P(_df_to_html(rdf, score_col="stress_score"))
            P("</details>")

    # News buckets
    if news:
        P("<h4 style='margin:14px 0 6px'>Notícias relevantes (96h)</h4>")
        for b in news:
            n_arts = b.get("n_articles") or 0
            P(f"<details><summary><b>{_e(b['label'])}</b> — {n_arts} artigos</summary>")
            if b.get("samples"):
                for s in b["samples"]:
                    title = s.get("title", "")
                    url = s.get("url", "")
                    src = s.get("source", "")
                    P(f"<div class='news-item'>· <a href='{_e(url)}' target='_blank'>{_e(title)}</a> "
                      f"<span class='small'>({_e(src)})</span></div>")
            else:
                P("<p class='small'>(sem amostras retornadas pelo GDELT)</p>")
            P("</details>")

    P("</div>")
    return "".join(parts)


def _filter_phase(wx_df, phase: str):
    if not isinstance(wx_df, pd.DataFrame) or wx_df.empty or "phase" not in wx_df:
        return wx_df
    return wx_df[wx_df["phase"] == phase].copy()


def _df_to_html(df: pd.DataFrame, score_col: str | None = None,
                scale_inverse: bool = False) -> str:
    if df is None or df.empty:
        return "<p><i>(sem dados)</i></p>"
    parts = ["<table><tr>"]
    for c in df.columns:
        parts.append(f"<th>{_e(c)}</th>")
    parts.append("</tr>")
    for _, row in df.iterrows():
        parts.append("<tr>")
        for c in df.columns:
            val = row[c]
            cls = ""
            style = ""
            if isinstance(val, float):
                if val != val:
                    txt = "n/d"
                else:
                    txt = f"{val:.2f}"
                cls = " class='num'"
            elif isinstance(val, (int,)):
                txt = str(val); cls = " class='num'"
            else:
                txt = _e(val)
            if c == score_col and isinstance(val, (int, float)) and val == val:
                color = _color_score(100 - val if scale_inverse else val)
                style = f" style='background:{color};color:#fff;font-weight:600'"
            parts.append(f"<td{cls}{style}>{txt}</td>")
        parts.append("</tr>")
    parts.append("</table>")
    return "".join(parts)


def _scenarios_lines(data: dict) -> list[str]:
    wx = data.get("weather_global") or 0
    geo = (data["geopolitics"]["index"] or {}).get("score", 0)
    px = data["prices"].get("CBOT_W") or {}
    lines = []
    lines.append(f"<b>Base (50%):</b> clima dentro do padrão, sem ruptura geopolítica nova; "
                 f"preço oscila em banda. CBOT mantém pct_band={_fmt(px.get('pct_of_range'),'.0f')}.")
    if wx > 40 or geo > 35:
        lines.append("<b>Alta (30%):</b> agravamento de estresse em 2+ regiões top-5 ou restrição "
                     "de exportação ⇒ rali de 8–15% em 30d, prêmio HRW-SRW abre.")
    else:
        lines.append("<b>Alta (20%):</b> choque idiossincrático (porto, ferrovia, geada tardia) ⇒ rali curto de 5–8%.")
    lines.append("<b>Baixa (25%):</b> chuvas pesadas em Black Sea + India safra de inverno positiva "
                 "+ sem ruptura ⇒ correção de 5–10%; CBOT testa piso 52w.")
    lines.append("<b>Cauda esquerda (5%):</b> escalada militar afeta o corredor de grãos diretamente "
                 "⇒ choque de 15–30% em poucas sessões.")
    return lines


# ============================================================================
# Serialização
# ============================================================================
def _json_default(o):
    if isinstance(o, pd.DataFrame):
        return o.to_dict(orient="records")
    if isinstance(o, pd.Series):
        return o.to_list()
    if isinstance(o, (pd.Timestamp, dt.datetime, dt.date)):
        return o.isoformat()
    if hasattr(o, "item"):
        try: return o.item()
        except Exception: pass
    return str(o)


def save(data: dict, html_path: Path | None = None,
         json_path: Path | None = None) -> tuple[Path, Path]:
    stamp = dt.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    html_path = html_path or (REPORT_DIR / f"wheat_report_{stamp}.html")
    json_path = json_path or (REPORT_DIR / f"wheat_report_{stamp}.json")
    html = render_html(data)
    html_path.write_text(html, encoding="utf-8")

    # Não serializa prices_raw (DataFrames grandes) nem imagery (paths locais)
    light = {k: v for k, v in data.items() if k not in ("prices_raw",)}
    light["verdict"] = verdict(data)
    json_path.write_text(json.dumps(light, default=_json_default, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    return html_path, json_path
