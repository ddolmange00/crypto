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

from auto_trade.app.loops.scan_loop import KLINE_RESPONSE_MAX_BARS
from auto_trade.structure.book import LEVEL_BOOK_STRUCTURAL_WINDOW_BARS
from auto_trade.structure.config import LevelConfig
from auto_trade.position.evidence import MANAGE_CANDLE_WINDOW_BARS, ManageEvidenceConfig
from auto_trade.market_data import conditions as conditions_module
from auto_trade.market_data import market_view as market_view_module
from auto_trade.market_data.cascade import CASCADE_ATR15_PERIOD, CASCADE_ATR15_WINDOW_BARS
from auto_trade.market_data.horizons import (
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
from auto_trade.market_data.indicators import (
    RANGE_VOL_BASELINE,
    RANGE_VOL_PERIOD,
    TREND_ATR_PERIOD,
    bar_flow_lookback,
    build_trend_facts,
    wilder_adx_lookback,
    wilder_lookback,
)
from auto_trade.market_data.models import Timeframe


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
    # Hurst 입력 길이 = 표본 정책의 하한(U9-c: 구 리터럴 480 → 정책 512, sigma 재측정 동반).
    "conditions._HURST_RETURN_WINDOW": (
        lambda: conditions_module._HURST_RETURN_WINDOW, lambda: HURST_RETURNS[0]),
    "conditions.HURST_MIN_CLOSED_BARS": (
        lambda: conditions_module.HURST_MIN_CLOSED_BARS, lambda: HURST_RETURNS[0] + 1),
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
    from auto_trade.app.loops.scan_loop import _derive_fetch_limits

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


def test_the_hurst_band_is_derived_from_the_sigma_measured_at_this_very_window() -> None:
    """밴드는 **이 창에서 잰** 귀무 sigma 에서만 유도된다 — 창과 sigma 는 함께 움직인다.

    U9-c 재측정(seed 20260913, 6,000 draws, lags 10..50 — ``scripts/diagnostics/hurst_null_sigma.py``):
    n=512 에서 sigma 0.044806 ± 0.000409, 양측 오탐율 실측 10.20%. 같은 스크립트로 구 창 n=480 을
    다시 재면 0.046100 ± 0.000421 로 코드에 적혀 있던 0.04615 를 MC 오차 안에서 재현한다(= 절차가
    옛 측정과 같다는 증거). 누군가 창만 옮기고 sigma 를 두고 가면 아래 등식이 먼저 깨진다.
    """
    assert conditions_module._HURST_RETURN_WINDOW == HURST_RETURNS[0] == 512
    assert conditions_module._HURST_NULL_SIGMA == 0.044806
    assert conditions_module._HURST_TREND == pytest.approx(
        0.5 + conditions_module._HURST_BAND_Z * conditions_module._HURST_NULL_SIGMA
    )
    assert conditions_module._HURST_RANGE == pytest.approx(
        0.5 - conditions_module._HURST_BAND_Z * conditions_module._HURST_NULL_SIGMA
    )


def test_the_hurst_supply_debt_is_declared_by_the_consumer_not_copied_by_the_collector() -> None:
    """이 축이 요구하는 **종결봉 수**는 소비자가 선언하고, 오늘 공급이 모자란 사실을 말한다.

    구조: 수집 층이 480+headroom 을 **복사**해 들고 있었고(``capture.O5_H1_MIN_HISTORY_BARS`` =
    495), 그 복사본이 낡으면 축이 조용히 기권한다 — 그래서 요구량을 소비자 쪽 이름
    (``conditions.HURST_MIN_CLOSED_BARS``)으로 올렸다.

    오늘의 사실(숨기지 않는다, §3-O⑤): 정책 하한으로 올린 창은 513봉을 요구하는데 라이브 H1 공급은
    500봉이라 축이 기권한다. 해소는 수집 floor 한 줄이고 그 파일은 이 슬라이스의 경계 밖이다 —
    이 테스트는 그 **부채의 크기**를 고정해 다음 세션이 숫자를 다시 세지 않게 한다.
    """
    from auto_trade.app.composition import assemble_weapons
    from auto_trade.app.loops.scan_loop import _derive_fetch_limits
    from auto_trade.market_data.capture import O5_H1_MIN_HISTORY_BARS

    required = conditions_module.HURST_MIN_CLOSED_BARS
    supplied = _derive_fetch_limits(assemble_weapons())[Timeframe.H1]
    assert required == 513
    assert supplied == 500
    assert O5_H1_MIN_HISTORY_BARS == 495
    assert supplied < required, (
        "공급이 요구를 넘었다면 이 테스트가 아니라 수집 floor 가 갱신된 것이다 — "
        "그때 이 테스트를 '요구 <= 공급' 불변식으로 바꾼다"
    )


#: H 클래스 이관을 마친 모듈 — 여기에 "봉/창"을 뜻하는 **새 정수 리터럴**이 다시 생기면
#: 그것이 재발이다. 위 두 레지스트리에 이름이 있으면 통과한다.
_SCANNED = (
    "market_data/indicators.py",
    "market_data/conditions.py",
    "market_data/market_view.py",
    "structure/book.py",
    "structure/config.py",
    "position/evidence.py",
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


# ── 무기 층 잠금 (U9-c) ──────────────────────────────────────────────────────────────────
#
# U9-b2 까지 이 파일은 엔진 코어(observe/levels/manage/scan)만 잠갔고 무기 19종은 census 처분표에
# "U9-c 이월"로 남아 있었다. 아래 둘이 그 층을 닫는다:
#   1. 선언 등식 — ACTIVE spec 의 lookback 다이얼은 그 요구가 선언한 **시간**에서 파생된 값과
#      정확히 같아야 한다(봉 리터럴을 되돌리면 여기서 먼저 깨진다 = 뮤테이션 프로브 (a)).
#   2. 소스 스캔 — 무기 5파일 + organ 파일에 "봉/창"을 뜻하는 새 정수 리터럴이 다시 생기지 않는다.

#: 시간 선언이 **없어도 되는** lookback 다이얼 = 그 값이 시간 지평이 아니라 **P 계급 warm-up**
#: (재귀 지표가 수렴하는 데 필요한 봉 수)인 자리. 근거 없는 등록은 금지한다.
WARMUP_DERIVED_LOOKBACK_DIALS = {
    "a6_lookback_bars_1h": "EMA20 warm-up(ema_lookback) 이 시간 floor 50h 를 이긴다 — 창 길이를 정하는 것은 지평이 아니라 수렴이다",
    "a6_lookback_bars_4h": "EMA50 warm-up 이 시간 floor 200h 를 이긴다 (같은 근거)",
    "bm1_h1_history": "H1_HISTORY_DEFAULT = ema_lookback(50) — EMA50 warm-up 창",
    "bm2_h1_history": "H1_HISTORY_DEFAULT = ema_lookback(EMA_SLOW_1H_DEFAULT) — EMA warm-up 창",
    "bm3_h1_history": "H1_HISTORY_DEFAULT = ema_lookback(EMA_SLOW_1H_DEFAULT) — EMA warm-up 창",
}


def _active_specs():
    from auto_trade.app.composition import assemble_weapons

    return sorted(
        assemble_weapons().strategy_registry.active_specs, key=lambda s: s.strategy_id
    )


def test_every_weapon_lookback_dial_is_derived_from_a_time_declaration() -> None:
    """무기의 분석 창 다이얼 = ``bars_in(그 요구가 선언한 초, 그 TF)``. 예외는 근거와 함께."""
    missing, mismatched = [], []
    for spec in _active_specs():
        for requirement in spec.candle_requirements:
            key = requirement.lookback_parameter
            if key is None:
                continue
            if requirement.lookback_seconds is None:
                if key in WARMUP_DERIVED_LOOKBACK_DIALS:
                    assert WARMUP_DERIVED_LOOKBACK_DIALS[key].strip()
                    continue
                missing.append(f"{spec.strategy_id}/{key}@{requirement.timeframe.value}")
                continue
            expected = bars_in(requirement.lookback_seconds, requirement.timeframe)
            actual = int(spec.parameters[key])
            if actual != expected:
                mismatched.append(
                    f"{spec.strategy_id}/{key}: 선언 {requirement.lookback_seconds}s "
                    f"@{requirement.timeframe.value} -> {expected}봉 이어야 하는데 {actual}"
                )
    assert not missing, (
        "무기 lookback 다이얼이 시간 선언 없이 봉 수만 들고 있다 — CandleRequirement 에 "
        f"lookback_seconds 를 선언하거나 근거와 함께 WARMUP_DERIVED_LOOKBACK_DIALS 에 등록한다: {missing}"
    )
    assert not mismatched, (
        f"무기 다이얼이 자기 시간 선언과 어긋난다 (봉 리터럴이 되돌아왔을 가능성): {mismatched}"
    )


# R1(2026-09-14): 무기는 ``strategies/<family>/<weapon>`` 두 겹이다.
_WEAPON_FAMILY_ROOTS = tuple(sorted(
    path for path in (_SRC / "strategies").iterdir()
    if path.is_dir() and not path.name.startswith("__")
))
_WEAPON_FILES = ("__init__.py", "manifest.py", "blueprint.py", "detectors.py", "evaluators.py")
#: 무기/organ 파일에서 "봉 수"를 뜻하는 이름 어휘. ``*_period`` 계열(P 관례)은 대상이 아니다.
_WEAPON_WINDOW_WORDS = (
    "_bars", "lookback", "window", "history", "horizon", "holding", "retest", "origin",
)
#: 위 어휘를 갖지만 **봉 수가 아닌** 이름의 표식. ``_seconds``/``_minutes`` 는 이미 시간 선언이고,
#: 나머지는 창 길이가 아니라 비율·가중치·배수·가격 허용폭이다(단위가 봉이 아니므로 대상 밖).
_WEAPON_NON_BAR_MARKERS = (
    "second", "minute", "hour", "_ms", "fraction", "frac", "weight", "ratio",
    "pct", "percent", "mult", "atr", "tolerance", "reliability",
)
#: 값 자체가 계약이라 정책이 바꾸지 않는 무기 층 리터럴 — 계급과 근거를 반드시 적는다.
WEAPON_REGISTERED_LITERALS = {
    "gex_swing_lookback_bars": (
        "K", "스윙 피벗 기하(좌우 k 봉 확인)이지 시간 창이 아니다 — census K유지 행"),
}


def _weapon_source_files():
    for family_root in _WEAPON_FAMILY_ROOTS:
        for directory in sorted(family_root.iterdir()):
            if not directory.is_dir():
                continue
            for name in _WEAPON_FILES:
                path = directory / name
                if path.exists():
                    yield f"strategies/{family_root.name}/{directory.name}/{name}", path
    yield "strategies/pattern_primitives.py", _SRC / "strategies" / "pattern_primitives.py"


def test_no_bar_count_literal_survives_in_the_weapon_or_organ_layer() -> None:
    """무기 5파일 + organ 파일에 봉 수 **리터럴**이 남아 있지 않다 (선언은 시간, 봉은 파생).

    대상 두 형태: ①모듈 상수 대입(``_RETEST_BARS = 3``) ②manifest ``parameters`` 의 다이얼 값
    (``"rf1_lookback_bars": 30.0``). 어느 쪽이든 값이 **상수 리터럴**이면 그 자리는 시간 뜻을
    잃은 선언이다 — 파생식(``bars_in(...)``·``ema_lookback(...)``)이거나 등록 리터럴이어야 한다.
    """
    def _is_bar_count_literal(name: str, node: ast.AST) -> bool:
        if not isinstance(node, ast.Constant):
            return False
        value = node.value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        if not float(value).is_integer():
            return False  # 비율·허용폭은 봉 수가 아니다
        lowered = name.lower()
        if any(marker in lowered for marker in _WEAPON_NON_BAR_MARKERS):
            return False
        if not any(word in lowered for word in _WEAPON_WINDOW_WORDS):
            return False
        return name not in WEAPON_REGISTERED_LITERALS

    offenders = []
    for relative, path in _weapon_source_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for name in (t.id for t in targets if isinstance(t, ast.Name)):
                    if _is_bar_count_literal(name, node.value):
                        offenders.append(
                            f"{relative}:{node.lineno} {name} = {node.value.value}"
                        )
            elif isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                        continue
                    if _is_bar_count_literal(key.value, value):
                        offenders.append(
                            f"{relative}:{key.lineno} {key.value!r}: {value.value}"
                        )
    assert not offenders, (
        "무기/organ 층에 봉 수 리터럴이 있다 — 시간으로 선언하고 bars_in 으로 파생하거나 "
        f"근거와 함께 WEAPON_REGISTERED_LITERALS 에 등록한다: {offenders}"
    )


def test_the_weapon_registry_entries_carry_a_class_and_a_reason() -> None:
    """등록은 '고치기 싫어서 만든 예외'가 아니다 — 계급과 근거가 없으면 등록이 아니다."""
    for name, (klass, reason) in WEAPON_REGISTERED_LITERALS.items():
        assert klass in {"P", "S", "F", "K"}, f"{name}: H 계급은 등록이 아니라 파생 대상이다"
        assert reason.strip(), f"{name}: 근거 없는 등록 금지"
