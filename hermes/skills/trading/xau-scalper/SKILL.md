---
name: xau-scalper
description: Supervise the XauScalper MetaTrader 5 gold bot - check its health, report results, and tune its settings inside fixed risk limits.
version: 1.0.0
author: Group-1
license: MIT
platforms: [windows]
metadata:
  hermes:
    tags: [Trading, MetaTrader, XAUUSD, Monitoring]
---

# XauScalper supervisor

XauScalper is a MetaTrader 5 Expert Advisor that scalps XAUUSD on this machine. It makes
every trading decision itself, tick by tick. You never place, modify or close trades
directly, and you never touch MetaTrader. Your job is to watch it, explain what it did,
and adjust its settings through one script.

The bot and you share a folder, `<MT5 data folder>\MQL5\Files\XauScalper`:

| File | Written by | Purpose |
|---|---|---|
| `status.txt` | bot, every 5 s | heartbeat, balance, today's result, settings in effect |
| `trades.csv` | bot, per closed trade | entry, exit, net result, exit reason, hold time |
| `params.txt` | you, via the script | settings the bot should use; re-read every 5 s |
| `changes.log` | the script | every change you made and why |

## When to Use

- The owner asks how the gold bot is doing, what it made or lost, or why it stopped.
- A scheduled daily or weekly review.
- The owner asks to stop, resume, or change the bot's behaviour.

## Quick Reference

Run with the terminal tool from this skill's `scripts` folder. Add
`--dir "<path to MQL5\Files\XauScalper>"` if the script cannot find the folder itself.

| Command | What it does |
|---|---|
| `python xau_supervisor.py status` | heartbeat, state, balance, today's numbers |
| `python xau_supervisor.py report --days 1` | trade statistics, by day, hour and direction |
| `python xau_supervisor.py show` | settings currently requested in `params.txt` |
| `python xau_supervisor.py set key=value --reason "why"` | change one or more settings |
| `python xau_supervisor.py stop --reason "why"` | stop opening new trades |
| `python xau_supervisor.py close-all --reason "why"` | close everything and stop |
| `python xau_supervisor.py resume --reason "why"` | start trading again |

Tunable settings: `mode` (momentum or fade), `window_s`, `trigger`, `min_ticks`,
`add_spacing`, `min_entry_gap_s`, `take_profit`, `stop_loss`, `max_hold_s`, `max_spread`,
`session_start_h`, `session_end_h`, `cooldown_after_loss_s`, `max_positions`, `lots`,
`daily_loss_limit`, `max_trades_per_day`. Distances are dollars of gold price.

## Hard Rules

1. Never raise risk on your own. `lots`, `max_positions`, `stop_loss`, `daily_loss_limit`
   and `max_trades_per_day` may be lowered by you, but raised only when the owner asks
   for that exact change in their own message. The bot also caps each of these at the
   value the owner typed into its input dialog, so a larger value is ignored.
2. Never run `resume` after the bot halted on its daily loss limit or minimum equity.
   Report it and wait for the owner.
3. Never edit `params.txt` by hand and never touch MetaTrader, its files outside this
   folder, or the account.
4. Change at most two settings per review, and only when at least 100 trades have closed
   since the last change. Fewer trades than that is noise.
5. If the heartbeat is stale or the numbers look wrong, change nothing. Report it.
6. Report losses as plainly as gains. Never describe a losing day as anything else.

## Procedure

### Health check
1. Run `status`.
2. A stale heartbeat means MetaTrader is closed, the bot is off the chart, or the server
   is down. Tell the owner; do not try to fix it.

### Daily review
1. Run `status`, then `report --days 1`, then `report --days 7`.
2. Send the owner: balance, today's net result, trade count, win rate, average result per
   trade, worst trade, max drawdown, and whether the bot is running or halted.
3. Compare the average result per trade with the cost per trade. If the average is
   negative across 7 days, say so directly.

### Weekly tuning
1. Run `report --days 7` and read `changes.log` for what was changed before and why.
2. Look for one clear pattern backed by at least 100 trades, for example:
   - an hour that loses consistently: narrow `session_start_h` / `session_end_h`
   - most exits are `time` with small losses: the burst is not continuing, so raise
     `trigger` or try the other `mode`
   - most losses are `sl` right after entry: raise `trigger` or `cooldown_after_loss_s`
   - trades taken at wide spread lose: lower `max_spread`
3. Make the change with `set ... --reason "<the evidence>"`.
4. Tell the owner what you changed, the evidence, and what would make you undo it.
5. If the last change made results worse over 100+ trades, revert it and say so.

### Owner asks to stop or close
Run `stop` or `close-all` immediately, then confirm with `status`.

## Pitfalls

- A week of profit is not proof of an edge. Scalping results swing widely; say how many
  trades the conclusion rests on.
- Results on a demo account usually look better than live ones because demo fills are
  ideal. Say which kind of account the numbers come from if the owner has told you.
- Times in the files are broker server time, not the owner's local time.
- `set` rejects values outside its bounds; that is deliberate. Do not look for a way around it.

## Verification

After any `set`, `stop`, `resume` or `close-all`, wait 10 seconds and run `status`: the
"Settings in effect" line and the state must show the change. If they do not, the bot is
not reading the file - report that instead of retrying.
