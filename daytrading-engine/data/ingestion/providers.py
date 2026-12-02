"""Interface para provedores de histórico alternativos (não-Bloomberg).

A `BloombergFeed` ABC já é o ponto de entrada para qualquer provedor de
streaming + histórico. Para um provedor alternativo (Cedro, CMA, B3
Datafeed, broker API), basta implementar a mesma interface — ou apenas
o subset histórico, se o provedor for read-only.

Esta módulo NÃO implementa um provedor real; apenas documenta a interface
mínima e fornece um esqueleto. Provedores específicos (cedro_feed.py,
b3datafeed_feed.py) entram como sub-fases próprias quando você tiver
credencial e vontade de usar.

Para implementar um novo provedor:

1. Subclasse `BloombergFeed` (em `feed.py`).
2. Implemente `historical_intraday_bars(ticker, start, end, interval_min)`
   retornando `list[Bar]` com tz UTC.
3. (Opcional) Implemente `subscribe`/`historical_intraday_ticks`/
   `index_members_on` se o provedor cobrir esses casos.
4. Cole instância do provedor no construtor do `Backtester`/`run_paper`.

O `IntradayCache` em DuckDB é independente do provedor — qualquer feed
populando-o serve. Cache híbrido (Bloomberg para alguns tickers + Cedro
para outros) é trivial: instancie 2 feeds e construa um router que
escolhe baseado em ticker prefix.

Esqueleto exemplo (sem implementação real):

    from data.ingestion.feed import BloombergFeed
    from data.ingestion.types import Bar, Tick, IndexMember

    class CedroFeed(BloombergFeed):
        def __init__(self, host, port, user, password):
            ...

        def start(self): ...
        def stop(self): ...
        def subscribe(self, tickers, fields=None): raise NotImplementedError
        def active_tickers(self): return set()

        def historical_intraday_bars(self, ticker, start, end, interval_minutes=1):
            # call Cedro REST/socket, normalize → list[Bar]
            ...

        def historical_intraday_ticks(self, ticker, start, end):
            raise NotImplementedError("Cedro free-tier não tem tick histórico")

        def index_members_on(self, index_ticker, asof_date):
            raise NotImplementedError("Cedro não tem composição de índice")
"""
