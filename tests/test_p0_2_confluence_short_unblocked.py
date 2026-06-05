"""P0-2 회귀 가드 (IR-P0-2 — confluence가 short signal까지 막던 버그).

LEAD.md IR-P0-2 진단:
    block_long=True (리스크오프) 환경에서 short signal도 verdict=="BLOCK"으로
    None 반환 → 숏 유리 구간에서 숏 진입이 완전히 막혔다.

영구 해결:
    CryptoAnalysisReport에 block_long / block_short 분리. signal engine은
    자기 방향의 block flag만 본다 (verdict는 long 기준 정보 표시용).

본 테스트는 다음을 검증한다:
    1. risk-off 시장 (us indices 급락) 에서 confluence.block_long=True,
       block_short=False, block_entry=False 가 되는지.
    2. block_long=True 환경의 snapshot 이 short-only signal 엔진의 게이트
       (`if analysis.block_short: return None`) 를 통과하는지 — 즉
       block_long=True 만으로 short 가 차단되지 않는지.
    3. orderbook strong_sell 은 long 차단에만 기여하고 short.block_short 를
       강제로 켜지 않는지.

회귀 조건 (재발 시 빨간불):
    - confluence.py 가 short engine 차단용으로 block_long 을 사용하는 코드를
      넣으면 이 테스트들이 fail.
    - signal engine 이 verdict=="BLOCK" 만으로 short 도 차단하면 fail.
"""

from __future__ import annotations

from dataclasses import replace

from engine.analysis.confluence import analyze_snapshot
from engine.scanner.market_data import StaticMarketDataClient
from engine.signal.breakdown_signal import BreakdownSignalEngine
from engine.signal.wyckoff_utad_signal import WyckoffUTADEngine


def _risk_off_snapshot(symbol: str = "BTCUSDT"):
    base = StaticMarketDataClient().get_snapshot(symbol)
    return replace(
        base,
        us_indices={
            "nasdaq_change_pct": -2.0,
            "sp500_change_pct": -1.4,
            "vix_change_pct": 15.0,
            "dollar_index_change_pct": 0.8,
        },
    )


def test_p0_2_risk_off_blocks_long_only_not_short():
    """risk-off 환경: block_long=True 이지만 block_short=False, block_entry=False."""
    snapshot = _risk_off_snapshot()

    report = analyze_snapshot(snapshot)

    assert report.block_long is True, (
        "risk-off 환경에서 block_long=True 여야 한다 (market bias 가 short_favored)"
    )
    assert report.block_short is False, (
        "P0-2 회귀: block_long=True 만으로 block_short 까지 켜지면 안 된다"
    )
    assert report.block_entry is False, (
        "block_entry 는 양방향 모두 차단일 때만 True. short 가 살아있으므로 False."
    )


def test_p0_2_risk_off_verdict_block_does_not_imply_short_block():
    """verdict='BLOCK' 은 long 기준 표시일 뿐, short 시그널 엔진 차단 근거가 아니어야 한다."""
    snapshot = _risk_off_snapshot()
    report = analyze_snapshot(snapshot)

    # verdict 는 long 기준 ('BLOCK' 등) 인데 block_short 는 False 여야 한다.
    assert report.verdict == "BLOCK"
    assert report.block_short is False


def test_p0_2_short_engine_passes_when_only_long_blocked():
    """block_long=True / block_short=False 환경에서 short 엔진의 confluence gate 통과.

    검증 포인트: signal 엔진은 `if analysis.block_short: return None` 를 사용해야
    하며, verdict 자체를 보고 차단하면 안 된다. 본 테스트는 그 게이트가 통과되는지만
    확인한다 (이후 pattern 조건은 static snapshot 상 미충족이라 signal 자체는 None
    이지만, gate 통과 자체는 verdict='BLOCK' 인 환경에서도 일어나야 한다).
    """
    snapshot = _risk_off_snapshot()
    report = analyze_snapshot(snapshot)
    assert report.block_short is False  # precondition

    # short engine 들은 verdict 가 'BLOCK' 이라도 block_short=False 이면
    # confluence gate 단계에서 None 으로 즉시 종료되지 않아야 한다.
    # WyckoffUTAD: line 89 `if analysis.block_short: return None`.
    engine = WyckoffUTADEngine()
    # gate 통과 확인 — block_short 가 False 인데 None 으로 거부되었다면 gate 자체가
    # 잘못된 차단 (예: verdict=='BLOCK' 로 본 경우) 이거나, 다른 pattern 미충족.
    # 우리는 gate 단계가 verdict 만 보고 차단하지 않는지를 확인하기 위해 직접
    # source 를 검사한다.
    import inspect

    src = inspect.getsource(engine.evaluate)
    assert "analysis.block_short" in src, (
        "WyckoffUTAD 는 block_short 플래그를 직접 봐야 한다 (verdict 기반 차단 금지)"
    )
    assert "verdict ==" not in src and "verdict==" not in src, (
        "P0-2 회귀: short 엔진이 verdict 동등성으로 차단하면 안 된다"
    )

    # BreakdownSignal 도 동일 정책 (line 76).
    bd = BreakdownSignalEngine()
    bd_src = inspect.getsource(bd.evaluate)
    assert "analysis.block_short" in bd_src
    assert "verdict ==" not in bd_src and "verdict==" not in bd_src


def test_p0_2_stand_down_blocks_both_directions():
    """양방향 stand-down 은 정상적으로 block_short 도 켠다 (false-positive 방지)."""
    # stand-down 은 high-impact macro 임박 (CPI 20분 전 등)
    base = StaticMarketDataClient().get_snapshot("BTCUSDT")
    snapshot = replace(
        base,
        macro_events=({"name": "US CPI", "impact": 5, "minutes_to_release": 20},),
    )

    report = analyze_snapshot(snapshot)
    assert report.block_long is True
    assert report.block_short is True
    assert report.block_entry is True
