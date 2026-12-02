"""
Gráficos matplotlib serializados como PNG base64 — embed direto no HTML.
"""
from __future__ import annotations
import base64
import io
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import numpy as np
import pandas as pd


def _png_b64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, bbox_inches="tight", facecolor="white")
    buf.seek(0)
    import matplotlib.pyplot as plt
    plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def price_chart(prices: dict) -> str | None:
    """Série de fechamento CBOT e KC últimas 252 sessões + média móvel 20/60."""
    import matplotlib.pyplot as plt
    series_to_plot = []
    for key in ("CBOT_W", "KC_HRW"):
        df = prices.get(key)
        if isinstance(df, pd.DataFrame) and not df.empty and "Close" in df:
            series_to_plot.append((key, df["Close"].astype(float).dropna().tail(252)))
    if not series_to_plot:
        return None

    fig, ax = plt.subplots(figsize=(9, 4))
    for key, s in series_to_plot:
        ax.plot(s.index, s.values, label=key, linewidth=1.6)
        ma20 = s.rolling(20).mean()
        ma60 = s.rolling(60).mean()
        ax.plot(ma20.index, ma20.values, linestyle=":", alpha=0.6,
                label=f"{key} MA20")
        ax.plot(ma60.index, ma60.values, linestyle="--", alpha=0.5,
                label=f"{key} MA60")
    ax.set_title("Fechamentos diários — últimos 12 meses", fontsize=12)
    ax.set_ylabel("¢/bushel")
    ax.legend(loc="upper left", fontsize=9, ncols=2)
    ax.grid(alpha=0.25)
    return _png_b64(fig)


def stress_bar(wx_df: pd.DataFrame) -> str | None:
    import matplotlib.pyplot as plt
    if wx_df is None or wx_df.empty or "stress_score" not in wx_df:
        return None
    d = wx_df.dropna(subset=["stress_score"]).copy()
    if d.empty:
        return None
    d = d.sort_values("stress_score", ascending=True).tail(20)
    colors = ["#c0392b" if v >= 60 else ("#e67e22" if v >= 40 else
              ("#f1c40f" if v >= 25 else "#27ae60")) for v in d["stress_score"]]
    fig, ax = plt.subplots(figsize=(8, max(3, 0.32 * len(d))))
    labels = [f"{r}  ({c})" for r, c in zip(d["region"], d["country"])]
    ax.barh(labels, d["stress_score"], color=colors, edgecolor="black", linewidth=0.4)
    ax.axvline(60, color="red", linestyle="--", alpha=0.6, label="crítico")
    ax.axvline(40, color="orange", linestyle="--", alpha=0.5, label="elevado")
    ax.set_xlim(0, 100)
    ax.set_title("Stress score por região (0=ok, 100=crítico)", fontsize=12)
    ax.set_xlabel("Score")
    ax.legend(loc="lower right", fontsize=8)
    ax.grid(axis="x", alpha=0.25)
    return _png_b64(fig)


def soil_moisture_chart(wx_df: pd.DataFrame) -> str | None:
    import matplotlib.pyplot as plt
    if wx_df is None or wx_df.empty or "soil_moist_root" not in wx_df:
        return None
    d = wx_df.dropna(subset=["soil_moist_root"]).copy()
    if d.empty:
        return None
    d = d.sort_values("soil_moist_root", ascending=True).head(20)
    fig, ax = plt.subplots(figsize=(8, max(3, 0.32 * len(d))))
    labels = [f"{r}  ({c})" for r, c in zip(d["region"], d["country"])]
    ax.barh(labels, d["soil_moist_root"], color="#2c7fb8", edgecolor="black", linewidth=0.4)
    ax.axvline(0.20, color="red", linestyle="--", alpha=0.6, label="crítico (0.20)")
    ax.axvline(0.30, color="orange", linestyle="--", alpha=0.5, label="baixo (0.30)")
    ax.set_xlim(0, 0.7)
    ax.set_title("Soil moisture root-zone (m³/m³) — 20 piores", fontsize=12)
    ax.set_xlabel("Umidade volumétrica")
    ax.legend(loc="lower right", fontsize=8)
    ax.grid(axis="x", alpha=0.25)
    return _png_b64(fig)


def precip_forecast_chart(wx_df: pd.DataFrame) -> str | None:
    """Comparativo precip observada 30d vs forecast 16d por região."""
    import matplotlib.pyplot as plt
    if wx_df is None or wx_df.empty:
        return None
    d = wx_df.dropna(subset=["precip_30d_mm", "precip_fc_16d_mm"]).copy()
    if d.empty:
        return None
    d = d.sort_values("precip_30d_mm").head(15)
    x = np.arange(len(d))
    fig, ax = plt.subplots(figsize=(9, max(3.5, 0.4 * len(d))))
    ax.barh(x - 0.2, d["precip_30d_mm"], 0.4, color="#7f8c8d", label="últimos 30d")
    ax.barh(x + 0.2, d["precip_fc_16d_mm"], 0.4, color="#2980b9", label="próximos 16d (forecast)")
    ax.set_yticks(x)
    ax.set_yticklabels([f"{r} ({c})" for r, c in zip(d["region"], d["country"])])
    ax.set_xlabel("mm")
    ax.set_title("Precipitação 30d vs forecast 16d — 15 regiões mais secas", fontsize=12)
    ax.legend()
    ax.grid(axis="x", alpha=0.25)
    return _png_b64(fig)
