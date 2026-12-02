"""Especificação de mercados (timezone, calendário) e helpers que respondem
às perguntas críticas do backtester e do risk overlay:

- Esta data é dia de pregão neste mercado?
- Qual o close (UTC) do pregão dessa data?
- Em que timestamp UTC devemos flatear N minutos antes do close?
- Qual a "session date" local de uma timestamp UTC?

A última pergunta é a mais sutil: para Nasdaq, um bar de 21:30 UTC pertence
à session do mesmo dia (16:00 EST close). Para B3 também. Mas uma `date()`
ingênua em UTC só funciona por sorte; a versão correta converte para o
timezone local antes de extrair a data.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas_market_calendars as mcal
import yaml

DEFAULT_PATH = Path(__file__).resolve().parent / "markets.yaml"


@dataclass(frozen=True)
class MarketSpec:
    code: str
    timezone: str
    calendar: str
    currency: str
    # Fee aplicado a instrumentos do mercado que não definirem o próprio.
    # Mantido como dict (mutável) por simplicidade; convenção: tratar como
    # imutável após o load.
    default_fee_model_config: dict | None = None
    # Override do horário do mcal para ajustar a janela de pregão (ex.:
    # "09:00" pra B3 futuros que abre antes do "BMF" do mcal). Strings
    # "HH:MM" no timezone local do mercado. Se None, usa mcal.
    session_open_local: str | None = None
    session_close_local: str | None = None
    # Horário local em que o sistema deve flattenar todas as posições
    # (independente do close oficial). Se setado, sobrescreve o cálculo
    # `close - minutes_before` no FlattenScheduler.
    flatten_at_local_time: str | None = None

    @property
    def tzinfo(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def load_markets(path: Path | None = None) -> dict[str, MarketSpec]:
    p = Path(path) if path else DEFAULT_PATH
    with p.open(encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    return {
        code: MarketSpec(
            code=code,
            timezone=cfg["timezone"],
            calendar=cfg["calendar"],
            currency=cfg["currency"],
            default_fee_model_config=cfg.get("default_fee_model"),
            session_open_local=cfg.get("session_open_local"),
            session_close_local=cfg.get("session_close_local"),
            flatten_at_local_time=cfg.get("flatten_at_local_time"),
        )
        for code, cfg in raw.items()
    }


@lru_cache(maxsize=1)
def default_markets() -> dict[str, MarketSpec]:
    return load_markets()


@lru_cache(maxsize=8)
def _calendar(name: str):
    return mcal.get_calendar(name)


def is_trading_day(market: MarketSpec, d: date) -> bool:
    return len(_calendar(market.calendar).schedule(start_date=d, end_date=d)) > 0


def _local_to_utc(market: MarketSpec, d: date, hhmm: str) -> datetime:
    """Converte 'HH:MM' no tz do mercado para datetime UTC."""
    h, m = (int(x) for x in hhmm.split(":"))
    local = datetime.combine(d, time(h, m), tzinfo=market.tzinfo)
    return local.astimezone(timezone.utc)


def session_window_utc(market: MarketSpec, d: date) -> tuple[datetime, datetime] | None:
    """Retorna (open_utc, close_utc) tz-aware, ou None se não houver pregão.

    Override por mercado (markets.yaml `session_open_local`/`session_close_local`)
    tem precedência sobre o calendário mcal — útil quando o calendário do
    mcal está desatualizado (ex.: B3 futuros pregão das 9:00 às 18:30, mas
    'BMF' do mcal retorna 17:00).
    """
    sched = _calendar(market.calendar).schedule(start_date=d, end_date=d)
    if len(sched) == 0:
        return None
    if market.session_open_local and market.session_close_local:
        return (_local_to_utc(market, d, market.session_open_local),
                _local_to_utc(market, d, market.session_close_local))
    row = sched.iloc[0]
    return row["market_open"].to_pydatetime(), row["market_close"].to_pydatetime()


def session_close_utc(market: MarketSpec, d: date) -> datetime | None:
    win = session_window_utc(market, d)
    return win[1] if win else None


def flatten_time_utc(
    market: MarketSpec, d: date, minutes_before_close: int
) -> datetime | None:
    """Override `flatten_at_local_time` no markets.yaml tem precedência —
    permite forçar flatten às 17:00 mesmo se o close oficial for 18:30."""
    if not is_trading_day(market, d):
        return None
    if market.flatten_at_local_time:
        return _local_to_utc(market, d, market.flatten_at_local_time)
    close = session_close_utc(market, d)
    return close - timedelta(minutes=minutes_before_close) if close else None


def session_date(market: MarketSpec, ts_utc: datetime) -> date:
    """`date()` correta para o mercado: converte tz e extrai data local."""
    if ts_utc.tzinfo is None:
        raise ValueError("ts_utc deve ser tz-aware")
    return ts_utc.astimezone(market.tzinfo).date()


def previous_trading_day(market: MarketSpec, d: date) -> date | None:
    """Último dia de pregão estritamente anterior a `d`."""
    cal = _calendar(market.calendar)
    sched = cal.schedule(start_date=d - timedelta(days=14), end_date=d - timedelta(days=1))
    if len(sched) == 0:
        return None
    return sched.index[-1].date()
