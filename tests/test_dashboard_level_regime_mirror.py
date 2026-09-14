"""대시보드 미장 패널이 봇 판정을 **그대로 거울**로 싣는지 (대표님 2026-07-22).

두 가지를 잠근다.

1. **재판정 금지**: 분위수를 대시보드가 자체 임계로 계산하지 않고, 봇이 사이징에 쓰는 그 함수·그 창을
   그대로 호출한다. 과거 사고가 정확히 이 형태였다 — 화면은 VIX 15/20/28, 봇은 20/30 을 써서
   같은 시장을 다르게 말했다.
2. **실시간과 일간의 분리**: FRED VIXCLS 는 일간 발표라 데이터 시각이 이틀 전인데 freshness 만 보면
   FRESH 로 읽혀 현재값으로 오독된다. 실시간 ^VIX 를 주값으로 싣고 FRED 는 별도 키로 구분한다.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.level_regime import (
    DEFAULT_MIN_SAMPLES,
    classify_level_regime,
    daily_levels,
)
from dashboard.crypto_reader import _level_regime_cell

NOW = datetime.now(timezone.utc)


def _store(path, symbol: str, values, *, kind: str = "index", spacing_hours: float = 1.0):
    with sqlite3.connect(path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS macro_observations (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                observed_at REAL NOT NULL, kind TEXT NOT NULL, symbol TEXT NOT NULL,
                value REAL, change_pct REAL, prev_close REAL, event_time REAL,
                session_state TEXT NOT NULL, freshness TEXT NOT NULL
            )
            """
        )
        for index, value in enumerate(values):
            conn.execute(
                "INSERT INTO macro_observations (observed_at, kind, symbol, value,"
                " session_state, freshness) VALUES (?,?,?,?,?,?)",
                (
                    (
                        NOW - timedelta(hours=spacing_hours * (len(values) - index))
                    ).timestamp(),
                    kind, symbol, value, "AFTER_HOURS", "SESSION_CLOSED",
                ),
            )


def test_the_dashboard_reproduces_the_bots_percentile_exactly(tmp_path) -> None:
    """THE MIRROR LOCK: 화면 값이 봇 함수의 출력과 부동소수점까지 같아야 한다.

    실제로 판정이 **나오는** 이력(하루 간격 40일)으로 검증한다 — 둘 다 None 인 경우만 보면
    "같이 침묵하는지"만 확인될 뿐 계산이 일치하는지는 잠기지 않는다.
    """
    path = tmp_path / "macro_observations.sqlite3"
    values = [10.0 + i for i in range(40)]
    _store(path, "^VIX", values, spacing_hours=24.0)  # 하루 간격 = 40일치
    history = [
        ((NOW - timedelta(hours=24.0 * (len(values) - i))).timestamp(), v)
        for i, v in enumerate(values)
    ]

    cell = _level_regime_cell(path, "^VIX", 29.0)
    expected = classify_level_regime("^VIX", 29.0, history)

    assert cell is not None and expected is not None
    assert cell["percentile"] == pytest.approx(expected.percentile)
    assert cell["score"] == pytest.approx(expected.score)
    assert cell["sample_count"] == expected.sample_count == 40
    assert cell["blank_reason"] is None


def test_a_day_of_repolls_is_not_twenty_samples(tmp_path) -> None:
    """실사고 잠금(화면 측): 같은 날 20번 폴링이 화면에서 "20/20" 으로 보여 활성화됐었다.

    행 수를 표본 수로 세면 폴링 주기가 분포로 둔갑한다 — 봇과 화면이 함께 오탐에 빠졌다.
    """
    path = tmp_path / "macro_observations.sqlite3"
    _store(path, "^VIX", [17.05] * 20)  # 헬퍼가 1시간 간격 -> 하루 이내

    cell = _level_regime_cell(path, "^VIX", 17.05)

    assert cell is not None
    assert cell["percentile"] is None
    assert cell["sample_count"] <= 2
    assert "일" in cell["blank_reason"]


def test_thin_history_shows_a_reason_not_a_neutral_number(tmp_path) -> None:
    """표본 부족이면 임의의 중립값을 그리지 않는다 — 봇도 그 구간엔 무반응이기 때문이다.

    숫자를 채우면 "측정된 중립"으로 오독되고, 그것이 오늘 하루 반복된 실패 패턴이다.
    """
    path = tmp_path / "macro_observations.sqlite3"
    _store(path, "^VIX", [10.0, 11.0, 12.0])

    cell = _level_regime_cell(path, "^VIX", 11.0)

    assert cell is not None
    assert cell["percentile"] is None
    assert cell["score"] is None
    # 세 행이 같은/인접 시각이므로 일 단위로는 1~2일에 불과하다.
    assert cell["sample_count"] <= 2
    assert cell["min_samples"] == DEFAULT_MIN_SAMPLES
    assert "판정 대기" in cell["blank_reason"]


def test_the_window_matches_the_bots_window(tmp_path) -> None:
    """창 길이도 봇 상수를 import 해 쓴다 — 화면만 다른 창을 보면 값이 갈린다.

    창 밖 이력을 **서로 다른 30일**로 깐다: leak 시 표본이 min_samples(20)를 넘겨 분위수가
    켜져 버리므로 탄로가 즉각적이다(같은 시각 30행은 일별 접기로 +1일이 되어 신호가 약하다).
    기대 표본 수는 봇 함수(daily_levels)로 같은 타임스탬프에서 계산한다 — "30시간 = 1~2일"
    같은 달력 가정을 하면 UTC 01~05시 실행에서 3일이 되어 깨진다(2026-08-01 실측 flake).
    """
    from auto_trade.market_data.macro_collector import _LEVEL_HISTORY_DAYS

    path = tmp_path / "macro_observations.sqlite3"
    fresh = [50.0] * 30
    _store(path, "^VIX", fresh)
    # 창 밖(오래된) 관측은 랭킹에 들어오면 안 된다.
    with sqlite3.connect(path) as conn:
        for day in range(30):
            conn.execute(
                "INSERT INTO macro_observations (observed_at, kind, symbol, value,"
                " session_state, freshness) VALUES (?,?,?,?,?,?)",
                (
                    (NOW - timedelta(days=_LEVEL_HISTORY_DAYS + 10 + day)).timestamp(),
                    "index", "^VIX", 1.0, "AFTER_HOURS", "SESSION_CLOSED",
                ),
            )

    cell = _level_regime_cell(path, "^VIX", 50.0)
    assert cell is not None
    # 창 안 = fresh 30행뿐. 그 일별 접기 결과와 정확히 같아야 한다(창 밖 leak 시 +30일).
    fresh_history = [
        ((NOW - timedelta(hours=1.0 * (len(fresh) - i))).timestamp(), value)
        for i, value in enumerate(fresh)
    ]
    assert cell["sample_count"] == len(daily_levels(fresh_history))
    # leak 이면 표본 30+일 >= min_samples 로 분위수가 켜진다 — 꺼져 있어야 창이 맞는 것.
    assert cell["percentile"] is None


def test_a_missing_level_or_unreadable_store_is_fail_soft(tmp_path) -> None:
    assert _level_regime_cell(tmp_path / "nope.sqlite3", "^VIX", 20.0) is None
    path = tmp_path / "macro_observations.sqlite3"
    _store(path, "^VIX", [10.0] * 30)
    assert _level_regime_cell(path, "^VIX", None) is None


def test_realtime_level_is_reported_separately_from_the_daily_fred_value() -> None:
    """실시간 ^VIX 와 FRED 일간값이 서로 다른 키로 나가야 한다.

    한 칸에 섞이면 "FRESH 인데 이틀 전 값"이라는 오독이 그대로 재발한다.
    """
    from dashboard.crypto_reader import _build_market_brief

    us = (_build_market_brief(None) or {}).get("us_indices") or {}
    # 키 계약: 주값 + 출처 라벨 + FRED 별도 칸
    assert "vix_level" in us
    assert "vix_level_source" in us
    assert "vix_level_fred_daily" in us
    if us.get("vix_level_source") == "realtime":
        assert us["vix_level"] is not None
