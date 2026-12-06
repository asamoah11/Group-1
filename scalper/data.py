"""Tick data loading.

Ticks are three aligned arrays: t_ms (epoch milliseconds, UTC), bid, ask.
Sources:
  * data/ticks/XAUUSD_YYYY-MM-DD.npz written by scripts/download_ticks.py
  * a tick CSV exported from MetaTrader 5 (Symbols -> Ticks -> Export)
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "ticks"


def available_days(data_dir: Path = DATA_DIR) -> list[str]:
    return sorted(p.stem.split("_", 1)[1] for p in data_dir.glob("XAUUSD_*.npz"))


def load_ticks(day: str, data_dir: Path = DATA_DIR):
    d = np.load(data_dir / f"XAUUSD_{day}.npz")
    return d["t_ms"].astype(np.int64), d["bid"].astype(np.float64), d["ask"].astype(np.float64)


def load_days(days: list[str], data_dir: Path = DATA_DIR):
    parts = [load_ticks(day, data_dir) for day in days]
    t = np.concatenate([p[0] for p in parts])
    bid = np.concatenate([p[1] for p in parts])
    ask = np.concatenate([p[2] for p in parts])
    order = np.argsort(t, kind="stable")
    return t[order], bid[order], ask[order]


def load_mt5_csv(path: str | Path):
    """Load a tick export from MetaTrader 5.

    Expected tab-separated columns: <DATE> <TIME> <BID> <ASK> ... with dates
    like 2026.11.10 and times like 13:00:00.123. Rows where only one side
    changed carry an empty value for the other side; those are forward-filled.
    """
    import pandas as pd

    df = pd.read_csv(path, sep="\t")
    df.columns = [c.strip("<>").lower() for c in df.columns]
    stamp = pd.to_datetime(df["date"] + " " + df["time"], format="%Y.%m.%d %H:%M:%S.%f")
    bid = df["bid"].ffill()
    ask = df["ask"].ffill()
    keep = bid.notna() & ask.notna()
    epoch = dt.datetime(1970, 1, 1)
    t_ms = ((stamp[keep] - epoch) // pd.Timedelta(milliseconds=1)).to_numpy(dtype=np.int64)
    return t_ms, bid[keep].to_numpy(dtype=np.float64), ask[keep].to_numpy(dtype=np.float64)


def synthetic_ticks(seconds: int = 3600, ticks_per_sec: float = 4.0, start_price: float = 3600.0,
                    vol_per_sqrt_sec: float = 0.06, spread: float = 0.20, seed: int = 1,
                    start_ms: int = 1_762_761_600_000):
    """Random-walk ticks, for tests only. A random walk has no edge by construction."""
    rng = np.random.default_rng(seed)
    n = int(seconds * ticks_per_sec)
    gaps = rng.exponential(1000.0 / ticks_per_sec, n).clip(1, None)
    t = start_ms + np.cumsum(gaps).astype(np.int64)
    steps = rng.normal(0.0, vol_per_sqrt_sec * np.sqrt(gaps / 1000.0))
    mid = np.round(start_price + np.cumsum(steps), 2)
    return t, mid - spread / 2, mid + spread / 2
