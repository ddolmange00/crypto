"""08 관리층 튜닝 표면 (C6, 대표님 2026-07-26 "섀도우 모드 돌리면서 튜닝 가능하도록").

이 슬라이스는 **값을 하나도 바꾸지 않는다** — 관리층 수치를 소스 수정 없이 조정할 수 있게 *노출*만 한다.
따라서 잠글 것은 세 가지다:

  1. **미주입 = 거동 불변** — 다이얼이 하나도 없으면 전 관리층 config 가 기존 dataclass 기본값 그대로다
     (라이브가 지금 이 상태이므로 이 슬라이스의 거동 변경은 0이어야 한다).
  2. **주입 = 실제 소비자까지 도달** — 다이얼을 넣으면 config 뿐 아니라 그 config 를 읽는 *순수 판정
     함수*의 출력이 바뀐다(§3-N 배선은 소비자까지가 완결 — dataclass 필드만 확인하면 "생산자만 만들고
     끝"이다). 대표 4키를 뮤테이션으로 확인한다.
  3. **오타·범위 밖·정합성 위반 = 부팅 실패** — 조용한 무시·클램프 없음(기존 계약 유지).
"""

from __future__ import annotations

import pytest

from auto_trade.app.bootstrap import ManageConfigs, _manage_configs_from_tuning
from auto_trade.storage.config import (
    NUMERIC_TUNING_BOUNDS,
    NUMERIC_TUNING_KEYS,
    RuntimeConfig,
    RuntimeMode,
)
from auto_trade.position.adds import (
    ADD_CONFIRM_WINDOW_SECONDS_KEY,
    PYRAMID_MAX_ADDS_KEY,
    PYRAMID_PROOF_R_KEY,
    PYRAMID_RETRACE_MAX_R_KEY,
    PYRAMID_RETRACE_MIN_R_KEY,
    SECONDARY_MAX_ADDS_KEY,
    SECONDARY_MAX_CHASE_BAND_WIDTHS_KEY,
    AddConfig,
)
from auto_trade.position.barrier_facts import (
    PROFIT_BARRIER_MIN_FAVORABLE_R_KEY,
    PYRAMID_MIN_ROOM_ATR_KEY,
    ProfitBarrierConfig,
    classify_profit_barrier_situation,
)
from auto_trade.position.conviction import Conviction
from auto_trade.position.disqualifiers import DisqualifierConfig
from auto_trade.position.evidence import ManageEvidenceConfig
from auto_trade.position.flow_facts import AdverseFlowConfig, ReversalConfig
from auto_trade.position.payoff import (
    MIN_SECONDS_BEFORE_BREAKEVEN_KEY,
    TP1_SCALEOUT_BASE_KEY,
    TRAIL_ATR_BUFFER_MULT_KEY,
    TRAIL_RUNNER_SLACK_KEY,
    TRAIL_PROOF_R_KEY,
    TRAIL_RUNNER_SLACK_STRONG_KEY,
    PayoffConfig,
    tp1_scaleout_fraction,
)
from auto_trade.position.signal_exit import (
    SIGNAL_EXIT_GIVEBACK_FLOOR_R_KEY,
    SIGNAL_EXIT_GIVEBACK_SPAN_TOP_R_KEY,
    SIGNAL_EXIT_HOLD_FULL_HEALTH_CONTINUATION_KEY,
    SIGNAL_EXIT_HOLD_FULL_HEALTH_KEY,
    SIGNAL_EXIT_HOLD_FULL_HEALTH_MEAN_REVERSION_KEY,
    SIGNAL_EXIT_SCALP_GAMMA_KEY,
    SIGNAL_EXIT_SWING_GAMMA_KEY,
    SignalExitConfig,
    hold_full_health_for,
    signal_exit_fraction,
)
from auto_trade.position.soft_facts import BREAKEVEN_EARNED_R_KEY, SoftFactConfig
from auto_trade.setup.models import ThesisKind

from tests.auto_trade.position.test_barrier_facts import _bar, _short_frame
from tests.auto_trade.position.test_payoff import _book, _hvn_support

# The fee co-injection the composition root resolves (NOT dials) — passed through unchanged.
_FEE = 0.0010
_COST = 0.0012
_MIN_STOP_FEE_MULT = 1.0 / 0.33

# key -> (bundle field, consumer attribute, probe value) for the whole registered manage.* dial
# family EXCEPT the two pre-existing invalidation-decisiveness dials (owned by
# app/manage_execution.InvalidationDecisivenessConfig and tested there).
#
# Each probe differs from the default AND keeps the whole config coherent when applied ALONE — the
# cross-field invariants (scalp>swing, strong>=mid slack>=1, tp1 min<=base<=max, giveback span>0,
# retrace min<effective max) are real contracts, not something a generic mid-range probe may break.
_DIAL_FIELDS = {
    SIGNAL_EXIT_HOLD_FULL_HEALTH_KEY: ("signal_exit", "hold_full_health", 0.7),
    SIGNAL_EXIT_HOLD_FULL_HEALTH_CONTINUATION_KEY: (
        "signal_exit",
        "hold_full_health_continuation",
        0.5,
    ),
    SIGNAL_EXIT_HOLD_FULL_HEALTH_MEAN_REVERSION_KEY: (
        "signal_exit",
        "hold_full_health_mean_reversion",
        0.3,
    ),
    SIGNAL_EXIT_SCALP_GAMMA_KEY: ("signal_exit", "scalp_gamma", 2.5),
    SIGNAL_EXIT_SWING_GAMMA_KEY: ("signal_exit", "swing_gamma", 0.9),
    SIGNAL_EXIT_GIVEBACK_FLOOR_R_KEY: ("signal_exit", "giveback_floor_r", 0.4),
    SIGNAL_EXIT_GIVEBACK_SPAN_TOP_R_KEY: ("signal_exit", "giveback_span_top_r", 1.0),
    TRAIL_ATR_BUFFER_MULT_KEY: ("payoff", "trail_atr_buffer_mult", 0.75),
    TRAIL_RUNNER_SLACK_KEY: ("payoff", "trail_runner_slack", 2.0),
    TRAIL_RUNNER_SLACK_STRONG_KEY: ("payoff", "trail_runner_slack_strong", 4.0),
    # U9-c: 다이얼은 초, 소비 필드도 초다(봉 수는 파생 property 라 다이얼 축이 아니다).
    # 900s = M3 5봉 = 구 probe 와 같은 지점.
    MIN_SECONDS_BEFORE_BREAKEVEN_KEY: ("payoff", "min_seconds_before_breakeven", 900),
    # M1-1: 트레일 전용 proof 바. probe 는 기본값(0.2)과 다르고 bounds (0, 0.5] 안이며
    # ``trail_proof_r <= min_proven_r``(0.5) 불변식도 만족해야 한다.
    TRAIL_PROOF_R_KEY: ("payoff", "trail_proof_r", 0.35),
    TP1_SCALEOUT_BASE_KEY: ("payoff", "tp1_scaleout_base", 0.6),
    BREAKEVEN_EARNED_R_KEY: ("soft", "be_earn_r", 0.8),
    PYRAMID_PROOF_R_KEY: ("add", "pyramid_proof_r", 0.75),
    PYRAMID_MAX_ADDS_KEY: ("add", "pyramid_max_adds", 4),
    SECONDARY_MAX_ADDS_KEY: ("add", "secondary_max_adds_per_position", 2),
    # B6 F-2: secondary 근접 핀(밴드폭 배수). probe 는 기본값(1.0)과 다르고 bounds (0,10] 안이다.
    SECONDARY_MAX_CHASE_BAND_WIDTHS_KEY: (
        "add",
        "secondary_max_chase_band_widths",
        2.0,
    ),
    # M2-1: 확인 윈도(닫힌 봉 수). probe 는 기본값(3)과 다르고 bounds (0,20] 안이며 정수여야 한다.
    # U9-c: 다이얼·소비 필드 모두 초다(봉 수는 파생 property). 900s = M3 5봉 = 구 probe 지점.
    ADD_CONFIRM_WINDOW_SECONDS_KEY: ("add", "add_confirm_window_seconds", 900),
    PYRAMID_RETRACE_MIN_R_KEY: ("add", "rebound_retrace_min_r", 0.3),
    PYRAMID_RETRACE_MAX_R_KEY: ("add", "rebound_retrace_max_r", 0.4),
    PROFIT_BARRIER_MIN_FAVORABLE_R_KEY: ("profit_barrier", "min_favorable_r", 0.4),
    PYRAMID_MIN_ROOM_ATR_KEY: ("profit_barrier", "continuation_min_room_atr", 1.5),
}


def _cfg(**tuning) -> RuntimeConfig:
    return RuntimeConfig(mode=RuntimeMode.SHADOW, numeric_tuning=tuning or {})


def _build(**tuning) -> ManageConfigs:
    return _manage_configs_from_tuning(
        _cfg(**tuning),
        round_trip_fee_fraction=_FEE,
        round_trip_cost_fraction=_COST,
        min_stop_fee_mult=_MIN_STOP_FEE_MULT,
    )


# ── 1. 미주입 = 거동 불변 ────────────────────────────────────────────────────────────────


def test_no_dials_yields_the_consumer_defaults():
    got = _build()
    # PayoffConfig 만 예외: 수수료 3필드는 다이얼이 아니라 composition root 의 fee 공동주입이다.
    assert got.payoff == PayoffConfig(
        round_trip_fee_fraction=_FEE,
        round_trip_cost_fraction=_COST,
        min_stop_fee_mult=_MIN_STOP_FEE_MULT,
    )
    assert got.signal_exit == SignalExitConfig()
    assert got.profit_barrier == ProfitBarrierConfig()
    assert got.soft == SoftFactConfig()
    assert got.add == AddConfig()
    assert got.evidence == ManageEvidenceConfig()
    assert got.disqualifier == DisqualifierConfig()
    assert got.reversal == ReversalConfig()
    assert got.adverse_flow == AdverseFlowConfig()


def test_payoff_keeps_the_fee_co_injection_when_dials_are_present():
    # 수수료는 다이얼로 덮이지 않는다 — app.fees SSOT 에서만 온다(이중 가격 방지).
    got = _build(**{TRAIL_RUNNER_SLACK_KEY: 2.0})
    assert got.payoff.round_trip_fee_fraction == pytest.approx(_FEE)
    assert got.payoff.round_trip_cost_fraction == pytest.approx(_COST)
    assert got.payoff.min_stop_fee_mult == pytest.approx(_MIN_STOP_FEE_MULT)
    assert got.payoff.round_trip_cost() == pytest.approx(_COST)


def test_unrelated_fields_survive_a_dial():
    # 다이얼 하나를 넣어도 같은 config 의 비-다이얼 필드는 기본값을 유지한다(부분 덮어쓰기 계약).
    defaults = SignalExitConfig()
    got = _build(**{SIGNAL_EXIT_SCALP_GAMMA_KEY: 3.0}).signal_exit
    assert got.scalp_gamma == pytest.approx(3.0)
    assert got.min_exit_fraction == defaults.min_exit_fraction
    assert got.partial_ceiling == defaults.partial_ceiling
    assert got.min_scale_favorable_r == defaults.min_scale_favorable_r


# ── 2. 주입 = config 도달 + 소비자 도달 ─────────────────────────────────────────────────


@pytest.mark.parametrize("key,target", sorted(_DIAL_FIELDS.items()))
def test_every_dial_reaches_its_config_field(key, target):
    bundle_field, attribute, probe = target
    default = getattr(getattr(_build(), bundle_field), attribute)
    low, high = NUMERIC_TUNING_BOUNDS[key]
    assert low < probe <= high, f"{key}: probe {probe} outside ({low}, {high}]"
    assert probe != default, f"{key}: probe 가 기본값과 같아 아무것도 증명하지 못한다"
    got = getattr(getattr(_build(**{key: probe}), bundle_field), attribute)
    assert got == pytest.approx(probe), key
    assert type(got) is type(default), f"{key}: 필드 타입이 바뀌었다"


def test_signal_exit_band_dial_changes_the_ratchet_decision():
    """뮤테이션 ①: MEAN_REVERSION hold-full 밴드가 실제 축소 판정을 움직인다."""
    default_cfg = _build().signal_exit
    tuned_cfg = _build(
        **{SIGNAL_EXIT_HOLD_FULL_HEALTH_MEAN_REVERSION_KEY: 0.8}
    ).signal_exit
    assert hold_full_health_for(ThesisKind.MEAN_REVERSION, default_cfg) == pytest.approx(0.25)
    assert hold_full_health_for(ThesisKind.MEAN_REVERSION, tuned_cfg) == pytest.approx(0.8)
    # health 0.4 = 기본 밴드(0.25) 위 → alive 1 → 축소 없음. 밴드를 0.8 로 올리면 alive<1 → 축소.
    args = dict(open_fraction=1.0, runner_fraction=0.3)
    assert (
        signal_exit_fraction(
            0.4,
            args["open_fraction"],
            args["runner_fraction"],
            default_cfg,
            hold_full_health=hold_full_health_for(ThesisKind.MEAN_REVERSION, default_cfg),
        )
        is None
    )
    tuned = signal_exit_fraction(
        0.4,
        args["open_fraction"],
        args["runner_fraction"],
        tuned_cfg,
        hold_full_health=hold_full_health_for(ThesisKind.MEAN_REVERSION, tuned_cfg),
    )
    assert tuned is not None and tuned > 0.0


def test_tp1_base_dial_changes_the_scaleout_fraction():
    """뮤테이션 ②: TP1 기본 비율이 실제 축소 분율 계산을 움직인다."""
    assert tp1_scaleout_fraction(0.0, _build().payoff) == pytest.approx(0.5)
    tuned = _build(**{TP1_SCALEOUT_BASE_KEY: 0.4}).payoff
    assert tp1_scaleout_fraction(0.0, tuned) == pytest.approx(0.4)


def test_profit_barrier_winner_floor_dial_changes_the_fire_decision():
    """뮤테이션 ③: 배리어 익절 승자 하한이 실제 발화/침묵을 뒤집는다."""
    book = _book(supports=(_hvn_support(86.0, 88.0, 90.0),))
    bar = _bar(low=87.0, high=91.0, close=89.0)  # 지지 관통 후 되돌아 마감 = 거부
    frame = _short_frame(90.0)
    fired = classify_profit_barrier_situation(
        frame, book, (bar,), favorable_r=0.35, config=_build().profit_barrier
    )
    assert len(fired) == 1  # 기본 하한 0.3R < 0.35R → 발화
    silent = classify_profit_barrier_situation(
        frame,
        book,
        (bar,),
        favorable_r=0.35,
        config=_build(**{PROFIT_BARRIER_MIN_FAVORABLE_R_KEY: 0.5}).profit_barrier,
    )
    assert silent == ()  # 하한 0.5R > 0.35R → 침묵


def test_pyramid_retrace_dial_moves_the_effective_band():
    """뮤테이션 ④: retrace 상한 다이얼이 실효 밴드(lifecycle giveback cap 과의 min)를 움직인다."""
    assert _build().add.effective_retrace_max_r == pytest.approx(0.5)
    lowered = _build(**{PYRAMID_RETRACE_MAX_R_KEY: 0.3}).add
    assert lowered.effective_retrace_max_r == pytest.approx(0.3)


def test_retrace_max_above_the_giveback_cap_is_rejected_not_silently_clamped():
    # 실효 상한 = min(선언, giveback cap 0.5) 이므로 0.5 초과 선언은 거동을 바꾸지 못한다.
    # 조용한 no-op("고쳤는데 안 바뀐다")를 남기지 않도록 레지스트리 범위를 실효 범위와 같게 잘랐다.
    assert NUMERIC_TUNING_BOUNDS[PYRAMID_RETRACE_MAX_R_KEY] == (0.0, 0.5)
    with pytest.raises(ValueError):
        _cfg(**{PYRAMID_RETRACE_MAX_R_KEY: 2.0})
    # 경계값(=cap)은 현재 기본값이므로 반드시 통과해야 한다(상한 inclusive).
    assert _build(**{PYRAMID_RETRACE_MAX_R_KEY: 0.5}).add.rebound_retrace_max_r == pytest.approx(0.5)


def test_breakeven_dial_cannot_ship_the_deferred_early_be_change():
    """BE 임계를 lifecycle proof(0.5R) 이하로 내리는 것은 다이얼이 아니라 설계 변경이다.

    soft_facts 의 필드 docstring 이 "Strictly above proof_r" 를 선언하고 EARLIER-BE(1.0R→0.5R)는
    3-채널 상호작용 검수 후로 **명시 보류**했다. 코드 불변식이 없으면 그 보류가 운영자 JSON 한 줄로
    우회돼 P3 선출 순서(BE 가 추세 트레일의 첫 조임을 선점)가 조용히 바뀐다 — 그 구멍을 잠근다.
    """
    for bad in (0.5, 0.4, 0.1):  # 0.5 = proof 와 동일(strictly above 여야 한다)
        with pytest.raises(ValueError):
            _build(**{BREAKEVEN_EARNED_R_KEY: bad})
    # 위쪽·proof 바로 위는 정상 튜닝 대상이다.
    assert _build(**{BREAKEVEN_EARNED_R_KEY: 0.6}).soft.be_earn_r == pytest.approx(0.6)
    assert _build(**{BREAKEVEN_EARNED_R_KEY: 1.5}).soft.be_earn_r == pytest.approx(1.5)


# ── 3. 레지스트리 정합 + fail-closed ──────────────────────────────────────────────────


def test_every_consumer_key_is_registered_with_bounds():
    # manage/* 는 infra 를 import 하지 않으므로(계층 역전 방지) 키 문자열이 두 곳에 산다.
    # 그 드리프트를 여기서 잠근다 — 등록 누락은 "고쳤는데 부팅이 터진다"가 된다.
    for key in _DIAL_FIELDS:
        assert key in NUMERIC_TUNING_KEYS, f"미등록 키: {key}"
        assert key in NUMERIC_TUNING_BOUNDS, f"bounds 누락: {key}"


def test_no_registered_manage_dial_is_left_unwired():
    # 반대 방향의 드리프트: 레지스트리에만 있고 아무 소비자도 안 읽는 죽은 다이얼 금지.
    registered = {k for k in NUMERIC_TUNING_KEYS if k.startswith("manage.")}
    # 무효화 결정성 게이트 2키는 app/manage_execution.InvalidationDecisivenessConfig 소유.
    owned_elsewhere = {
        "manage.invalidation_decisive_atr_mult",
        "manage.invalidation_decisive_atr_mult_chop",
        # S8: app/bootstrap 소유 (ManageExecutionPipeline.signal_baseline_window_hours) — manage
        # config 번들이 아니라 앱 레인이 소비한다.
        "manage.signal_baseline_window_hours",
    }
    assert registered - owned_elsewhere == set(_DIAL_FIELDS)


def test_registry_and_bounds_are_the_same_keyset():
    # 검수 S2 실사고 잠금 (S8): BOUNDS 에만 넣고 KEYS 에 빠뜨리면 그 다이얼은 死코드이자 부팅
    # 트랩이 된다 — runtime_tuning.json 에 키를 넣는 순간 "not a registered numeric tuning key" 로
    # 기동 실패, 안 넣으면 영원히 기본값. 방향 하나만 검사하던 갭을 양방향 집합 동치로 잠근다.
    assert set(NUMERIC_TUNING_BOUNDS) == set(NUMERIC_TUNING_KEYS)


def test_current_defaults_sit_inside_registered_bounds():
    # 기본값이 범위 밖이면 "기본값 그대로 넣기"가 부팅을 깨뜨린다 — 그 모순을 잠근다.
    bundle = _build()
    for key, (bundle_field, attribute, _probe) in _DIAL_FIELDS.items():
        value = float(getattr(getattr(bundle, bundle_field), attribute))
        low, high = NUMERIC_TUNING_BOUNDS[key]
        assert low < value <= high, f"{key}={value} outside ({low}, {high}]"


@pytest.mark.parametrize(
    "key,bad",
    (
        (SIGNAL_EXIT_HOLD_FULL_HEALTH_KEY, 1.5),        # 밴드는 (0,1) 안이어야 한다
        (SIGNAL_EXIT_HOLD_FULL_HEALTH_KEY, 0.0),        # lower-EXCLUSIVE
        (SIGNAL_EXIT_SCALP_GAMMA_KEY, 50.0),            # 지수 폭주(오타)
        (TRAIL_RUNNER_SLACK_KEY, 100.0),                # slack 오타
        (TP1_SCALEOUT_BASE_KEY, 5.0),                   # 0.5 를 5 로
        (PYRAMID_MAX_ADDS_KEY, 200.0),                  # 유닛 상한 폭주
        (PROFIT_BARRIER_MIN_FAVORABLE_R_KEY, 50.0),     # R 하한 오타
    ),
)
def test_out_of_range_dial_is_rejected_at_config_load(key, bad):
    with pytest.raises(ValueError):
        _cfg(**{key: bad})


def test_unregistered_manage_key_is_rejected_at_config_load():
    with pytest.raises(ValueError):
        _cfg(**{"manage.trail_runner_slak": 2.0})  # 오타 키


@pytest.mark.parametrize(
    "tuning",
    (
        # scalp_gamma <= swing_gamma (라쳇 방향 규약 위반) — 범위는 통과, 정합성에서 거부.
        {SIGNAL_EXIT_SCALP_GAMMA_KEY: 0.5, SIGNAL_EXIT_SWING_GAMMA_KEY: 0.9},
        # giveback 램프 span 이 뒤집힘(분모 <= 0).
        {
            SIGNAL_EXIT_GIVEBACK_FLOOR_R_KEY: 0.9,
            SIGNAL_EXIT_GIVEBACK_SPAN_TOP_R_KEY: 0.4,
        },
        # strong slack < mid slack (트렌드 다이얼은 넓히는 방향만).
        {TRAIL_RUNNER_SLACK_KEY: 2.0, TRAIL_RUNNER_SLACK_STRONG_KEY: 1.2},
        # slack < 1.0 (winner 트레일을 조이는 방향).
        {TRAIL_RUNNER_SLACK_KEY: 0.5},
        # TP1 base 가 min..max(0.3~0.7) 밖.
        {TP1_SCALEOUT_BASE_KEY: 0.9},
        # pyramid retrace 밴드가 비어버림(min >= 실효 max 0.5).
        {PYRAMID_RETRACE_MIN_R_KEY: 0.6},
    ),
)
def test_incoherent_dial_combination_is_rejected_at_build(tuning):
    # 2차 방어: 범위는 통과해도 dataclass 정합성이 깨지면 조용히 클램프되지 않고 부팅이 실패한다.
    with pytest.raises(ValueError):
        _build(**tuning)


def test_shipped_example_manage_values_are_the_current_defaults():
    # 예시 파일을 그대로 복사해 써도 거동이 변하지 않아야 한다(값은 전부 현재 기본값).
    # 또한 등록된 manage 다이얼이 예시에서 빠지면 대표님이 존재를 모른다 — 누락도 실패로 잡는다.
    import json
    from pathlib import Path

    example = Path(__file__).resolve().parents[3] / "config" / "runtime_tuning.example.json"
    payload = {
        k: v
        for k, v in json.loads(example.read_text(encoding="utf-8")).items()
        if not k.startswith("_")
    }
    documented = {k: v for k, v in payload.items() if k in _DIAL_FIELDS}
    assert set(documented) == set(_DIAL_FIELDS), (
        f"예시 파일에서 누락된 다이얼: {sorted(set(_DIAL_FIELDS) - set(documented))}"
    )
    tuned = _build(**documented)
    defaults = _build()
    for key, (bundle_field, attribute, _probe) in _DIAL_FIELDS.items():
        assert getattr(getattr(tuned, bundle_field), attribute) == pytest.approx(
            getattr(getattr(defaults, bundle_field), attribute)
        ), key


# ── 4. composition root 가 실제로 주입하는가 (배선은 소비자까지가 완결) ────────────────


def test_build_runtime_injects_the_tuned_manage_configs(tmp_path):
    from tests.auto_trade.app.test_bootstrap_runtime import FakeRuntimeTransport
    from auto_trade.app.bootstrap import build_runtime

    config = RuntimeConfig(
        mode=RuntimeMode.SHADOW,
        symbols=("BTCUSDT",),
        numeric_tuning={
            SIGNAL_EXIT_SCALP_GAMMA_KEY: 2.5,
            TRAIL_RUNNER_SLACK_KEY: 1.8,
            BREAKEVEN_EARNED_R_KEY: 0.8,
            PYRAMID_MAX_ADDS_KEY: 2.0,
            PROFIT_BARRIER_MIN_FAVORABLE_R_KEY: 0.4,
        },
    )
    assembled = build_runtime(
        config, base_path=tmp_path, transport=FakeRuntimeTransport()
    )
    pipeline = assembled.ticks._manage_pipeline
    assert pipeline._signal_exit_config.scalp_gamma == pytest.approx(2.5)
    assert pipeline._payoff_config.trail_runner_slack == pytest.approx(1.8)
    assert pipeline._soft_config.be_earn_r == pytest.approx(0.8)
    assert pipeline._add_config.pyramid_max_adds == 2
    assert pipeline._profit_barrier_config.min_favorable_r == pytest.approx(0.4)
    # 수수료 공동주입은 유지된다(다이얼과 독립).
    assert pipeline._payoff_config.round_trip_cost() > pipeline._payoff_config.round_trip_fee_fraction


# ── U9-c: 시간 다이얼 ↔ 관리 cadence 계약 ────────────────────────────────────────────────
def test_the_manage_cadence_the_time_dials_divide_by_matches_the_composition_root() -> None:
    """``manage`` 가 선언한 관리 TF 와 조립 루트가 주입하는 TF 는 **같아야** 한다.

    ``manage`` 는 ``app`` 을 import 할 수 없으므로(계층 역전) 봉 파생에 쓰는 cadence 를
    ``manage/charter.MANAGE_TIMEFRAME`` 에 직접 선언한다. 다이얼 키 문자열과 같은 규약이다 —
    선언은 소비자 쪽에 두고, 두 층이 갈라지지 않는다는 사실은 이 계약 테스트가 잠근다. 갈라지면
    540 초가 3봉이 아닌 다른 봉 수로 파생돼 BE 유예·ADD 확인 창이 조용히 바뀐다.
    """
    from auto_trade.app.bootstrap import _MANAGE_CANDLE_TIMEFRAME
    from auto_trade.position.charter import MANAGE_TIMEFRAME

    assert MANAGE_TIMEFRAME is _MANAGE_CANDLE_TIMEFRAME


def test_the_time_dials_derive_exactly_the_legacy_bar_counts() -> None:
    """단위만 바뀌고 값은 그대로다 — 540s / M3 = 3봉(구 두 다이얼의 기본값)."""
    from auto_trade.position.adds import AddConfig
    from auto_trade.position.payoff import PayoffConfig

    assert AddConfig().add_confirm_window_seconds == 540
    assert AddConfig().add_confirm_window_bars == 3
    assert PayoffConfig().min_seconds_before_breakeven == 540
    assert PayoffConfig().min_bars_before_breakeven == 3


@pytest.mark.parametrize(
    "retired, replacement",
    [
        ("manage.min_bars_before_breakeven", "manage.min_seconds_before_breakeven"),
        ("manage.add_confirm_window_bars", "manage.add_confirm_window_seconds"),
    ],
)
def test_a_retired_bar_dial_key_is_refused_with_its_conversion(retired, replacement) -> None:
    """구 **봉 수** 키는 조용히 무시되지도, 오타로 뭉뚱그려지지도 않고 환산식과 함께 거절된다.

    단위가 바뀐 이전에서 값을 그대로 옮기면 3봉이 3초가 된다 — 그래서 "등록 안 된 키"가 아니라
    **은퇴 키**로 따로 잡아 새 키 이름과 ``N*180`` 환산을 돌려준다.

    기대값은 고정 상수다(astra A6 #13): 생산 레지스트리를 순회하면 항목을 지웠을 때 그 키의
    테스트도 같이 사라지고, ``"180"``/``"seconds"`` 부분 검사는 두 안내 대상이 뒤바뀌어도
    통과한다. 두 구 키 각각이 **정확한** 새 키를 안내해야 하고, 레지스트리는 정확히 이 둘이다.
    """
    from auto_trade.storage.config import RETIRED_NUMERIC_TUNING_KEYS

    with pytest.raises(ValueError, match="retired numeric tuning key") as excinfo:
        RuntimeConfig(
            mode=RuntimeMode.SHADOW,
            symbols=("BTCUSDT",),
            numeric_tuning={retired: 3.0},
        )
    message = str(excinfo.value)
    assert retired in message
    assert replacement in message
    assert "N*180" in message and "540" in message
    assert set(RETIRED_NUMERIC_TUNING_KEYS) == {
        "manage.min_bars_before_breakeven", "manage.add_confirm_window_bars",
    }
