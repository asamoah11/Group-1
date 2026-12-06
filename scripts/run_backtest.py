#!/usr/bin/env python3
"""Backtest the XAUUSD scalper on real ticks under different trading costs.

    python scripts/run_backtest.py                 presets x cost scenarios, all days
    python scripts/run_backtest.py --sweep         search settings on the first half
                                                   of the days, verify on the second
    python scripts/run_backtest.py --csv ticks.csv use a tick export from MetaTrader 5

Tick data comes from scripts/download_ticks.py (data/ticks/*.npz).
"""
from __future__ import annotations

import argparse
import itertools
import sys
from dataclasses import replace
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scalper import Params, load_days, run_backtest  # noqa: E402
from scalper.costs import PRESETS, SCENARIOS  # noqa: E402
from scalper.data import available_days, load_mt5_csv  # noqa: E402

_TICKS = None


def _run(job):
    params, costs = job
    return run_backtest(*_TICKS, params, costs).summary()


def run_many(ticks, jobs, workers=4):
    global _TICKS
    _TICKS = ticks
    if len(jobs) < 4:
        return [_run(j) for j in jobs]
    with Pool(workers) as pool:          # fork: workers inherit the tick arrays
        return pool.map(_run, jobs, chunksize=1)


def row(label, s):
    return (f"| {label} | {s['trades']} | {s['win_rate']:.0%} | {s['net']:+.2f} | "
            f"{s['avg_trade']:+.3f} | {s['profit_factor']:.2f} | {s['max_drawdown']:.2f} | "
            f"{s['winning_days']}/{s['days']} | {s['net_per_session_hour']:+.2f} |")


HEADER = ("| {} | Trades | Win rate | Net $ | Avg $/trade | Profit factor | Max drawdown $ | "
          "Winning days | Net $/hour |\n|---|---|---|---|---|---|---|---|---|")


def presets_report(ticks):
    for key, costs in SCENARIOS.items():
        print(f"\n### {costs.name}\n")
        print(HEADER.format("Strategy"))
        jobs = [(p, costs) for p in PRESETS.values()]
        for name, s in zip(PRESETS, run_many(ticks, jobs)):
            print(row(name, s))


def sweep_grid():
    grid = itertools.product(
        ("momentum", "fade"),
        (2.0, 10.0, 30.0),          # window_s
        (0.3, 0.6, 1.2),            # trigger
        (0.3, 0.8, 2.0),            # take_profit
        (0.6, 2.0),                 # stop_loss
        (60.0, 600.0),              # max_hold_s
    )
    for mode, window, trigger, tp, sl, hold in grid:
        # No daily loss limit or trade cap here: they would cut losing runs
        # short and hide how a setting really performs per trade.
        yield Params(mode=mode, max_positions=1, window_s=window, trigger=trigger,
                     take_profit=tp, stop_loss=sl, max_hold_s=hold, cooldown_after_loss_s=30.0,
                     daily_loss_limit=1e9, max_trades_per_day=10**9)


def describe(p: Params) -> str:
    return (f"{p.mode} w{p.window_s:g}s trig{p.trigger:g} tp{p.take_profit:g} "
            f"sl{p.stop_loss:g} hold{p.max_hold_s:g}s")


def sweep_report(train, test, scenario: str, top: int):
    costs = SCENARIOS[scenario]
    grid = list(sweep_grid())
    print(f"\nSearching {len(grid)} settings under: {costs.name}")
    results = run_many(train, [(p, costs) for p in grid])
    ranked = sorted(zip(grid, results), key=lambda x: x[1]["net"], reverse=True)
    eligible = [(p, s) for p, s in ranked if s["trades"] >= 30]
    profitable = sum(s["net"] > 0 for _, s in eligible)
    print(f"{profitable} of {len(eligible)} settings with 30+ trades made money on the search days.\n")
    best = eligible[:top]
    verify = run_many(test, [(p, costs) for p, _ in best])
    print(HEADER.format("Setting (search days)"))
    for p, s in best:
        print(row(describe(p), s))
    print("\n" + HEADER.format("Same setting (unseen days)"))
    for (p, _), s in zip(best, verify):
        print(row(describe(p), s))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", help="MetaTrader 5 tick export instead of data/ticks")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--scenario", default="hfm_zero", choices=sorted(SCENARIOS))
    ap.add_argument("--top", type=int, default=5)
    args = ap.parse_args()

    if args.csv:
        ticks = load_mt5_csv(args.csv)
        days = None
        print(f"{len(ticks[0]):,} ticks from {args.csv}")
    else:
        days = available_days()
        if not days:
            raise SystemExit("No tick data. Run scripts/download_ticks.py first.")
        ticks = load_days(days)
        print(f"{len(ticks[0]):,} ticks over {len(days)} days: {days[0]} to {days[-1]}")

    if not args.sweep:
        presets_report(ticks)
        return
    if days is None or len(days) < 2:
        raise SystemExit("--sweep needs at least two days in data/ticks.")
    half = len(days) // 2
    print(f"Search days: {days[:half]}\nUnseen days: {days[half:]}")
    sweep_report(load_days(days[:half]), load_days(days[half:]), args.scenario, args.top)


if __name__ == "__main__":
    main()
