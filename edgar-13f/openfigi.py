"""Cliente OpenFIGI para resolver CUSIP → ticker e código Bloomberg.

API gratuita, sem chave: https://www.openfigi.com/api
- Rate limit sem chave: 25 jobs/min, 100 IDs/job
- Com chave (registro grátis): 250 jobs/min, 100 IDs/job
"""
from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass

import requests

OPENFIGI_URL = "https://api.openfigi.com/v3/mapping"


@dataclass
class FigiHit:
    cusip: str
    ticker: str | None
    bbg_ticker: str | None       # ex: "AAPL US Equity"
    composite_figi: str | None   # ex: "BBG000B9XRY4"
    security_name: str | None
    exch_code: str | None
    security_type: str | None


def _build_bbg_ticker(ticker: str | None, exch_code: str | None,
                      security_type: str | None) -> str | None:
    """Constrói o ticker estilo terminal Bloomberg: 'TICKER COUNTRY SECURITY_TYPE'.

    Heurística simples baseada nos campos do OpenFIGI:
    - exchCode 'US', 'UN', 'UW', 'UQ', etc. → "US"
    - securityType 'Common Stock' → 'Equity'
    """
    if not ticker:
        return None
    exch = (exch_code or "").upper()
    # Mapeamento simplificado: a maioria das US listings começam com U
    if exch.startswith("U") or exch in ("UN", "UW", "UQ", "UR", "UA", "UV"):
        country = "US"
    elif exch in ("LN",):
        country = "LN"
    else:
        country = exch or "US"
    stype = (security_type or "").lower()
    if "stock" in stype or "share" in stype or "depositary" in stype:
        bbg_type = "Equity"
    elif "etf" in stype or "fund" in stype:
        bbg_type = "Equity"
    elif "bond" in stype or "note" in stype:
        bbg_type = "Corp"
    else:
        bbg_type = "Equity"
    return f"{ticker} {country} {bbg_type}"


def resolve_batch(
    cusips: list[str], api_key: str | None = None,
    timeout: int = 30,
) -> dict[str, FigiHit]:
    """Resolve um batch de CUSIPs (max 10 sem chave, max 100 com chave).
    Retorna {cusip: FigiHit}.

    Limites OpenFIGI:
    - Sem chave: 25 req/min, 10 jobs/request
    - Com chave: 250 req/min, 100 jobs/request
    """
    if not cusips:
        return {}
    max_batch = 100 if api_key else 10
    if len(cusips) > max_batch:
        raise ValueError(f"Max {max_batch} IDs por request (chave={'sim' if api_key else 'não'}).")

    payload = [{"idType": "ID_CUSIP", "idValue": c} for c in cusips]
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-OPENFIGI-APIKEY"] = api_key

    resp = requests.post(OPENFIGI_URL, headers=headers,
                          data=json.dumps(payload), timeout=timeout)
    resp.raise_for_status()
    data = resp.json()

    out: dict[str, FigiHit] = {}
    for cusip, result in zip(cusips, data):
        if "data" in result and result["data"]:
            d = result["data"][0]  # pega o primeiro hit (geralmente o composite)
            ticker = d.get("ticker")
            exch = d.get("exchCode")
            stype = d.get("securityType2") or d.get("securityType")
            out[cusip] = FigiHit(
                cusip=cusip, ticker=ticker,
                bbg_ticker=_build_bbg_ticker(ticker, exch, stype),
                composite_figi=d.get("compositeFIGI"),
                security_name=d.get("name"),
                exch_code=exch,
                security_type=stype,
            )
        else:
            # Sem hit (ou erro) — armazena como "resolved mas sem dados"
            out[cusip] = FigiHit(
                cusip=cusip, ticker=None, bbg_ticker=None,
                composite_figi=None, security_name=None,
                exch_code=None, security_type=None,
            )
    return out


def resolve_all_cusips(
    conn: sqlite3.Connection, api_key: str | None = None,
    rate_limit_jobs_per_min: int = 22,
    progress_cb=None,
) -> tuple[int, int]:
    """Resolve todos os CUSIPs do DB ainda não cacheados.

    Retorna (n_processed, n_resolved_ok).
    """
    # CUSIPs únicos em holdings que ainda não estão em instruments
    pending = conn.execute(
        """SELECT DISTINCT h.cusip FROM holdings h
           LEFT JOIN instruments i ON i.cusip = h.cusip
           WHERE i.cusip IS NULL"""
    ).fetchall()
    cusips = [r["cusip"] for r in pending]
    if not cusips:
        return 0, 0

    n_total = len(cusips)
    n_ok = 0
    batch_size = 100 if api_key else 10
    if progress_cb:
        eta_min = n_total / (batch_size * rate_limit_jobs_per_min)
        progress_cb(
            f"Resolvendo {n_total} CUSIPs via OpenFIGI "
            f"(batch={batch_size}, rate={rate_limit_jobs_per_min}/min, ETA ~{eta_min:.0f} min)..."
        )
        if not api_key:
            progress_cb(
                "  (Sem chave: limite restritivo. Pra acelerar 10x, registre uma "
                "chave grátis em https://www.openfigi.com/api e passe via --api-key.)"
            )

    min_interval = 60.0 / rate_limit_jobs_per_min
    from datetime import datetime, timezone
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    last_call = 0.0
    for i in range(0, n_total, batch_size):
        batch = cusips[i:i+batch_size]
        elapsed = time.monotonic() - last_call
        if elapsed < min_interval:
            time.sleep(min_interval - elapsed)
        last_call = time.monotonic()

        try:
            results = resolve_batch(batch, api_key=api_key)
        except requests.HTTPError as e:
            if progress_cb:
                progress_cb(f"  HTTPError ({e.response.status_code}); aguardo 30s e tento de novo")
            time.sleep(30)
            try:
                results = resolve_batch(batch, api_key=api_key)
            except Exception as e2:
                if progress_cb:
                    progress_cb(f"  ERR persistente, skip batch: {e2}")
                continue
        except Exception as e:
            if progress_cb:
                progress_cb(f"  ERR: {e}")
            continue

        rows_to_insert = []
        for cusip, hit in results.items():
            rows_to_insert.append((
                hit.cusip, hit.ticker, hit.bbg_ticker, hit.composite_figi,
                hit.security_name, hit.exch_code, hit.security_type,
                now_iso, "openfigi",
            ))
            if hit.ticker:
                n_ok += 1

        conn.executemany(
            """INSERT INTO instruments(cusip, ticker, bbg_ticker, composite_figi,
                  security_name, exch_code, security_type, resolved_at, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(cusip) DO UPDATE SET
                 ticker=excluded.ticker,
                 bbg_ticker=excluded.bbg_ticker,
                 composite_figi=excluded.composite_figi,
                 security_name=excluded.security_name,
                 exch_code=excluded.exch_code,
                 security_type=excluded.security_type,
                 resolved_at=excluded.resolved_at""",
            rows_to_insert,
        )
        conn.commit()
        if progress_cb and (i // batch_size) % 5 == 0:  # log a cada 5 batches
            done = min(i + batch_size, n_total)
            progress_cb(f"  {done}/{n_total} ({n_ok} ticker resolvido)")

    return n_total, n_ok
