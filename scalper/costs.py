"""Cost scenarios and strategy presets used by the backtest scripts.

The HFM figures are approximations from public broker reviews, which disagree
with each other. Before trusting a result, open the XAUUSD specification in
your own MetaTrader terminal and compare the live spread and commission.
"""
from __future__ import annotations

from .backtest import Costs, Params

SCENARIOS: dict[str, Costs] = {
    # What the TikTok clip showed: positions open 1 cent down, no commission.
    "video": Costs(name="Video-like (1c spread, no commission, instant)",
                   spread_mode="fixed", spread=0.01, commission_per_lot_rt=0.0, latency_ms=0),
    # Raw-spread account: tight spread plus a commission per lot.
    "hfm_zero": Costs(name="HFM Zero, approx (8c spread + $7/lot, 100 ms)",
                      spread_mode="fixed", spread=0.08, commission_per_lot_rt=7.0, latency_ms=100),
    # Standard account: everything is in the spread.
    "hfm_premium": Costs(name="HFM Premium, approx (30c spread, 100 ms)",
                         spread_mode="fixed", spread=0.30, commission_per_lot_rt=0.0, latency_ms=100),
}

PRESETS: dict[str, Params] = {
    # Quick in-and-out on small bursts, stacking up to three, as in the clip.
    "video_momentum": Params(mode="momentum"),
    "video_fade": Params(mode="fade"),
    # Fewer, larger trades: targets several times the cost of a trade.
    "slow_momentum": Params(mode="momentum", max_positions=1, window_s=30.0, trigger=1.0,
                            take_profit=2.0, stop_loss=2.0, max_hold_s=600.0,
                            cooldown_after_loss_s=60.0),
    "slow_fade": Params(mode="fade", max_positions=1, window_s=30.0, trigger=1.0,
                        take_profit=2.0, stop_loss=2.0, max_hold_s=600.0,
                        cooldown_after_loss_s=60.0),
}
