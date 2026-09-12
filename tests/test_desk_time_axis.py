"""S16-b Desk 시간축·KST 달력일 결측 계약."""
from __future__ import annotations

import inspect
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import scripts.ops.desk_data as desk_data
import scripts.ops.crypto_desk as crypto_desk


_MISSING_DISPLAY = "— / 계측 없음"


def _ui_source() -> str:
    return crypto_desk._DESK_SHELL_PATH.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("before", "after", "before_zone", "after_zone", "before_dst", "after_dst"),
    [
        (
            datetime(2026, 3, 8, 6, 59, tzinfo=timezone.utc),
            datetime(2026, 3, 8, 7, 0, tzinfo=timezone.utc),
            "EST", "EDT", False, True,
        ),
        (
            datetime(2026, 11, 1, 5, 59, tzinfo=timezone.utc),
            datetime(2026, 11, 1, 6, 0, tzinfo=timezone.utc),
            "EDT", "EST", True, False,
        ),
    ],
)
def test_desk_time_axis_uses_new_york_dst_boundaries(
    before, after, before_zone, after_zone, before_dst, after_dst,
):
    """3월·11월 전환은 고정 오프셋이 아니라 S02 America/New_York SSOT를 따른다."""
    before_axis = desk_data._desk_time_axis(before)
    after_axis = desk_data._desk_time_axis(after)

    assert (before_axis["et_zone"], after_axis["et_zone"]) == (before_zone, after_zone)
    assert (before_axis["dst"], after_axis["dst"]) == (before_dst, after_dst)
    assert before_axis["dst_label"] == ("DST 적용" if before_dst else "DST 미적용")
    assert after_axis["dst_label"] == ("DST 적용" if after_dst else "DST 미적용")
    assert before_axis["kst_display"].endswith("KST")
    assert "to_new_york" in inspect.getsource(desk_data._desk_time_axis)


def test_calendar_and_macro_release_publish_the_shared_time_axis():
    scheduled = "2026-03-08T07:00:00+00:00"
    calendar = [{"kind": "cpi", "label": "미국 CPI", "at_utc": scheduled}]
    release = [{
        "kind": "cpi",
        "scheduled_at_utc": scheduled,
        "official_scheduled_at_utc": scheduled,
        "released_at_utc": "2026-03-08T07:00:03+00:00",
    }]

    decorated = desk_data._calendar_with_releases(calendar, release)[0]
    projected = desk_data._macro_surface_rows(release)[0]

    assert decorated["time_axis"]["et_zone"] == "EDT"
    assert decorated["official_time_axis"]["dst_label"] == "DST 적용"
    assert projected["time_axis"]["kst_display"] == "2026-03-08 16:00 KST"


class _TimestampProjectionReader:
    def v3_status(self) -> dict:
        return {
            "gate_telemetry": {
                "available": True,
                "recent": [{
                    "ts": "2026-09-08T05:12:34+00:00",
                    "decision": "deny",
                    "strategy_id": "A6",
                    "regime": "trend",
                    "reasons": [],
                }],
                "by_reason": [],
                "by_decision": [],
            },
            "scenarios": {},
            "calibration": {},
            "liveness": {},
        }

    def risk_decisions_summary(self) -> dict:
        return {
            "available": True,
            "recent": [{
                "ts": "2026-09-08T05:12:34+00:00",
                "lane": "entry",
                "verdict": "deny",
                "symbol": "BTCUSDT",
                "reasons": [],
            }],
        }

    def v3_decisions(self, _limit: int) -> dict:
        return {
            "decisions": [{
                "ts": "2026-09-08T05:12:34+00:00",
                "position_id": "scenario:leg:BTCUSDT:long",
                "situation": "trend_alive",
                "action": "hold",
                "reason": "hold",
            }],
        }


def test_recent_payload_timestamps_are_complete_aware_instants():
    projected = desk_data.trade_extras(_TimestampProjectionReader())

    for row in (
        projected["risk"]["recent"][0],
        projected["gate"]["recent"][0],
        projected["decisions"][0],
    ):
        instant = datetime.fromisoformat(row["ts"])
        assert instant.utcoffset() is not None
        assert row["ts"] == "2026-09-08T05:12:34+00:00"

    source = inspect.getsource(desk_data.trade_extras)
    assert not re.search(r'"ts"\s*:\s*str\([^\n]+\)\s*\[[^\]]*:[^\]]*\]', source)


def test_us_market_renders_row_source_time_separately_from_query_time():
    ui = _ui_source()

    assert "원천 ${timeAxisText(r0.source_time)}" in ui
    assert "timeAuditFold(r0.source_time, r0.name" in ui
    assert "조회 시각 ${timeAxisText(m.us_market_time)}" in ui
    assert "timeAuditFold(m.us_market_time, '미국 시장')" not in ui


def test_us_index_keeps_primary_and_futures_source_times(monkeypatch):
    primary_axis = desk_data._desk_time_axis("2026-09-05T20:00:00+00:00")
    futures_axis = desk_data._desk_time_axis("2026-09-08T05:12:34+00:00")

    monkeypatch.setattr(desk_data, "_YAHOO", (("^GSPC", "S&P 500"),))
    monkeypatch.setattr(desk_data, "_FUTURES", {"^GSPC": "ES=F"})
    monkeypatch.setattr(
        desk_data,
        "_yahoo_quote",
        lambda ticker: {
            "price": 6500.0 if ticker == "^GSPC" else 6510.0,
            "change_pct": 0.5,
            "session_day": "2026-09-05",
            "market_open": False,
            "source_time": primary_axis if ticker == "^GSPC" else futures_axis,
        },
    )

    row = desk_data._us_indices()[0]

    assert row["source_time"] == primary_axis
    assert row["futures"]["source_time"] == futures_axis


def test_fmt_desk_time_rejects_naive_strings_but_accepts_aware_instants():
    node = shutil.which("node")
    if not node:
        pytest.skip("node 미설치 — JS 시간 포맷터 실행 검사 생략")
    ui = _ui_source()
    start = ui.index("function fmtDeskTime(")
    end = ui.index("\nfunction minsSince(", start)
    formatter = ui[start:end]
    probe = (
        f"const MISSING_DISPLAY = {json.dumps(_MISSING_DISPLAY, ensure_ascii=False)};\n"
        f"{formatter}\n"
        "console.log(JSON.stringify(["
        "fmtDeskTime('2026-09-08 05:12'),"
        "fmtDeskTime('2026-09-08T05:12:00+00:00')"
        "]));"
    )

    proc = subprocess.run(
        [node, "-e", probe], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
    )

    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == [_MISSING_DISPLAY, "2026-09-08 14:12 KST"]


def test_recent_performance_distinguishes_pre_ledger_missing_from_observed_zero():
    rows = [
        {"date": "2026-09-06", "count": 1, "net_r_sum": 0.5},
        {"date": "2026-09-08", "count": 2, "net_r_sum": 1.25},
    ]

    result = desk_data.kst_calendar_performance_days(
        rows, end_day="2026-09-08", days=4
    )

    assert [row["date"] for row in result] == [
        "2026-09-08", "2026-09-07", "2026-09-06", "2026-09-05",
    ]
    assert [row["count"] for row in result] == [2, 0, 1, None]
    assert [row["net_r_sum"] for row in result] == [1.25, 0.0, 0.5, None]
    assert [row["observed_zero"] for row in result] == [False, True, False, False]

    ui = _ui_source()
    assert "calendarMetricDisplay(row,'count'" in ui
    assert "calendarMetricDisplay(row,'net_r_sum'" in ui
    assert "row.observed_zero === true" in ui
    assert "관측 0" in ui


def test_kst_calendar_pnl_fills_only_after_the_first_ledger_day():
    pnl = desk_data.kst_calendar_pnl_days(
        [
            {"date": "2026-09-06", "pnl": 1.0, "cumulative": 1.0, "segment": "win"},
            {"date": "2026-09-08", "pnl": -0.25, "cumulative": 0.75, "segment": "loss"},
        ],
        end_day="2026-09-08",
        limit=4,
    )

    assert [row["date"] for row in pnl] == ["2026-09-06", "2026-09-07", "2026-09-08"]
    assert pnl[1] == {
        "date": "2026-09-07",
        "pnl": 0.0,
        "cumulative": 1.0,
        "segment": None,
        "observed_zero": True,
    }
    ui = _ui_source()
    assert "if (dateOnly) return arr.slice(-days);" in ui
    assert "KST 달력일별 실현손익" in ui
    assert "d.observed_zero === true ? ' · 관측 0'" in ui


def test_ui_has_one_kst_formatter_and_limits_utc_to_the_audit_fold():
    ui = _ui_source()

    assert "function fmtDeskTime(" in ui
    assert "fmtUtcShort" not in ui and "minsSinceUtc" not in ui
    assert "timeZone: 'Asia/Seoul'" in ui
    assert "function timeAxisText(" in ui
    assert "DST 적용" in inspect.getsource(desk_data._desk_time_axis)
    assert "원천·시각·결측 감사" in ui and "UTC 원문" in ui
    for visible_utc_label in ("(UTC)", "시각 UTC", "UTC 기준"):
        assert visible_utc_label not in ui
