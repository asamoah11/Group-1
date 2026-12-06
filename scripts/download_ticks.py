#!/usr/bin/env python3
"""Download historical XAUUSD tick data from Dukascopy's public datafeed.

Each hour is one LZMA-compressed file of 20-byte records:
  uint32 ms-offset-in-hour, uint32 ask, uint32 bid, float32 ask_vol, float32 bid_vol
Prices are integers in thousandths of a dollar. Output: one .npz per UTC day in
data/ticks/ with arrays t_ms (epoch milliseconds), bid, ask.

Usage:  python scripts/download_ticks.py 2026-11-02 2026-11-20 [first_hour last_hour]

The optional hours (UTC, inclusive) limit the download to the trading session,
which matters because the feed is slow.
"""
from __future__ import annotations

import datetime as dt
import lzma
import struct
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

BASE = "https://datafeed.dukascopy.com/datafeed/XAUUSD"
OUT = Path(__file__).resolve().parent.parent / "data" / "ticks"
RAW = OUT.parent / "raw"
PRICE_SCALE = 1000.0
REC = struct.Struct(">IIIff")
PAUSE_S = 0.7


def fetch_hour(day: dt.date, hour: int) -> bytes:
    """Fetch one hour file, keeping the raw download so a rerun resumes.

    The feed throttles hard (503s, connection resets, ~10 s per file), so
    requests go one at a time with a growing back-off. Dukascopy months are
    zero-indexed.
    """
    cache = RAW / f"{day.isoformat()}_{hour:02d}.bi5"
    if cache.exists():
        return cache.read_bytes()
    url = f"{BASE}/{day.year}/{day.month - 1:02d}/{day.day:02d}/{hour:02d}h_ticks.bi5"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(15):
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                data = r.read()
            RAW.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(data)
            time.sleep(PAUSE_S)
            return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return b""
            err = f"HTTP {e.code}"
        except Exception as e:  # resets and timeouts are routine on this feed
            err = type(e).__name__
        print(f"  {day} {hour:02d}h attempt {attempt + 1}: {err}", flush=True)
        time.sleep(min(30, 2 * (attempt + 1)))
    raise RuntimeError(f"failed to download {url}")


def decode_hour(raw: bytes, hour_start_ms: int):
    if not raw:
        return None
    data = lzma.decompress(raw)
    n = len(data) // REC.size
    if n == 0:
        return None
    arr = np.frombuffer(data[: n * REC.size], dtype=np.dtype(
        [("ms", ">u4"), ("ask", ">u4"), ("bid", ">u4"), ("av", ">f4"), ("bv", ">f4")]))
    t = hour_start_ms + arr["ms"].astype(np.int64)
    return t, arr["bid"] / PRICE_SCALE, arr["ask"] / PRICE_SCALE


def download_day(day: dt.date, hours: range = range(24)) -> int:
    out = OUT / f"XAUUSD_{day.isoformat()}.npz"
    if out.exists():
        return -1
    day_start = int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp() * 1000)
    raws = []
    for h in range(24):
        if h not in hours:
            raws.append(b"")
            continue
        raws.append(fetch_hour(day, h))
        print(f"  {day} {h:02d}h ok", flush=True)
    parts = [decode_hour(raw, day_start + h * 3_600_000) for h, raw in enumerate(raws)]
    parts = [p for p in parts if p is not None]
    if not parts:
        return 0
    t = np.concatenate([p[0] for p in parts])
    bid = np.concatenate([p[1] for p in parts])
    ask = np.concatenate([p[2] for p in parts])
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, t_ms=t, bid=bid, ask=ask)
    return len(t)


def main() -> None:
    start = dt.date.fromisoformat(sys.argv[1])
    end = dt.date.fromisoformat(sys.argv[2])
    hours = range(int(sys.argv[3]), int(sys.argv[4]) + 1) if len(sys.argv) > 4 else range(24)
    day = start
    while day <= end:
        if day.weekday() != 5:  # market is closed all of Saturday (UTC)
            n = download_day(day, hours)
            print(f"{day} {'cached' if n < 0 else f'{n} ticks'}", flush=True)
        day += dt.timedelta(days=1)


if __name__ == "__main__":
    main()
