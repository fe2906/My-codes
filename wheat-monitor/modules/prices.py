"""
Preços de futuros de trigo.
Fonte primária: yfinance (Chicago/KC/MGEX/Matif). Calcula retornos, volatilidade
realizada, momentum, spreads inter-mercados e converte cents/bu para USD/t.
"""
from __future__ import annotations
import datetime as dt
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
import numpy as np

from config import FUTURES, USD_CENTS_PER_BU_TO_USD_PER_TON


def _try_yfinance(symbol: str, period: str = "1y") -> pd.DataFrame | None:
    try:
        import yfinance as yf
    except ImportError:
        print("[prices] yfinance não instalado — rode: pip install yfinance")
        return None
    try:
        df = yf.download(symbol, period=period, progress=False, auto_adjust=False)
        if df is None or df.empty:
            return None
        # yfinance pode devolver MultiIndex de colunas dependendo da versão
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        return df
    except Exception as e:
        print(f"[prices] erro yfinance {symbol}: {e}")
        return None


def fetch_all(period: str = "2y", use_bloomberg: bool = False) -> dict[str, pd.DataFrame]:
    # Caminho Bloomberg: sobrescreve yfinance por ticker, com sanity check
    bbg_data: dict[str, pd.DataFrame] = {}
    if use_bloomberg:
        from modules import bloomberg
        if bloomberg.available():
            print("[prices] tentando Bloomberg como fonte primária")
            bbg_data = bloomberg.fetch_history(period_days=2 * 365) or {}
        else:
            print("[prices] blpapi não instalado, usando yfinance")

    out = {}
    # Para cada ticker, prefere Bloomberg se passou sanity check; senão yfinance.
    for key, meta in FUTURES.items():
        df_bbg = bbg_data.get(key)
        lo, hi = meta.get("sane_range", (None, None))
        if df_bbg is not None and not df_bbg.empty and "Close" in df_bbg:
            last_bbg = float(df_bbg["Close"].dropna().iloc[-1])
            if (lo is None or hi is None) or (lo <= last_bbg <= hi):
                out[key] = df_bbg
                print(f"[prices] {key}: Bloomberg ({last_bbg:.2f})")
                continue
            else:
                print(f"[prices] {key}: Bloomberg devolveu {last_bbg:.2f} fora do range [{lo},{hi}] — caindo para yfinance")

        # Fallback yfinance (alguns contratos são Bloomberg-only — meta['yahoo'] = None)
        if not meta.get("yahoo"):
            print(f"[prices] {key}: sem dados de Bloomberg e sem cobertura Yahoo")
            continue
        df_yf = _try_yfinance(meta["yahoo"], period=period)
        if df_yf is None or df_yf.empty:
            print(f"[prices] sem dados para {key}")
            continue
        if lo is not None and hi is not None and "Close" in df_yf:
            last_yf = float(df_yf["Close"].dropna().iloc[-1])
            if not (lo <= last_yf <= hi):
                print(f"[prices] {key}: yfinance também fora do range ({last_yf:.2f}) — pulando")
                continue
        out[key] = df_yf
        if not use_bloomberg:
            continue
        print(f"[prices] {key}: yfinance fallback ({float(df_yf['Close'].dropna().iloc[-1]):.2f})")
    return out


def _safe_last(s: pd.Series) -> float | None:
    try:
        v = float(s.dropna().iloc[-1])
        return v
    except Exception:
        return None


def realized_vol(close: pd.Series, window: int = 30) -> float | None:
    r = np.log(close / close.shift(1)).dropna()
    if len(r) < window:
        return None
    return float(r.tail(window).std() * np.sqrt(252) * 100)


def momentum(close: pd.Series, lookback: int) -> float | None:
    c = close.dropna()
    if len(c) <= lookback:
        return None
    return float((c.iloc[-1] / c.iloc[-lookback - 1] - 1) * 100)


def summarize(prices: dict[str, pd.DataFrame]) -> dict:
    """Resumo executivo de preços e regimes de risco."""
    summary = {}
    for key, df in prices.items():
        if df is None or df.empty or "Close" not in df:
            continue
        close = df["Close"].astype(float)
        last  = _safe_last(close)
        meta  = FUTURES[key]
        usd_t = USD_CENTS_PER_BU_TO_USD_PER_TON(last) if (last and meta["unit"] == "cents/bu") else None

        # 52-week range
        hi_52 = float(close.tail(252).max()) if len(close) >= 20 else None
        lo_52 = float(close.tail(252).min()) if len(close) >= 20 else None
        pct_range = ((last - lo_52) / (hi_52 - lo_52) * 100) if (last and hi_52 and lo_52 and hi_52 != lo_52) else None

        summary[key] = {
            "desc":          meta["desc"],
            "unit":          meta["unit"],
            "last":          last,
            "usd_per_ton":   usd_t,
            "ret_1d_pct":    momentum(close, 1),
            "ret_5d_pct":    momentum(close, 5),
            "ret_20d_pct":   momentum(close, 20),
            "ret_60d_pct":   momentum(close, 60),
            "ret_252d_pct":  momentum(close, 252),
            "vol_30d_ann":   realized_vol(close, 30),
            "vol_90d_ann":   realized_vol(close, 90),
            "high_52w":      hi_52,
            "low_52w":       lo_52,
            "pct_of_range":  pct_range,
            "n_obs":         int(close.dropna().shape[0]),
            "as_of":         close.dropna().index[-1].strftime("%Y-%m-%d") if not close.dropna().empty else None,
        }

    # Spread Chicago vs Kansas (HRW prêmio sobre SRW é leitura clássica de aperto em alta-proteína)
    if "CBOT_W" in summary and "KC_HRW" in summary:
        c = summary["CBOT_W"]["last"]
        k = summary["KC_HRW"]["last"]
        if c and k:
            summary["_spread_KC_minus_CBOT_cents"] = round(k - c, 2)

    # Spread Chicago vs Minneapolis (HRS — força/proteína)
    if "CBOT_W" in summary and "MGEX_HRS" in summary:
        c = summary["CBOT_W"]["last"]
        m = summary["MGEX_HRS"]["last"]
        if c and m:
            summary["_spread_MGEX_minus_CBOT_cents"] = round(m - c, 2)

    return summary


def price_regime(summary: dict) -> str:
    """Classifica o regime de preço do CBOT em uma linha."""
    s = summary.get("CBOT_W")
    if not s or s.get("last") is None:
        return "indeterminado"
    pct = s.get("pct_of_range")
    vol = s.get("vol_30d_ann")
    ret60 = s.get("ret_60d_pct") or 0
    parts = []
    if pct is not None:
        if pct > 80:   parts.append("topo da banda 52w")
        elif pct < 20: parts.append("fundo da banda 52w")
        else:          parts.append(f"~{pct:.0f}% da banda 52w")
    if ret60 > 10:     parts.append("momentum altista 60d")
    elif ret60 < -10:  parts.append("momentum baixista 60d")
    if vol and vol > 35:  parts.append(f"vol elevada ({vol:.0f}% aa)")
    elif vol and vol < 18: parts.append(f"vol baixa ({vol:.0f}% aa)")
    return "; ".join(parts) or "regime neutro"
