#!/usr/bin/env python3
"""Hermes script-only cron job: speak up only when the trading bot needs attention.

Copy this file and xau_supervisor.py into the Hermes scripts folder, then:

    hermes cron create "every 5m" --no-agent --script xau_watchdog.py \
        --deliver telegram --name "xau-watchdog"

Empty output means a silent tick, so nothing is sent while the bot is healthy.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import xau_supervisor  # noqa: E402

if __name__ == "__main__":
    sys.exit(xau_supervisor.main(["check"]))
