"""Fonte de preços pública: Yahoo Finance, via biblioteca `yfinance` (instalação opcional).

Mapeamento de códigos:
  - B3: PETR4 -> PETR4.SA (sufixo configurável);
  - exterior: "AAPL US" -> AAPL, "RIO LN" -> RIO.L (tabela `precos.yahoo.sufixos_pais`).
Com `ajustar_proventos: true` usa o preço ajustado por dividendos e desdobramentos (auto_adjust).
Os dados do Yahoo são gratuitos, sem garantia de qualidade; confira os termos de uso antes de redistribuir.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

import pandas as pd

from ..config import YahooCfg
from ..util import eh_ticker_b3, eh_ticker_exterior
from .base import FontePrecos, vazio

log = logging.getLogger(__name__)


def simbolo_yahoo(ticker: str, cfg: YahooCfg) -> str | None:
    t = ticker.strip().upper()
    if eh_ticker_b3(t):
        return t + cfg.sufixo_b3
    if eh_ticker_exterior(t):
        simbolo, pais = t.split()
        if pais in cfg.sufixos_pais:
            return simbolo.replace("/", "-") + cfg.sufixos_pais[pais]
    return None


class FonteYahoo(FontePrecos):
    nome = "yahoo"

    def __init__(self, cfg: YahooCfg):
        self.cfg = cfg

    def baixar(self, tickers: list[str], inicio: date, fim: date) -> pd.DataFrame:
        try:
            import yfinance as yf
        except ImportError as e:  # pragma: no cover - depende do ambiente
            raise RuntimeError("fonte 'yahoo' exige o pacote yfinance: pip install yfinance") from e

        mapa = {}
        for t in tickers:
            s = simbolo_yahoo(t, self.cfg)
            if s:
                mapa[s] = t
            else:
                log.warning("sem símbolo Yahoo para %s (fica sem preço)", t)
        simbolos = sorted(mapa)
        frames = []
        for i in range(0, len(simbolos), self.cfg.lote):
            lote = simbolos[i:i + self.cfg.lote]
            bruto = yf.download(lote, start=inicio.isoformat(), end=(fim + timedelta(days=1)).isoformat(),
                                auto_adjust=self.cfg.ajustar_proventos, progress=False, threads=True,
                                group_by="column")
            if bruto is None or bruto.empty:
                continue
            fech = bruto["Close"]
            if isinstance(fech, pd.Series):          # um único símbolo
                fech = fech.to_frame(lote[0])
            longo = fech.reset_index().melt(id_vars=fech.index.name or "Date", var_name="simbolo", value_name="preco")
            longo = longo.rename(columns={fech.index.name or "Date": "data"}).dropna(subset=["preco"])
            longo["ticker"] = longo["simbolo"].map(mapa)
            frames.append(longo[["ticker", "data", "preco"]])
        if not frames:
            return vazio()
        out = pd.concat(frames, ignore_index=True)
        out["data"] = pd.to_datetime(out["data"]).dt.tz_localize(None).dt.normalize()
        sem = sorted(set(tickers) - set(out["ticker"]))
        if sem:
            log.warning("Yahoo não devolveu preço para %d ticker(s): %s", len(sem), ", ".join(sem[:20]))
        return out[out["preco"] > 0].reset_index(drop=True)
