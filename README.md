# XAUUSD scalping bot for MetaTrader 5, with a Hermes supervisor

An automated gold (XAUUSD) scalper for an HFM MetaTrader 5 account, a backtester that
checks it against real tick data and real trading costs, and a Hermes Agent skill that
monitors the bot and reports to you.

## How it fits together

```
MetaTrader 5 on a Windows server
  mt5/XauScalper.mq5        the bot: reads every tick, opens and closes trades,
                            enforces stop loss, daily loss limit and kill switch
        |  status.txt, trades.csv            ^  params.txt
        v                                    |
Hermes Agent (same server)
  hermes/skills/trading/xau-scalper          reads results, sends reports and alerts
                                             to Telegram, tunes settings within limits
```

The bot makes every trading decision in plain code, because a scalp lasts seconds and an
AI model takes seconds to answer. Hermes handles the slow work: watching, explaining and
adjusting.

## What the bot does

- Watches for a burst: the gold price moving at least `Trigger` dollars within
  `WindowSec` seconds.
- Opens a 0.01-lot position with the burst (Momentum mode) or against it (Fade mode),
  stacking up to three in the same direction.
- Closes each position at a small take profit, a stop loss, or a time limit.
- Stops trading for the day at the daily loss limit, and skips trades when the spread is
  wide or the session is closed.

## Read this before using real money

- No setting in this repository is proven profitable. See `docs/BACKTEST.md` for what
  the tests on real gold ticks showed.
- The cost of each trade (spread plus commission) is about as large as the profit a
  quick scalp aims for. A strategy that looks excellent with a 1-cent spread can lose
  steadily with a real one.
- Run stages 3 and 4 of `docs/SETUP.md` (HFM's own price history, then a demo account)
  before any live trading, and only risk money you can afford to lose.

## Repository layout

| Path | What it is |
|---|---|
| `mt5/XauScalper.mq5` | The MetaTrader 5 Expert Advisor |
| `scalper/` | Python reference of the same strategy, and the tick backtester |
| `scripts/download_ticks.py` | Downloads historical XAUUSD ticks from Dukascopy |
| `scripts/run_backtest.py` | Runs the strategy under different cost scenarios |
| `hermes/` | Hermes skill, supervisor script and watchdog |
| `docs/SETUP.md` | Step-by-step installation on the Windows server |
| `docs/BACKTEST.md` | Backtest results and what they mean |
| `tests/` | Tests for the backtester and the supervisor |

## Running the backtest

```bash
pip install numpy pandas pytest
python scripts/download_ticks.py 2026-11-16 2026-11-20 7 19   # dates, then UTC hours
python scripts/run_backtest.py                 # presets under each cost scenario
python scripts/run_backtest.py --sweep         # search settings, verify on unseen days
python -m pytest tests
```

To test against HFM's own ticks, export them from MetaTrader (**View > Symbols > Ticks >
Export**) and run `python scripts/run_backtest.py --csv ticks.csv`.

The cost scenarios in `scalper/costs.py` are approximations of HFM's Zero and Premium
accounts. Check the live spread and commission in your own terminal and edit them.
