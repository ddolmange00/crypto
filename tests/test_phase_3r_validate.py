from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta

from scripts.research.phase_3r_validate import (
    KST,
    find_bot_processes,
    parse_dt,
    scan_entry_links,
    scan_logs,
)


def test_find_bot_processes_only_actual_python_bot():
    ps = "\n".join([
        "55456 Wed May 27 19:05:34 2026 03:13:58 SCREEN -dmS cryptobot bash -lc python3 -u bot.py",
        "55460 Wed May 27 19:05:34 2026 03:13:58 /usr/bin/Python -u bot.py",
        "99999 Wed May 27 19:05:34 2026 00:00:00 rg Python -u bot.py",
    ])

    rows = find_bot_processes(ps)

    assert len(rows) == 1
    assert rows[0]["pid"] == 55460
    assert rows[0]["started_at"].startswith("2026-05-27T19:05:34")


def test_scan_logs_filters_by_process_start(tmp_path):
    log = tmp_path / "bot.log"
    log.write_text(
        "\n".join([
            "2026-05-27 18:00:00 [INFO] bot: [ENTRY-FLOOR] old",
            "2026-05-27 19:06:00 [INFO] bot: [ENTRY-FLOOR] new",
            "2026-05-27 19:07:00 [INFO] bot: TRAIL_LOOSE trail_atr_mult=3.5",
            "2026-05-27 19:08:00 [INFO] bot: secured-BE applied",
        ]),
        encoding="utf-8",
    )

    report = scan_logs([log], since=parse_dt("2026-05-27T19:05:34+09:00"))

    assert report["entry_floor"]["found"] is True
    assert report["entry_floor"]["count"] == 1
    assert report["trail_ratchet"]["found"] is True
    assert report["secured_be"]["found"] is True


def test_scan_entry_links_separates_explicit_from_stale_cpv(tmp_path):
    journal = tmp_path / "links.jsonl"
    rows = [
        {
            "linked_ts": "2026-05-27T08:00:00+00:00",
            "decision_ts": "2026-05-27T17:00:00+09:00",
            "symbol": "BTCUSDT",
            "trade_id": "cpv-old",
        },
        {
            "linked_ts": "2026-05-27T10:30:00+00:00",
            "decision_ts": "2026-05-27T19:30:00+09:00",
            "symbol": "ETHUSDT",
            "trade_id": "abc123",
            "match_type": "explicit_decision_ts",
        },
    ]
    journal.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

    report = scan_entry_links(
        journal,
        since=datetime(2026, 5, 27, 19, 5, 34, tzinfo=KST),
    )

    assert report["post_start_links"] == 1
    assert report["explicit_trade_log_links"] == 1
    assert report["stale_cpv_links"] == 0
    assert report["found"] is True


def test_parse_dt_assumes_kst_for_naive_values():
    dt = parse_dt("2026-05-27 19:05:34")

    assert dt == datetime(2026, 5, 27, 19, 5, 34, tzinfo=KST)
    assert parse_dt("2026-05-27T10:05:34+00:00") == dt
