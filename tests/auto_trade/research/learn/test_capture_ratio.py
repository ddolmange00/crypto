"""포획률 계측 계약 (2026-07-26 — 대표님 "너무 익절을 빨리한다는 뜻 아니야?").

실측 기준선(99건): 승자 평균 MFE 1.097R → 실현 0.428R, **포획률 중앙값 39%**. 즉 벌 수 있었던 것의
61%를 뱉고 있었고, 그 사실이 청산 기록 어디에도 남지 않아 튜닝이 눈감고 이뤄졌다. 이 파일은 그
계기판의 계약을 잠근다 — 특히 **결측을 값으로 위장하지 않는 것**(0/1 로 채우면 집계 평균이 조용히
오염되고, 그 오염된 평균 위에서 내려진 판단은 전부 틀린다).
"""

from __future__ import annotations

import math

import pytest

from auto_trade.research.learn.attribution import _peak_favorable_r
from auto_trade.research.learn.exit_review import capture_ratio


class _Rec:
    """max_favorable_r 만 보는 최소 스텁(어트리뷰션은 이 필드만 읽는다)."""

    def __init__(self, value):
        self.max_favorable_r = value


# ── capture_ratio: 산술 ────────────────────────────────────────────────────


def test_capture_ratio_matches_the_measured_baseline():
    # 실측 승자 평균(MFE 1.097R → 실현 0.428R)이 39%로 나와야 한다 — 기준선이 바뀌면 알아차리게.
    assert capture_ratio(0.428, 1.097) == pytest.approx(0.39, abs=0.005)


def test_capture_ratio_extremes():
    assert capture_ratio(1.0, 1.0) == pytest.approx(1.0)      # 꼭지에서 청산
    assert capture_ratio(0.5, 1.0) == pytest.approx(0.5)      # 절반 반납
    # 수익권에 갔다가 손실로 마감 → 음수. 이건 결측이 아니라 진짜 나쁜 신호이므로 값이 나와야 한다.
    assert capture_ratio(-0.5, 0.43) < 0


def test_large_negative_capture_is_preserved_without_clamping():
    # A tiny positive MFE denominator can legitimately magnify a later loss far below -1.
    assert capture_ratio(-1.0, 1.0 / 162.0) == pytest.approx(-162.0)


# ── capture_ratio: 결측 규율 (0/1 위장 금지) ──────────────────────────────


@pytest.mark.parametrize(
    "realized,peak,why",
    (
        (None, 1.0, "실현 R 결측"),
        (0.3, None, "피크 결측"),
        (0.3, 0.0, "한 번도 유리하게 안 감 → 뱉을 것이 없었다"),
        (0.3, -0.2, "피크가 음수 → 비율 부호가 뒤집힌다"),
        (float("nan"), 1.0, "실현 NaN"),
        (0.3, float("inf"), "피크 비유한"),
    ),
)
def test_capture_ratio_returns_none_instead_of_faking_a_number(realized, peak, why):
    assert capture_ratio(realized, peak) is None, why


def test_zero_peak_never_raises_division_error():
    # 0 분모가 예외로 새면 청산 기록 자체가 실패한다(fail-soft 평면이라 더 위험).
    assert capture_ratio(0.0, 0.0) is None


# ── _peak_favorable_r: in-trade MFE 집계 ─────────────────────────────────


def test_peak_is_the_max_of_running_peaks():
    assert _peak_favorable_r([_Rec(0.2), _Rec(1.1), _Rec(0.5)]) == pytest.approx(1.1)


def test_peak_ignores_missing_and_non_finite():
    assert _peak_favorable_r([_Rec(None), _Rec(float("nan")), _Rec(0.7)]) == pytest.approx(0.7)


@pytest.mark.parametrize("records", ([], [_Rec(None)], [_Rec(float("inf"))]))
def test_peak_is_none_when_nothing_usable(records):
    # 기록이 없거나 전부 결측이면 None — 0 으로 만들면 "유리하게 간 적 없다"는 거짓 사실이 된다.
    assert _peak_favorable_r(records) is None


def test_negative_peak_is_preserved_not_clamped():
    # 한 번도 유리하게 못 간 포지션의 피크는 음수 그대로 남아야 한다(capture_ratio 가 None 처리).
    peak = _peak_favorable_r([_Rec(-0.4), _Rec(-0.1)])
    assert peak == pytest.approx(-0.1)
    assert capture_ratio(-0.5, peak) is None


# ── 레코드 왕복 (payload 직렬화·복원) ────────────────────────────────────


def test_capture_fields_survive_payload_roundtrip():
    from auto_trade.research.learn.exit_review import _payload_json
    import json

    from datetime import datetime, timezone

    from auto_trade.research.learn.exit_review import ExitReviewRecord

    now = datetime(2026, 7, 26, tzinfo=timezone.utc)
    record = ExitReviewRecord(
        position_id="scenario-x:leg1:BTCUSDT:short",
        symbol="BTCUSDT",
        side="short",
        opened_at=now,
        closed_at=now,
        reviewed_at=now,
        holding_seconds=120.0,
        decision_count=3,
        exit_channel="protective_leg",
        realized_net_r=0.428,
        cost_r=0.05,
        markout_evaluable=True,
        markout_final_r=0.1,
        markout_horizon_bars=240,
        regret_kind="missed_runner",
        regret_threshold_r=0.25,
        verdict="regret",
        reason="test",
        terminal_situation="trend_alive",
        terminal_action="tighten_stop",
        terminal_reason="reason",
        peak_favorable_r=1.097,
        capture_ratio=0.39,
    )
    payload = json.loads(_payload_json(record))
    assert payload["peak_favorable_r"] == pytest.approx(1.097)
    assert payload["capture_ratio"] == pytest.approx(0.39)


def test_older_payload_without_capture_fields_still_loads():
    # 이번 슬라이스 이전에 기록된 행은 두 필드가 없다 — 로딩이 깨지면 과거 복기가 통째로 죽는다.
    from auto_trade.research.learn.exit_review import _record_from_row

    payload = {
        "position_id": "scenario-y:leg1:ETHUSDT:long",
        "symbol": "ETHUSDT",
        "side": "long",
        "opened_at": None,
        "closed_at": "2026-07-25T00:00:00+00:00",
        "holding_seconds": None,
        "decision_count": 0,
        "exit_channel": "protective_leg",
        "realized_net_r": None,
        "cost_r": None,
        "markout_evaluable": False,
        "markout_final_r": None,
        "markout_horizon_bars": 240,
        "regret_kind": "unevaluable",
        "regret_threshold_r": 0.25,
        "verdict": "unevaluable",
        "reason": "old",
        "terminal_situation": None,
        "terminal_action": None,
        "terminal_reason": None,
    }
    import json

    row = {"payload_json": json.dumps(payload), "reviewed_at": "2026-07-25T00:00:00+00:00"}
    record = _record_from_row(row)
    assert record.peak_favorable_r is None
    assert record.capture_ratio is None
