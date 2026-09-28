"""Map section of the Korean briefing (PLAN I38-d C90-21): formatting of the kernel dump lines, no subprocess."""

from crypto_research.brief_market import build_market_lines

E8 = 100_000_000
CLOSE_US = 1_790_208_000_000_000  # 2026-09-24T00:00:00Z


def _reading(**overrides):
    reading = {
        "symbol": "BTC",
        "close_us": CLOSE_US,
        "hour_us": CLOSE_US,
        "map": {
            "schema": "crypto.v3.map_dump.v1",
            "close_e8": 84_355 * E8,
            "views": [
                {"lo_e8": 83_450 * E8, "hi_e8": 83_970 * E8, "grade": "MAJOR", "blocking": True},
                {"lo_e8": 86_727 * E8, "hi_e8": 87_385 * E8, "grade": "MINOR", "blocking": False},
            ],
            "active_below": 0,
            "active_above": 1,
            "error": None,
        },
        "lsm": {"trend": {"readings": [
            {"tf": "D1", "direction": "RANGE", "health": "WEAKENING"},
            {"tf": "H4", "direction": "UP", "health": "HEALTHY"},
        ]}},
        "liq": {
            "top_long": [[82_279 * E8, 82_660 * E8, "1", "0"]],
            "top_short": [[89_136 * E8, 89_517 * E8, "0", "1"]],
        },
    }
    reading.update(overrides)
    return reading


def test_map_section_reads_trend_levels_and_liquidation_bins():
    lines = build_market_lines(_reading())
    assert lines[0] == "BTC 84,355 (H4 마감 2026-09-24 00:00 UTC 기준): 추세 H4 상승(양호) · D1 횡보(약화)"
    assert lines[1] == "  가까운 지지 83,450~83,970(MAJOR, 차단) · 저항 86,727~87,385(MINOR, 비차단)"
    assert lines[2] == "  청산 밀집 — 아래(롱 청산) 82,279~82,660 / 위(숏 청산) 89,136~89,517"


def test_a_dump_error_is_reported_not_guessed():
    reading = _reading(map={"schema": "crypto.v3.map_dump.v1", "error": "not collected", "views": []})
    assert build_market_lines(reading) == ["BTC 지도: 산출 불가 (not collected)"]
    assert build_market_lines(_reading(error="dump exit 2")) == ["BTC 지도: 산출 불가 (dump exit 2)"]
