"""Composition 계약(P2-O6): EVENT_WINDOW 생산자가 자격증명 없이 조립되고 소비자까지 도달하는가.

2026-07-26 감사가 잡은 결함은 로직이 아니라 **배선**이었다: FOMC/CPI/NFP 창을 계산하는 코드는 있었고
×0.5 사이징도 단위 테스트까지 있었으나, 그것을 발행하는 유일한 주체가 Finnhub/FRED 키가 있을 때만
조립되는 macro collector 였다 — 키 없는 배포(=현행)에는 producer 가 0이라 방어가 한 번도 발동하지
않았다. 그래서 이 파일은 로직이 아니라 조립을 검증한다(§3-N "생산자만 만들고 소비자 미배선" 재발 방지).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from auto_trade.market_data.event_window import EventWindowSourceStatus
from auto_trade.market_data.macro_calendar import EventKind, EventWindow
from auto_trade.risk.hazard_sizing_policy import EVENT_RELEASE_SIZE_MULTIPLIER
from auto_trade.risk.models import RiskLimits

from tests.auto_trade.app.test_bootstrap_runtime import _build

FOMC_AT = datetime(2026, 7, 29, 18, 0, tzinfo=timezone.utc)
IN_RELEASE = FOMC_AT - timedelta(hours=2)
QUIET = datetime(2026, 7, 20, 0, 0, tzinfo=timezone.utc)


def _scan(assembled):
    return assembled.ticks._scan_pipeline


def test_the_event_window_publisher_is_assembled_without_any_credential(tmp_path) -> None:
    """키 없는 배포에도 producer 가 존재해야 한다 — 부재가 곧 방어 사망이었다."""
    scan = _scan(_build(tmp_path))
    assert scan._event_window_publisher is not None
    assert scan._market_context_holder is not None


def test_scan_entry_and_manage_share_one_event_axis(tmp_path) -> None:
    assembled = _build(tmp_path)
    holder = _scan(assembled)._market_context_holder
    assert holder is assembled.ticks._entry_pipeline._market_context_holder
    assert holder is assembled.ticks._manage_pipeline._market_context_holder


def test_a_scan_tick_publishes_and_reads_the_same_revision(tmp_path, monkeypatch) -> None:
    """발행→소비가 한 revision 으로 닫히는가 (프레임과 사실의 정합)."""
    assembled = _build(tmp_path)
    scan = _scan(assembled)
    monkeypatch.setattr(scan, "_clock", lambda: (IN_RELEASE, 1.0))

    fact = scan._refresh_event_window()

    assert fact is not None
    assert fact.source_status is EventWindowSourceStatus.OK
    assert fact.window is EventWindow.RELEASE
    assert fact.event_kind is EventKind.FOMC
    assert fact.revision == scan._market_context_holder.revision == 1


def test_the_published_window_reaches_entry_sizing(tmp_path, monkeypatch) -> None:
    """END-TO-END: 스캔 lane 이 발행한 창이 엔트리 명목가를 실제로 줄인다(표시가 아니라 영향)."""
    assembled = _build(tmp_path)
    scan = _scan(assembled)
    entry = assembled.ticks._entry_pipeline
    monkeypatch.setattr(scan, "_clock", lambda: (IN_RELEASE, 1.0))

    baseline = entry._event_scaled_limits(IN_RELEASE)
    assert baseline.target_notional_fraction == entry._limits.target_notional_fraction

    scan._refresh_event_window()
    scaled = entry._event_scaled_limits(IN_RELEASE)

    assert scaled.target_notional_fraction == (
        entry._limits.target_notional_fraction * EVENT_RELEASE_SIZE_MULTIPLIER
    )
    # 비율 보존 — 게이트가 보는 risk/notional 비율은 그대로이므로 진입 가능성 판정은 불변이다.
    assert scaled.max_trade_risk_fraction / scaled.target_notional_fraction == (
        entry._limits.max_trade_risk_fraction / entry._limits.target_notional_fraction
    )


def test_a_quiet_instant_leaves_entry_sizing_byte_identical(tmp_path, monkeypatch) -> None:
    assembled = _build(tmp_path)
    scan = _scan(assembled)
    entry = assembled.ticks._entry_pipeline
    monkeypatch.setattr(scan, "_clock", lambda: (QUIET, 1.0))

    scan._refresh_event_window()

    assert entry._event_scaled_limits(QUIET) == entry._limits


def test_a_publisher_sink_fault_never_aborts_a_scan_tick(tmp_path, monkeypatch) -> None:
    assembled = _build(tmp_path)
    scan = _scan(assembled)

    def _boom(publication):
        raise RuntimeError("sink exploded")

    monkeypatch.setattr(scan._event_window_publisher, "_sink", _boom)
    monkeypatch.setattr(scan, "_clock", lambda: (IN_RELEASE, 1.0))

    fact = scan._refresh_event_window()  # 발행은 실패했지만 tick 은 살아있다
    assert fact is not None and not fact.usable  # 아무 발행도 없으므로 MISSING


def test_a_producer_failure_is_recorded_so_scan_and_entry_agree(
    tmp_path, monkeypatch
) -> None:
    """생산자 실패를 발행해 기록한다 — scan 프레임의 evidence 와 entry 사이징이 같은 ERROR 를 본다."""
    assembled = _build(tmp_path)
    scan = _scan(assembled)
    entry = assembled.ticks._entry_pipeline
    monkeypatch.setattr(scan, "_clock", lambda: (IN_RELEASE, 1.0))
    monkeypatch.setattr(
        scan._event_window_publisher,
        "schedule_for",
        lambda now: (_ for _ in ()).throw(RuntimeError("schedule exploded")),
    )

    scan_fact = scan._refresh_event_window()
    entry_fact = entry._event_window_fact(IN_RELEASE)

    assert scan_fact is not None
    assert scan_fact.source_status is EventWindowSourceStatus.ERROR
    assert entry_fact.source_status is scan_fact.source_status
    assert entry_fact.fallback_reason == scan_fact.fallback_reason
    # 실패해도 진입은 막지 않는다(축 미참여).
    assert entry._event_scaled_limits(IN_RELEASE) == entry._limits


def test_the_numeric_macro_lane_is_never_starved_by_event_publications(
    tmp_path, monkeypatch
) -> None:
    """THE STARVATION LOCK (quant S2, 최우선): 스캔 tick 마다의 이벤트 발행이 뒤늦은 수치 프레임을
    거부하면 SPY/뉴스/변동성 축과 manage macro-hold 가 조용히 영구 1.0 이 된다."""
    from datetime import timedelta

    from auto_trade.market_data.market_context import (
        MacroField,
        MarketContext,
        UsMarketContext,
    )
    from auto_trade.market_data.macro_calendar import resolve_event_context
    from auto_trade.market_data.us_session import MacroFreshness, UsSessionState

    assembled = _build(tmp_path)
    scan = _scan(assembled)
    holder = scan._market_context_holder
    monkeypatch.setattr(scan, "_clock", lambda: (IN_RELEASE, 1.0))
    for _ in range(3):
        scan._refresh_event_window()

    numeric_at = IN_RELEASE - timedelta(seconds=45)
    holder.publish(
        MarketContext(
            resolved_at=numeric_at,
            us_market=UsMarketContext(
                resolved_at=numeric_at,
                session_state=UsSessionState.REGULAR,
                fields={
                    "SPY": MacroField(
                        name="SPY",
                        kind="etf",
                        value=500.0,
                        event_time=numeric_at,
                        freshness=MacroFreshness.FRESH,
                        change_pct=-3.0,
                    )
                },
            ),
            events=resolve_event_context(numeric_at),
        )
    )

    context = holder.latest_within(IN_RELEASE, 600.0)
    assert context is not None, "이벤트 발행이 수치 레인을 굶겼다"
    assert context.us_market.field("SPY") is not None
    # 이벤트 축도 살아있다 — 두 레인이 서로를 지우지 않는다.
    assert holder.latest_event_window(IN_RELEASE).window is EventWindow.RELEASE


def test_no_numeric_publication_leaves_the_manage_macro_read_absent(
    tmp_path, monkeypatch
) -> None:
    """키 없는 배포: 이벤트 축만 있고 수치 프레임은 없다 → manage 의 macro_context 는 이전처럼 None."""
    assembled = _build(tmp_path)
    scan = _scan(assembled)
    monkeypatch.setattr(scan, "_clock", lambda: (IN_RELEASE, 1.0))
    scan._refresh_event_window()

    assert scan._market_context_holder.latest_within(IN_RELEASE, 600.0) is None
    assert scan._refresh_event_window().usable


def test_the_add_lane_prices_the_same_hazard_as_the_entry_lane(
    tmp_path, monkeypatch
) -> None:
    """ADD(위험 증가)도 같은 정책을 경유한다 — RELEASE 창에서 스케일인이 전량 크기면 축이 반쪽이다."""
    assembled = _build(tmp_path)
    scan = _scan(assembled)
    manage = assembled.ticks._manage_pipeline
    entry = assembled.ticks._entry_pipeline
    monkeypatch.setattr(scan, "_clock", lambda: (IN_RELEASE, 1.0))

    assert manage._hazard_size_multiplier(IN_RELEASE) == 1.0  # 창 발행 전 = 무배수

    scan._refresh_event_window()
    multiplier = manage._hazard_size_multiplier(IN_RELEASE)

    assert multiplier == EVENT_RELEASE_SIZE_MULTIPLIER
    # 두 레인이 같은 배수를 적용한다(정책 SSOT 공유).
    entry_scaled = entry._event_scaled_limits(IN_RELEASE)
    assert multiplier == (
        entry_scaled.target_notional_fraction / entry._limits.target_notional_fraction
    )
    # ENTRY 레인은 비율 보존 limits 축소를 유지한다(그 레인에선 그것이 옳다).
    assert entry_scaled.max_trade_risk_fraction / entry_scaled.target_notional_fraction == (
        entry._limits.max_trade_risk_fraction / entry._limits.target_notional_fraction
    )
    # ADD 레인은 limits 를 건드리지 않는다 — 배수는 승인 수량에 적용된다(HF-2 item 1):
    # limits 축소는 ADD 의 기존-레그 리스크 네팅과 겹쳐 평시 허용 ADD 를 no_addable_quantity 로 만들었다.
    assert manage._limits.max_trade_risk_fraction == RiskLimits().max_trade_risk_fraction
