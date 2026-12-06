import os
import sys
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "hermes" / "skills" / "trading" / "xau-scalper" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import xau_supervisor as sup  # noqa: E402

STATUS = """updated=2026.12.07 10:00:05
updated_unix=1796637605
symbol=XAUUSD
account=123456
state=running
balance=1000.00
equity=1000.40
day_realized=1.20
day_floating=0.40
day_trades=14
open_positions=2
spread=0.12
mode=momentum
lots=0.01
max_positions=3
trigger=0.25
take_profit=0.20
stop_loss=0.60
max_hold_s=30.0
max_spread=0.35
daily_loss_limit=10.00
max_trades_per_day=300
last_error=
last_error_unix=0
"""

TRADES = """close_time,position,direction,lots,entry,exit,net,reason,hold_s,balance
2026.12.07 09:10:01,1,buy,0.01,3600.10,3600.32,0.22,tp,4.0,1000.22
2026.12.07 09:12:30,2,sell,0.01,3601.00,3601.62,-0.62,sl,11.5,999.60
2026.12.07 10:02:11,3,buy,0.01,3602.00,3602.21,0.21,tp,3.2,999.81
"""


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "status.txt").write_text(STATUS)
    (tmp_path / "trades.csv").write_text(TRADES)
    return tmp_path


def run(folder, *argv):
    return sup.main(["--dir", str(folder), *argv])


def test_status_and_report(folder, capsys):
    assert run(folder, "status") == 0
    out = capsys.readouterr().out
    assert "live" in out and "balance 1000.00" in out
    assert run(folder, "report", "--days", "1") == 0
    out = capsys.readouterr().out
    assert "3 trades" in out and "net -0.19" in out and "win rate 67%" in out


def test_set_validates_and_logs(folder, capsys):
    run(folder, "set", "trigger=0.3", "mode=fade", "--reason", "test")
    params = sup.read_kv(folder / "params.txt")
    assert params == {"trigger": "0.3", "mode": "fade"}
    assert "trigger: (input value) -> 0.3" in (folder / "changes.log").read_text()
    with pytest.raises(SystemExit):
        run(folder, "set", "lots=1.0", "--reason", "too big")
    with pytest.raises(SystemExit):
        run(folder, "set", "leverage=500", "--reason", "unknown key")
    assert sup.read_kv(folder / "params.txt") == params


def test_stop_resume_close_all(folder):
    run(folder, "stop")
    assert sup.read_kv(folder / "params.txt")["enabled"] == "0"
    run(folder, "close-all")
    assert sup.read_kv(folder / "params.txt")["close_all"] == "1"
    run(folder, "resume")
    params = sup.read_kv(folder / "params.txt")
    assert params["enabled"] == "1" and params["close_all"] == "0"


def test_check_is_silent_when_healthy(folder, capsys):
    run(folder, "check")
    assert capsys.readouterr().out == ""


def test_check_alerts_once_then_reports_recovery(folder, capsys):
    (folder / "status.txt").write_text(STATUS.replace("state=running", "state=halted today: daily loss limit reached"))
    run(folder, "check")
    assert "halted today" in capsys.readouterr().out
    run(folder, "check")
    assert capsys.readouterr().out == ""            # same problem: not repeated
    (folder / "status.txt").write_text(STATUS)
    run(folder, "check")
    assert "running normally again" in capsys.readouterr().out


def test_check_flags_stale_heartbeat_and_fresh_errors(folder, capsys):
    old = time.time() - 600
    os.utime(folder / "status.txt", (old, old))
    run(folder, "check")
    assert "No heartbeat" in capsys.readouterr().out
    (folder / "status.txt").write_text(
        STATUS.replace("last_error=", "last_error=open failed: 10019 No money")
              .replace("last_error_unix=0", "last_error_unix=1796637600"))
    run(folder, "check")
    assert "No money" in capsys.readouterr().out
    # The same error ten minutes later is no longer fresh.
    (folder / "status.txt").write_text(
        STATUS.replace("last_error=", "last_error=open failed: 10019 No money")
              .replace("last_error_unix=0", "last_error_unix=1796630000"))
    assert not sup.find_problems(folder)
