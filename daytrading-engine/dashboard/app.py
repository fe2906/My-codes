"""Daytrade Engine — Dashboard (Streamlit + Plotly).

Read-only por design (botões que disparam ordens exigem hard guards
adicionais e ficam para rodada própria).

Tabs:
1. **Visão geral** — badge ambiente, AUM, estratégias enabled, programação
   do flatten EOD, schedule do dia.
2. **Performance** — carrega um resultado de backtest (ou os fills do
   FillsStore) e mostra: equity curve, daily P&L, distribuição de
   trades, win rate, Sharpe, Sortino, drawdown, P&L por estratégia.
3. **Trades** — tabela paginada com filtros por ticker / estratégia /
   janela.
4. **Risco** — limites configurados e schedule do flatten.

Para a aba Performance, esperamos ou:
- O FillsStore com fills do paper-trading recente (modo "live").
- Um arquivo `BacktestResult` salvo (modo "backtest"; via train script).

Para rodar:
    cd Daytrading && streamlit run dashboard/app.py
"""
from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# Brasil sem DST desde 2019 — offset fixo UTC-3.
BR_TZ = timezone(timedelta(hours=-3))


def _to_br(dt) -> datetime:
    """Converte datetime UTC (ou string ISO) pra horário de Brasília."""
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BR_TZ)

# Adiciona raiz do projeto ao sys.path para imports.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from account.command_bus import CommandBus
from account.fills_store import FillsStore
from account.runtime_state import RuntimeState
from account.store import AccountStore
from account.strategy_toggle import StrategyToggle
from analytics.metrics import return_stats, trade_stats
from analytics.report import build_report, render_text_summary
from analytics.trade import Trade, compute_max_margin_brl, extract_trades
from backtest.result import BacktestResult
from config.environment import CURRENT_ENV, ExecutionEnvironment, get_environment
from config.instruments import default_instruments
from config.markets import default_markets, flatten_time_utc, is_trading_day
from execution.base import OrderSide
from strategies.loader import load_strategies

import os


# ---------------- helpers de UI ----------------

def _env_badge(env: ExecutionEnvironment) -> None:
    if env is ExecutionEnvironment.LIVE:
        st.error("🔴  AMBIENTE: **LIVE** — ordens reais via EMSX  🔴")
    else:
        st.success("🟢  AMBIENTE: **PAPER** — sem ordens reais")


def _fmt_brl(v: float) -> str:
    return f"R$ {v:,.2f}"


def _fmt_pct(v: float) -> str:
    return f"{v*100:.2f}%"


# ---------------- carregamento de dados ----------------

def _load_trades_from_fills_store() -> tuple[list[Trade], dict[str, float]]:
    """Carrega todos os fills do DB e extrai trades. Em paper-trading,
    o realized P&L vive nesses trades. Para backtests salvos, usamos
    um caminho separado (não implementado ainda)."""
    fills_store = FillsStore()
    instruments = default_instruments()
    point_values = {t: spec.point_value for t, spec in instruments.items()}
    fills = fills_store.query(limit=100_000)
    return extract_trades(fills, point_values), point_values


# ---------------- seções ----------------

def _live_overview_section(
    account: AccountStore,
    trades: list[Trade],
) -> None:
    """Visão geral ao vivo: status sistema, posições, P&L do dia, trades hoje.
    Lê `runtime_state.json` (escrito pelo paper a cada bar)."""
    rs = RuntimeState.read()

    # --- Status do sistema ---
    cols = st.columns(4)
    if rs is None:
        cols[0].metric("Paper", "OFF")
        cols[1].metric("Feed", "—")
        cols[2].metric("Reconnects", "—")
        cols[3].metric("Run id", "—")
        st.warning("Paper não está rodando (runtime_state.json não encontrado). "
                    "Inicie o paper para ver dados ao vivo.")
    else:
        age_sec = max(0.0, datetime.now().timestamp() - rs.updated_at)
        paper_status = "ON" if age_sec < 30 else f"STALE ({age_sec:.0f}s)"
        cols[0].metric("Paper", paper_status)
        cols[1].metric("Feed", "DOWN" if rs.feed_connection_down else "UP")
        cols[2].metric("Reconnects", rs.reconnect_count)
        cols[3].metric("Run id", rs.paper_run_id[:8] + "…")

    st.divider()

    # --- AUM atual ---
    st.subheader("AUM")
    cols = st.columns(3)
    last = account.load_last_closing_aum()
    if last is not None:
        d, value = last
        cols[0].metric("Último fechamento", _fmt_brl(value), help=str(d))
    else:
        cols[0].metric("Último fechamento", "—")

    # --- Trades abertos (legs) + P&L unrealized por leg ---
    st.divider()
    st.subheader("Trades abertos")
    instruments = default_instruments()
    if rs is None or not rs.open_legs:
        st.info("Nenhum trade aberto.")
        total_margin = 0.0
    else:
        legs_df = pd.DataFrame([{
            "abertura (BRT)": (_to_br(leg["entry_ts"]).strftime("%H:%M:%S")
                                if leg.get("entry_ts") else "—"),
            "ticker": leg["ticker"],
            "side": leg["side"],
            "qty": leg["qty"],
            "entry": round(leg["entry_price"], 2),
            "preço atual": round(leg["current_price"], 2)
                if leg.get("current_price") is not None else "—",
            "P&L unrealized (R$)": round(leg["unrealized_pnl"], 2),
            "strategy": leg["strategy_id"],
        } for leg in rs.open_legs])
        st.dataframe(legs_df, use_container_width=True)
        # Margem total das posições agregadas
        total_margin = 0.0
        for ticker, qty in rs.positions.items():
            if qty == 0:
                continue
            spec = instruments.get(ticker)
            last_price = rs.last_prices.get(ticker, 0.0)
            if spec is None or last_price <= 0:
                continue
            total_margin += abs(qty) * last_price * spec.point_value * spec.margin_pct_daytrade
        aum = last[1] if last is not None else 1_000_000.0
        cols = st.columns(3)
        cols[0].metric("Margem total em uso",
                       _fmt_brl(total_margin),
                       f"{(total_margin/aum*100):.1f}% AUM")
        cols[1].metric("# legs abertas", len(rs.open_legs))
        cols[2].metric("Unrealized total", _fmt_brl(rs.unrealized_pnl))

    # --- P&L do dia (realized + unrealized) ---
    st.divider()
    st.subheader("P&L do dia")
    if rs is None:
        st.caption("—")
    else:
        total_today = rs.realized_today_net + rs.unrealized_pnl
        cols = st.columns(5)
        cols[0].metric("Realized gross", _fmt_brl(rs.realized_today_gross))
        cols[1].metric("Fees",           _fmt_brl(rs.realized_today_fees))
        cols[2].metric("Realized net",   _fmt_brl(rs.realized_today_net))
        cols[3].metric("Unrealized",     _fmt_brl(rs.unrealized_pnl))
        cols[4].metric("**Total (R+U)**", _fmt_brl(total_today),
                       f"{rs.n_fills_today} fills hoje")
        if rs.kill_switch_armed:
            st.error(f"KILL SWITCH ARMADO: {rs.kill_reason or '?'}")

    # --- Trades fechados hoje ---
    today_br = datetime.now(BR_TZ).date()
    today_trades = [t for t in trades if _to_br(t.exit_ts).date() == today_br]
    st.divider()
    st.subheader(f"Trades fechados hoje ({len(today_trades)})")
    if not today_trades:
        st.caption("—")
    else:
        df = pd.DataFrame([{
            "exit (BRT)": _to_br(t.exit_ts).strftime("%H:%M:%S"),
            "ticker": t.ticker,
            "side": t.side,
            "qty": t.quantity,
            "entry": round(t.entry_price, 2),
            "exit_price": round(t.exit_price, 2),
            "pnl_gross": round(t.pnl, 2),
            "fees": round(t.fees, 2),
            "pnl_net": round(t.pnl_net, 2),
            "hold_min": round(t.holding_seconds / 60, 1),
            "strategy": t.strategy_id,
        } for t in today_trades])
        st.dataframe(df, use_container_width=True)

    # --- Gráfico intraday (P&L: closed cumulative + unrealized atual) ---
    st.subheader("Gráfico intraday (horário Brasília)")
    if not today_trades and (rs is None or rs.unrealized_pnl == 0):
        st.caption("Sem trades hoje ainda.")
    else:
        fig = go.Figure()
        if today_trades:
            # Converte exit_ts UTC → BRT removendo tzinfo (Plotly exibe naive
            # como horário local fixo na axis; mantém tzinfo embaralha o eixo).
            df = pd.DataFrame([{
                "ts": _to_br(t.exit_ts).replace(tzinfo=None),
                "pnl_net": t.pnl_net,
            } for t in today_trades]).sort_values("ts")
            df["cum"] = df["pnl_net"].cumsum()
            fig.add_trace(go.Scatter(
                x=df["ts"], y=df["cum"], mode="lines+markers",
                name="Realized (trades fechados)",
            ))
            last_realized = float(df["cum"].iloc[-1])
            last_ts = df["ts"].iloc[-1]
        else:
            last_realized = 0.0
            last_ts = datetime.now(BR_TZ).replace(tzinfo=None)
        if rs is not None:
            now_ts = _to_br(datetime.fromtimestamp(rs.updated_at,
                                                     tz=timezone.utc)
                             ).replace(tzinfo=None)
            total_now = last_realized + rs.unrealized_pnl
            fig.add_trace(go.Scatter(
                x=[last_ts, now_ts], y=[last_realized, total_now],
                mode="lines+markers", name="Realized + Unrealized (agora)",
                line=dict(dash="dot"),
            ))
        fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), height=300,
                          yaxis_title="P&L (R$)",
                          xaxis_title="Horário (BRT)",
                          legend=dict(orientation="h", y=-0.15))
        st.plotly_chart(fig, use_container_width=True)


def _strategy_toggle_section() -> None:
    """Liga/desliga estratégias em runtime sem reiniciar o paper.
    Lê IDs do runtime_state.json (publicado pelo paper a cada bar).
    Escreve em strategy_disabled.json — paper consulta a cada bar."""
    rs = RuntimeState.read()
    if rs is None or not rs.strategy_ids:
        st.info("Paper não está rodando, ou ainda não publicou estratégias.")
        return
    toggle = StrategyToggle()
    current_disabled = toggle.get_disabled()
    new_disabled: set[str] = set()
    cols = st.columns(min(3, len(rs.strategy_ids)))
    for i, sid in enumerate(rs.strategy_ids):
        with cols[i % len(cols)]:
            active = st.checkbox(
                sid, value=(sid not in current_disabled),
                key=f"toggle_{sid}",
            )
            if not active:
                new_disabled.add(sid)
    if new_disabled != current_disabled:
        toggle.set_disabled(new_disabled)
        st.success(f"Atualizado: {len(new_disabled)} desativada(s).")


def _force_actions_section() -> None:
    """Botões de força: flatten manual + desbloquear + reset histórico."""
    st.subheader("Ações de força (use com cuidado)")
    bus = CommandBus()
    cols = st.columns(3)

    with cols[0]:
        st.markdown("**Force Flatten**")
        st.caption("Fecha posições E **bloqueia** mercado pelo dia (invariante "
                   "day-trade). Use só se quiser parar de operar hoje.")
        flat_c1 = st.checkbox("Confirmo: vou parar trading hoje",
                               key="flatten_confirm_1")
        flat_c2 = st.checkbox("Tenho certeza",
                               key="flatten_confirm_2")
        if flat_c1 and flat_c2:
            if st.button("FORCE FLATTEN", type="primary",
                          key="flatten_btn"):
                cmd_id = bus.enqueue("flatten_all")
                st.success(f"Comando enfileirado (id {cmd_id[:8]}…)")
                for k in ("flatten_confirm_1", "flatten_confirm_2"):
                    st.session_state.pop(k, None)

    with cols[1]:
        st.markdown("**Desbloquear mercados**")
        st.caption("Reverte um Force Flatten — paper volta a aceitar entradas. "
                   "Útil se clicou em flatten por engano.")
        if st.button("Unblock markets", key="unblock_btn"):
            cmd_id = bus.enqueue("unblock_markets")
            st.success(f"Comando enfileirado (id {cmd_id[:8]}…)")

    with cols[2]:
        st.markdown("**Reset histórico (zera fills + posições)**")
        confirm1 = st.checkbox("Confirmo: apagar histórico de fills do DB",
                                key="reset_confirm_1")
        confirm2 = st.checkbox("Confirmo: zerar posições do PaperExecutor",
                                key="reset_confirm_2")
        warn = st.checkbox("Tenho certeza, posso perder dados",
                            key="reset_confirm_3")
        if confirm1 and confirm2 and warn:
            if st.button("RESET TUDO", type="secondary"):
                # 1. apaga fills (dashboard mesmo executa)
                fs = FillsStore()
                with fs._connect() as conn:        # noqa: SLF001
                    n = conn.execute("DELETE FROM fills").rowcount
                # 2. pede ao paper pra zerar pos
                bus.enqueue("reset_positions")
                st.success(f"Apagados {n} fills do DB. Comando "
                            "reset_positions enfileirado pro paper.")
                # Limpa flags pra evitar reset acidental seguinte
                for key in ("reset_confirm_1", "reset_confirm_2",
                             "reset_confirm_3"):
                    st.session_state.pop(key, None)


def _aum_section(account: AccountStore) -> None:
    st.subheader("AUM")
    last = account.load_last_closing_aum()
    cols = st.columns(3)
    if last is not None:
        d, value = last
        cols[0].metric("Último fechamento", _fmt_brl(value), help=str(d))
    else:
        cols[0].metric("Último fechamento", "—")
    audit = account.audit_trail(limit=10)
    if audit:
        df = pd.DataFrame(audit, columns=["ts", "user", "event", "prev", "new", "notes"])
        st.caption("Trilha de auditoria (últimos 10 eventos)")
        st.dataframe(df, use_container_width=True, height=240)


def _strategies_section() -> None:
    st.subheader("Estratégias enabled")
    try:
        strategies = load_strategies()
    except RuntimeError as e:
        st.warning(f"strategies.yaml inconsistente: {e}")
        return
    if not strategies:
        st.info("Nenhuma estratégia enabled em strategies.yaml.")
        return
    rows = []
    for s in strategies:
        target = (getattr(s, "target_ticker", None)
                  or getattr(s, "target_tickers", None))
        rows.append({"id": s.id, "tipo": type(s).__name__, "target": str(target)})
    st.dataframe(pd.DataFrame(rows), use_container_width=True)


def _flatten_schedule_section() -> None:
    st.subheader("Flatten-at-EOD programado para hoje")
    today = date.today()
    rows = []
    for code, market in default_markets().items():
        if not is_trading_day(market, today):
            rows.append({"market": code, "status": "feriado", "flatten_utc": "-"})
            continue
        ft = flatten_time_utc(market, today, minutes_before_close=10)
        if ft is None:
            rows.append({"market": code, "status": "sem schedule", "flatten_utc": "-"})
            continue
        passed = ft < datetime.now(timezone.utc)
        rows.append({
            "market": code,
            "status": "já passou" if passed else "armado",
            "flatten (BRT)": _to_br(ft).strftime("%H:%M:%S"),
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True)


def _trade_stats_section(trades: list[Trade], starting_aum: float,
                          fills=None) -> None:
    """`fills` opcional — quando passado, calcula a margem máxima alocada
    no período (reconstruída via fills + instrumentos)."""
    if not trades:
        st.info("Nenhum trade fechado encontrado. "
                "Execute paper-trading ou backtest para popular dados.")
        return

    ts_stats = trade_stats(trades)
    daily_pnl: dict[date, float] = {}
    for t in trades:
        d = t.exit_ts.date()
        daily_pnl[d] = daily_pnl.get(d, 0.0) + t.pnl_net
    rs_stats = return_stats(daily_pnl, starting_aum=starting_aum)

    st.subheader("Performance (consolidado)")
    cols = st.columns(4)
    cols[0].metric("Trades", f"{ts_stats.n_trades:,}")
    cols[1].metric("Win rate", _fmt_pct(ts_stats.win_rate))
    pf_str = f"{ts_stats.profit_factor:.2f}" if ts_stats.profit_factor != float("inf") else "∞"
    cols[2].metric("Profit factor", pf_str)
    cols[3].metric("Expectancy", _fmt_brl(ts_stats.expectancy))

    cols = st.columns(4)
    cols[0].metric("Sharpe (anual)", f"{rs_stats.sharpe_annual:+.2f}")
    cols[1].metric("Sortino (anual)", f"{rs_stats.sortino_annual:+.2f}")
    cols[2].metric("Max drawdown", _fmt_brl(rs_stats.max_drawdown),
                   delta=_fmt_pct(rs_stats.max_drawdown_pct))
    cols[3].metric("Total P&L (net)", _fmt_brl(rs_stats.total_pnl))

    total_fees = sum(t.fees for t in trades)
    total_gross = sum(t.pnl for t in trades)
    cols = st.columns(3)
    cols[0].metric("Total P&L (gross)", _fmt_brl(total_gross))
    cols[1].metric("Total corretagem", _fmt_brl(total_fees))
    cols[2].metric("Fee médio / trade", _fmt_brl(total_fees / len(trades)))

    cols = st.columns(3)
    cols[0].metric("Best trade", _fmt_brl(ts_stats.best_trade))
    cols[1].metric("Worst trade", _fmt_brl(ts_stats.worst_trade))
    cols[2].metric("Holding médio (min)",
                   f"{ts_stats.avg_holding_seconds/60:.1f}")

    if fills:
        max_m, max_ts = compute_max_margin_brl(fills, default_instruments())
        pct = (max_m / starting_aum * 100) if starting_aum > 0 else 0.0
        ts_str = (_to_br(max_ts).strftime("%Y-%m-%d %H:%M:%S")
                   if max_ts is not None else "—")
        cols = st.columns(2)
        cols[0].metric("Max margin allocated",
                       _fmt_brl(max_m),
                       f"{pct:.1f}% AUM")
        cols[1].metric("Quando (BRT)", ts_str)


def _equity_curve(trades: list[Trade], starting_aum: float,
                   key_prefix: str = "perf") -> None:
    """Equity curve. Modo 'agregado' (1 linha cumulativa) ou 'por strategy'
    (1 linha por strategy_id, com checkboxes pra mostrar/ocultar)."""
    if not trades:
        return
    mode = st.radio(
        "Equity curve:", options=["agregado", "por strategy"],
        horizontal=True, key=f"{key_prefix}_equity_mode",
    )
    fig = go.Figure()
    if mode == "agregado":
        df = pd.DataFrame([
            {"ts": _to_br(t.exit_ts).replace(tzinfo=None),
              "pnl_net": t.pnl_net}
            for t in trades
        ]).sort_values("ts")
        df["equity"] = starting_aum + df["pnl_net"].cumsum()
        fig.add_trace(go.Scatter(x=df["ts"], y=df["equity"],
                                  mode="lines", name="agregado"))
        fig.add_hline(y=starting_aum, line_dash="dash", line_color="grey",
                       annotation_text="Starting AUM")
    else:
        # Por strategy: cada strategy tem sua própria curva (P&L cumulativo
        # local; somar `starting_aum` deformaria o eixo).
        strats: dict[str, list[Trade]] = {}
        for t in trades:
            strats.setdefault(t.strategy_id, []).append(t)
        for sid, sts in sorted(strats.items()):
            df = pd.DataFrame([
                {"ts": _to_br(t.exit_ts).replace(tzinfo=None),
                  "pnl_net": t.pnl_net}
                for t in sts
            ]).sort_values("ts")
            df["cum"] = df["pnl_net"].cumsum()
            fig.add_trace(go.Scatter(x=df["ts"], y=df["cum"],
                                      mode="lines", name=sid))
        fig.add_hline(y=0, line_dash="dash", line_color="grey")
    fig.update_layout(title="Equity (cumulativo P&L net)",
                       xaxis_title="exit (BRT)",
                       yaxis_title="equity (R$)" if mode == "agregado" else "P&L cum (R$)",
                       height=420,
                       legend=dict(orientation="h", y=-0.15))
    st.plotly_chart(fig, use_container_width=True)


def _daily_pnl_bars(trades: list[Trade]) -> None:
    if not trades:
        return
    daily: dict[date, float] = {}
    for t in trades:
        d = t.exit_ts.date()
        daily[d] = daily.get(d, 0.0) + t.pnl_net
    df = pd.DataFrame([{"day": d, "pnl_net": p} for d, p in sorted(daily.items())])
    df["color"] = df["pnl_net"].apply(lambda v: "green" if v >= 0 else "red")
    fig = go.Figure(go.Bar(x=df["day"], y=df["pnl_net"],
                           marker_color=df["color"]))
    fig.update_layout(title="P&L por dia",
                      xaxis_title="dia", yaxis_title="P&L net (R$)",
                      height=380)
    st.plotly_chart(fig, use_container_width=True)


def _pnl_distribution(trades: list[Trade]) -> None:
    if not trades:
        return
    pnls = [t.pnl_net for t in trades]
    fig = px.histogram(pnls, nbins=30,
                       title="Distribuição de P&L por trade",
                       labels={"value": "P&L net (R$)"})
    # Linhas de quartil para inspeção visual.
    s = trade_stats(trades)
    for q, name in zip(s.quartiles, ["Q1", "mediana", "Q3"]):
        fig.add_vline(x=q, line_dash="dash", line_color="orange",
                      annotation_text=f"{name}={q:+.2f}")
    fig.update_layout(height=400, showlegend=False)
    st.plotly_chart(fig, use_container_width=True)


def _wins_vs_losses_bars(trades: list[Trade]) -> None:
    if not trades:
        return
    wins = sorted([t.pnl_net for t in trades if t.pnl_net > 0])
    losses = sorted([t.pnl_net for t in trades if t.pnl_net <= 0])
    fig = go.Figure()
    if wins:
        fig.add_trace(go.Bar(x=list(range(len(wins))), y=wins,
                             marker_color="green", name="ganhos"))
    if losses:
        fig.add_trace(go.Bar(x=list(range(len(losses))), y=losses,
                             marker_color="red", name="perdas",
                             xaxis="x2", yaxis="y2"))
    fig.update_layout(
        title="Ganhos e perdas em barras (ordenados)",
        height=380,
        xaxis=dict(domain=[0, 0.48], title="ganhos (idx)"),
        yaxis=dict(title="P&L net"),
        xaxis2=dict(domain=[0.52, 1.0], anchor="y2", title="perdas (idx)"),
        yaxis2=dict(anchor="x2", overlaying=None, side="right"),
        showlegend=False,
    )
    st.plotly_chart(fig, use_container_width=True)


def _by_strategy(trades: list[Trade], starting_aum: float) -> None:
    if not trades:
        return
    grouped: dict[str, list[Trade]] = {}
    for t in trades:
        if t.strategy_id == "__flatten_eod__":
            continue
        grouped.setdefault(t.strategy_id, []).append(t)
    if not grouped:
        return

    rows = []
    for sid, ts in sorted(grouped.items()):
        s = trade_stats(ts)
        pnl_total = sum(t.pnl_net for t in ts)
        pf = (f"{s.profit_factor:.2f}"
              if s.profit_factor != float("inf") else "∞")
        rows.append({
            "estratégia": sid,
            "trades": s.n_trades,
            "wins/losses": f"{s.n_wins}/{s.n_losses}",
            "win rate": _fmt_pct(s.win_rate),
            "PF": pf,
            "expectancy": _fmt_brl(s.expectancy),
            "best": _fmt_brl(s.best_trade),
            "worst": _fmt_brl(s.worst_trade),
            "P&L total": _fmt_brl(pnl_total),
        })
    st.subheader("Performance por estratégia")
    st.dataframe(pd.DataFrame(rows), use_container_width=True)


def _trades_table(trades: list[Trade]) -> None:
    if not trades:
        st.info("Nenhum trade encontrado.")
        return
    df = pd.DataFrame([
        {
            "exit_ts (BRT)": _to_br(t.exit_ts).strftime("%Y-%m-%d %H:%M:%S"),
            "ticker": t.ticker,
            "side": t.side,
            "qty": t.quantity,
            "entry": round(t.entry_price, 4),
            "exit": round(t.exit_price, 4),
            "pnl_gross": round(t.pnl, 2),
            "fees": round(t.fees, 2),
            "pnl_net": round(t.pnl_net, 2),
            "holding_min": round(t.holding_seconds / 60, 1),
            "strategy": t.strategy_id,
            "win": "✓" if t.is_win else "✗",
        }
        for t in trades
    ])
    cols = st.columns(4)
    tickers = ["(todos)"] + sorted(df["ticker"].unique().tolist())
    strats = ["(todas)"] + sorted(df["strategy"].unique().tolist())
    sel_t = cols[0].selectbox("Ticker", tickers)
    sel_s = cols[1].selectbox("Estratégia", strats)
    if sel_t != "(todos)":
        df = df[df["ticker"] == sel_t]
    if sel_s != "(todas)":
        df = df[df["strategy"] == sel_s]
    st.dataframe(df, use_container_width=True, height=520)


# ---------------- entry point ----------------

def _mfe_mae_scatter(trades: list[Trade]) -> None:
    """Scatter MFE × MAE × P&L. Útil para ver se trades ganhadores
    aproveitaram o move (alto MFE) ou se sofreram drawdown intra-trade
    (MAE muito negativo)."""
    if not trades:
        return
    has_mfe = any(t.mfe is not None for t in trades)
    if not has_mfe:
        st.info("MFE/MAE indisponíveis (trades sem bars intra-trade). "
                "Execute backtest com cache populado para ativar.")
        return
    df = pd.DataFrame([
        {
            "mfe": t.mfe or 0.0,
            "mae": t.mae or 0.0,
            "pnl_net": t.pnl_net,
            "ticker": t.ticker,
            "strategy": t.strategy_id,
        }
        for t in trades if t.mfe is not None
    ])
    fig = px.scatter(
        df, x="mae", y="mfe", color="pnl_net",
        color_continuous_scale="RdYlGn", hover_data=["ticker", "strategy"],
        title="MFE × MAE — cor: P&L net (verde = ganho)",
        labels={"mfe": "MFE (R$, máximo a favor)",
                "mae": "MAE (R$, máximo contra)"},
    )
    fig.add_hline(y=0, line_dash="dash", line_color="grey")
    fig.add_vline(x=0, line_dash="dash", line_color="grey")
    fig.update_layout(height=420)
    st.plotly_chart(fig, use_container_width=True)


def _hour_dow_heatmap(trades: list[Trade]) -> None:
    """Heatmap P&L por hora do dia × dia da semana — ajuda a ver se a
    estratégia tem horário/dia "tóxico" sistemático."""
    if not trades:
        return
    rows = []
    for t in trades:
        local_ts = t.exit_ts   # já em UTC; bom o suficiente para ranking
        rows.append({
            "hour": local_ts.hour,
            "dow": local_ts.weekday(),    # 0=Mon .. 6=Sun
            "pnl_net": t.pnl_net,
        })
    df = pd.DataFrame(rows)
    pivot = df.pivot_table(index="hour", columns="dow",
                           values="pnl_net", aggfunc="sum", fill_value=0)
    dow_names = {0: "Seg", 1: "Ter", 2: "Qua", 3: "Qui", 4: "Sex",
                 5: "Sab", 6: "Dom"}
    pivot.columns = [dow_names.get(c, str(c)) for c in pivot.columns]
    fig = px.imshow(
        pivot, color_continuous_scale="RdYlGn", aspect="auto",
        title="Heatmap de P&L (R$) por hora UTC × dia da semana",
        labels={"x": "dia da semana", "y": "hora UTC", "color": "P&L"},
    )
    fig.update_layout(height=420)
    st.plotly_chart(fig, use_container_width=True)


def _backtest_section() -> None:
    """Carrega resultado salvo de backtest/walk-forward e renderiza
    métricas + gráficos como na aba Performance."""
    import pickle as _pickle
    st.subheader("Backtest / Walk-forward — carregar resultado salvo")

    backtests_root = Path(__file__).resolve().parents[1] / "backtests"
    backtests_root.mkdir(parents=True, exist_ok=True)

    # Lista subdiretórios em backtests/ que contêm .pkl, ordenados por mtime.
    candidates: list[tuple[Path, datetime]] = []
    for sub in backtests_root.iterdir():
        if not sub.is_dir():
            continue
        has_pkl = any(sub.glob("*.pkl"))
        if not has_pkl:
            continue
        mtime = datetime.fromtimestamp(sub.stat().st_mtime, tz=timezone.utc)
        candidates.append((sub, mtime))
    candidates.sort(key=lambda x: x[1], reverse=True)

    options: list[str] = ["(escolha uma pasta)"]
    label_to_path: dict[str, Path] = {}
    for sub, mtime in candidates:
        label = f"{sub.name}    [{_to_br(mtime).strftime('%Y-%m-%d %H:%M')}]"
        options.append(label)
        label_to_path[label] = sub

    sel = st.selectbox("Pasta de backtest", options, index=0,
                        key="backtest_folder_select")
    custom = st.text_input("...ou caminho manual", value="",
                            help="Ex.: `backtests/oos/test`")

    base: Path | None = None
    if custom:
        base = Path(custom)
        if not base.is_absolute():
            base = Path(__file__).resolve().parents[1] / base
    elif sel and sel != options[0]:
        base = label_to_path[sel]

    if base is None:
        st.info("Selecione uma pasta acima ou informe um caminho.")
        return

    # Resolve o pkl: arquivo direto ou diretório (procura windows depois result).
    pkl_path = None
    if base.is_file() and base.suffix == ".pkl":
        pkl_path = base
    elif base.is_dir():
        for candidate in ("windows.pkl", "result.pkl"):
            if (base / candidate).exists():
                pkl_path = base / candidate
                break
    if pkl_path is None:
        st.warning(f"Não achei nenhum .pkl em `{base}`. "
                   "Esperado `windows.pkl` (walk-forward) ou `result.pkl` (backtest).")
        return

    try:
        with pkl_path.open("rb") as fh:
            obj = _pickle.load(fh)
    except Exception as e:
        st.error(f"Falha ao carregar {pkl_path}: {e}")
        return

    st.caption(f"Carregado de: `{pkl_path.relative_to(Path(__file__).resolve().parents[1])}`")

    if isinstance(obj, list):
        _render_walk_forward(obj)
    else:
        _render_backtest_result(obj)


def _render_walk_forward(windows: list) -> None:
    st.write(f"**Walk-forward** — {len(windows)} janelas")
    rows = []
    for i, w in enumerate(windows):
        rs = w.report.overall_returns
        ts = w.report.overall_trades
        rows.append({
            "window": i,
            "test_start": w.test_start.isoformat(),
            "test_end": w.test_end.isoformat(),
            "n_trades": ts.n_trades,
            "win_rate": f"{ts.win_rate:.2%}",
            "sharpe": f"{rs.sharpe_annual:+.2f}",
            "drawdown": f"R$ {rs.max_drawdown:+,.2f}",
            "pnl": f"R$ {rs.total_pnl:+,.2f}",
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True)
    sharpes = [w.report.overall_returns.sharpe_annual for w in windows]
    fig = go.Figure(go.Bar(x=list(range(len(sharpes))), y=sharpes,
                           marker_color=["green" if s >= 0 else "red"
                                          for s in sharpes]))
    fig.update_layout(title="Sharpe (anual) por janela",
                      xaxis_title="window idx", yaxis_title="Sharpe",
                      height=320)
    st.plotly_chart(fig, use_container_width=True)


def _render_backtest_result(result) -> None:
    """Renderiza um BacktestResult como na aba Performance."""
    instruments = default_instruments()
    point_values = {t: spec.point_value for t, spec in instruments.items()}
    trades = extract_trades(result.fills, point_values)
    if not trades:
        st.warning("BacktestResult não contém trades fechados.")
        return

    starting_aum = result.starting_aum or 100_000.0
    all_strats = sorted({t.strategy_id for t in trades})
    sel_strats = st.multiselect(
        "Filtrar estratégias (vazio = todas):",
        all_strats, default=all_strats, key="bt_strat_filter",
    )
    ftrades = [t for t in trades if t.strategy_id in sel_strats] \
        if sel_strats else trades
    if not ftrades:
        st.info("Nenhum trade após filtro.")
        return

    _trade_stats_section(ftrades, starting_aum, fills=result.fills)
    st.divider()
    _equity_curve(ftrades, starting_aum, key_prefix="bt")
    _daily_pnl_bars(ftrades)
    col1, col2 = st.columns(2)
    with col1:
        _pnl_distribution(ftrades)
    with col2:
        _wins_vs_losses_bars(ftrades)
    st.divider()
    _hour_dow_heatmap(ftrades)
    st.divider()
    _by_strategy(ftrades, starting_aum)


def _arm_panel() -> None:
    """Painel ARM/DISARM do LIVE. Lê e escreve `live_arm_state.json`.

    O EMSXExecutor (com `require_arm_file=True`) consulta esse estado antes
    de cada ordem real. Em PAPER, o estado é informativo apenas — runner
    nunca usa EMSXExecutor."""
    # Import lazy: emsx só carrega quando o painel é renderizado.
    try:
        from execution.emsx import read_arm_state, write_arm_state
    except Exception as e:
        st.warning(f"execution.emsx não disponível: {e}")
        return

    st.subheader("Estado de ARM do LIVE")
    state = read_arm_state()
    env_var = os.environ.get("TRADING_ENV", "(não setada)")
    cols = st.columns(3)
    cols[0].metric("ARM atual", "ARMADO" if state.armed else "desarmado")
    cols[1].metric("Quem armou", state.armed_by or "—")
    cols[2].metric("Quando", state.armed_at_utc.isoformat() if state.armed_at_utc else "—")
    st.caption(f"TRADING_ENV no servidor que roda o dashboard: `{env_var}`")
    st.caption(
        "ARM controla apenas o EMSXExecutor com `require_arm_file=True`. "
        "PAPER ignora este estado por completo."
    )

    col_arm, col_disarm = st.columns(2)
    if state.armed:
        if col_disarm.button("DESARMAR", type="primary", use_container_width=True):
            write_arm_state(False)
            st.success("LIVE desarmado.")
            st.rerun()
        col_arm.button("ARMAR", disabled=True, use_container_width=True)
    else:
        col_disarm.button("DESARMAR", disabled=True, use_container_width=True)
        with col_arm.expander("ARMAR LIVE"):
            st.warning("Confirme que quer permitir envio de ordens reais via EMSX.")
            if st.button("confirmar e armar", type="primary"):
                write_arm_state(True)
                st.success("LIVE armado.")
                st.rerun()


def main() -> None:
    st.set_page_config(page_title="Daytrade Engine", layout="wide")
    try:
        env = get_environment()
    except Exception:
        env = CURRENT_ENV

    st.title("Daytrade Engine")
    _env_badge(env)

    # Auto-refresh a cada 2s SEM perder session_state (st_autorefresh faz
    # rerun interno; <meta refresh> faria full reload e perderia a aba).
    # Pacote `streamlit-autorefresh` é dependência obrigatória pra UX live.
    from streamlit_autorefresh import st_autorefresh  # noqa: PLC0415
    st_autorefresh(interval=2000, key="auto_refresh")

    account = AccountStore()
    starting_aum = (account.load_last_closing_aum() or (None, 100_000.0))[1]
    trades, _ = _load_trades_from_fills_store()

    # Persistência da aba: st.radio com `key=` deixa o session_state cuidar
    # do valor. NÃO passar `index=` junto — conflita com key e Streamlit
    # reseta para o default a cada rerun.
    tab_names = ["Visão geral", "Performance", "Trades", "Backtest",
                  "Risco", "LIVE control"]
    if "active_tab" not in st.session_state:
        st.session_state["active_tab"] = tab_names[0]
    active = st.radio(
        " ", tab_names,
        horizontal=True,
        label_visibility="collapsed",
        key="active_tab",
    )

    if active == "Visão geral":
        _live_overview_section(account, trades)
        st.divider()
        st.subheader("Estratégias ativas")
        _strategy_toggle_section()
        st.divider()
        _force_actions_section()
        st.divider()
        _strategies_section()

    elif active == "Performance":
        # Filtro multiselect de strategies aplica em TODOS os gráficos.
        all_strats = sorted({t.strategy_id for t in trades}) if trades else []
        sel_strats = st.multiselect(
            "Filtrar estratégias (vazio = todas):",
            all_strats, default=all_strats, key="perf_strat_filter",
        )
        ftrades = [t for t in trades if t.strategy_id in sel_strats] \
            if sel_strats else trades
        all_fills = FillsStore().query()
        _trade_stats_section(ftrades, starting_aum, fills=all_fills)
        st.divider()
        _equity_curve(ftrades, starting_aum, key_prefix="perf")
        _daily_pnl_bars(ftrades)
        col1, col2 = st.columns(2)
        with col1:
            _pnl_distribution(ftrades)
        with col2:
            _wins_vs_losses_bars(ftrades)
        st.divider()
        _mfe_mae_scatter(ftrades)
        st.divider()
        _hour_dow_heatmap(ftrades)
        st.divider()
        _by_strategy(ftrades, starting_aum)

    elif active == "Trades":
        _trades_table(trades)

    elif active == "Backtest":
        _backtest_section()

    elif active == "Risco":
        _flatten_schedule_section()
        st.caption(
            "Os limites duros do risk overlay (drawdown, max position, "
            "loss streak, vol breaker) são avaliados em runtime; este "
            "painel é leitura — não permite alterar."
        )

    elif active == "LIVE control":
        _arm_panel()


if __name__ == "__main__":
    main()
