"""시계 오차 사고(2026-07-20) 회귀 봉인 — ExchangeClock + lookahead 불변식.

라이브 사고: 로컬 시계가 바이낸스보다 ~2.03s 느려서 exchange 발 ``event_time`` 이
로컬 ``now`` 보다 미래로 보였고 -> ``mark`` INVALID -> ``data_health=UNUSABLE`` ->
``portfolio_reducer._mark`` raise -> ``reducer:unavailable`` kill -> 진입 전면 차단.

이 파일이 봉인하는 것:
  1. 임계를 올리지 않았다 — 1.0s future-skew 계약은 그대로다.
  2. 보정 후에도 **진짜 lookahead 는 여전히 잡힌다**(보정이 미래 데이터를 정상으로
     둔갑시키지 않는다).
  3. 보정 전에는 2s 오차가 실제로 UNUSABLE 을 만든다(사고 재현).
  4. 오프셋 측정·가드(RTT 상한, 비대칭 크기 상한, 미측정=무보정)가 계약대로 동작한다.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.builder import build_symbol_snapshot
from auto_trade.market_data.health import (
    FUTURE_SKEW_TOLERANCE_SECONDS,
    DataHealthState,
    FieldRequirement,
    describe_data_health,
    describe_field_fault,
)
from auto_trade.market_data.models import MarketConditionSet, MarketRegime
from auto_trade.market_data.quality import (
    FieldMeta,
    FieldQuality,
    FreshnessPolicy,
    Observed,
    assess_quality,
)
from auto_trade.market_data.sources.base import TransportNetworkError, TransportResponse
from auto_trade.market_data.sources.exchange_clock import (
    SERVER_TIME_PATH,
    ExchangeClock,
)


# 로컬 시계가 진짜 시각보다 이만큼 느리다(사고 실측: +2.028/+2.038/+2.033/+2.020/+2.021s).
LIVE_INCIDENT_LAG = timedelta(seconds=2.03)
TRUE_NOW = datetime(2026, 7, 20, 19, 39, 0, tzinfo=timezone.utc)
MARK_AGE_LIMIT = 90.0


class FakeTimeTransport:
    """``/fapi/v1/time`` 만 응답하는 가짜 전송 계층 (서버 시각을 주입해 제어)."""

    def __init__(self, server_time: datetime, *, rtt_seconds: float = 0.05) -> None:
        self.server_time = server_time
        self.rtt_seconds = rtt_seconds
        self.paths: list[str] = []
        self.fail_with: Exception | None = None
        self.status_code = 200

    def fetch(self, request) -> TransportResponse:
        self.paths.append(request.url)
        if self.fail_with is not None:
            raise self.fail_with
        ms = int(self.server_time.timestamp() * 1000)
        return TransportResponse(
            status_code=self.status_code,
            body=json.dumps({"serverTime": ms}),
            headers=(),
            received_time=self.server_time,
            received_monotonic=1.0,
        )


def _stepping_clock(start_wall: datetime, *, step: float):
    """호출마다 monotonic 이 ``step`` 초 전진하는 로컬 시계(왕복시간 모사)."""
    state = {"wall": start_wall, "mono": 100.0}

    def _clock():
        current = (state["wall"], state["mono"])
        state["wall"] = state["wall"] + timedelta(seconds=step)
        state["mono"] = state["mono"] + step
        return current

    return _clock


def _observed(value, event_at, received_at):
    return Observed(
        value,
        FieldMeta(
            source="binance_futures_public",
            event_time=event_at,
            received_time=received_at,
            received_monotonic=50.0,
            sequence=1,
            quality=FieldQuality.VALID,
        ),
    )


def _mark_policy() -> FreshnessPolicy:
    return FreshnessPolicy(MARK_AGE_LIMIT, MARK_AGE_LIMIT)


# ── 1. 사고 재현: 보정 전에는 2s 로컬 지연이 데이터를 죽인다 ────────────────────


def test_uncorrected_local_lag_kills_the_mark_field() -> None:
    """보정 없는 로컬 시계(-2.03s)로는 정상 mark 가 INVALID 로 떨어진다 (사고 재현)."""
    event_time = TRUE_NOW  # 거래소가 지금 찍어 보낸 정상 mark
    skewed_now = TRUE_NOW - LIVE_INCIDENT_LAG  # 우리 시계는 2.03s 느리다

    quality = assess_quality(
        _observed(65086.89, event_time, skewed_now),
        _mark_policy(),
        now=skewed_now,
        monotonic_now=50.0,
    )
    assert quality is FieldQuality.INVALID


def test_uncorrected_local_lag_forces_unusable_snapshot() -> None:
    """같은 오차가 스냅샷 전체를 UNUSABLE 로 만든다 — 이것이 kill 을 트립시켰다."""
    skewed_now = TRUE_NOW - LIVE_INCIDENT_LAG
    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={"mark": _observed(65086.89, TRUE_NOW, skewed_now)},
        candles={},
        requirements=(FieldRequirement("mark", MARK_AGE_LIMIT, MARK_AGE_LIMIT),),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("trend",), skewed_now, 1
        ),
        captured_at=skewed_now,
        monotonic_now=50.0,
    )
    assert snapshot.data_health.state is DataHealthState.UNUSABLE
    assert "mark" in snapshot.data_health.invalid_fields


def test_offset_corrected_clock_restores_the_same_snapshot() -> None:
    """오프셋을 보정하면 동일한 데이터가 HEALTHY 로 돌아온다 (임계 변경 없이)."""
    corrected_now = TRUE_NOW  # (로컬 -2.03s) + (측정 오프셋 +2.03s)
    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={"mark": _observed(65086.89, TRUE_NOW, corrected_now)},
        candles={},
        requirements=(FieldRequirement("mark", MARK_AGE_LIMIT, MARK_AGE_LIMIT),),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("trend",), corrected_now, 1
        ),
        captured_at=corrected_now,
        monotonic_now=50.0,
    )
    assert snapshot.data_health.state is DataHealthState.HEALTHY


# ── 2. lookahead 방지는 여전히 유효하다 (이 파일의 핵심) ──────────────────────


def test_future_skew_tolerance_was_not_raised() -> None:
    """수정의 전제: 임계를 올려서 해결한 것이 아니다. 1.0s 계약은 불변."""
    assert FreshnessPolicy.max_future_skew_seconds == 1.0
    assert FUTURE_SKEW_TOLERANCE_SECONDS == 1.0


@pytest.mark.parametrize("lead_seconds", [1.5, 2.0, 60.0, 3600.0])
def test_genuine_lookahead_still_rejected_on_a_corrected_clock(lead_seconds) -> None:
    """보정된 시계에서도 결정 시점을 앞서는 event 는 INVALID — 보정이 lookahead 를 가리지 않는다.

    보정 후의 ``now`` 는 거래소 타임라인 위에 있다. 그 위에서 1.0s 넘게 앞서는 event 는
    여전히 거부되어야 한다. 이것이 "오프셋 보정이 미래 데이터를 정상으로 둔갑시키는가?"
    에 대한 직접적인 반증이다.
    """
    corrected_now = TRUE_NOW
    future_event = corrected_now + timedelta(seconds=lead_seconds)

    quality = assess_quality(
        _observed(65086.89, future_event, corrected_now),
        _mark_policy(),
        now=corrected_now,
        monotonic_now=50.0,
    )
    assert quality is FieldQuality.INVALID


def test_lookahead_rejected_even_when_the_offset_is_large() -> None:
    """큰 오프셋을 보정 중이어도, 보정된 now 를 앞서는 event 는 여전히 거부된다.

    masking 시나리오의 정면 검증: 오프셋이 아무리 커도 판정은 보정된 타임라인 위에서
    이뤄지므로, 그 타임라인 기준의 미래는 그대로 미래다.
    """
    local_now = TRUE_NOW - timedelta(seconds=4.5)
    corrected_now = local_now + timedelta(seconds=4.5)  # 오프셋 +4.5s 보정 적용
    future_event = corrected_now + timedelta(seconds=1.5)

    quality = assess_quality(
        _observed(65086.89, future_event, corrected_now),
        _mark_policy(),
        now=corrected_now,
        monotonic_now=50.0,
    )
    assert quality is FieldQuality.INVALID


def test_builder_temporal_guard_still_fails_closed_after_correction() -> None:
    """builder 의 temporal-integrity 가드도 보정된 시계 위에서 그대로 fail-closed."""
    corrected_now = TRUE_NOW
    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={"mark": _observed(65086.89, corrected_now + timedelta(seconds=5), corrected_now)},
        candles={},
        requirements=(FieldRequirement("mark", MARK_AGE_LIMIT, MARK_AGE_LIMIT),),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("trend",), corrected_now, 1
        ),
        captured_at=corrected_now,
        monotonic_now=50.0,
    )
    assert snapshot.data_health.state is DataHealthState.UNUSABLE
    assert "mark" in snapshot.data_health.invalid_fields


def test_staleness_is_not_weakened_by_correction() -> None:
    """보정은 staleness 도 약화시키지 않는다 — 오히려 과소계산되던 age 를 바로잡는다."""
    corrected_now = TRUE_NOW
    stale_event = corrected_now - timedelta(seconds=MARK_AGE_LIMIT + 1)
    quality = assess_quality(
        _observed(65086.89, stale_event, corrected_now),
        _mark_policy(),
        now=corrected_now,
        monotonic_now=50.0,
    )
    assert quality is FieldQuality.STALE


# ── 2b. 통합: 실제 ExchangeClock.now() 를 lookahead 판정에 흘려넣는다 ─────────────
#     (위 2. 는 손으로 만든 corrected_now 로 quality.py 임계만 재검증한다 — 부호가
#      뒤집혀도 통과할 수 있다. 아래는 오프셋 측정→now() 보정→assess_quality 를 실제로
#      연결해, 부호가 틀리면 반드시 깨지도록 만든 회귀다.)


def test_correction_end_to_end_keeps_normal_data_valid_and_lookahead_invalid() -> None:
    """오프셋을 실제로 측정한 뒤 그 보정된 now() 로 판정한다.

    로컬이 2.03s 느린 상태에서:
      * 정상 mark(거래소가 방금 찍음)는 VALID 로 살아나야 하고,
      * 보정된 now() 를 1.5s 앞서는 진짜 미래 event 는 여전히 INVALID 여야 한다.
    부호가 뒤집히면 now() 가 2.03s 더 과거로 가서 정상 mark 조차 미래로 보여 INVALID 가
    되므로 첫 단언에서 깨진다 — 즉 이 테스트는 부호를 실제 경로로 잠근다.
    """
    local_start = TRUE_NOW - LIVE_INCIDENT_LAG
    clock = ExchangeClock(
        FakeTimeTransport(TRUE_NOW),
        local_clock=_stepping_clock(local_start, step=0.0),
        samples_per_refresh=1,
    )
    clock.refresh()
    corrected_now = clock.now()  # 실제 보정 경로의 산출물
    assert abs((corrected_now - TRUE_NOW).total_seconds()) < 1e-6

    # 거래소가 방금 찍은 정상 mark (event_time = 진짜 now) -> 보정 후 VALID.
    normal = assess_quality(
        _observed(65086.89, TRUE_NOW, corrected_now),
        _mark_policy(),
        now=corrected_now,
        monotonic_now=50.0,
    )
    assert normal is FieldQuality.VALID

    # 보정된 now() 를 1.5s 앞서는 진짜 미래 event -> 여전히 INVALID.
    lookahead = assess_quality(
        _observed(65086.89, corrected_now + timedelta(seconds=1.5), corrected_now),
        _mark_policy(),
        now=corrected_now,
        monotonic_now=50.0,
    )
    assert lookahead is FieldQuality.INVALID


# ── 3. ExchangeClock 계약 ────────────────────────────────────────────────────


def test_unmeasured_clock_is_exactly_the_local_clock() -> None:
    """한 번도 측정 못 한 시계 = 기존 로컬 시계 (콜드 경로 무행동 변화)."""
    transport = FakeTimeTransport(TRUE_NOW)
    clock = ExchangeClock(transport, local_clock=_stepping_clock(TRUE_NOW, step=0.0))
    assert clock.offset_seconds == 0.0
    assert clock.has_measured is False
    assert clock.is_stale() is True
    assert clock.now() == TRUE_NOW


def test_refresh_measures_the_local_lag() -> None:
    """서버가 로컬보다 2.03s 앞서면 오프셋 ≈ +2.03s 로 측정된다."""
    local_start = TRUE_NOW - LIVE_INCIDENT_LAG
    transport = FakeTimeTransport(TRUE_NOW)
    clock = ExchangeClock(
        transport,
        local_clock=_stepping_clock(local_start, step=0.0),
        samples_per_refresh=3,
    )
    applied = clock.refresh()
    assert applied == pytest.approx(2.03, abs=1e-6)
    assert clock.offset_seconds == pytest.approx(2.03, abs=1e-6)
    # 보정된 now 는 거래소 시각과 일치한다.
    assert abs((clock.now() - TRUE_NOW).total_seconds()) < 1e-6


def test_refresh_reads_only_the_allowlisted_server_time_path() -> None:
    """시계는 공개 GET allowlist 안의 serverTime 경로만 읽는다 (새 네트워크 표면 0)."""
    transport = FakeTimeTransport(TRUE_NOW)
    clock = ExchangeClock(
        transport, local_clock=_stepping_clock(TRUE_NOW, step=0.0), samples_per_refresh=2
    )
    clock.refresh()
    assert transport.paths
    for url in transport.paths:
        assert url.endswith(SERVER_TIME_PATH)
        assert url.startswith("https://fapi.binance.com")


def test_high_round_trip_samples_are_refused() -> None:
    """RTT 가 상한을 넘는 표본은 채택하지 않는다 (오프셋 불확실도 = RTT/2)."""
    transport = FakeTimeTransport(TRUE_NOW)
    clock = ExchangeClock(
        transport,
        local_clock=_stepping_clock(TRUE_NOW - LIVE_INCIDENT_LAG, step=5.0),
        samples_per_refresh=2,
        max_sample_rtt_seconds=1.0,
    )
    assert clock.refresh() is None
    assert clock.offset_seconds == 0.0


def test_absurd_offset_is_refused_not_obeyed() -> None:
    """크기 상한을 넘는 오프셋은 적용하지 않는다 (고장난/적대적 시계 방어)."""
    absurd_server_time = TRUE_NOW + timedelta(hours=3)
    transport = FakeTimeTransport(absurd_server_time)
    clock = ExchangeClock(
        transport, local_clock=_stepping_clock(TRUE_NOW, step=0.0), samples_per_refresh=1
    )
    assert clock.refresh() is None
    assert clock.offset_seconds == 0.0
    assert clock.now() == TRUE_NOW


def test_offset_bound_is_asymmetric_like_the_published_rule() -> None:
    """상한은 비대칭이다 — 뒤진 방향 5.0s(recvWindow 기본), 앞선 방향 1.0s(하드 상한).

    근거: Binance USD-M general-info 의
    ``if (timestamp < serverTime + 1000 && serverTime - timestamp <= recvWindow)``
    + "If recvWindow is not sent, it defaults to 5000".
    """
    # 로컬이 3s 뒤짐(offset +3.0) -> 5.0s 한도 안이라 채택된다.
    behind = ExchangeClock(
        FakeTimeTransport(TRUE_NOW + timedelta(seconds=3)),
        local_clock=_stepping_clock(TRUE_NOW, step=0.0),
        samples_per_refresh=1,
    )
    assert behind.refresh() == pytest.approx(3.0, abs=1e-6)

    # 로컬이 3s 앞섬(offset -3.0) -> 1.0s 한도를 넘어 거부된다.
    ahead = ExchangeClock(
        FakeTimeTransport(TRUE_NOW - timedelta(seconds=3)),
        local_clock=_stepping_clock(TRUE_NOW, step=0.0),
        samples_per_refresh=1,
    )
    assert ahead.refresh() is None
    assert ahead.offset_seconds == 0.0


def test_network_failure_keeps_the_last_good_offset() -> None:
    """새로고침 실패는 마지막 정상 오프셋을 유지한다 (절대 raise 하지 않는다)."""
    transport = FakeTimeTransport(TRUE_NOW + timedelta(seconds=2))
    clock = ExchangeClock(
        transport, local_clock=_stepping_clock(TRUE_NOW, step=0.0), samples_per_refresh=1
    )
    assert clock.refresh() == pytest.approx(2.0, abs=1e-6)

    transport.fail_with = TransportNetworkError("boom", reason="dns")
    assert clock.refresh() is None
    assert clock.offset_seconds == pytest.approx(2.0, abs=1e-6)


def test_non_200_response_is_not_trusted() -> None:
    """HTTP 200 이 아닌 응답은 시각 표본으로 채택하지 않는다."""
    transport = FakeTimeTransport(TRUE_NOW + timedelta(seconds=2))
    transport.status_code = 418
    clock = ExchangeClock(
        transport, local_clock=_stepping_clock(TRUE_NOW, step=0.0), samples_per_refresh=2
    )
    assert clock.refresh() is None
    assert clock.offset_seconds == 0.0


def test_monotonic_component_is_never_offset_corrected() -> None:
    """monotonic 은 보정 대상이 아니다 — 순간이 아니라 지속시간을 재기 때문."""
    transport = FakeTimeTransport(TRUE_NOW + timedelta(seconds=2))
    clock = ExchangeClock(
        transport, local_clock=_stepping_clock(TRUE_NOW, step=0.0), samples_per_refresh=1
    )
    clock.refresh()
    wall, monotonic_now = clock.now_with_monotonic()
    assert monotonic_now == 100.0  # 로컬 monotonic 그대로
    assert wall == TRUE_NOW + timedelta(seconds=2)  # 벽시계만 보정


# ── 4. 관측성: 왜 UNUSABLE 인지가 로그 한 줄에 보인다 ─────────────────────────


def test_future_skew_is_named_in_the_diagnosis() -> None:
    """미래 skew 는 stale/missing 과 구분되어 문자열로 진단된다 (사고 진단 20분 -> 즉시)."""
    skewed_now = TRUE_NOW - LIVE_INCIDENT_LAG
    fault = describe_field_fault(
        _observed(65086.89, TRUE_NOW, skewed_now), now=skewed_now
    )
    assert "future_skew" in fault
    assert "local clock behind" in fault


def test_health_description_distinguishes_the_failure_modes() -> None:
    """결측/미래/정상이 각각 다른 문자열로 나온다 — 로그만 보고 원인 분기 가능."""
    skewed_now = TRUE_NOW - LIVE_INCIDENT_LAG
    fields = {"mark": _observed(65086.89, TRUE_NOW, skewed_now)}
    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields=fields,
        candles={},
        requirements=(FieldRequirement("mark", MARK_AGE_LIMIT, MARK_AGE_LIMIT),),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("trend",), skewed_now, 1
        ),
        captured_at=skewed_now,
        monotonic_now=50.0,
    )
    described = describe_data_health(
        snapshot.data_health, snapshot.fields, now=skewed_now
    )
    assert described.startswith("unusable(")
    assert "mark=future_skew" in described

    assert describe_field_fault(None, now=skewed_now) == "absent"


def test_producer_reason_is_surfaced_not_swallowed() -> None:
    """실제 라이브 경로 봉인: 미래 event_time 은 producer 가 먼저 INVALID 로 깎는다.

    ``binance_rest._field`` 는 quality 계층이 보기도 전에
    ``future_source_timestamp`` 로 실패시킨다. 그 사유(``FieldMeta.errors``)를 버리면
    라이브 로그에는 맨 "invalid" 만 남아 시계 원인이 사라진다 — 2026-07-20 에 실제로
    그랬고, 진단에 ~20분이 들었다.
    """
    produced = Observed(
        None,
        FieldMeta(
            source="binance_futures_public",
            event_time=None,
            received_time=TRUE_NOW,
            received_monotonic=50.0,
            sequence=None,
            quality=FieldQuality.INVALID,
            errors=("future_source_timestamp",),
        ),
    )
    fault = describe_field_fault(produced, now=TRUE_NOW)
    assert "future_source_timestamp" in fault
    assert "local clock behind" in fault

    # 시계와 무관한 producer 실패는 시계 힌트를 달지 않는다 (오진 유도 금지).
    other = Observed(
        None,
        FieldMeta(
            source="binance_futures_public",
            event_time=None,
            received_time=TRUE_NOW,
            received_monotonic=50.0,
            sequence=None,
            quality=FieldQuality.INVALID,
            errors=("non_finite_value:markPrice",),
        ),
    )
    other_fault = describe_field_fault(other, now=TRUE_NOW)
    assert "non_finite_value:markPrice" in other_fault
    assert "local clock behind" not in other_fault


def test_healthy_description_stays_a_bare_word() -> None:
    """정상일 때는 기존과 동일한 'healthy' — 흔한 경우의 로그를 어지럽히지 않는다."""
    corrected_now = TRUE_NOW
    snapshot = build_symbol_snapshot(
        symbol="BTCUSDT",
        fields={"mark": _observed(65086.89, corrected_now, corrected_now)},
        candles={},
        requirements=(FieldRequirement("mark", MARK_AGE_LIMIT, MARK_AGE_LIMIT),),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("trend",), corrected_now, 1
        ),
        captured_at=corrected_now,
        monotonic_now=50.0,
    )
    assert (
        describe_data_health(snapshot.data_health, snapshot.fields, now=corrected_now)
        == "healthy"
    )
