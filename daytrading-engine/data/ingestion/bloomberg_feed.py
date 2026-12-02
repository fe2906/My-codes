"""Implementação real do BloombergFeed via BLPAPI.

Princípio crítico (Camada 1):
- Subscriptions BLPAPI são abertas UMA VEZ por ticker e mantidas pela vida
  do processo. `subscribe()` é idempotente: tickers já assinados não são
  re-assinados (consumiria quota).
- Reconexão restaura as subscriptions ativas a partir do estado interno —
  não recria sob demanda.
- Estratégias e features NUNCA falam direto com `blpapi.Session`; consultam
  o `MarketDataBus`.

Imports de `blpapi` são lazy (dentro dos métodos), para que o resto do
código possa rodar em ambientes sem o terminal Bloomberg ativo.
"""
from __future__ import annotations

import threading
from datetime import date, datetime, timezone
from typing import Any

from data.ingestion.bus import MarketDataBus
from data.ingestion.feed import BloombergFeed
from data.ingestion.types import Bar, Tick, TickType, TopOfBook
from data.reference.types import IndexMember

DEFAULT_FIELDS = ["BID", "ASK", "BID_SIZE", "ASK_SIZE", "LAST_PRICE", "LAST_TRADE_SIZE"]
MKTDATA_SERVICE = "//blp/mktdata"
REFDATA_SERVICE = "//blp/refdata"

# Yellow keys padrão da Bloomberg. INDX_MWEIGHT_HIST retorna o ticker sem
# yellow key (ex.: "ABEV3 BS"); precisamos appendar a key correta para o
# ticker funcionar em subscribe/historical.
_KNOWN_YELLOW_KEYS = {
    "Equity", "Curncy", "Index", "Govt", "Corp", "Comdty", "M-Mkt", "Pfd", "Mtge",
}


def _normalize_member_ticker(raw: str) -> str:
    """Garante o yellow key. `'ABEV3 BS'` vira `'ABEV3 BS Equity'`."""
    parts = raw.strip().split()
    if not parts:
        return raw
    if parts[-1] in _KNOWN_YELLOW_KEYS:
        return raw
    return f"{raw} Equity"


class RealBloombergFeed(BloombergFeed):
    def __init__(
        self,
        bus: MarketDataBus,
        host: str = "localhost",
        port: int = 8194,
        fields: list[str] | None = None,
    ) -> None:
        self._bus = bus
        self._host = host
        self._port = port
        self._fields = list(fields) if fields else list(DEFAULT_FIELDS)
        self._session: Any = None
        self._active_tickers: set[str] = set()
        self._stop = threading.Event()
        self._event_thread: threading.Thread | None = None
        self._lock = threading.RLock()
        # Métricas observáveis pelo dashboard
        self._connection_down = False
        self._reconnect_count = 0

    def start(self) -> None:
        import blpapi  # noqa: PLC0415

        opts = blpapi.SessionOptions()
        opts.setServerHost(self._host)
        opts.setServerPort(self._port)
        self._session = blpapi.Session(opts)
        if not self._session.start():
            raise RuntimeError("BLPAPI Session.start() falhou")
        if not self._session.openService(MKTDATA_SERVICE):
            raise RuntimeError(f"Não abriu {MKTDATA_SERVICE}")
        if not self._session.openService(REFDATA_SERVICE):
            raise RuntimeError(f"Não abriu {REFDATA_SERVICE}")
        # Event thread NÃO inicia aqui. Começa em `subscribe()` (lazy) para
        # que requests síncronos (`historical_intraday_bars`,
        # `index_members_on`) possam usar `nextEvent` sem competir com o
        # event thread pelos eventos de RESPONSE da mesma Session.
        self._stop.clear()

    def stop(self) -> None:
        self._stop.set()
        if self._session is not None:
            try:
                self._session.stop()
            except Exception:
                pass
        if self._event_thread is not None:
            self._event_thread.join(timeout=5)

    def subscribe(self, tickers: list[str], fields: list[str] | None = None) -> None:
        import blpapi  # noqa: PLC0415

        if self._session is None:
            raise RuntimeError("Feed não iniciado — chame start() primeiro.")

        with self._lock:
            if fields:
                self._fields = list(fields)
            new = [t for t in tickers if t not in self._active_tickers]
            if not new:
                return  # Idempotente: subscriptions já existem.

            sub_list = blpapi.SubscriptionList()
            fields_csv = ",".join(self._fields)
            for t in new:
                sub_list.add(t, fields_csv, "", blpapi.CorrelationId(t))
            self._session.subscribe(sub_list)
            self._active_tickers.update(new)

            # Lazy start do event thread: só passa a haver consumidor de
            # eventos quando há subscriptions para drenar. Antes disso,
            # requests síncronos chamam `nextEvent` direto sem competição.
            if self._event_thread is None or not self._event_thread.is_alive():
                self._event_thread = threading.Thread(
                    target=self._run_event_loop,
                    name="bbg-events",
                    daemon=True,
                )
                self._event_thread.start()

    def active_tickers(self) -> set[str]:
        with self._lock:
            return set(self._active_tickers)

    @property
    def is_connection_down(self) -> bool:
        return self._connection_down

    @property
    def reconnect_count(self) -> int:
        return self._reconnect_count

    def _resubscribe_all(self) -> None:
        """Re-envia subscriptions para o servidor após reconexão.

        NÃO reseta `_active_tickers` — preserva o estado interno; o que
        recriamos é só o handle no servidor BLPAPI.
        """
        import blpapi  # noqa: PLC0415

        with self._lock:
            if not self._active_tickers or self._session is None:
                return
            sub_list = blpapi.SubscriptionList()
            fields_csv = ",".join(self._fields)
            for t in self._active_tickers:
                sub_list.add(t, fields_csv, "", blpapi.CorrelationId(t))
            self._session.subscribe(sub_list)
            self._reconnect_count += 1

    def historical_intraday_bars(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
        interval_minutes: int = 1,
        timeout_sec: float = 60.0,
    ) -> list[Bar]:
        import time as _time  # noqa: PLC0415
        import blpapi  # noqa: PLC0415

        if self._session is None:
            raise RuntimeError("Feed não iniciado — chame start() primeiro.")

        ref = self._session.getService(REFDATA_SERVICE)
        request = ref.createRequest("IntradayBarRequest")
        request.set("security", ticker)
        request.set("eventType", "TRADE")
        request.set("interval", int(interval_minutes))
        request.set("startDateTime", start)
        request.set("endDateTime", end)
        # Não usamos correlationId rastreável aqui — request síncrono abaixo.
        self._session.sendRequest(request)

        bars: list[Bar] = []
        deadline = _time.monotonic() + timeout_sec
        while True:
            if _time.monotonic() > deadline:
                raise TimeoutError(
                    f"IntradayBarRequest({ticker}, {start.date()}) excedeu "
                    f"{timeout_sec}s — provável session down."
                )
            event = self._session.nextEvent(500)
            etype = event.eventType()
            if etype in (blpapi.Event.SESSION_STATUS, blpapi.Event.SERVICE_STATUS):
                for msg in event:
                    mt = str(msg.messageType())
                    if mt in ("SessionConnectionDown", "SessionTerminated",
                              "ServiceDown"):
                        raise RuntimeError(
                            f"Bloomberg session/service down durante "
                            f"IntradayBarRequest({ticker}): {mt}"
                        )
                continue
            if etype == blpapi.Event.REQUEST_STATUS:
                for msg in event:
                    if str(msg.messageType()) == "RequestFailure":
                        raise RuntimeError(
                            f"Bloomberg RequestFailure em IntradayBarRequest"
                            f"({ticker}): {msg}"
                        )
                continue
            for msg in event:
                if msg.hasElement("responseError"):
                    err = msg.getElement("responseError")
                    raise RuntimeError(
                        f"Bloomberg responseError em IntradayBarRequest"
                        f"({ticker}): {err}"
                    )
                if not msg.hasElement("barData"):
                    continue
                bar_data = msg.getElement("barData")
                if not bar_data.hasElement("barTickData"):
                    continue
                tick_data = bar_data.getElement("barTickData")
                for i in range(tick_data.numValues()):
                    bd = tick_data.getValue(i)
                    ts = bd.getElement("time").getValueAsDatetime()
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    bars.append(
                        Bar(
                            ticker=ticker,
                            ts_open=ts,
                            ts_close=ts,
                            open=float(bd.getElement("open").getValueAsFloat()),
                            high=float(bd.getElement("high").getValueAsFloat()),
                            low=float(bd.getElement("low").getValueAsFloat()),
                            close=float(bd.getElement("close").getValueAsFloat()),
                            volume=int(bd.getElement("volume").getValueAsInteger()),
                            num_events=int(bd.getElement("numEvents").getValueAsInteger()),
                        )
                    )
            if etype == blpapi.Event.RESPONSE:
                break
        return bars

    def historical_intraday_ticks(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
        timeout_sec: float = 180.0,
    ) -> list[Tick]:
        """Ticks históricos (TRADE+BID+ASK) via `IntradayTickRequest`.

        Como `historical_intraday_bars`/`index_members_on`, este método
        chama `nextEvent` direto e portanto não pode rodar com event thread
        ativo (subscriptions). Use no warmup, antes do primeiro `subscribe()`.

        Robustez: corta o loop se a session cai (SESSION_STATUS) ou se um
        request status reporta falha. Sem isso, `nextEvent` ficava em loop
        infinito quando Bloomberg desconectava no meio do request.
        """
        import time as _time  # noqa: PLC0415
        import blpapi  # noqa: PLC0415

        if self._session is None:
            raise RuntimeError("Feed não iniciado — chame start() primeiro.")
        if self._event_thread is not None and self._event_thread.is_alive():
            raise RuntimeError(
                "historical_intraday_ticks() não pode ser chamado com event "
                "thread ativo (competiria por nextEvent). Chame antes de "
                "subscribe(), ou após stop()."
            )

        ref = self._session.getService(REFDATA_SERVICE)
        request = ref.createRequest("IntradayTickRequest")
        request.set("security", ticker)
        request.append("eventTypes", "TRADE")
        request.append("eventTypes", "BID")
        request.append("eventTypes", "ASK")
        request.set("startDateTime", start)
        request.set("endDateTime", end)
        request.set("includeConditionCodes", False)
        self._session.sendRequest(request)

        ticks: list[Tick] = []
        deadline = _time.monotonic() + timeout_sec
        while True:
            if _time.monotonic() > deadline:
                raise TimeoutError(
                    f"IntradayTickRequest({ticker}, {start.date()}) excedeu "
                    f"{timeout_sec}s — provável session down ou request perdido."
                )
            event = self._session.nextEvent(500)
            etype = event.eventType()
            if etype in (blpapi.Event.SESSION_STATUS, blpapi.Event.SERVICE_STATUS):
                for msg in event:
                    mt = str(msg.messageType())
                    if mt in ("SessionConnectionDown", "SessionTerminated",
                              "ServiceDown"):
                        raise RuntimeError(
                            f"Bloomberg session/service down durante "
                            f"IntradayTickRequest({ticker}): {mt}"
                        )
                continue
            if etype == blpapi.Event.REQUEST_STATUS:
                for msg in event:
                    mt = str(msg.messageType())
                    if mt == "RequestFailure":
                        raise RuntimeError(
                            f"Bloomberg RequestFailure em "
                            f"IntradayTickRequest({ticker}): {msg}"
                        )
                continue
            for msg in event:
                if msg.hasElement("responseError"):
                    err = msg.getElement("responseError")
                    raise RuntimeError(
                        f"Bloomberg responseError em IntradayTickRequest"
                        f"({ticker}): {err}"
                    )
                if not msg.hasElement("tickData"):
                    continue
                tick_data_outer = msg.getElement("tickData")
                if not tick_data_outer.hasElement("tickData"):
                    continue
                arr = tick_data_outer.getElement("tickData")
                for i in range(arr.numValues()):
                    row = arr.getValue(i)
                    ts = row.getElement("time").getValueAsDatetime()
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    type_str = row.getElement("type").getValueAsString().lower()
                    try:
                        tick_type = TickType(type_str)
                    except ValueError:
                        # Bloomberg pode mandar tipos exóticos; ignorar.
                        continue
                    price = float(row.getElement("value").getValueAsFloat())
                    size = int(row.getElement("size").getValueAsInteger()) \
                        if row.hasElement("size") else 0
                    ticks.append(Tick(
                        ticker=ticker, ts=ts, tick_type=tick_type,
                        price=price, size=size,
                    ))
            if etype == blpapi.Event.RESPONSE:
                break
        return ticks

    def index_members_on(
        self,
        index_ticker: str,
        asof_date: date,
    ) -> list[IndexMember]:
        """Composição do índice via `INDX_MWEIGHT_HIST` com END_DATE_OVERRIDE.

        Validado em 2026-05-01 contra terminal real:
        - Tickers vêm SEM yellow key (ex.: "ABEV3 BS"). Normalizamos para
          o formato canônico (`+ Equity`) via `_normalize_member_ticker`.
        - Para IBX, `Percent Weight` vem populado.
        - Para NDX, weight vem ZERO (entitlement Bloomberg). Lista de
          membros está correta; quem precisar de peso vai precisar de
          entitlement extra ou inferir a partir de Index Membership.

        Pré-condição: event thread não pode estar ativo — chamamos
        `nextEvent` direto e ele competiria com `_run_event_loop` pela mesma
        Session. Convenção: usar antes do primeiro `subscribe()`.
        """
        import blpapi  # noqa: PLC0415

        if self._session is None:
            raise RuntimeError("Feed não iniciado — chame start() primeiro.")
        if self._event_thread is not None and self._event_thread.is_alive():
            raise RuntimeError(
                "index_members_on() não pode ser chamado com event thread ativo "
                "(competiria por nextEvent). Chame antes de subscribe(), "
                "ou após stop()."
            )

        ref = self._session.getService(REFDATA_SERVICE)
        request = ref.createRequest("ReferenceDataRequest")
        request.append("securities", index_ticker)
        request.append("fields", "INDX_MWEIGHT_HIST")
        overrides = request.getElement("overrides")
        ov = overrides.appendElement()
        ov.setElement("fieldId", "END_DATE_OVERRIDE")
        ov.setElement("value", asof_date.strftime("%Y%m%d"))
        self._session.sendRequest(request)

        members: list[IndexMember] = []
        while True:
            event = self._session.nextEvent(500)
            for msg in event:
                if not msg.hasElement("securityData"):
                    continue
                sec_data_arr = msg.getElement("securityData")
                for i in range(sec_data_arr.numValues()):
                    sec = sec_data_arr.getValue(i)
                    if not sec.hasElement("fieldData"):
                        continue
                    fd = sec.getElement("fieldData")
                    if not fd.hasElement("INDX_MWEIGHT_HIST"):
                        continue
                    seq = fd.getElement("INDX_MWEIGHT_HIST")
                    for j in range(seq.numValues()):
                        row = seq.getValue(j)
                        # Esquema típico: ["Index Member", "Percent Weight"].
                        # Bloomberg às vezes usa "Member Ticker and Exchange Code"
                        # — tratar genericamente lendo por posição se necessário.
                        try:
                            tkr = row.getElementAsString("Index Member")
                        except Exception:
                            tkr = row.getElement(0).getValueAsString()
                        try:
                            wt = row.getElementAsFloat("Percent Weight")
                        except Exception:
                            wt = float(row.getElement(1).getValueAsFloat())
                        members.append(IndexMember(
                            ticker=_normalize_member_ticker(tkr),
                            weight_pct=wt,
                        ))
            if event.eventType() == blpapi.Event.RESPONSE:
                break
        return members

    # ---------- event loop interno ----------
    def _run_event_loop(self) -> None:
        import blpapi  # noqa: PLC0415

        while not self._stop.is_set():
            event = self._session.nextEvent(500)
            etype = event.eventType()
            if etype == blpapi.Event.SUBSCRIPTION_DATA:
                for msg in event:
                    self._handle_data_msg(msg)
            elif etype == blpapi.Event.SESSION_STATUS:
                for msg in event:
                    self._handle_session_status(msg)
            elif etype == blpapi.Event.SUBSCRIPTION_STATUS:
                # SubscriptionFailure por ticker pode aparecer aqui;
                # registrar e seguir — não recriar a subscription inteira.
                pass

    def _handle_session_status(self, msg: Any) -> None:
        msg_type = str(msg.messageType())
        if msg_type == "SessionConnectionDown":
            self._connection_down = True
        elif msg_type in ("SessionConnectionUp", "SessionStarted"):
            if self._connection_down:
                # Conexão restaurada: re-subscribe tudo a partir do estado
                # interno. Sem isso, o servidor BLPAPI não envia mais nada
                # para os correlation IDs antigos.
                try:
                    self._resubscribe_all()
                finally:
                    self._connection_down = False
        elif msg_type == "SessionTerminated":
            self._connection_down = True
            self._stop.set()

    def _handle_data_msg(self, msg: Any) -> None:
        cids = msg.correlationIds()
        if not cids:
            return
        ticker = str(cids[0].value())
        ts = datetime.now(timezone.utc)

        bid = msg.getElementAsFloat("BID") if msg.hasElement("BID") else None
        ask = msg.getElementAsFloat("ASK") if msg.hasElement("ASK") else None
        bid_sz = msg.getElementAsInteger("BID_SIZE") if msg.hasElement("BID_SIZE") else None
        ask_sz = msg.getElementAsInteger("ASK_SIZE") if msg.hasElement("ASK_SIZE") else None
        last = msg.getElementAsFloat("LAST_PRICE") if msg.hasElement("LAST_PRICE") else None
        last_sz = msg.getElementAsInteger("LAST_TRADE_SIZE") if msg.hasElement("LAST_TRADE_SIZE") else 0

        if bid is not None or ask is not None:
            self._bus.publish_top_of_book(
                TopOfBook(ticker=ticker, ts=ts, bid=bid, bid_size=bid_sz, ask=ask, ask_size=ask_sz)
            )
        if last is not None:
            self._bus.publish_tick(
                Tick(ticker=ticker, ts=ts, tick_type=TickType.TRADE, price=last, size=int(last_sz or 0))
            )
