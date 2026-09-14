"""Composition 계약: 위험 국면 사이징 3축이 ENTRY 레인에 실제로 배선돼 있는가.

2026-07-26 실사고. ``EntryExecutionPipeline._event_scaled_limits()`` 는 예정 이벤트(FOMC/CPI/NFP
RELEASE 창 ×0.5) · 뉴스 hazard(CRITICAL ×0.5 / ELEVATED ×0.75) · 변동성 레짐(VIX 자기이력 분위수
×1.0→0.5)을 곱해 ``target_notional_fraction`` 을 줄인다. 로직도 단위 테스트도 완성돼 있었으나
``build_runtime`` 이 ``market_context_holder`` 를 **엔트리 파이프라인에 넘기지 않아**(관리 레인에는
넘기고 있었다) 라이브에서 한 번도 발동하지 않았다 — 대표님 실패 시나리오 "지표 발표 전 진입했다가
사이즈 축소를 못해 털림"에 정확히 대응하는 방어가 죽어 있던 것.

기존 단위 테스트가 이 갭을 못 잡은 이유: ``pipeline._market_context_holder = holder`` 로 **직접
주입**해 로직만 검증했기 때문이다. 그래서 이 파일은 로직이 아니라 **조립(composition)**을 검증한다.

§3-N "생산자만 만들고 소비자 미배선" 재발 방지 장치.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.event_window import EventSchedulePublication
from auto_trade.market_data.macro_calendar import EventKind, MacroEvent

from tests.auto_trade.app.test_bootstrap_runtime import _build


def test_entry_pipeline_receives_the_macro_context_holder(tmp_path):
    """엔트리 레인이 홀더를 실제로 들고 있어야 한다 (None 이면 사이징 축소가 통째로 no-op)."""
    assembled = _build(tmp_path)
    entry = assembled.ticks._entry_pipeline
    assert entry._market_context_holder is not None, (
        "EntryExecutionPipeline 에 market_context_holder 미배선 — 이벤트/뉴스/변동성 사이징 "
        "축소가 라이브에서 전부 죽는다 (bootstrap.build_runtime 확인)"
    )


def test_entry_and_manage_share_one_macro_holder(tmp_path):
    """두 레인이 같은 홀더를 봐야 한다 — 서로 다른 매크로 사실 위에서 판단하면 SSOT 이원화."""
    assembled = _build(tmp_path)
    entry_holder = assembled.ticks._entry_pipeline._market_context_holder
    manage_holder = assembled.ticks._manage_pipeline._market_context_holder
    assert entry_holder is not None and manage_holder is not None
    assert entry_holder is manage_holder


def test_published_event_schedule_actually_shrinks_entry_size(tmp_path):
    """publish 된 RELEASE 창이 엔트리 사이징까지 도달해 실제로 축소하는가.

    배선 존재만 보면 "연결은 됐는데 값이 안 흐르는" 경우를 놓친다 — 이벤트 레인에 publish 하고
    파이프라인이 내놓는 한도가 줄어드는지 end-to-end 로 확인한다.

    주의(P2-O6): 이벤트 축의 SSOT 는 발행된 **일정**이다(``latest_event_window`` = read-time 재판정).
    ``MarketContext.events`` 는 그 프레임의 저널 스탬프일 뿐 판정 입력이 아니므로, 여기서는 실제
    생산자(``EventWindowPublisher``)로 발행한다.
    """
    assembled = _build(tmp_path)
    entry = assembled.ticks._entry_pipeline
    # A one-event schedule whose release window contains ``now`` (D-1h).
    now = datetime.now(timezone.utc)
    event = MacroEvent(
        kind=EventKind.FOMC, label="FOMC", scheduled_at=now + timedelta(hours=1)
    )

    baseline = entry._event_scaled_limits(now)
    assert baseline.target_notional_fraction == entry._limits.target_notional_fraction

    entry._market_context_holder.publish_event_window(
        EventSchedulePublication(
            published_at=now,
            schedule=(event,),
            schedule_digest="fomc-only-probe",
            source="local_schedule",
        )
    )

    scaled = entry._event_scaled_limits(now)
    assert scaled.target_notional_fraction < baseline.target_notional_fraction, (
        "RELEASE 창을 publish 했는데 엔트리 사이즈가 줄지 않았다 — 값이 흐르지 않는 배선"
    )


# ── S1b 4번째 축: 심볼 자신의 실현 레인지 변동성(GK) 백분위 ──


def test_entry_pipeline_receives_the_snapshot_registry_for_the_range_vol_axis(tmp_path):
    """조립 계약: 엔트리 레인의 range-vol 축 소스 = 코히어런트 스냅샷 레지스트리 그 자체.

    None 이면 축이 통째로 no-op(1.0) — 2026-07-26 홀더 미배선 실사고와 같은 클래스라 같은
    방식(조립 identity)으로 잠근다. 관리 레인은 자기 snapshot_source 로 같은 레지스트리를 이미
    소비하므로(manage frame 정합) 두 레인이 한 스냅샷 평면을 본다.
    """
    assembled = _build(tmp_path)
    registry = assembled.snapshot_registry
    assert assembled.ticks._entry_pipeline._snapshot_source is registry
    assert assembled.ticks._manage_pipeline._snapshot_source is registry


def test_range_vol_percentile_actually_shrinks_entry_size(tmp_path):
    """자기 이력 최고 변동성(gk_pct=100)이 엔트리 한도를 실제로 절반으로 줄이는가 (값 흐름).

    축 부재(None/스냅샷 없음/기권)는 무보정이어야 한다 — 부재를 '측정된 중립'으로 취급하면
    관측이 죽었을 때 조용히 풀사이즈로 돌아가는 게 아니라, 원래부터 풀사이즈가 정답이다.
    """
    from auto_trade.market_data.models import RangeVolFacts, Timeframe

    assembled = _build(tmp_path)
    entry = assembled.ticks._entry_pipeline
    now = datetime.now(timezone.utc)
    baseline = entry._event_scaled_limits(now, symbol="BTCUSDT")  # 레지스트리 비어 있음 = 축 부재

    class _Facts:
        pass

    class _Snapshot:
        range_vol_facts = {
            Timeframe.H1: RangeVolFacts(
                gk_vol=0.01, rs_vol=0.01, gk_pct=100.0, samples=14, baseline_bars=100
            )
        }

    class _Source:
        def current(self, watermark, **kwargs):
            return {"BTCUSDT": _Snapshot()}

    entry._snapshot_source = _Source()
    shrunk = entry._event_scaled_limits(now, symbol="BTCUSDT")

    assert baseline.target_notional_fraction == assembled.ticks._limits.target_notional_fraction
    assert shrunk.target_notional_fraction == pytest.approx(
        baseline.target_notional_fraction * 0.5
    )
    # 심볼 미스레딩(구 호출 형태)은 축이 참여하지 않는다 — 무보정.
    unthreaded = entry._event_scaled_limits(now)
    assert unthreaded.target_notional_fraction == baseline.target_notional_fraction


def test_range_vol_axis_policy_curve_and_abstention():
    """정책 곡선: 중앙값 이하 = 무보정 · 최고 = ×0.5 (VIX 축과 동일 곡선) · 비정상 입력 = 무보정."""
    from auto_trade.risk.hazard_sizing_policy import (
        hazard_size_multiplier,
        range_vol_size_multiplier,
    )

    assert range_vol_size_multiplier(None) == 1.0
    assert range_vol_size_multiplier(0.0) == 1.0
    assert range_vol_size_multiplier(50.0) == 1.0  # 중앙값까지는 축소 없음
    assert range_vol_size_multiplier(75.0) == pytest.approx(0.75)
    assert range_vol_size_multiplier(100.0) == pytest.approx(0.5)
    assert range_vol_size_multiplier(float("nan")) == 1.0
    assert range_vol_size_multiplier(True) == 1.0  # bool 은 백분위가 아니다
    # 합성: 다른 축 전부 부재 + gk_pct=100 → 전체 배율 0.5.
    assert hazard_size_multiplier(range_vol_pct=100.0) == pytest.approx(0.5)
    assert hazard_size_multiplier() == 1.0


def test_range_vol_axis_survives_a_missing_macro_holder(tmp_path):
    """축 독립성(2026-08-04 codex·grok 합치): 매크로 홀더 부재가 4번째 축을 침묵시키면 안 된다."""
    from auto_trade.market_data.models import RangeVolFacts, Timeframe

    assembled = _build(tmp_path)
    entry = assembled.ticks._entry_pipeline
    manage = assembled.ticks._manage_pipeline
    now = datetime.now(timezone.utc)

    class _Snapshot:
        range_vol_facts = {
            Timeframe.H1: RangeVolFacts(
                gk_vol=0.01, rs_vol=0.01, gk_pct=100.0, samples=14, baseline_bars=100
            )
        }

    class _Source:
        def current(self, watermark, **kwargs):
            return {"BTCUSDT": _Snapshot()}

    entry._market_context_holder = None
    entry._snapshot_source = _Source()
    shrunk = entry._event_scaled_limits(now, symbol="BTCUSDT")
    assert shrunk.target_notional_fraction == pytest.approx(
        assembled.ticks._limits.target_notional_fraction * 0.5
    )

    manage._market_context_holder = None
    manage._snapshot_source = _Source()
    assert manage._hazard_size_multiplier(now, symbol="BTCUSDT") == pytest.approx(0.5)


def test_manage_range_vol_read_is_pit_bounded_never_latest(tmp_path):
    """PIT 대칭(codex S0급): ADD 축은 current(as_of)만 — current 없는 소스는 기권(latest 폴백 금지)."""
    assembled = _build(tmp_path)
    manage = assembled.ticks._manage_pipeline
    now = datetime.now(timezone.utc)
    seen = {}

    class _PitSource:
        def current(self, watermark, **kwargs):
            seen["watermark"] = watermark
            return {}

    manage._snapshot_source = _PitSource()
    assert manage._range_vol_pct("BTCUSDT", now) is None  # 빈 뷰 = 기권
    assert seen["watermark"] == now  # 결정 시계가 그대로 PIT 경계로 전달된다

    class _LatestOnly:
        def latest(self):
            raise AssertionError("latest() 폴백 금지 — 호출되면 룩어헤드 경로")

    manage._snapshot_source = _LatestOnly()
    assert manage._range_vol_pct("BTCUSDT", now) is None  # PIT 표면 없는 소스 = 축 기권


def test_range_vol_curve_is_clamped_above_100():
    from auto_trade.risk.hazard_sizing_policy import range_vol_size_multiplier

    assert range_vol_size_multiplier(150.0) == pytest.approx(0.5)  # 축 단독 최대 축소 = x0.5 고정


# ── 2026-08-04 deep-review 채택분 잠금 (뮤테이션 유실 사고 + 조립 계약) ──


def test_entry_call_site_threads_the_intent_symbol_source_lock():
    """소스 잠금: 검수 하니스의 뮤테이션 프로브가 로그인 만료로 죽으며 이 스레딩을 지운 채
    남겼고, 전체 스위트가 그걸 **못 잡았다**(2026-08-04 실사고 — c017f0e7 에 오염 커밋).
    행동 테스트는 직접 주입이라 조립 호출부의 회귀를 못 보므로, 호출부 리터럴을 잠근다."""
    import pathlib

    source = pathlib.Path("00_auto_trade/src/auto_trade/app/entry_execution.py").read_text(
        encoding="utf-8"
    )
    assert "self._event_scaled_limits(now, symbol=intent.symbol)" in source, (
        "entry 레인이 심볼을 스레딩하지 않으면 S1b 4번째 축이 전 진입에서 조용히 1.0 이 된다"
    )


def test_bootstrap_resolves_the_quarter_cooloff_dial_and_the_override_seam(tmp_path):
    """조립 계약: ①다이얼이 RuntimeTicks 까지 실제로 흐른다 ②명시 override(0.0 — 다이얼이
    표현 못 하는 봉정렬 하네스 seam)가 다이얼보다 우선한다. (같은 뮤테이션 유실 사고에서
    bootstrap 주입이 지워졌었다 — 워킹트리에서 발견·복구.)"""
    from auto_trade.storage.config import RuntimeConfig, RuntimeMode

    config = RuntimeConfig(
        mode=RuntimeMode.SHADOW,
        numeric_tuning={"entry.quarter_cooloff_seconds": 7.0},
    )
    assembled = _build(tmp_path, config=config)
    assert assembled.ticks._quarter_cooloff_seconds == 7.0

    overridden = _build(
        tmp_path / "b", config=config, quarter_cooloff_seconds=0.0
    )
    assert overridden.ticks._quarter_cooloff_seconds == 0.0


def test_tuning_key_constant_is_registered_mirror_lock():
    """키 문자열 3곳(상수·config 등록·example) 중 상수↔등록의 표류를 잠근다."""
    from auto_trade.entry.watcher import ENTRY_QUARTER_COOLOFF_SECONDS_KEY
    from auto_trade.storage.config import NUMERIC_TUNING_KEYS

    assert ENTRY_QUARTER_COOLOFF_SECONDS_KEY in NUMERIC_TUNING_KEYS


def test_worst_case_four_axis_composite_is_exactly_one_sixteenth():
    """합성 최악값 잠금(deep-review): 4축 전부 최악 = 0.5⁴=0.0625 — 3축 시절(0.125)의 절반.
    이 값이 venue 최소명목 거부 밴드를 배가시킨다는 사실이 hazard 모듈 docstring 에 기록돼
    있고, 5번째 축을 얹으려는 세션은 이 테스트가 먼저 멈춰 세운다."""
    from datetime import datetime, timezone

    from auto_trade.market_data.event_window import (
        EventWindow,
        EventWindowFact,
        EventWindowSourceStatus,
    )
    from auto_trade.market_data.macro_calendar import EventKind
    from auto_trade.market_data.news_severity import NewsSeverity
    from auto_trade.risk.hazard_sizing_policy import hazard_size_multiplier

    now = datetime.now(timezone.utc)
    release = EventWindowFact(
        available_at=now,
        source_status=EventWindowSourceStatus.OK,
        window=EventWindow.RELEASE,
        resolved_at=now,
        published_at=now,
        event_kind=EventKind.FOMC,
        event_label="FOMC",
        scheduled_at=now + timedelta(hours=1),
    )

    class _Regime:
        percentile = 1.0

    class _Context:
        news_severity = NewsSeverity.CRITICAL

        def level_regime(self, symbol):
            return _Regime()

    worst = hazard_size_multiplier(
        event_window=release, macro_context=_Context(), range_vol_pct=100.0
    )
    assert worst == pytest.approx(0.0625)


def test_bootstrap_resolves_the_band_drift_hold_dial(tmp_path):
    """E-2 조립 계약: ``entry.band_drift_max_holds`` 가 entry 파이프라인까지 실제로 흐르고,
    미지정이면 consumer 기본값(3)이 그대로 산다. 생산자(등록 키)만 만들고 소비자를 배선하지
    않으면 다이얼은 조용한 no-op 이 된다(§3-O)."""
    from auto_trade.app.entry_execution import DEFAULT_BAND_DRIFT_MAX_HOLDS
    from auto_trade.storage.config import (
        ENTRY_BAND_DRIFT_MAX_HOLDS_KEY,
        NUMERIC_TUNING_BOUNDS,
        NUMERIC_TUNING_KEYS,
        RuntimeConfig,
        RuntimeMode,
    )

    assert ENTRY_BAND_DRIFT_MAX_HOLDS_KEY in NUMERIC_TUNING_KEYS
    low, high = NUMERIC_TUNING_BOUNDS[ENTRY_BAND_DRIFT_MAX_HOLDS_KEY]
    assert low < DEFAULT_BAND_DRIFT_MAX_HOLDS <= high  # 기본값 그대로 주입해도 부팅한다

    default = _build(tmp_path)
    assert default.ticks._entry_pipeline._band_drift_max_holds == (
        DEFAULT_BAND_DRIFT_MAX_HOLDS
    )

    tuned = _build(
        tmp_path / "tuned",
        config=RuntimeConfig(
            mode=RuntimeMode.SHADOW,
            numeric_tuning={ENTRY_BAND_DRIFT_MAX_HOLDS_KEY: 7.0},
        ),
    )
    assert tuned.ticks._entry_pipeline._band_drift_max_holds == 7
