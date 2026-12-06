# Backtest results

**Result: no setting tested makes money once realistic HFM trading costs are applied.
With the near-zero costs seen in the TikTok clip, the same strategy roughly breaks even.**

## What was tested

- **Data:** 1,999,219 real XAUUSD ticks from Dukascopy, 16 to 20 November 2026,
  07:00 to 20:00 UTC each day. Gold ranged from about $3,503 to $3,891 that week, so it
  was an unusually volatile one.
- **Strategy:** the burst scalper in `scalper/backtest.py`, which `mt5/XauScalper.mq5`
  mirrors. 0.01 lot per position.
- **Costs:** three scenarios from `scalper/costs.py`. The two HFM ones are approximations
  taken from public broker reviews.

| Scenario | Spread | Commission | Fill delay | Cost per 0.01-lot trade |
|---|---|---|---|---|
| Video-like | $0.01 | none | none | about $0.01 |
| HFM Zero (approx) | $0.08 | $7 per lot | 100 ms | about $0.15 |
| HFM Premium (approx) | $0.30 | none | 100 ms | about $0.30 |

## The four preset strategies over all five days

These ran with the bot's real safety limits: $10 daily loss limit, 300 entries per day.

| Scenario | Strategy | Trades | Win rate | Net $ | Avg $ per trade | Winning days |
|---|---|---|---|---|---|---|
| Video-like | video_momentum | 1249 | 70% | +1.70 | +0.001 | 3 of 5 |
| Video-like | video_fade | 1190 | 69% | -23.95 | -0.020 | 2 of 5 |
| Video-like | slow_momentum | 677 | 49% | -23.31 | -0.034 | 1 of 5 |
| Video-like | slow_fade | 921 | 50% | -5.75 | -0.006 | 2 of 5 |
| HFM Zero | video_momentum | 364 | 60% | -51.60 | -0.142 | 0 of 5 |
| HFM Zero | video_fade | 282 | 53% | -50.48 | -0.179 | 0 of 5 |
| HFM Zero | slow_momentum | 131 | 40% | -50.65 | -0.387 | 0 of 5 |
| HFM Zero | slow_fade | 492 | 48% | -50.37 | -0.102 | 0 of 5 |
| HFM Premium | video_momentum | 162 | 36% | -49.56 | -0.306 | 0 of 5 |
| HFM Premium | video_fade | 223 | 41% | -50.55 | -0.227 | 0 of 5 |
| HFM Premium | slow_momentum | 79 | 33% | -50.55 | -0.640 | 0 of 5 |
| HFM Premium | slow_fade | 175 | 42% | -50.51 | -0.289 | 0 of 5 |

Under both HFM scenarios every preset hit the $10 daily loss limit on all five days,
which is why each lost almost exactly $50. The limit did its job: without it the losses
would have been several times larger (see the search below).

## Searching for better settings

216 combinations of mode, look-back, trigger, take profit, stop loss and hold time were
tried on the first two days, with no daily limit so the true per-trade result shows. The
five best were then run on the three days they had never seen.

| Scenario | Settings profitable on the search days | Best five on the unseen days |
|---|---|---|
| Video-like | 71 of 216 | all five lost (-$13 to -$105) |
| HFM Zero | 0 of 216 | all five lost (-$124 to -$235) |
| HFM Premium | 0 of 216 | all five lost (-$192 to -$327) |

The full tables are produced by `python scripts/run_backtest.py --sweep --scenario <name>`.

## What this means

- **The strategy has no measurable edge.** The average loss per trade is close to the
  cost of a trade under real costs: about $0.14 to $0.21 on Zero and about $0.32 to
  $0.42 on Premium on the unseen days. That is what trading at random looks like after
  costs.
- **A high win rate is not profit.** Several settings won 60% to 80% of their trades and
  still lost, because the wins are small and the losses are larger.
- **The video's numbers depend on its costs.** With a 1-cent spread and no commission
  the quick-scalp preset breaks even over five days and has winning stretches, so a
  22-second clip of wins is easy to produce. The 71 settings that looked profitable on
  two days all failed on the next three, which is the signature of luck.

## Limits of this test

- Five days is a small sample, and it was a volatile week.
- The ticks are Dukascopy's, not HFM's, and the HFM costs are estimates with a fixed
  spread. Real spreads widen around news.
- Only one family of strategy was tested: reacting to short price bursts. Other ideas
  could behave differently, but they face the same cost per trade.

The next check that matters is stage 3 of `docs/SETUP.md`: MetaTrader's Strategy Tester
on HFM's own tick history, which uses HFM's real recorded spreads.
