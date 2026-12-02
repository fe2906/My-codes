"""
Integração Bloomberg para preços de trigo (fonte primária quando disponível).

Tickers Bloomberg sugeridos:
  - W A Comdty   — CBOT SRW front-month active
  - KW A Comdty  — KC HRW front-month active
  - MW A Comdty  — MGEX HRS front-month active (se ainda houver liquidez)
  - CA A Comdty  — Euronext Milling Wheat (Matif) front-month active
  - SM1 Comdty   — também usado para Matif

Premissa: subscriptions abertas são mantidas pela vida do processo (uma por
ticker) e o valor atual vem do bus interno. Aqui fornecemos:
  (a) Caminho HistoricalDataRequest para a curva diária (1 chamada/ticker, ~2y)
  (b) Esqueleto para integrar com o bus interno via callback

Para usar, instalar:
    pip install blpapi
Configurar BLPAPI_DIR conforme o ambiente.
"""
from __future__ import annotations
import datetime as dt
from typing import Optional
import pandas as pd


# Tickers principais + alternativas (ordem de preferência).
# Em alguns perfis Bloomberg "KW A Comdty" devolve escala inesperada — fallback "KEA Comdty" / "KW1 Comdty".
# Corrigido em 13/11/2026 (conferido com BDP NAME/EXCH_CODE). Os candidatos antigos eram outros ativos:
#   'KEA Comdty' = futuro de título coreano de 3 anos; 'KW A Comdty' = ação Kennedy-Wilson;
#   'MWE A'/'MW A Comdty' = ações; 'CA A Comdty' = ETF de muni bonds; 'BL2 Comdty' = contrato da MCX (Índia, INR).
#   O "Matif" de 195,45 dos relatórios antigos era o BL2 indiano.
# Este módulo é do relatório antigo; o v2 lê os preços de dados_hist/precos_diarios.csv (refresh_historico.py).
BBG_TICKERS = {
    "CBOT_W":  {"alts": ["W A Comdty", "W 1 Comdty"], "field": "PX_LAST", "unit": "cents/bu",
                "sane_range": (200, 1500)},
    "KC_HRW":  {"alts": ["KW1 Comdty"],               "field": "PX_LAST", "unit": "cents/bu",
                "sane_range": (200, 1500)},
    # MGEX/MIAX HRS: 'MWE1 Comdty' vem em US$/bu (6,27), fora da faixa em ¢/bu -> fica de fora até converter
    "MGEX_HRS":{"alts": [],                           "field": "PX_LAST", "unit": "cents/bu",
                "sane_range": (200, 1500)},
    "MATIF":   {"alts": ["CA1 Comdty"],               "field": "PX_LAST", "unit": "EUR/t",
                "sane_range": (100, 600)},
}


def available() -> bool:
    try:
        import blpapi  # noqa: F401
        return True
    except Exception:
        return False


def fetch_history(period_days: int = 730) -> dict[str, pd.DataFrame]:
    """Busca histórico via HistoricalDataRequest. Retorna {key: DataFrame[Close]}."""
    out: dict[str, pd.DataFrame] = {}
    if not available():
        return out

    import blpapi
    session = blpapi.Session()
    if not session.start():
        print("[bloomberg] não consegui iniciar sessão")
        return out
    if not session.openService("//blp/refdata"):
        print("[bloomberg] não consegui abrir //blp/refdata")
        return out
    refdata = session.getService("//blp/refdata")

    end = dt.date.today()
    start = end - dt.timedelta(days=period_days)

    def _request_one(ticker: str, field: str) -> list[dict]:
        req = refdata.createRequest("HistoricalDataRequest")
        req.append("securities", ticker)
        req.append("fields", field)
        req.set("periodicityAdjustment", "ACTUAL")
        req.set("periodicitySelection",  "DAILY")
        req.set("startDate", start.strftime("%Y%m%d"))
        req.set("endDate",   end.strftime("%Y%m%d"))
        req.set("nonTradingDayFillOption", "ACTIVE_DAYS_ONLY")
        session.sendRequest(req)
        recs = []
        done = False
        while not done:
            ev = session.nextEvent(5000)
            for msg in ev:
                if msg.hasElement("securityData"):
                    sd = msg.getElement("securityData")
                    if sd.hasElement("securityError"):
                        return []
                    fd = sd.getElement("fieldData")
                    for i in range(fd.numValues()):
                        row = fd.getValueAsElement(i)
                        d = row.getElementAsDatetime("date")
                        if hasattr(d, "date") and callable(d.date):
                            d = d.date()
                        try:
                            v = row.getElementAsFloat(field)
                        except Exception:
                            continue
                        recs.append({"date": d, "Close": v})
            if ev.eventType() == blpapi.Event.RESPONSE:
                done = True
        return recs

    for key, meta in BBG_TICKERS.items():
        lo, hi = meta.get("sane_range", (None, None))
        chosen = None
        for ticker in meta["alts"]:
            records = _request_one(ticker, meta["field"])
            if not records:
                continue
            df = pd.DataFrame(records)
            df.index = pd.to_datetime(df["date"])
            df = df[["Close"]]
            last = float(df["Close"].dropna().iloc[-1])
            if lo is not None and hi is not None and not (lo <= last <= hi):
                print(f"[bloomberg] {key} via '{ticker}' devolveu {last:.2f} fora do range — tentando próximo")
                continue
            chosen = (ticker, df, last)
            break
        if chosen:
            ticker, df, last = chosen
            out[key] = df
            print(f"[bloomberg] {key} ({ticker}): {len(df)} dias, último {last:.2f}")
        else:
            print(f"[bloomberg] {key}: nenhum ticker alternativo entregou dado válido")

    session.stop()
    return out


def fetch_live_from_bus(reader_callable=None) -> dict[str, float]:
    """Stub para o bus interno.
    O usuário deve injetar um callable que devolva o último valor para um BBG ticker
    a partir do bus de subscriptions abertas.
        reader_callable("W A Comdty") -> float | None
    """
    if reader_callable is None:
        return {}
    out = {}
    for key, meta in BBG_TICKERS.items():
        try:
            v = reader_callable(meta["bbg"])
            if v is not None:
                out[key] = float(v)
        except Exception:
            pass
    return out
