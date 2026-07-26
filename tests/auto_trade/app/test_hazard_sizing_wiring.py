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

from auto_trade.observe.event_window import EventSchedulePublication
from auto_trade.observe.macro_calendar import EventKind, MacroEvent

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
