"""Tick-by-tick backtester for the XAUUSD burst scalper.

The strategy here is the reference for mt5/XauScalper.mq5 - both must make
the same decisions from the same ticks:

  signal   mid price moved >= `trigger` dollars within the last `window_s`
           seconds ("momentum" trades with the move, "fade" against it)
  entry    market order, one `lot`; up to `max_positions` stacked in the same
           direction, each at least `add_spacing` away from the previous entry
           and `min_entry_gap_s` later
  exit     per position: take profit, stop loss, or time stop
  safety   spread filter, trading session, daily loss limit, daily trade cap,
           cool-down after a losing trade

Prices are dollars per ounce. One lot is `contract_size` ounces, so a $0.20
move on 0.01 lot of a 100 oz contract is $0.20.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field

import numpy as np

MS_PER_DAY = 86_400_000
MS_PER_HOUR = 3_600_000
GAP_MS = 5 * 60_000     # a hole this long in the ticks ends the segment: go flat before it


@dataclass(frozen=True)
class Params:
    mode: str = "momentum"            # "momentum" or "fade"
    lot: float = 0.01
    max_positions: int = 3
    window_s: float = 3.0
    trigger: float = 0.25
    min_ticks: int = 3
    add_spacing: float = 0.05
    min_entry_gap_s: float = 1.0
    take_profit: float = 0.20
    stop_loss: float = 0.60
    max_hold_s: float = 30.0          # 0 disables the time stop
    max_spread: float = 0.35
    session_start_h: int = 7          # UTC, inclusive
    session_end_h: int = 20           # UTC, exclusive
    daily_loss_limit: float = 10.0    # dollars; closes everything and stops for the day
    max_trades_per_day: int = 300
    cooldown_after_loss_s: float = 10.0


@dataclass(frozen=True)
class Costs:
    name: str = "data"
    spread_mode: str = "data"         # "data": as recorded; "fixed": `spread` around mid
    spread: float = 0.0
    commission_per_lot_rt: float = 0.0   # dollars per 1.0 lot, round turn
    latency_ms: int = 0               # delay between decision and fill
    contract_size: float = 100.0


@dataclass(frozen=True)
class Trade:
    entry_ms: int
    exit_ms: int
    direction: int                    # +1 buy, -1 sell
    entry: float
    exit: float
    pnl: float                        # dollars, after commission
    reason: str                       # tp | sl | time | daily_stop | end (data ran out)


@dataclass
class BacktestResult:
    params: Params
    costs: Costs
    trades: list[Trade] = field(default_factory=list)
    session_hours: float = 0.0

    @property
    def n(self) -> int:
        return len(self.trades)

    @property
    def net(self) -> float:
        return sum(tr.pnl for tr in self.trades)

    @property
    def win_rate(self) -> float:
        return sum(tr.pnl > 0 for tr in self.trades) / self.n if self.n else 0.0

    @property
    def avg_trade(self) -> float:
        return self.net / self.n if self.n else 0.0

    @property
    def profit_factor(self) -> float:
        won = sum(tr.pnl for tr in self.trades if tr.pnl > 0)
        lost = -sum(tr.pnl for tr in self.trades if tr.pnl < 0)
        return won / lost if lost > 0 else float("inf") if won > 0 else 0.0

    @property
    def max_drawdown(self) -> float:
        peak = equity = worst = 0.0
        for tr in sorted(self.trades, key=lambda x: x.exit_ms):
            equity += tr.pnl
            peak = max(peak, equity)
            worst = max(worst, peak - equity)
        return worst

    @property
    def avg_hold_s(self) -> float:
        return sum(tr.exit_ms - tr.entry_ms for tr in self.trades) / 1000 / self.n if self.n else 0.0

    @property
    def per_hour(self) -> float:
        return self.net / self.session_hours if self.session_hours else 0.0

    def daily(self) -> dict[int, float]:
        out: dict[int, float] = {}
        for tr in self.trades:
            day = tr.exit_ms // MS_PER_DAY
            out[day] = out.get(day, 0.0) + tr.pnl
        return out

    def reasons(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for tr in self.trades:
            out[tr.reason] = out.get(tr.reason, 0) + 1
        return out

    def summary(self) -> dict:
        daily = self.daily()
        return {
            "scenario": self.costs.name,
            "trades": self.n,
            "win_rate": round(self.win_rate, 4),
            "net": round(self.net, 2),
            "avg_trade": round(self.avg_trade, 4),
            "profit_factor": round(self.profit_factor, 3),
            "max_drawdown": round(self.max_drawdown, 2),
            "avg_hold_s": round(self.avg_hold_s, 1),
            "net_per_session_hour": round(self.per_hour, 3),
            "days": len(daily),
            "winning_days": sum(v > 0 for v in daily.values()),
            "worst_day": round(min(daily.values()), 2) if daily else 0.0,
            "exits": self.reasons(),
        }


def apply_costs(bid: np.ndarray, ask: np.ndarray, costs: Costs):
    """Return the bid/ask series the account would see under this cost scenario."""
    if costs.spread_mode == "fixed":
        mid = (bid + ask) / 2.0
        return mid - costs.spread / 2.0, mid + costs.spread / 2.0
    if costs.spread_mode == "data":
        return bid, ask
    raise ValueError(f"unknown spread_mode {costs.spread_mode!r}")


def momentum_series(t_ms: np.ndarray, mid: np.ndarray, window_s: float):
    """Change in mid price over the trailing window, and tick count inside it."""
    first = np.searchsorted(t_ms, t_ms - int(window_s * 1000), side="left")
    return mid - mid[first], np.arange(len(t_ms)) - first


def run_backtest(t_ms: np.ndarray, bid: np.ndarray, ask: np.ndarray,
                 params: Params = Params(), costs: Costs = Costs()) -> BacktestResult:
    p, c = params, costs
    if p.mode not in ("momentum", "fade"):
        raise ValueError(f"unknown mode {p.mode!r}")
    result = BacktestResult(params=p, costs=c)
    n = len(t_ms)
    if n == 0:
        return result

    bid_s, ask_s = apply_costs(bid, ask, c)
    mid = (bid + ask) / 2.0
    mom, ticks_in_window = momentum_series(t_ms, mid, p.window_s)
    hour = (t_ms // MS_PER_HOUR) % 24
    if p.session_start_h <= p.session_end_h:
        in_session = (hour >= p.session_start_h) & (hour < p.session_end_h)
    else:
        in_session = (hour >= p.session_start_h) | (hour < p.session_end_h)
    signal_ok = (np.abs(mom) >= p.trigger) & (ticks_in_window >= p.min_ticks) \
        & ((ask_s - bid_s) <= p.max_spread + 1e-9) & in_session
    candidates = np.flatnonzero(signal_ok).tolist()
    sig = signal_ok.tolist()

    # Hours of session covered by the data, for the per-hour figure.
    gaps = np.diff(t_ms, prepend=t_ms[0])
    result.session_hours = float(gaps[in_session & (gaps < 60_000)].sum()) / MS_PER_HOUR

    # Missing hours (weekends, the daily break, data not downloaded) must not be
    # traded across: the price on the far side has nothing to do with this side.
    gap_next = np.zeros(n, dtype=bool)
    gap_next[:-1] = gaps[1:] > GAP_MS
    gap_next[-1] = True
    last_before_gap = gap_next.tolist()

    t = t_ms.tolist()
    b = bid_s.tolist()
    a = ask_s.tolist()
    m = mom.tolist()
    sign = 1 if p.mode == "momentum" else -1
    usd_per_price = c.contract_size * p.lot
    commission = c.commission_per_lot_rt * p.lot
    hold_ms = int(p.max_hold_s * 1000)
    gap_ms = int(p.min_entry_gap_s * 1000)
    cooldown_ms = int(p.cooldown_after_loss_s * 1000)

    # A position is [direction, entry_price, entry_ms, close_index, close_reason].
    positions: list[list] = []
    pending_opens: list[tuple[int, int]] = []     # (fill_index, direction)
    day = -1
    day_pnl = 0.0
    day_trades = 0
    halted = False
    last_entry_ms = -10**18
    last_entry_price = 0.0
    last_loss_ms = -10**18
    cand_pos = 0
    n_cand = len(candidates)
    trades = result.trades

    def fill_index(i: int) -> int:
        if c.latency_ms <= 0:
            return i
        return min(n - 1, bisect_left(t, t[i] + c.latency_ms, i))

    def close(pos: list, i: int, reason: str) -> None:
        nonlocal day_pnl, last_loss_ms
        direction, entry = pos[0], pos[1]
        exit_price = b[i] if direction > 0 else a[i]
        pnl = (exit_price - entry) * direction * usd_per_price - commission
        trades.append(Trade(pos[2], t[i], direction, entry, exit_price, pnl, reason))
        day_pnl += pnl
        if pnl < 0:
            last_loss_ms = t[i]

    i = 0
    while i < n:
        if not positions and not pending_opens:
            # Flat: nothing can happen until the next tick that carries a signal.
            while cand_pos < n_cand and candidates[cand_pos] < i:
                cand_pos += 1
            if cand_pos >= n_cand:
                break
            i = candidates[cand_pos]

        ti = t[i]
        bi = b[i]
        ai = a[i]
        today = ti // MS_PER_DAY
        if today != day:
            day, day_pnl, day_trades, halted = today, 0.0, 0, False

        if pending_opens:
            still = []
            for k, direction in pending_opens:
                if k <= i:
                    entry = ai if direction > 0 else bi
                    positions.append([direction, entry, ti, -1, ""])
                else:
                    still.append((k, direction))
            pending_opens = still

        if positions:
            kept = []
            floating = 0.0
            for pos in positions:
                direction, entry = pos[0], pos[1]
                exit_price = bi if direction > 0 else ai
                move = (exit_price - entry) * direction
                if move <= -p.stop_loss:
                    close(pos, i, "sl")              # server-side stop: fills on this tick
                    continue
                if pos[3] >= 0:
                    if pos[3] <= i:
                        close(pos, i, pos[4])
                        continue
                elif move >= p.take_profit:
                    pos[3], pos[4] = fill_index(i), "tp"
                    if pos[3] <= i:
                        close(pos, i, "tp")
                        continue
                elif hold_ms and ti - pos[2] >= hold_ms:
                    pos[3], pos[4] = fill_index(i), "time"
                    if pos[3] <= i:
                        close(pos, i, "time")
                        continue
                floating += move * usd_per_price - commission
                kept.append(pos)
            positions = kept

            if not halted and day_pnl + floating <= -p.daily_loss_limit:
                halted = True
                pending_opens = []
                k = fill_index(i)
                kept = []
                for pos in positions:
                    if k <= i:
                        close(pos, i, "daily_stop")
                    else:
                        if pos[3] < 0 or pos[3] > k:
                            pos[3], pos[4] = k, "daily_stop"
                        kept.append(pos)
                positions = kept
        elif not halted and day_pnl <= -p.daily_loss_limit:
            halted = True

        if last_before_gap[i]:
            for pos in positions:
                close(pos, i, "end")
            positions = []
            pending_opens = []
            i += 1
            continue

        if not halted and sig[i] and day_trades < p.max_trades_per_day:
            direction = sign if m[i] > 0 else -sign
            open_count = len(positions) + len(pending_opens)
            same_side = all(pos[0] == direction for pos in positions) \
                and all(d == direction for _, d in pending_opens)
            price = ai if direction > 0 else bi
            if (open_count < p.max_positions and same_side
                    and ti - last_entry_ms >= gap_ms
                    and ti - last_loss_ms >= cooldown_ms
                    and (open_count == 0 or abs(price - last_entry_price) >= p.add_spacing - 1e-9)):
                k = fill_index(i)
                if k <= i:
                    positions.append([direction, price, ti, -1, ""])
                else:
                    pending_opens.append((k, direction))
                last_entry_ms = ti
                last_entry_price = price
                day_trades += 1
        i += 1
    return result
