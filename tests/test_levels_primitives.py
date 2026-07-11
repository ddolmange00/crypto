"""tests/test_levels_primitives.py — 레벨 최하위 SSOT primitive 회귀 pin (H-6, trade-rebuild Wave 1 S6).

이주 최하위 SSOT(find_swing_highs/lows · wilder_atr · analyze_key_levels)의 **현행 거동을 고정**한다
(수정 아님 — 회귀 검출력 확보). research §A-4/§A-2 H-6 갭: 이 3종을 이름으로 직접 검증하는 dedicated
테스트 부재였다(soft-consumer 만 간접 검증 → 회귀 미검출 위험). 값은 전부 손계산 대조.
"""
from __future__ import annotations

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows
from engine.observe.analysis.technical import wilder_atr
from trade.levels.sources.key import analyze_key_levels
from trade.levels.sources.round_number import find_round_numbers


class _Bar:
    """high/low(/close) 만 갖는 최소 캔들. 필드 미지정 = 접근 안 함(None 명시 가능)."""
    def __init__(self, high=None, low=None, close=None):
        self.high = high
        self.low = low
        self.close = close


# ══════════════════════════════════════════════════════════════════════════════
# 1) find_swing_highs / find_swing_lows — strict tie · right/left 확인 경계 · 빈/짧은 입력
# ══════════════════════════════════════════════════════════════════════════════

def test_find_swing_strict_tie_behavior():
    """strict=True(default)=`>`(tie 제외) vs strict=False=`>=`(평평한 극점 tie 포함)."""
    highs = [1.0, 5.0, 5.0, 5.0, 1.0]   # center==이웃 tie
    assert find_swing_highs(highs, 2, 2) == []               # strict `>`: tie 배제
    assert find_swing_highs(highs, 2, 2, strict=False) == [2]  # `>=`: center tie 포함
    lows = [9.0, 3.0, 3.0, 3.0, 9.0]
    assert find_swing_lows(lows, 2, 2) == []
    assert find_swing_lows(lows, 2, 2, strict=False) == [2]


def test_find_swing_right_confirmation_boundary():
    """마지막 `right` 봉은 피벗 불가(right-confirmation = lookahead-free). 인덱스 범위 range(left, n-right)."""
    # 인-레인지 피벗(index 2=9)은 잡히고, 우측 확인 밖 극점(index 6=20)은 잡히지 않는다.
    highs = [1.0, 2.0, 9.0, 2.0, 1.0, 2.0, 20.0]   # n=7, range(2, 5) → i∈{2,3,4}
    res = find_swing_highs(highs, 2, 2)
    assert res == [2]           # 9 만 검출
    assert 6 not in res         # 우측 2봉 이내 극점(20) 미검출 = right-confirmation


def test_find_swing_left_confirmation_boundary():
    """처음 `left` 봉도 피벗 불가(좌측 확인 필요)."""
    highs = [20.0, 2.0, 1.0, 2.0, 9.0, 2.0, 1.0]   # n=7, range(2, 5) → i∈{2,3,4}
    res = find_swing_highs(highs, 2, 2)
    assert res == [4]           # 9(index 4) 만 검출
    assert 0 not in res         # 좌측 확인 밖 극점(20, index 0) 미검출


def test_find_swing_empty_and_short_input():
    """빈/짧은 입력 = 빈 리스트(n < left+right+1 이면 스캔 범위 없음)."""
    assert find_swing_highs([], 2, 2) == []
    assert find_swing_lows([], 2, 2) == []
    assert find_swing_highs([1.0, 2.0, 3.0], 2, 2) == []        # n=3 → range(2,1) 공집합
    assert find_swing_highs([1.0, 2.0, 3.0, 4.0], 2, 2) == []   # n=4 → range(2,2) 공집합


# ══════════════════════════════════════════════════════════════════════════════
# 2) wilder_atr — 수계산 대조 · len<period+1→None · 부분평균 fallback
# ══════════════════════════════════════════════════════════════════════════════

def test_wilder_atr_hand_calc_parity():
    """SMA init → Wilder EMA 롤링 손계산 대조.
    TR = max(h-l, |h-prev_close|, |l-prev_close|).
    c1..c3 TR = [2, 2, 4]; period=2 → SMA init mean([2,2])=2.0 → roll [4]: (2·1+4)/2 = 3.0.
    """
    candles = [
        _Bar(10.0, 8.0, 9.0),
        _Bar(11.0, 9.0, 10.0),   # TR = max(2, 2, 0) = 2
        _Bar(12.0, 10.0, 11.0),  # TR = max(2, 2, 0) = 2
        _Bar(13.0, 9.0, 12.0),   # TR = max(4, 2, 2) = 4
    ]
    assert wilder_atr(candles, period=2) == 3.0


def test_wilder_atr_insufficient_returns_none():
    """len(candles) < period+1 → None (첫 가드)."""
    short = [_Bar(10.0, 8.0, 9.0), _Bar(11.0, 9.0, 10.0), _Bar(12.0, 10.0, 11.0)]
    assert wilder_atr(short, period=3) is None    # len=3 < 4
    assert wilder_atr([_Bar(1.0, 1.0, 1.0)] * 5, period=14) is None  # len=5 < 15


def test_wilder_atr_partial_average_fallback():
    """유효 TR 수 < period → 남은 TR 의 단순 평균(부분평균 fallback, lookahead-free).
    첫 가드(len≥period+1)는 통과하나 None-필드 봉이 TR 을 떨궈 len(trs)<period 가 되는 경로.
    c1/c2 high=None → TR 스킵; c3/c4 TR = [4, 4] → mean = 4.0.
    """
    candles = [
        _Bar(10.0, 8.0, 9.0),
        _Bar(None, 9.0, 10.0),    # high=None → i=1 TR 스킵
        _Bar(None, 10.0, 11.0),   # high=None → i=2 TR 스킵
        _Bar(13.0, 9.0, 12.0),    # i=3 TR = max(4, 2, 2) = 4
        _Bar(16.0, 12.0, 13.0),   # i=4 TR = max(4, 4, 0) = 4
    ]
    # len=5 ≥ period+1=5 통과, 유효 trs=[4,4] len=2 < 4 → 부분평균
    assert wilder_atr(candles, period=4) == 4.0


# ══════════════════════════════════════════════════════════════════════════════
# 3) analyze_key_levels — PDH/PDL·PWH/PWL 슬라이스 · ±10% 필터 · 라운드 스텝
# ══════════════════════════════════════════════════════════════════════════════

def _daily(highs_lows):
    return [_Bar(h, l) for (h, l) in highs_lows]


def test_analyze_key_levels_pdh_pdl_pwh_pwl_slices():
    """PDH/PDL = candles_1d[-2](어제) · PWH/PWL = [-8:-1] 7봉 max/min. 합성 일봉으로 슬라이스 정확성 고정."""
    daily = _daily([
        (50500.0, 49500.0),   # idx0
        (50600.0, 49400.0),   # idx1
        (52000.0, 48000.0),   # idx2 = 주간 극값(PWH/PWL)
        (50400.0, 49600.0),   # idx3
        (50700.0, 49300.0),   # idx4
        (50800.0, 49200.0),   # idx5
        (51000.0, 49000.0),   # idx6 = 어제(PDH/PDL)
        (50100.0, 49900.0),   # idx7 = 오늘
    ])
    rep = analyze_key_levels(50000.0, daily, None)
    lv = {(x.level_type, round(x.price, 6)) for x in rep.levels}
    assert ("pdh", 51000.0) in lv     # 어제 봉[-2] high
    assert ("pdl", 49000.0) in lv     # 어제 봉[-2] low
    assert ("pwh", 52000.0) in lv     # 주간 window max high (idx2)
    assert ("pwl", 48000.0) in lv     # 주간 window min low (idx2)
    # strength 라벨 보존(PDH/PDL=4, PWH/PWL=5)
    by_type = {x.level_type: x.strength for x in rep.levels}
    assert by_type["pdh"] == 4 and by_type["pwl"] == 5


def test_analyze_key_levels_ten_pct_filter_drops_far_level():
    """현재가에서 >10% 떨어진 레벨은 drop. 주간 고점을 +20% 로 두면 pwh 자체가 필터링돼 사라진다."""
    daily = _daily([
        (50500.0, 49500.0),
        (50600.0, 49400.0),
        (60000.0, 48000.0),   # idx2 주간 고점 60000 = 현재가 50000 대비 +20% → pwh 필터 대상
        (50400.0, 49600.0),
        (50700.0, 49300.0),
        (50800.0, 49200.0),
        (51000.0, 49000.0),   # 어제
        (50100.0, 49900.0),
    ])
    rep = analyze_key_levels(50000.0, daily, None)
    assert not any(x.level_type == "pwh" for x in rep.levels)   # 60000 = >10% → drop
    assert any(x.level_type == "pwl" and abs(x.price - 48000.0) < 1e-9 for x in rep.levels)  # 48000 = 유지


def test_analyze_key_levels_too_few_daily_no_pdh():
    """일봉 2개 미만 = PDH/PDL 미산출(가드)."""
    rep = analyze_key_levels(50000.0, _daily([(50100.0, 49900.0)]), None)
    assert not any(x.level_type in ("pdh", "pdl") for x in rep.levels)


def test_find_round_numbers_step_and_filter():
    """라운드 스텝 = max(10^(자릿수−2), 100), ±10% 필터."""
    # price=50000 → step=1000. base=50000, offset −3..3 → 47000..53000 (전부 ±10% 이내).
    rn = find_round_numbers(50000.0, count=3)
    prices = sorted(x.price for x in rn)
    assert prices == [47000.0, 48000.0, 49000.0, 50000.0, 51000.0, 52000.0, 53000.0]
    assert all(x.level_type == "round_number" and x.strength == 2 for x in rn)
    # price=100 → step=max(10,100)=100. 이웃 라운드(200/0)는 ±10% 밖 → 100 만 생존.
    assert [x.price for x in find_round_numbers(100.0, count=3)] == [100.0]
    # price≤0 → 빈 리스트(div0 가드).
    assert find_round_numbers(0.0, count=3) == []
