"""Out-of-sample backtest: roda grid em janela de treino, escolhe params,
e mede edge na janela de teste. Configuração em config/backtest.yaml (bloco
`oos:`).

Saídas (em <out>/):
- `train/` — backtest in-sample (params do grid). report.txt, trades.csv, result.pkl
- `test/`  — backtest OOS (mesmos params). idem
- `comparison.txt` — tabela IS vs OOS por estratégia + agregado
- `chosen_params.yaml` — params escolhidos pra cada strategy (auditável)

Estratégias otimizadas: Bollinger+RSI e Fibonacci (params próprios por ticker).
Outras (mean_rev, OBI, ORB) usam o strategies.yaml como está.
"""
from __future__ import annotations

import argparse
import itertools
import pickle
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import yaml                                                          # noqa: E402

from analytics.report import build_report                            # noqa: E402
from backtest import Backtester, BacktestConfig                      # noqa: E402
from backtest.sizer import VolTargetSignalMultSizer                  # noqa: E402
from config.instruments import default_instruments                   # noqa: E402
from config.markets import default_markets                           # noqa: E402
from data.ingestion.bus import MarketDataBus                         # noqa: E402
from data.ingestion.cache import IntradayCache                       # noqa: E402
from data.ingestion.feed import MockBloombergFeed                    # noqa: E402
from risk.limits_loader import load_risk_limits                      # noqa: E402
from strategies.base import Strategy                                 # noqa: E402
from strategies.bollinger_rsi import BollingerRSIStrategy            # noqa: E402
from strategies.fibonacci import FibonacciRetracementStrategy        # noqa: E402
from strategies.loader import load_strategies                        # noqa: E402

DEFAULT_YAML = Path(__file__).resolve().parents[1] / "config" / "backtest.yaml"

# Grids (mesmos dos scripts grid_search_*).
BB_GRID = {
    "ma_period":      [30, 50, 90],
    "bb_std":         [1.5, 2.0, 2.5],
    "rsi_period":     [7, 14],
    "rsi_overbought": [70.0, 75.0],
}
FIB_GRID_WINDOW = [30, 60, 90, 120]
FIB_GRID_ENTRY = [
    (0.382, 0.500),
    (0.500, 0.618),
    (0.618, 0.786),
    (0.382, 0.618),
]
FIB_GRID_EXIT = [0.236, 0.382, 0.500]


# ---------------- helpers ----------------
def _parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", default=str(DEFAULT_YAML),
                   help="config/backtest.yaml por default")
    p.add_argument("--deploy", action="store_true",
                   help="Se Sharpe OOS >= --min-sharpe-oos, atualiza "
                        "strategies.yaml com os params escolhidos pelo grid. "
                        "Cria backup .bak antes.")
    p.add_argument("--min-sharpe-oos", type=float, default=1.0,
                   help="Sharpe OOS mínimo pra deploy (default 1.0).")
    return p.parse_args()


def _utc(d_iso) -> datetime:
    """Aceita str ISO ('YYYY-MM-DD') ou date object (yaml já parsa data)."""
    if isinstance(d_iso, date):
        d = d_iso
    else:
        d = date.fromisoformat(str(d_iso))
    return datetime.combine(d, time.min, tzinfo=timezone.utc)


def _build_backtester(strategies, instruments, markets, sizer,
                       slippage_pts: dict[str, float] | None = None):
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus)
    feed.start()
    cache = IntradayCache()
    bt = Backtester(feed, instruments, strategies, sizer=sizer,
                    cache=cache, markets=markets,
                    slippage_pts=slippage_pts or {})
    return bt, feed


def _run_strategy(strat: Strategy, ticker: str, start_dt, end_dt,
                   instruments, markets, starting_aum: float,
                   slippage_pts: dict[str, float] | None = None) -> dict:
    """Roda 1 strategy isolada (sizer fixo de 1 contrato) — pra avaliar
    edge limpo no grid. Slippage opcional faz o grid escolher params
    robustos a custo de tick (alvos maiores, menos scalp)."""
    from backtest.sizer import FixedContractSizer
    bt, feed = _build_backtester([strat], instruments, markets,
                                  FixedContractSizer(1),
                                  slippage_pts=slippage_pts)
    result = bt.run([ticker], start=start_dt, end=end_dt,
                     config=BacktestConfig(starting_aum=starting_aum))
    feed.stop()
    rep = build_report(result, instruments)
    if not rep.trades:
        return {"n_trades": 0, "pnl_net": 0.0, "sharpe": 0.0,
                "profit_factor": 0.0, "win_rate": 0.0}
    return {
        "n_trades": rep.overall_trades.n_trades,
        "pnl_net": sum(t.pnl_net for t in rep.trades),
        "sharpe": rep.overall_returns.sharpe_annual,
        "profit_factor": rep.overall_trades.profit_factor or 0.0,
        "win_rate": rep.overall_trades.win_rate,
    }


def _grid_bollinger(ticker: str, train_start, train_end, instruments, markets,
                     starting_aum: float, min_trades: int,
                     slippage_pts: dict[str, float] | None = None) -> dict:
    keys = list(BB_GRID.keys())
    combos = list(itertools.product(*[BB_GRID[k] for k in keys]))
    print(f"\n  Grid BB+RSI {ticker}: {len(combos)} combos...")
    best: tuple[float, dict] | None = None    # (sharpe, params)
    for w in combos:
        params = dict(zip(keys, w))
        params["rsi_oversold"] = 100.0 - params["rsi_overbought"]
        strat = BollingerRSIStrategy(ticker=ticker, **params)
        m = _run_strategy(strat, ticker, train_start, train_end,
                           instruments, markets, starting_aum,
                           slippage_pts=slippage_pts)
        if m["n_trades"] < min_trades:
            continue
        if best is None or m["sharpe"] > best[0]:
            best = (m["sharpe"], {**params, "_metrics": m})
    if best is None:
        raise RuntimeError(f"BB+RSI {ticker}: nenhum combo com >= {min_trades} trades.")
    print(f"  best BB+RSI {ticker}: ma={best[1]['ma_period']} bb={best[1]['bb_std']} "
          f"rsi={best[1]['rsi_period']} ob={best[1]['rsi_overbought']} "
          f"→ Sharpe={best[0]:.2f} n={best[1]['_metrics']['n_trades']}")
    return best[1]


def _grid_fibonacci(ticker: str, train_start, train_end, instruments, markets,
                     starting_aum: float, min_trades: int,
                     slippage_pts: dict[str, float] | None = None) -> dict:
    combos = [(w, e, x) for w, e, x in itertools.product(
        FIB_GRID_WINDOW, FIB_GRID_ENTRY, FIB_GRID_EXIT
    ) if x < min(e)]
    print(f"\n  Grid Fibonacci {ticker}: {len(combos)} combos...")
    best: tuple[float, dict] | None = None
    for w, entry, exit_lvl in combos:
        params = {"swing_window": w, "entry_levels": entry, "exit_level": exit_lvl}
        strat = FibonacciRetracementStrategy(ticker=ticker, **params)
        m = _run_strategy(strat, ticker, train_start, train_end,
                           instruments, markets, starting_aum,
                           slippage_pts=slippage_pts)
        if m["n_trades"] < min_trades:
            continue
        if best is None or m["sharpe"] > best[0]:
            best = (m["sharpe"], {**params, "_metrics": m})
    if best is None:
        raise RuntimeError(f"Fib {ticker}: nenhum combo com >= {min_trades} trades.")
    print(f"  best Fib {ticker}: w={best[1]['swing_window']} "
          f"entry={best[1]['entry_levels']} exit={best[1]['exit_level']} "
          f"→ Sharpe={best[0]:.2f} n={best[1]['_metrics']['n_trades']}")
    return best[1]


def _build_strategies(bb_params: dict[str, dict], fib_params: dict[str, dict],
                       tickers: list[str]) -> list[Strategy]:
    """Bollinger e Fibonacci instanciados com params do grid; outras
    estratégias (mean_rev, OBI, ORB) lidas do strategies.yaml."""
    strats: list[Strategy] = []
    # Bollinger e Fibonacci com params dedicados por ticker.
    for t in tickers:
        if t in bb_params:
            p = {k: v for k, v in bb_params[t].items() if not k.startswith("_")}
            strats.append(BollingerRSIStrategy(ticker=t,
                                                strategy_id=f"bb_oos__{t.split()[0]}",
                                                **p))
        if t in fib_params:
            p = {k: v for k, v in fib_params[t].items() if not k.startswith("_")}
            strats.append(FibonacciRetracementStrategy(
                ticker=t, strategy_id=f"fib_oos__{t.split()[0]}", **p,
            ))
    # Outras strategies do yaml (com enabled: true), exceto bollinger/fib
    # que já foram instanciadas com params do grid.
    for s in load_strategies():
        sid = s.id
        if sid.startswith("bollinger_rsi") or sid.startswith("fibonacci"):
            continue
        strats.append(s)
    return strats


def _run_one_window(strategies, tickers, instruments, markets,
                     start_dt, end_dt, starting_aum: float, sizer,
                     out_dir: Path, label: str,
                     slippage_pts: dict[str, float] | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus)
    feed.start()
    cache = IntradayCache()
    # Strategies podem ter buffer interno; precisamos 1 cópia por janela.
    # Mais simples: rebind no bus do backtester (handled internamente).
    bt = Backtester(feed, instruments, strategies, sizer=sizer,
                    cache=cache, markets=markets,
                    slippage_pts=slippage_pts or {})
    result = bt.run(tickers, start=start_dt, end=end_dt,
                     config=BacktestConfig(starting_aum=starting_aum))
    feed.stop()
    rep = build_report(result, instruments)
    pnl = sum(t.pnl_net for t in rep.trades)
    sharpe = rep.overall_returns.sharpe_annual
    pf = rep.overall_trades.profit_factor or 0.0
    print(f"  [{label}] n_trades={rep.overall_trades.n_trades}  "
          f"pnl_net=R$ {pnl:+,.2f}  sharpe={sharpe:+.2f}  pf={pf:.2f}")
    # Persiste
    with (out_dir / "result.pkl").open("wb") as fh:
        pickle.dump(result, fh)
    by_strategy = {s.strategy_id: {"trades": s.n_trades,
                                     "pnl_net": s.total_pnl_net,
                                     "pf": s.trade_stats.profit_factor or 0.0,
                                     "wr": s.trade_stats.win_rate}
                    for s in rep.by_strategy}
    return {
        "n_trades": rep.overall_trades.n_trades,
        "pnl_net": pnl,
        "sharpe": sharpe,
        "pf": pf,
        "wr": rep.overall_trades.win_rate,
        "max_dd": rep.overall_returns.max_drawdown,
        "by_strategy": by_strategy,
    }


def _format_comparison(train: dict, test: dict, train_window: tuple[str, str],
                        test_window: tuple[str, str]) -> str:
    lines = [
        "=" * 72, "OOS — IN-SAMPLE vs OUT-OF-SAMPLE", "=" * 72, "",
        f"Treino : {train_window[0]} → {train_window[1]}",
        f"Teste  : {test_window[0]} → {test_window[1]}",
        "",
        f"{'métrica':22s} {'IS (train)':>16s} {'OOS (test)':>16s} {'Δ':>10s}",
        "-" * 72,
    ]
    for key, label in (("n_trades", "n trades"), ("pnl_net", "P&L net (R$)"),
                        ("sharpe", "Sharpe anual"), ("pf", "Profit factor"),
                        ("wr", "Win rate"), ("max_dd", "Max DD (R$)")):
        v_is = train[key]; v_os = test[key]
        if isinstance(v_is, float):
            lines.append(f"{label:22s} {v_is:>16,.2f} {v_os:>16,.2f} "
                          f"{(v_os - v_is):>+10,.2f}")
        else:
            lines.append(f"{label:22s} {v_is:>16d} {v_os:>16d} "
                          f"{(v_os - v_is):>+10d}")
    lines += ["", "-" * 72, "Por estratégia:", ""]
    all_sids = sorted(set(train["by_strategy"]) | set(test["by_strategy"]))
    lines.append(f"{'strategy':38s} {'IS pnl':>11s} {'IS PF':>7s} "
                  f"{'OOS pnl':>11s} {'OOS PF':>7s} {'verdict':>10s}")
    for sid in all_sids:
        is_d = train["by_strategy"].get(sid, {})
        os_d = test["by_strategy"].get(sid, {})
        is_pnl = is_d.get("pnl_net", 0.0); os_pnl = os_d.get("pnl_net", 0.0)
        is_pf = is_d.get("pf", 0.0);       os_pf = os_d.get("pf", 0.0)
        verdict = ("OK" if os_pnl > 0 and os_pf > 1 else
                    "marginal" if os_pnl > 0 else "ruim")
        lines.append(f"{sid:38s} {is_pnl:>+11,.0f} {is_pf:>7.2f} "
                      f"{os_pnl:>+11,.0f} {os_pf:>7.2f} {verdict:>10s}")
    return "\n".join(lines) + "\n"


def _deploy_chosen_params(bb_top: dict[str, dict],
                            fib_top: dict[str, dict]) -> None:
    """Atualiza config/strategies.yaml com os params escolhidos pelo grid.
    Faz backup .bak.<timestamp> antes."""
    import shutil
    strat_yaml = Path(__file__).resolve().parents[1] / "config" / "strategies.yaml"
    raw = yaml.safe_load(strat_yaml.read_text(encoding="utf-8")) or {}

    # Backup com timestamp
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = strat_yaml.with_suffix(f".yaml.bak.{ts}")
    shutil.copy2(strat_yaml, backup)
    print(f"\n[deploy] backup salvo: {backup.name}")

    updated_blocks: list[str] = []
    for block_name, block in raw.items():
        if not isinstance(block, dict):
            continue
        block_type = block.get("type") or block_name
        block_tickers = block.get("tickers") or []
        if not block_tickers:
            continue
        # Cada bloco aqui só aceita 1 ticker (caso uso atual: __wdo / __xba).
        # Pra blocos com múltiplos tickers, pula (params seriam compartilhados).
        if len(block_tickers) != 1:
            continue
        ticker = block_tickers[0]

        if block_type == "bollinger_rsi_v1" and ticker in bb_top:
            new_p = {k: v for k, v in bb_top[ticker].items()
                      if not k.startswith("_")}
            for k, v in new_p.items():
                if k in block:
                    block[k] = v
            updated_blocks.append(block_name)
        elif block_type == "fibonacci_v1" and ticker in fib_top:
            new_p = {k: v for k, v in fib_top[ticker].items()
                      if not k.startswith("_")}
            # entry_levels vem como tuple; converte pra lista pro yaml
            if "entry_levels" in new_p:
                new_p["entry_levels"] = list(new_p["entry_levels"])
            for k, v in new_p.items():
                if k in block:
                    block[k] = v
            updated_blocks.append(block_name)

    if not updated_blocks:
        print("[deploy] Nenhum bloco compatível encontrado no strategies.yaml. "
              "Esperado: blocos com `type: bollinger_rsi_v1` ou "
              "`type: fibonacci_v1` e exatamente 1 ticker.")
        return

    strat_yaml.write_text(
        yaml.safe_dump(raw, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    print(f"[deploy] OK — atualizados: {', '.join(updated_blocks)}")
    print("[deploy] REINICIE o paper para carregar os novos params.")


# ---------------- main ----------------
def main():
    args = _parse_args()
    cfg_path = Path(args.config)
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    oos = cfg.get("oos") or {}
    if not oos:
        sys.exit("config/backtest.yaml: bloco `oos:` ausente. Ver template.")

    train_start = _utc(oos["train_start"])
    train_end = _utc(oos["train_end"])
    test_start = _utc(oos["test_start"])
    test_end = _utc(oos["test_end"])
    # Clamp: nunca incluir o dia atual (cache pode estar sendo populado pelo
    # paper rodando concorrente). Reprodutibilidade > range largo.
    today_utc = datetime.combine(date.today(), time.min, tzinfo=timezone.utc)
    if train_end > today_utc:
        print(f"  [aviso] train_end > hoje — clampando para {today_utc.date()}")
        train_end = today_utc
    if test_end > today_utc:
        print(f"  [aviso] test_end > hoje — clampando para {today_utc.date()}")
        test_end = today_utc
    out_dir = Path(oos.get("out", "backtests/oos"))
    out_dir.mkdir(parents=True, exist_ok=True)
    min_trades = int(oos.get("min_trades", 20))
    tickers = list(cfg.get("tickers") or ["WDOA Curncy", "XBA Index"])
    starting_aum = float(cfg.get("starting_aum", 1_000_000.0))
    optimize = oos.get("optimize") or {}
    do_bb = bool(optimize.get("bollinger", True))
    do_fib = bool(optimize.get("fibonacci", True))

    instruments = default_instruments()
    markets = default_markets()

    # Slippage lido AQUI (antes do grid) pra que o grid escolha params
    # robustos a slippage — não só edge bruto.
    slippage_pts = {str(k): float(v)
                     for k, v in (cfg.get("slippage") or {}).items()}
    if slippage_pts:
        print(f"\n  slippage (aplicado em grid + IS/OOS): {slippage_pts}")

    # 1) Grid por ticker em treino — escolhe top params (com slippage).
    print(f"--- TREINO {oos['train_start']} → {oos['train_end']} ---")
    bb_top: dict[str, dict] = {}
    fib_top: dict[str, dict] = {}
    for t in tickers:
        if do_bb:
            bb_top[t] = _grid_bollinger(t, train_start, train_end,
                                         instruments, markets,
                                         starting_aum, min_trades,
                                         slippage_pts=slippage_pts)
        if do_fib:
            fib_top[t] = _grid_fibonacci(t, train_start, train_end,
                                          instruments, markets,
                                          starting_aum, min_trades,
                                          slippage_pts=slippage_pts)

    # 2) Salva params escolhidos
    chosen = {
        "bollinger": {t: {k: v for k, v in p.items() if not k.startswith("_")}
                       for t, p in bb_top.items()},
        "fibonacci": {t: {k: list(v) if isinstance(v, tuple) else v
                          for k, v in p.items() if not k.startswith("_")}
                       for t, p in fib_top.items()},
    }
    (out_dir / "chosen_params.yaml").write_text(
        yaml.safe_dump(chosen, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    print(f"\n  → params salvos em {out_dir/'chosen_params.yaml'}")

    # 3) Backtest IS e OOS com mesmos params.
    print(f"\n--- BACKTEST IN-SAMPLE ---")
    sizer_train = VolTargetSignalMultSizer(
        aum_brl=load_risk_limits().aum_brl,
        instruments=instruments, bus=MarketDataBus(),
        margin_pct_per_trade=float(cfg.get("margin_pct_per_trade", 0.15)),
        mult_max=float(cfg.get("mult_max", 2.0)),
    )
    strats_train = _build_strategies(bb_top, fib_top, tickers)
    is_metrics = _run_one_window(strats_train, tickers, instruments, markets,
                                  train_start, train_end, starting_aum,
                                  sizer_train, out_dir / "train", "IS",
                                  slippage_pts=slippage_pts)

    print(f"\n--- BACKTEST OUT-OF-SAMPLE ---")
    sizer_test = VolTargetSignalMultSizer(
        aum_brl=load_risk_limits().aum_brl,
        instruments=instruments, bus=MarketDataBus(),
        margin_pct_per_trade=float(cfg.get("margin_pct_per_trade", 0.15)),
        mult_max=float(cfg.get("mult_max", 2.0)),
    )
    strats_test = _build_strategies(bb_top, fib_top, tickers)
    os_metrics = _run_one_window(strats_test, tickers, instruments, markets,
                                  test_start, test_end, starting_aum,
                                  sizer_test, out_dir / "test", "OOS",
                                  slippage_pts=slippage_pts)

    # 4) Comparação
    comp = _format_comparison(
        is_metrics, os_metrics,
        (str(oos["train_start"]), str(oos["train_end"])),
        (str(oos["test_start"]), str(oos["test_end"])),
    )
    print("\n" + comp)
    (out_dir / "comparison.txt").write_text(comp, encoding="utf-8")
    print(f"Comparação salva em {out_dir/'comparison.txt'}")

    # 5) Deploy opcional: atualiza strategies.yaml com os params escolhidos
    # se Sharpe OOS bate o threshold.
    if args.deploy:
        sharpe_oos = os_metrics["sharpe"]
        if sharpe_oos < args.min_sharpe_oos:
            print(f"\n[deploy] BLOQUEADO: Sharpe OOS {sharpe_oos:+.2f} < "
                  f"threshold {args.min_sharpe_oos:+.2f}. "
                  f"strategies.yaml NÃO foi alterado.")
        else:
            _deploy_chosen_params(bb_top, fib_top)


if __name__ == "__main__":
    main()
