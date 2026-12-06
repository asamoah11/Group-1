#!/usr/bin/env python3
"""Supervisor for the XauScalper MetaTrader 5 bot.

The bot writes status.txt and trades.csv into <MT5 data folder>/MQL5/Files/XauScalper
and reads params.txt from the same folder every 5 seconds. This script is the
only thing that should write params.txt. It needs nothing beyond the Python
standard library.

    xau_supervisor.py status              current state of the bot
    xau_supervisor.py report --days 1     trade statistics
    xau_supervisor.py check               prints only when something is wrong
    xau_supervisor.py show                params currently requested
    xau_supervisor.py set trigger=0.3 --reason "..."   change tunables
    xau_supervisor.py stop | resume | close-all

The folder is taken from --dir, then XAU_SCALPER_DIR, then found under
%APPDATA%/MetaQuotes/Terminal/*/MQL5/Files/XauScalper.

The bot enforces its own ceilings on lot size, position count, stop distance
and daily loss limit from the values typed into its input dialog. The bounds
below are a second, narrower fence for automated changes.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import glob
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

FOLDER = "XauScalper"
STALE_AFTER_S = 90
ERROR_FRESH_S = 600
REPEAT_ALERT_S = 6 * 3600

# key: (type, low, high). Risk keys (lots, max_positions, stop_loss,
# daily_loss_limit, max_trades_per_day, max_spread) are additionally capped by
# the bot at the values in its input dialog.
BOUNDS: dict[str, tuple[type, float, float]] = {
    "enabled": (int, 0, 1),
    "close_all": (int, 0, 1),
    "lots": (float, 0.01, 0.05),
    "max_positions": (int, 1, 3),
    "window_s": (float, 0.5, 60.0),
    "trigger": (float, 0.05, 5.0),
    "min_ticks": (int, 1, 50),
    "add_spacing": (float, 0.0, 2.0),
    "min_entry_gap_s": (float, 0.5, 600.0),
    "take_profit": (float, 0.05, 10.0),
    "stop_loss": (float, 0.10, 5.0),
    "max_hold_s": (float, 0.0, 3600.0),
    "max_spread": (float, 0.01, 0.50),
    "session_start_h": (int, 0, 24),
    "session_end_h": (int, 0, 24),
    "daily_loss_limit": (float, 1.0, 50.0),
    "max_trades_per_day": (int, 0, 500),
    "cooldown_after_loss_s": (float, 0.0, 3600.0),
}
MODES = ("momentum", "fade")


def find_dir(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    env = os.environ.get("XAU_SCALPER_DIR")
    if env:
        return Path(env)
    appdata = os.environ.get("APPDATA")
    if appdata:
        hits = glob.glob(os.path.join(appdata, "MetaQuotes", "Terminal", "*", "MQL5", "Files", FOLDER))
        if hits:
            # Several terminals may be installed: use the one written to most recently.
            return Path(max(hits, key=lambda h: os.path.getmtime(h)))
    raise SystemExit(
        "Cannot find the XauScalper folder. Pass --dir or set XAU_SCALPER_DIR to "
        "<MT5 data folder>\\MQL5\\Files\\XauScalper (in MetaTrader: File > Open Data Folder).")


def read_kv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        out[key.strip().lower()] = val.strip()
    return out


def write_params(folder: Path, params: dict[str, str]) -> None:
    lines = ["# Written by xau_supervisor.py. The bot re-reads this file every 5 seconds."]
    lines += [f"{k}={v}" for k, v in sorted(params.items())]
    tmp = folder / "params.txt.tmp"
    tmp.write_text("\n".join(lines) + "\n", encoding="ascii")
    os.replace(tmp, folder / "params.txt")


def log_change(folder: Path, text: str) -> None:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    with open(folder / "changes.log", "a", encoding="utf-8") as f:
        f.write(f"{stamp}  {text}\n")


def validate(key: str, raw: str) -> str:
    key = key.strip().lower()
    raw = raw.strip().lower()
    if key == "mode":
        if raw not in MODES:
            raise SystemExit(f"mode must be one of {MODES}")
        return raw
    if key not in BOUNDS:
        raise SystemExit(f"unknown setting {key!r}. Allowed: mode, {', '.join(sorted(BOUNDS))}")
    kind, lo, hi = BOUNDS[key]
    try:
        val = kind(float(raw))
    except ValueError:
        raise SystemExit(f"{key} needs a number, got {raw!r}")
    if not lo <= val <= hi:
        raise SystemExit(f"{key}={val} is outside the allowed range {lo} to {hi}")
    return str(val) if kind is int else f"{val:g}"


def read_trades(folder: Path) -> list[dict]:
    path = folder / "trades.csv"
    if not path.exists():
        return []
    rows = []
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        for r in csv.DictReader(f):
            try:
                rows.append({
                    "time": dt.datetime.strptime(r["close_time"], "%Y.%m.%d %H:%M:%S"),
                    "direction": r["direction"],
                    "lots": float(r["lots"]),
                    "entry": float(r["entry"]),
                    "exit": float(r["exit"]),
                    "net": float(r["net"]),
                    "reason": r["reason"],
                    "hold_s": float(r["hold_s"]),
                    "balance": float(r["balance"]),
                })
            except (KeyError, ValueError):
                continue
    return rows


def stats(rows: list[dict]) -> dict:
    n = len(rows)
    if n == 0:
        return {"trades": 0}
    wins = [r["net"] for r in rows if r["net"] > 0]
    losses = [r["net"] for r in rows if r["net"] < 0]
    equity = peak = drawdown = 0.0
    for r in rows:
        equity += r["net"]
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    reasons: dict[str, int] = defaultdict(int)
    for r in rows:
        reasons[r["reason"]] += 1
    return {
        "trades": n,
        "net": sum(r["net"] for r in rows),
        "win_rate": len(wins) / n,
        "avg_trade": sum(r["net"] for r in rows) / n,
        "avg_win": sum(wins) / len(wins) if wins else 0.0,
        "avg_loss": sum(losses) / len(losses) if losses else 0.0,
        "profit_factor": (sum(wins) / -sum(losses)) if losses else float("inf"),
        "worst_trade": min(r["net"] for r in rows),
        "max_drawdown": drawdown,
        "avg_hold_s": sum(r["hold_s"] for r in rows) / n,
        "exits": dict(reasons),
    }


def format_stats(title: str, s: dict) -> str:
    if s["trades"] == 0:
        return f"{title}: no closed trades"
    exits = ", ".join(f"{k} {v}" for k, v in sorted(s["exits"].items()))
    return (
        f"{title}: {s['trades']} trades, net {s['net']:+.2f}, win rate {s['win_rate']:.0%}, "
        f"average {s['avg_trade']:+.3f} per trade\n"
        f"  average win {s['avg_win']:+.2f}, average loss {s['avg_loss']:+.2f}, "
        f"profit factor {s['profit_factor']:.2f}\n"
        f"  worst trade {s['worst_trade']:+.2f}, max drawdown {s['max_drawdown']:.2f}, "
        f"average hold {s['avg_hold_s']:.0f}s\n"
        f"  exits: {exits}"
    )


def status_age_s(folder: Path) -> float | None:
    path = folder / "status.txt"
    return time.time() - path.stat().st_mtime if path.exists() else None


def cmd_status(folder: Path, _args) -> int:
    st = read_kv(folder / "status.txt")
    if not st:
        print("No status.txt yet: the bot has not run in this MetaTrader terminal.")
        return 1
    age = status_age_s(folder)
    fresh = "live" if age is not None and age < STALE_AFTER_S else f"STALE, last update {age:.0f}s ago"
    print(f"Bot heartbeat: {fresh} (server time {st.get('updated', '?')})")
    print(f"State: {st.get('state', '?')}")
    print(f"Account {st.get('account', '?')} on {st.get('symbol', '?')}: "
          f"balance {st.get('balance', '?')}, equity {st.get('equity', '?')}")
    print(f"Today: realized {st.get('day_realized', '?')}, floating {st.get('day_floating', '?')}, "
          f"entries {st.get('day_trades', '?')} of {st.get('max_trades_per_day', '?')}, "
          f"open positions {st.get('open_positions', '?')}")
    print(f"Spread now {st.get('spread', '?')} (max {st.get('max_spread', '?')})")
    print("Settings in effect: " + ", ".join(
        f"{k}={st[k]}" for k in ("mode", "lots", "max_positions", "window_s", "trigger", "take_profit",
                                  "stop_loss", "max_hold_s", "daily_loss_limit") if k in st))
    if st.get("last_error"):
        print(f"Last error: {st['last_error']}")
    return 0


def cmd_report(folder: Path, args) -> int:
    rows = read_trades(folder)
    if not rows:
        print("No closed trades logged yet.")
        return 0
    last = max(r["time"] for r in rows)
    since = (last - dt.timedelta(days=args.days - 1)).replace(hour=0, minute=0, second=0)
    rows = [r for r in rows if r["time"] >= since]
    print(format_stats(f"Last {args.days} day(s) to {last:%Y-%m-%d %H:%M} server time", stats(rows)))
    by_day: dict[dt.date, list[dict]] = defaultdict(list)
    by_hour: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        by_day[r["time"].date()].append(r)
        by_hour[r["time"].hour].append(r)
    if len(by_day) > 1:
        print("\nBy day:")
        for day in sorted(by_day):
            s = stats(by_day[day])
            print(f"  {day}: {s['trades']} trades, net {s['net']:+.2f}, win rate {s['win_rate']:.0%}")
    print("\nBy server hour:")
    for hour in sorted(by_hour):
        s = stats(by_hour[hour])
        print(f"  {hour:02d}h: {s['trades']} trades, net {s['net']:+.2f}, average {s['avg_trade']:+.3f}")
    for name in ("buy", "sell"):
        side = [r for r in rows if r["direction"] == name]
        if side:
            s = stats(side)
            print(f"\n{name.capitalize()} trades: {s['trades']}, net {s['net']:+.2f}, win rate {s['win_rate']:.0%}")
    return 0


def find_problems(folder: Path) -> list[str]:
    problems = []
    st = read_kv(folder / "status.txt")
    age = status_age_s(folder)
    if not st:
        return ["The bot has never written a status file in this terminal."]
    if age is not None and age > STALE_AFTER_S:
        problems.append("No heartbeat from the bot. MetaTrader may be closed or the bot "
                        "removed from the chart.")
    state = st.get("state", "")
    if state.startswith("halted") or state.startswith("stopped"):
        problems.append(f"Bot is {state}.")
    try:
        error_age = int(st.get("updated_unix", "0")) - int(st.get("last_error_unix", "0"))
    except ValueError:
        error_age = 0
    if st.get("last_error") and error_age < ERROR_FRESH_S:
        problems.append(f"Recent error from the bot: {st['last_error']}")
    return problems


def cmd_check(folder: Path, _args) -> int:
    """Watchdog: silent when all is well, and it reports each problem once.

    The same set of problems is repeated only after REPEAT_ALERT_S, so a bot
    that is halted for the day does not send a message every few minutes.
    """
    problems = find_problems(folder)
    state_file = folder / "watchdog_state.txt"
    signature = " | ".join(problems)
    previous, when = "", 0.0
    if state_file.exists():
        previous = state_file.read_text(encoding="utf-8", errors="replace").strip()
        when = state_file.stat().st_mtime
    if signature == previous and time.time() - when < REPEAT_ALERT_S:
        return 0
    state_file.write_text(signature, encoding="utf-8")
    if problems:
        st = read_kv(folder / "status.txt")
        print("XauScalper alert\n" + "\n".join(f"- {p}" for p in problems))
        if st:
            print(f"Balance {st.get('balance', '?')}, today's realized result {st.get('day_realized', '?')}.")
    elif previous:
        print("XauScalper is running normally again.")
    return 0


def cmd_show(folder: Path, _args) -> int:
    params = read_kv(folder / "params.txt")
    if not params:
        print("params.txt is empty: the bot is using the values from its input dialog.")
    for k, v in sorted(params.items()):
        print(f"{k}={v}")
    return 0


def cmd_set(folder: Path, args) -> int:
    params = read_kv(folder / "params.txt")
    changes = []
    for pair in args.pairs:
        if "=" not in pair:
            raise SystemExit(f"expected key=value, got {pair!r}")
        key, raw = pair.split("=", 1)
        key = key.strip().lower()
        val = validate(key, raw)
        if params.get(key) != val:
            changes.append(f"{key}: {params.get(key, '(input value)')} -> {val}")
            params[key] = val
    if not changes:
        print("Nothing to change.")
        return 0
    write_params(folder, params)
    log_change(folder, "; ".join(changes) + f"  | reason: {args.reason}")
    print("Changed " + "; ".join(changes))
    return 0


def set_flags(folder: Path, reason: str, **flags: int) -> None:
    params = read_kv(folder / "params.txt")
    for k, v in flags.items():
        params[k] = str(v)
    write_params(folder, params)
    log_change(folder, ", ".join(f"{k}={v}" for k, v in flags.items()) + f"  | reason: {reason}")


def cmd_stop(folder: Path, args) -> int:
    set_flags(folder, args.reason, enabled=0)
    print("Bot told to stop opening trades. Open positions still exit by their own rules.")
    return 0


def cmd_resume(folder: Path, args) -> int:
    set_flags(folder, args.reason, enabled=1, close_all=0)
    print("Bot told to resume trading.")
    return 0


def cmd_close_all(folder: Path, args) -> int:
    set_flags(folder, args.reason, enabled=0, close_all=1)
    print("Bot told to close every position and stop. Use resume to start again.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Supervisor for the XauScalper MT5 bot")
    ap.add_argument("--dir", help="path to MQL5/Files/XauScalper")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    rp = sub.add_parser("report")
    rp.add_argument("--days", type=int, default=1)
    rp.set_defaults(fn=cmd_report)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    sub.add_parser("show").set_defaults(fn=cmd_show)
    sp = sub.add_parser("set")
    sp.add_argument("pairs", nargs="+", metavar="key=value")
    sp.add_argument("--reason", required=True, help="why this change is being made")
    sp.set_defaults(fn=cmd_set)
    for name, fn in (("stop", cmd_stop), ("resume", cmd_resume), ("close-all", cmd_close_all)):
        p = sub.add_parser(name)
        p.add_argument("--reason", default="manual")
        p.set_defaults(fn=fn)
    args = ap.parse_args(argv)
    folder = find_dir(args.dir)
    if not folder.is_dir():
        raise SystemExit(f"{folder} does not exist. Start the bot once so it creates the folder.")
    return args.fn(folder, args)


if __name__ == "__main__":
    sys.exit(main())
