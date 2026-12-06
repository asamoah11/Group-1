import numpy as np
import pytest

from scalper import Costs, Params, run_backtest
from scalper.backtest import apply_costs, momentum_series
from scalper.data import synthetic_ticks

MIDNIGHT = 1_762_732_800_000              # 2025-11-10 00:00 UTC
T0 = MIDNIGHT + 10 * 3_600_000            # 10:00 UTC, inside the default session


def ticks(prices, step_ms=250, spread=0.0, start=T0):
    mid = np.array(prices, dtype=float)
    t = start + np.arange(len(mid), dtype=np.int64) * step_ms
    return t, mid - spread / 2, mid + spread / 2


def ramp(start, stop, n):
    return list(np.linspace(start, stop, n))


BASE = Params(trigger=0.25, window_s=3.0, min_ticks=3, take_profit=0.20, stop_loss=0.60,
              max_positions=1, cooldown_after_loss_s=0, max_hold_s=0)


def test_momentum_series_uses_trailing_window():
    t, bid, ask = ticks([100.0, 100.1, 100.2, 100.3, 100.4], step_ms=1000)
    mom, count = momentum_series(t, (bid + ask) / 2, window_s=2.0)
    assert mom[4] == pytest.approx(0.2)
    assert count[4] == 2


def test_buy_on_up_burst_and_take_profit():
    prices = [100.0] * 5 + ramp(100.0, 100.30, 4) + ramp(100.35, 100.60, 6)
    res = run_backtest(*ticks(prices), BASE, Costs())
    assert res.n >= 1
    first = res.trades[0]
    assert first.direction == 1 and first.reason == "tp"
    assert first.pnl == pytest.approx((first.exit - first.entry) * 1.0)
    assert first.exit - first.entry >= 0.20 - 1e-9


def test_fade_mode_sells_the_up_burst():
    prices = [100.0] * 5 + ramp(100.0, 100.30, 4) + ramp(100.25, 100.00, 6)
    res = run_backtest(*ticks(prices), Params(**{**BASE.__dict__, "mode": "fade"}), Costs())
    assert res.trades[0].direction == -1
    assert res.trades[0].reason == "tp"


def test_stop_loss_caps_the_loss():
    prices = [100.0] * 5 + ramp(100.0, 100.30, 4) + ramp(100.20, 99.40, 9) + [99.40] * 20
    res = run_backtest(*ticks(prices), BASE, Costs())
    first = res.trades[0]
    assert first.reason == "sl"
    assert first.pnl <= -0.60 + 1e-9


def test_spread_and_commission_reduce_profit():
    prices = [100.0] * 5 + ramp(100.0, 100.30, 4) + ramp(100.35, 101.20, 18)
    free = run_backtest(*ticks(prices), BASE, Costs())
    costly = run_backtest(*ticks(prices), BASE,
                          Costs(spread_mode="fixed", spread=0.10, commission_per_lot_rt=8.0))
    assert costly.trades[0].reason == "tp"
    # Take profit is measured after the spread, so only commission comes off.
    assert costly.trades[0].pnl == pytest.approx(
        (costly.trades[0].exit - costly.trades[0].entry) - 0.08)
    assert costly.trades[0].exit_ms >= free.trades[0].exit_ms


def test_fixed_spread_is_centred_on_mid():
    bid, ask = apply_costs(np.array([99.9]), np.array([100.1]), Costs(spread_mode="fixed", spread=0.30))
    assert bid[0] == pytest.approx(99.85) and ask[0] == pytest.approx(100.15)


def test_stacks_up_to_max_positions_same_direction():
    prices = [100.0] * 5 + ramp(100.0, 101.0, 21) + [101.0] * 3
    p = Params(**{**BASE.__dict__, "max_positions": 3, "take_profit": 5.0,
                  "min_entry_gap_s": 0.5, "add_spacing": 0.05})
    res = run_backtest(*ticks(prices), p, Costs())
    assert res.n == 3
    assert {tr.direction for tr in res.trades} == {1}


def test_wide_spread_blocks_entries():
    prices = [100.0] * 5 + ramp(100.0, 100.30, 4) + ramp(100.35, 100.60, 6)
    res = run_backtest(*ticks(prices, spread=0.50), BASE, Costs())
    assert res.n == 0


def test_outside_session_blocks_entries():
    prices = [100.0] * 5 + ramp(100.0, 100.30, 4) + ramp(100.35, 100.60, 6)
    night = MIDNIGHT + 2 * 3_600_000
    res = run_backtest(*ticks(prices, start=night), BASE, Costs())
    assert res.n == 0


def test_time_stop_closes_stale_position():
    prices = [100.0] * 5 + ramp(100.0, 100.30, 4) + [100.30] * 60
    p = Params(**{**BASE.__dict__, "max_hold_s": 5.0})
    res = run_backtest(*ticks(prices), p, Costs())
    assert res.trades[0].reason == "time"
    assert 5000 <= res.trades[0].exit_ms - res.trades[0].entry_ms <= 5250


def test_latency_delays_the_fill():
    prices = [100.0] * 5 + ramp(100.0, 100.30, 4) + ramp(100.35, 101.20, 18)
    fast = run_backtest(*ticks(prices), BASE, Costs())
    slow = run_backtest(*ticks(prices), BASE, Costs(latency_ms=500))
    assert slow.trades[0].entry_ms - fast.trades[0].entry_ms == 500
    assert slow.trades[0].entry > fast.trades[0].entry


def test_daily_loss_limit_halts_trading():
    one_loss = [100.0] * 5 + ramp(100.0, 100.30, 4) + ramp(100.20, 99.40, 9) + [99.40] * 16
    prices = []
    for k in range(6):
        prices += [x + k for x in one_loss]
    p = Params(**{**BASE.__dict__, "daily_loss_limit": 1.5})
    res = run_backtest(*ticks(prices), p, Costs())
    assert res.net <= -1.5
    assert res.n < 6
    unlimited = run_backtest(*ticks(prices), Params(**{**BASE.__dict__, "daily_loss_limit": 1e9}), Costs())
    assert unlimited.n > res.n


def test_random_walk_loses_roughly_the_cost_per_trade():
    t, bid, ask = synthetic_ticks(seconds=6 * 3600, spread=0.0, seed=7)
    p = Params(daily_loss_limit=1e9, max_trades_per_day=10**9)
    free = run_backtest(t, bid, ask, p, Costs(spread_mode="fixed", spread=0.0))
    costly = run_backtest(t, bid, ask, p, Costs(spread_mode="fixed", spread=0.30))
    assert free.n > 100
    assert abs(free.avg_trade) < 0.05          # no edge on a random walk
    assert costly.avg_trade < -0.15            # the spread comes straight out


def test_positions_are_flattened_before_a_hole_in_the_data():
    first = [100.0] * 5 + ramp(100.0, 100.30, 4) + [100.30] * 4
    t1, bid1, ask1 = ticks(first)
    # Next segment starts two hours later and $40 away: must not count as a loss.
    t2, bid2, ask2 = ticks([60.0] * 20, start=T0 + 2 * 3_600_000)
    p = Params(**{**BASE.__dict__, "take_profit": 5.0})
    res = run_backtest(np.concatenate([t1, t2]), np.concatenate([bid1, bid2]),
                       np.concatenate([ask1, ask2]), p, Costs())
    assert res.n == 1
    assert res.trades[0].reason == "end"
    assert res.trades[0].exit == pytest.approx(100.30)
