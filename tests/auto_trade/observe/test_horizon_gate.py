"""봉수 리터럴 게이트 — 시간 지평(H 계급) 심볼은 **정책 파생으로만** 정의된다.

대표님 지시(2026-09-13): *"빗각이 TF 별로 14봉 하드코딩된 거 같은데 … 그딴 식으로
하드코딩되어서 로직 산출하는 거 전수조사해서 뜯어고쳐놔."* 예시는 빗각 하나였지만 문제
클래스는 **TF 와 무관하게 봉 개수로 고정된 시간지평**이고, 이 파일이 그 클래스를 잠근다.

방식 = **허용 리터럴 레지스트리**(브리틀 정규식 금지). 정규식으로 "숫자 리터럴 금지"를 치면
계급이 다른 값(P 봉단위 관례·S 표본 수·F 페이지 한도·K 기하 상수)까지 잡히거나, 반대로
변수명 하나 바꾸면 통과하는 가짜 게이트가 된다. 그래서 인벤토리의 H 행이 가리키던 **심볼
이름을 직접 읽고**, 그 값이 정책에서 파생됐는지(또는 왜 리터럴로 남았는지)를 행마다 잠근다.

세 갈래 잠금:
  1. **파생 심볼** — 런타임 값이 ``horizons`` 표에서 계산한 값과 **정확히 같아야** 한다.
     리터럴을 되돌리면(뮤테이션) 그 등식이 깨져 이 파일이 먼저 실패한다.
  2. **등록 리터럴** — 계급(P/S/F/K)과 근거를 적어 둔 값. 값 자체가 계약이라 정책이 바꾸지
     않는다(예: ATR 14 = Wilder 관례). 근거 없는 등록은 만들지 않는다.
  3. **소스 스캔** — 이관된 모듈에 "봉 수를 뜻하는 새 리터럴"이 슬며시 다시 들어오지 않는지
     확인한다(허용 목록 밖의 `= <정수>` 대입 중 봉/창 어휘를 가진 이름만 대상).
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from auto_trade.app.scan import KLINE_RESPONSE_MAX_BARS
from auto_trade.levels.book import LEVEL_BOOK_STRUCTURAL_WINDOW_BARS
from auto_trade.levels.config import LevelConfig
from auto_trade.manage.evidence import MANAGE_CANDLE_WINDOW_BARS, ManageEvidenceConfig
from auto_trade.observe import conditions as conditions_module
from auto_trade.observe import market_view as market_view_module
from auto_trade.observe.cascade import CASCADE_ATR15_PERIOD, CASCADE_ATR15_WINDOW_BARS
from auto_trade.observe.horizons import (
    CVD_DIVERGENCE,
    HURST_RETURNS,
    PER_BAR_CONVENTIONS,
    PIVOT_K,
    RV_BASELINE,
    STRUCTURE,
    TREND_ANGLE,
    Z_BASELINE_SAMPLES,
    bars_for,
    bars_in,
    resolve,
)
from auto_trade.observe.indicators import (
    RANGE_VOL_BASELINE,
    RANGE_VOL_PERIOD,
    TREND_ATR_PERIOD,
    bar_flow_lookback,
    build_trend_facts,
    wilder_adx_lookback,
    wilder_lookback,
)
from auto_trade.observe.models import Timeframe


_SRC = pathlib.Path(__file__).resolve().parents[3] / "00_auto_trade" / "src" / "auto_trade"

#: 인벤토리 H 행이 가리키던 엔진 심볼 → **정책에서 계산한 기대값**.
#: 등식이 깨지는 유일한 경우는 누군가 리터럴을 되돌렸을 때다(뮤테이션 프로브가 그것을 증명한다).
DERIVED_FROM_POLICY = {
    # 빗각 — TF 별 M 지평 봉 수. 구 구현은 전 TF 14봉이었다.
    "trend_facts.slope_lookback@1m": (
        lambda: _slope_lookback(Timeframe.M1),
        lambda: bars_for(TREND_ANGLE[Timeframe.M1][1], Timeframe.M1),
    ),
    "trend_facts.slope_lookback@15m": (
        lambda: _slope_lookback(Timeframe.M15),
        lambda: bars_for(TREND_ANGLE[Timeframe.M15][1], Timeframe.M15),
    ),
    "trend_facts.slope_lookback@4h": (
        lambda: _slope_lookback(Timeframe.H4),
        lambda: bars_for(TREND_ANGLE[Timeframe.H4][1], Timeframe.H4),
    ),
    # CVD / 플로우 다이버전스 창.
    "indicators.bar_flow_lookback@1m": (
        lambda: bar_flow_lookback(Timeframe.M1),
        lambda: bars_for(CVD_DIVERGENCE[Timeframe.M1][1], Timeframe.M1),
    ),
    "indicators.bar_flow_lookback@1h": (
        lambda: bar_flow_lookback(Timeframe.H1),
        lambda: bars_for(CVD_DIVERGENCE[Timeframe.H1][1], Timeframe.H1),
    ),
    # 백분위 사전분포 = 표본 수(S) — 두 소비자가 같은 정책 상수를 읽는다.
    "indicators.RANGE_VOL_BASELINE": (
        lambda: RANGE_VOL_BASELINE, lambda: Z_BASELINE_SAMPLES[0]),
    "conditions._VOL_LOOKBACK": (
        lambda: conditions_module._VOL_LOOKBACK, lambda: Z_BASELINE_SAMPLES[0]),
    # O5 히스테리시스 리플레이 창 = 시간 선언(2일) → H1 봉 수.
    "conditions._REPLAY_WINDOW": (
        lambda: conditions_module._REPLAY_WINDOW,
        lambda: bars_in(conditions_module._REPLAY_WINDOW_SECONDS, Timeframe.H1),
    ),
    # 상대강도 지평 = 1h/4h 시간 선언 → H1 봉 수.
    "market_view.RS_HORIZON_BARS": (
        lambda: market_view_module.RS_HORIZON_BARS,
        lambda: tuple(
            bars_in(seconds, Timeframe.H1)
            for seconds in market_view_module.RS_HORIZON_SECONDS
        ),
    ),
    # LevelBook 구조 접미사 = 구조 정책 M 지평(구 표는 TF 별 손 숫자 8/31/45/105/269/155).
    "levels.LEVEL_BOOK_STRUCTURAL_WINDOW_BARS": (
        lambda: dict(LEVEL_BOOK_STRUCTURAL_WINDOW_BARS),
        lambda: {
            tf: bars_for(STRUCTURE[tf][1], tf)
            for tf in LEVEL_BOOK_STRUCTURAL_WINDOW_BARS
        },
    ),
    # 확정 피벗 반폭 — 책 기본값은 관리 TF(M3), 관리 증거는 자기 구조 TF(H1).
    "levels.LevelConfig.swing_pivot_k": (
        lambda: LevelConfig().swing_pivot_k, lambda: PIVOT_K[Timeframe.M3]),
    "manage.ManageEvidenceConfig.swing_pivot_k": (
        lambda: ManageEvidenceConfig().swing_pivot_k, lambda: PIVOT_K[Timeframe.H1]),
    # 관리 캔들 창 = 쓰는 지표의 P warm-up 최댓값(값 140 불변, 리터럴 14 제거).
    "manage.MANAGE_CANDLE_WINDOW_BARS": (
        lambda: MANAGE_CANDLE_WINDOW_BARS,
        lambda: max(
            wilder_lookback(PER_BAR_CONVENTIONS["atr"].bar_periods[0]),
            wilder_adx_lookback(PER_BAR_CONVENTIONS["adx"].bar_periods[0]),
        ),
    ),
    # cascade ATR 창 = 그 P 관례의 warm-up.
    "cascade.CASCADE_ATR15_WINDOW_BARS": (
        lambda: CASCADE_ATR15_WINDOW_BARS, lambda: wilder_lookback(CASCADE_ATR15_PERIOD)),
}

#: 값 자체가 계약이라 **정책이 바꾸지 않는** 리터럴. 계급과 근거를 반드시 적는다(근거 없는
#: 등록은 곧 "고치기 싫어서 예외 처리"다).
REGISTERED_LITERALS = {
    "indicators.TREND_ATR_PERIOD": (
        14, "P", "Wilder ATR 관례 — horizons.PER_BAR_CONVENTIONS['atr'] 등록, 추세 지평 아님"),
    "indicators.RANGE_VOL_PERIOD": (
        14, "P", "GK/RS 평활 기간 = 같은 ATR 관례(별도 등록을 새로 만들면 그것이 이원화다)"),
    "conditions._ADX_PERIOD": (14, "P", "Wilder ADX 관례 — PER_BAR_CONVENTIONS['adx']"),
    "conditions._ATR_PERIOD": (14, "P", "Wilder ATR 관례 — PER_BAR_CONVENTIONS['atr']"),
    "conditions._VOL_MIN_SAMPLE": (
        20, "S", "신규 상장 가드 표본 하한(vol_state.py:35) — 창 길이가 아니라 표본 수"),
    "conditions._HURST_MIN_LAG": (10, "S", "R/S lag 하한(hurst.py:25) — 봉 수 아님"),
    "conditions._HURST_MAX_LAG_CAP": (50, "S", "R/S lag 상한(regime_classifier.py:145)"),
    "conditions._HURST_RETURN_WINDOW": (
        480, "S",
        "측정 결박: _HURST_NULL_SIGMA(0.04615)가 **정확히 n=480, lags 10..50** 에서 6,000 draws "
        "로 측정됐고 밴드가 그 sigma 에서 유도된다. 정책 하한 512 로 올리려면 512 에서 null "
        "sigma 를 재측정해야 하므로(근거 없는 값 이동 금지) U9-c 로 이월 — 격차는 "
        "_HURST_POLICY_FLOOR_RETURNS 로 코드에 남겨 침묵하지 않는다"),
    "scan.KLINE_RESPONSE_MAX_BARS": (
        500, "F", "한 kline 응답의 행 상한(venue 사실) — 지평이 아니라 공급 한도"),
}


def _slope_lookback(tf: Timeframe) -> int:
    """그 TF 의 ``TrendFacts.slope_lookback`` — 빈 창에서도 **요구 봉 수**를 싣는다."""
    return build_trend_facts((), tf=tf).slope_lookback


@pytest.mark.parametrize("symbol", sorted(DERIVED_FROM_POLICY))
def test_horizon_symbols_are_policy_derived_not_bar_count_literals(symbol) -> None:
    actual, expected = DERIVED_FROM_POLICY[symbol]
    assert actual() == expected(), (
        f"{symbol} 이 정책 파생값과 다르다 — 봉 수 리터럴이 되돌아왔을 가능성"
    )


def test_registered_literals_still_hold_their_declared_values() -> None:
    """등록 리터럴은 **값이 계약**이다 — 조용히 움직이면 등록의 근거가 거짓이 된다."""
    live = {
        "indicators.TREND_ATR_PERIOD": TREND_ATR_PERIOD,
        "indicators.RANGE_VOL_PERIOD": RANGE_VOL_PERIOD,
        "conditions._ADX_PERIOD": conditions_module._ADX_PERIOD,
        "conditions._ATR_PERIOD": conditions_module._ATR_PERIOD,
        "conditions._VOL_MIN_SAMPLE": conditions_module._VOL_MIN_SAMPLE,
        "conditions._HURST_MIN_LAG": conditions_module._HURST_MIN_LAG,
        "conditions._HURST_MAX_LAG_CAP": conditions_module._HURST_MAX_LAG_CAP,
        "conditions._HURST_RETURN_WINDOW": conditions_module._HURST_RETURN_WINDOW,
        "scan.KLINE_RESPONSE_MAX_BARS": KLINE_RESPONSE_MAX_BARS,
    }
    assert set(live) == set(REGISTERED_LITERALS)
    for symbol, value in live.items():
        declared, klass, reason = REGISTERED_LITERALS[symbol]
        assert value == declared, f"{symbol}: 등록값 {declared} != 실제 {value}"
        assert klass in {"P", "S", "F", "K"}, f"{symbol}: H 계급은 등록이 아니라 파생 대상이다"
        assert reason.strip(), f"{symbol}: 근거 없는 등록 금지"


def test_a_timeframe_without_a_policy_row_fails_closed_rather_than_inventing_a_horizon() -> None:
    """정책에 행이 없는 TF 는 **크게 실패**한다 — 보간한 지평으로 조용히 돌지 않는다.

    오늘 라이브 fetch 맵은 정책 TF 6종뿐이므로 이 경로는 닿지 않는다. 닿게 되는 조건은
    하나다: 정책 표에 행이 없는 TF(M30/W1/MO1)를 요구하는 무기를 로스터에 넣는 것 — 그때는
    R3 행을 먼저 만들어야 한다는 뜻이고, 그 사실이 KeyError 로 즉시 드러나는 편이 낫다
    (기권으로 돌리면 그 TF 의 추세 사실이 영구히 비어 있는데 아무것도 실패하지 않는다).
    """
    assert Timeframe.M30 not in TREND_ANGLE
    with pytest.raises(KeyError):
        build_trend_facts((), tf=Timeframe.M30)
    with pytest.raises(KeyError):
        bar_flow_lookback(Timeframe.M30)
    # 그리고 오늘의 파생 fetch 맵은 정책 TF 안에 있다(이 경로가 닿지 않는다는 근거).
    from auto_trade.app.composition import assemble_weapons
    from auto_trade.app.scan import _derive_fetch_limits

    assert set(_derive_fetch_limits(assemble_weapons())) <= set(TREND_ANGLE)


def test_the_rv_baseline_refusal_table_is_why_the_percentile_baseline_stays_sample_class() -> None:
    """RV 시간 기준선은 느린 TF 에서 **자기 하한에 걸려 거부**된다 — 그래서 백분위 기준선을
    거기로 옮기지 않았다(A4 검수 지적 4).

    옮겼다면 선택지는 둘뿐이었다: ①H1 백분위를 24봉(하한 30 미달)으로 떨어뜨리거나 ②하한을
    넘는 다른 역할로 **조용히 폴백**(§3-O② 금지). 대신 계급을 바로잡아 표본 수로 등록했고,
    이 표가 그 판정의 증거다. 표가 움직이면 이 테스트가 먼저 말한다.
    """
    refusals = {
        (tf.value, spec.role): resolve(spec, tf, 10**9).status
        for tf in (
            Timeframe.M1, Timeframe.M3, Timeframe.M5, Timeframe.M15,
            Timeframe.H1, Timeframe.H4, Timeframe.D1,
        )
        for spec in RV_BASELINE
    }
    refused = sorted(key for key, status in refusals.items() if status != "ok")
    assert refused == [
        ("1d", "L"), ("1d", "M"), ("1d", "S"),
        ("1h", "S"),
        ("4h", "L"), ("4h", "M"), ("4h", "S"),
    ]
    # 그리고 실제 소비자는 시간이 아니라 표본 수를 읽는다(폴백 경로가 아예 없다).
    assert RANGE_VOL_BASELINE == Z_BASELINE_SAMPLES[0] == 100


def test_the_hurst_gap_to_the_policy_floor_is_declared_not_silent() -> None:
    """정책 하한을 못 맞춘 자리는 **코드가 말한다** — 숨기면 다음 세션이 못 찾는다(§3-O⑤)."""
    assert conditions_module._HURST_POLICY_FLOOR_RETURNS == HURST_RETURNS[0]
    assert conditions_module._HURST_RETURN_WINDOW < HURST_RETURNS[0]


#: H 클래스 이관을 마친 모듈 — 여기에 "봉/창"을 뜻하는 **새 정수 리터럴**이 다시 생기면
#: 그것이 재발이다. 위 두 레지스트리에 이름이 있으면 통과한다.
_SCANNED = (
    "observe/indicators.py",
    "observe/conditions.py",
    "observe/market_view.py",
    "levels/book.py",
    "levels/config.py",
    "manage/evidence.py",
)
_WINDOW_WORDS = ("lookback", "window", "baseline", "_bars", "horizon", "pivot_k")
_REGISTERED_NAMES = {name.split(".")[-1] for name in REGISTERED_LITERALS}


def test_no_new_bar_count_literal_sneaks_back_into_a_migrated_module() -> None:
    offenders = []
    for relative in _SCANNED:
        path = _SRC / relative
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [t.id for t in targets if isinstance(t, ast.Name)]
            value = node.value
            if not names or not isinstance(value, ast.Constant):
                continue
            if not isinstance(value.value, int) or isinstance(value.value, bool):
                continue
            for name in names:
                lowered = name.lower()
                if not any(word in lowered for word in _WINDOW_WORDS):
                    continue
                if name in _REGISTERED_NAMES:
                    continue
                offenders.append(f"{relative}:{node.lineno} {name} = {value.value}")
    assert not offenders, (
        "봉 수 리터럴이 이관된 모듈에 다시 들어왔다 — 정책 파생으로 바꾸거나 "
        f"근거와 함께 REGISTERED_LITERALS 에 등록한다: {offenders}"
    )
