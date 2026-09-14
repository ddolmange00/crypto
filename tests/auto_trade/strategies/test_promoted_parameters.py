"""리터럴 → 다이얼 승격(N9/N10) 고정 계약.

A3-a 슬라이스는 무기 detector/blueprint 본문에 박혀 있던 **행동 다이얼**(strength 형상·
reliability·문턱·트리거 대기·TTL)을 각 무기 manifest ``SPEC.parameters`` 로 승격했다. 승격의
목적은 백테스트 ``parameter_overrides`` 축이 그 값을 만질 수 있게 하는 것이므로, 두 가지가
동시에 참이어야 한다.

1. 승격된 이름이 SPEC 에 **레거시 값 그대로** 선언돼 있을 것 — 값이 조용히 바뀌면 과거 성적표와
   현재 거동이 어긋난다(무해한 리팩터로 위장한 파라미터 변경 방지).
2. detector 가 쓰는 ``parameter(context, name, default, ...)`` 의 **default 가 SPEC 선언과
   같을 것** — accessor 는 ``.get(name, default)`` 라서 둘이 어긋나면 SPEC 을 읽어 화면·번들에
   표시한 값과 실제 계산값이 갈린다(전 무기 전수 — 승격분만이 아니다).
"""

from __future__ import annotations

import ast
import pathlib

import pytest

import auto_trade.strategies as strategies_package
import auto_trade.strategies.promoted_parameters as promoted_module
from auto_trade.app.composition import discover_weapon_manifests
from auto_trade.strategies.promoted_parameters import (
    accessor_defaults,
    parameter_bound_violations,
    weapon_parameter_accessors,
)


# (strategy_id, parameter, 승격 전 리터럴). 값 변경은 이 표를 함께 고쳐야 한다 = 의도된 변경만.
PROMOTED_PARAMETERS: tuple[tuple[str, str, float], ...] = (
    ("A_pullback_swing", "pullback_level_strength_weight", 0.55),
    ("A_pullback_swing", "pullback_reclaim_strength_weight", 0.45),
    ("A_pullback_swing", "trend_strength_base", 0.55),
    ("A_pullback_swing", "trend_separation_full_scale", 0.04),
    ("A_pullback_swing", "trend_strength_span", 0.45),
    ("A_pullback_swing", "trend_reliability", 0.78),
    ("A5_htf_day_pullback", "a5_structure_strength_base", 0.55),
    ("A5_htf_day_pullback", "a5_structure_strength_span", 0.20),
    ("A5_htf_day_pullback", "a5_trend_strength_base", 0.55),
    ("A5_htf_day_pullback", "a5_trend_strength_span", 0.30),
    ("A5_htf_day_pullback", "a5_trend_separation_full_scale", 0.04),
    ("A6_breakdown_short_swing", "a6_strength_base", 0.55),
    ("A6_breakdown_short_swing", "a6_strength_span", 0.20),
    ("B_breakout_day", "breakout_level_strength_weight", 0.60),
    ("B_breakout_day", "breakout_retest_proximity_weight", 0.40),
    ("B_breakout_day", "breakout_volume_strength_base", 0.55),
    ("B_breakout_day", "breakout_volume_strength_span", 0.45),
    ("BM1_momentum_burst_scalp", "bm1_trend_strength_base", 0.55),
    ("BM1_momentum_burst_scalp", "bm1_trend_strength_span", 0.25),
    ("BM1_momentum_burst_scalp", "bm1_trend_adx_full_scale", 50.0),
    ("BM1_momentum_burst_scalp", "bm1_flow_strength_base", 0.55),
    ("BM1_momentum_burst_scalp", "bm1_flow_strength_span", 0.45),
    ("BM2_vol_contraction_scalp", "bm2_structure_strength_base", 0.55),
    ("BM2_vol_contraction_scalp", "bm2_structure_squeeze_weight", 0.20),
    ("BM2_vol_contraction_scalp", "bm2_structure_excursion_weight", 0.10),
    ("BM2_vol_contraction_scalp", "bm2_flow_strength_base", 0.55),
    ("BM2_vol_contraction_scalp", "bm2_flow_strength_span", 0.45),
    ("BM3_day5m_transition_day", "bm3_structure_strength_base", 0.55),
    ("BM3_day5m_transition_day", "bm3_structure_strength_span", 0.20),
    ("BM3_day5m_transition_day", "bm3_flow_strength_base", 0.55),
    ("BM3_day5m_transition_day", "bm3_flow_strength_span", 0.45),
    ("BM3_day5m_transition_day", "bm3_stop_buffer_atr", 0.5),
    ("C1_topping_reversal_swing", "pattern_strength", 0.78),
    ("C2_bear_continuation_swing", "pattern_strength", 0.78),
    ("L1_fvg_reclaim_day", "fvg_quality_base", 0.45),
    ("L1_fvg_reclaim_day", "fvg_quality_gap_share_weight", 0.30),
    ("L1_fvg_reclaim_day", "fvg_quality_reclaim_depth_weight", 0.25),
    ("L1_fvg_reclaim_day", "fvg_entry_trigger_wait_seconds", 900.0),
    ("L1_fvg_reclaim_day", "fvg_ladder_add_wait_seconds", 900.0),
    ("L2_naked_poc_magnet_scalp", "npoc_long_close_min_position", 0.6),
    ("L2_naked_poc_magnet_scalp", "npoc_short_close_max_position", 0.4),
    ("L2_naked_poc_magnet_scalp", "npoc_strength_base", 0.75),
    ("L2_naked_poc_magnet_scalp", "npoc_strength_distance_penalty", 0.20),
    ("L2_naked_poc_magnet_scalp", "npoc_strength_age_penalty", 0.03),
    ("L2_naked_poc_magnet_scalp", "npoc_anchor_expiry_seconds", 900.0),
    ("L3_trendline_bounce_day", "trendline_quality_base", 0.45),
    ("L3_trendline_bounce_day", "trendline_quality_touch_weight", 0.08),
    ("L3_trendline_bounce_day", "trendline_quality_touch_cap", 5.0),
    ("L3_trendline_bounce_day", "trendline_quality_volume_weight", 0.15),
    ("L3_trendline_bounce_day", "trendline_quality_volume_full_scale", 2.0),
    ("L3_trendline_bounce_day", "trendline_entry_trigger_wait_seconds", 900.0),
    ("L3_trendline_bounce_day", "trendline_ladder_add_wait_seconds", 900.0),
    ("L4_scalp3m_mr_scalp", "scalp3m_strength_base", 0.50),
    ("L4_scalp3m_mr_scalp", "scalp3m_strength_excursion_weight", 0.15),
    ("L4_scalp3m_mr_scalp", "scalp3m_strength_range_weight", 0.10),
    ("L4_scalp3m_mr_scalp", "scalp3m_detection_ttl_seconds", 360.0),
    ("R_gex_reversal_scalp", "gex_strength_base", 0.50),
    ("R_gex_reversal_scalp", "gex_strength_span", 0.15),
    ("R_gex_reversal_scalp", "gex_detection_ttl_bars", 2.0),
    ("RF1_band_fade_scalp", "rf1_rsi_midline", 50.0),
    ("RF1_band_fade_scalp", "rf1_keltner_strength_base", 0.50),
    ("RF1_band_fade_scalp", "rf1_keltner_strength_span", 0.15),
    ("RF1_band_fade_scalp", "rf1_vwap_strength_base", 0.50),
    ("RF1_band_fade_scalp", "rf1_vwap_strength_span", 0.15),
    ("RF1_band_fade_scalp", "rf1_detection_ttl_bars", 2.0),
    ("RF3_crowd_fade_scalp", "rf3_strength_base", 0.50),
    ("RF3_crowd_fade_scalp", "rf3_strength_span", 0.15),
    ("RF3_crowd_fade_scalp", "rf3_detection_ttl_bars", 2.0),
    ("RF4_funding_fade_scalp", "rf4_strength_base", 0.50),
    ("RF4_funding_fade_scalp", "rf4_strength_span", 0.15),
    ("RF4_funding_fade_scalp", "rf4_detection_ttl_bars", 2.0),
    ("RF6_lsr_flat_funding_scalp", "rf6_strength_base", 0.50),
    ("RF6_lsr_flat_funding_scalp", "rf6_strength_span", 0.15),
    ("RF6_lsr_flat_funding_scalp", "rf6_detection_ttl_bars", 2.0),
    ("S_sweep_reversal_swing", "sweep_thickness_penalty_weight", 0.10),
    ("S_sweep_reversal_swing", "sweep_level_strength_weight", 0.60),
    ("S_sweep_reversal_swing", "sweep_depth_weight", 0.40),
    ("S_sweep_reversal_swing", "sweep_depth_full_scale", 0.02),
    ("S_sweep_reversal_swing", "sweep_quality_volume_weight", 0.35),
    ("S_sweep_reversal_swing", "sweep_quality_wick_weight", 0.35),
    ("S_sweep_reversal_swing", "sweep_quality_depth_weight", 0.30),
    ("S_sweep_reversal_swing", "sweep_reclaim_reliability", 0.74),
)


def _specs() -> dict[str, object]:
    return {
        manifest.strategy_id: manifest.spec for manifest in discover_weapon_manifests()
    }


@pytest.mark.parametrize(
    ("strategy_id", "name", "legacy_value"),
    PROMOTED_PARAMETERS,
    ids=[f"{item[0]}:{item[1]}" for item in PROMOTED_PARAMETERS],
)
def test_promoted_parameter_is_declared_with_its_legacy_value(
    strategy_id: str, name: str, legacy_value: float
) -> None:
    spec = _specs()[strategy_id]

    assert name in spec.parameters, f"{strategy_id} lost promoted dial {name}"
    assert float(spec.parameters[name]) == legacy_value


#: 무기 소스 AST 인구조사는 **프로덕션이 SSOT** 다 (S09 §2-3): 조립이 오버라이드 범위를
#: 대조할 때 같은 추출기를 쓰므로, 테스트가 사본을 들고 있으면 둘이 갈라진다. 여기서는 그
#: SSOT 를 import 해 (키, default, 줄번호, 파일) 형태로만 소비한다.
_accessor_defaults = accessor_defaults


def test_every_weapon_accessor_default_matches_its_manifest_declaration() -> None:
    specs = _specs()
    drift = [
        (strategy_id, file_name, lineno, key, default, specs[strategy_id].parameters.get(key))
        for strategy_id in sorted(specs)
        for key, default, lineno, file_name in _accessor_defaults(strategy_id)
        if specs[strategy_id].parameters.get(key) is None
        or float(specs[strategy_id].parameters[key]) != default
    ]

    assert drift == []


#: 모듈 상수 default 를 쓰는 접근자 전량(2026-08-16 실측) — 이름 default 해석이 꺼지면
#: 이 목록이 비어 커버리지 상실이 즉시 보인다(검사의 검사).
_NAME_DEFAULT_ACCESSORS: tuple[tuple[str, str], ...] = (
    ("BM1_momentum_burst_scalp", "bm1_h1_history"),
    ("BM2_vol_contraction_scalp", "bm2_ema_fast_1h"),
    ("BM2_vol_contraction_scalp", "bm2_ema_slow_1h"),
    ("BM2_vol_contraction_scalp", "bm2_h1_history"),
    ("BM3_day5m_transition_day", "bm3_ema_fast_1h"),
    ("BM3_day5m_transition_day", "bm3_ema_slow_1h"),
    ("BM3_day5m_transition_day", "bm3_h1_history"),
    ("RF1_band_fade_scalp", "rf1_detection_ttl_bars"),
    ("RF3_crowd_fade_scalp", "rf3_detection_ttl_bars"),
    ("RF4_funding_fade_scalp", "rf4_detection_ttl_bars"),
    ("RF6_lsr_flat_funding_scalp", "rf6_detection_ttl_bars"),
    ("R_gex_reversal_scalp", "gex_detection_ttl_bars"),
)


def test_module_constant_defaults_are_inside_the_drift_check() -> None:
    """상수 이름 default 를 쓰는 접근자가 위 드리프트 검사에 **실제로 잡히는지**.

    종전 스캐너는 ``ast.Name`` default 를 건너뛰어 이 12 개가 통째로 비검사였다: 상수를 3 으로
    바꿔도 SPEC 은 2.0 인 채 초록이었다(조용한 파라미터 변경).
    """
    for strategy_id, key in _NAME_DEFAULT_ACCESSORS:
        covered = {item[0] for item in _accessor_defaults(strategy_id)}
        assert key in covered, f"{strategy_id}:{key} is invisible to the drift check"


#: 임포트 시점에 실행되는 무기 파일 — 여기서 SPEC 파라미터를 읽으면 그 값은 인스턴스에 굳는다.
_CONSTRUCTION_FILES: tuple[str, ...] = ("manifest.py", "blueprint.py", "__init__.py")


def _module_scope_nodes(tree: ast.AST):
    """임포트 시점에 **실행되는** 노드만 순회한다(함수 본문은 제외, 클래스 본문은 포함).

    함수/메서드 안의 같은 표현은 호출 시점에 읽히므로 런타임 판독이다 — 그것까지 '생성자
    바인딩'으로 세면 런타임 다이얼이 잘못 잠긴다(변주축 상실).
    """
    stack = list(getattr(tree, "body", ()))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue  # 호출 시점 실행 = 런타임 판독
        yield node
        if isinstance(node, ast.ClassDef):
            stack.extend(node.body)  # 클래스 본문은 임포트 시점에 실행된다
            continue
        for child in ast.iter_child_nodes(node):
            stack.append(child)


def _is_spec_parameters(node: ast.AST) -> bool:
    """``SPEC.parameters`` 또는 deterministic factory의 ``spec.parameters``인가."""
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "parameters"
        and isinstance(node.value, ast.Name)
        and (node.value.id.endswith("SPEC") or node.value.id == "spec")
    )


def _construction_consumed_parameters(package_name: str) -> tuple[tuple[str, int, str], ...]:
    """임포트 시점에 키 단위로 소비되는 SPEC 파라미터 (키, 줄번호, 파일).

    이 소비는 **임포트 1회**이므로 값이 도면 인스턴스에 굳는다 — 백테스트 조립이 spec 을
    갈아끼워도 인스턴스는 안 바뀐다(A3-b 결함). 잡는 형태 2가지: 첨자 ``SPEC.parameters["k"]``
    와 ``SPEC.parameters.get("k", ...)``. 키를 특정할 수 없는 형태(별칭·dict()·splat)는
    :func:`_opaque_construction_uses` 가 따로 세어 **사람이 판정**하게 만든다(조용한 누락 금지).
    AST 로 세는 이유는 grep 이 문자열 안의 유사 표현까지 세기 때문이다.
    """
    directory = strategies_package.weapon_directory(package_name)
    if directory is None:
        raise AssertionError(f"weapon package not found: {package_name}")
    found: list[tuple[str, int, str]] = []
    for file_name in _CONSTRUCTION_FILES:
        path = directory / file_name
        if not path.exists():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        # Factory bodies are now part of the construction contract: assembly invokes them
        # deterministically after applying overrides. Inspect the whole colocated construction
        # surface instead of only import-time statements.
        for node in ast.walk(tree):
            if isinstance(node, ast.Subscript) and _is_spec_parameters(node.value):
                key = node.slice
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    found.append((key.value, node.lineno, file_name))
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and _is_spec_parameters(node.func.value)
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                found.append((node.args[0].value, node.lineno, file_name))
    return tuple(found)


def _opaque_construction_uses(package_name: str) -> tuple[tuple[str, int, str], ...]:
    """임포트 시점에 SPEC 파라미터 **매핑 전체**를 소비하는 형태 (형태, 줄번호, 파일).

    별칭 대입(``P = SPEC.parameters``) · ``dict(SPEC.parameters)`` · ``**SPEC.parameters`` ·
    상수가 아닌 첨자/`get` 은 어떤 키가 굳는지 정적으로 말할 수 없다. 이런 형태가 생기면 키
    단위 인구조사가 **조용히 0 건**을 반환하므로, 사람이 보게 실패시킨다(자동 추정 금지).
    """
    directory = strategies_package.weapon_directory(package_name)
    if directory is None:
        raise AssertionError(f"weapon package not found: {package_name}")
    found: list[tuple[str, int, str]] = []
    for file_name in _CONSTRUCTION_FILES:
        path = directory / file_name
        if not path.exists():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and _is_spec_parameters(node.value):
                found.append(("alias_assignment", node.lineno, file_name))
            elif isinstance(node, ast.keyword) and node.arg is None and _is_spec_parameters(node.value):
                found.append(("splat", node.lineno, file_name))
            elif (
                isinstance(node, ast.Call)
                and any(_is_spec_parameters(argument) for argument in node.args)
            ):
                found.append(("mapping_argument", node.lineno, file_name))
            elif isinstance(node, ast.Subscript) and _is_spec_parameters(node.value):
                if not (
                    isinstance(node.slice, ast.Constant)
                    and isinstance(node.slice.value, str)
                ):
                    found.append(("dynamic_subscript", node.lineno, file_name))
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and _is_spec_parameters(node.func.value)
                and not (
                    node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                )
            ):
                found.append(("dynamic_get", node.lineno, file_name))
    return tuple(found)


def test_no_weapon_consumes_the_whole_parameter_mapping_at_construction() -> None:
    """키를 특정할 수 없는 임포트-시점 소비가 있으면 인구조사가 눈이 먼다 — 0 건을 잠근다."""
    opaque = {
        strategy_id: _opaque_construction_uses(strategy_id)
        for strategy_id in sorted(
            manifest.strategy_id for manifest in discover_weapon_manifests()
        )
    }

    assert {k: v for k, v in opaque.items() if v} == {}


def test_every_construction_consumed_dial_is_declared_construction_bound() -> None:
    """인구조사(A3-b): 생성자로 굳는 다이얼은 **전부** manifest 가 선언해야 한다.

    선언이 빠지면 그 키의 오버라이드가 검증을 통과한 뒤 아무 효과 없이 돌아 — 오버라이드된
    번들 digest 아래 오버라이드 안 된 거동 = 조용한 오채점이 된다. 새 무기가 같은 패턴을
    쓰면(도면 생성자 주입) 이 테스트가 먼저 깨진다.
    """
    manifests = {item.strategy_id: item for item in discover_weapon_manifests()}
    missing = [
        (strategy_id, key, file_name, lineno)
        for strategy_id in sorted(manifests)
        for key, lineno, file_name in _construction_consumed_parameters(strategy_id)
        if key not in manifests[strategy_id].construction_bound_parameters
    ]

    assert missing == []


def test_the_construction_census_sees_exactly_the_four_live_key_consumptions() -> None:
    """현재 무기고의 임포트-시점 키 소비 전량(2026-08-16 실측, 전 파일·전 형태 스캔).

    스캐너가 조용히 눈멀면(형태 추가·파일 이동) 이 목록이 줄어드는 것으로 먼저 보인다.
    """
    consumed = {
        strategy_id: sorted(
            {key for key, _, _ in _construction_consumed_parameters(strategy_id)}
        )
        for strategy_id in sorted(
            manifest.strategy_id for manifest in discover_weapon_manifests()
        )
    }

    assert {k: v for k, v in consumed.items() if v} == {
        "L1_fvg_reclaim_day": [
            "fvg_entry_trigger_wait_seconds",
            "fvg_ladder_add_wait_seconds",
        ],
        "L3_trendline_bounce_day": [
            "trendline_entry_trigger_wait_seconds",
            "trendline_ladder_add_wait_seconds",
        ],
    }


def test_declared_construction_bound_dials_are_actually_consumed_at_construction() -> None:
    """역방향: 선언만 하고 실제로는 런타임에 읽히는 키를 굳었다고 표시하면 **변주축이 헛되이
    닫힌다**(오버라이드 가능한 다이얼을 잃는다). 선언 = 실물 소비의 거울이어야 한다."""
    manifests = {item.strategy_id: item for item in discover_weapon_manifests()}
    for strategy_id, manifest in sorted(manifests.items()):
        consumed = {key for key, _, _ in _construction_consumed_parameters(strategy_id)}
        assert set(manifest.construction_bound_parameters) <= consumed, strategy_id


def test_the_known_construction_bound_dials_are_exactly_the_wait_seconds_pair() -> None:
    """현재 무기고의 생성자-바인딩 다이얼 전량(2026-08-16 실측) — 늘어나면 여기서 먼저 보인다."""
    manifests = {item.strategy_id: item for item in discover_weapon_manifests()}
    declared = {
        strategy_id: sorted(manifest.construction_bound_parameters)
        for strategy_id, manifest in manifests.items()
        if manifest.construction_bound_parameters
    }

    assert declared == {
        "L1_fvg_reclaim_day": [
            "fvg_entry_trigger_wait_seconds",
            "fvg_ladder_add_wait_seconds",
        ],
        "L3_trendline_bounce_day": [
            "trendline_entry_trigger_wait_seconds",
            "trendline_ladder_add_wait_seconds",
        ],
    }


def test_promoted_blueprint_wait_dials_reach_the_blueprint_instance() -> None:
    """SPEC 이 소유한 트리거 대기 값이 실제 도면 인스턴스에 주입돼 있는지 — 선언만 하고
    도면은 옛 리터럴을 쓰는 '죽은 다이얼'을 막는다.

    ``int(...)`` 절단 잠금(2026-08-16 검수 S3): 종전 비교는 양쪽에 ``int()`` 를 씌워
    SPEC 이 900.9 여도 통과했다 — 화면·번들은 900.9 를 말하고 런은 900 으로 도는 침묵 오차.
    등가 비교 + 정수성 단언으로 그 간극을 닫는다.
    """
    manifests = {item.strategy_id: item for item in discover_weapon_manifests()}
    for strategy_id, prefix in (
        ("L1_fvg_reclaim_day", "fvg"),
        ("L3_trendline_bounce_day", "trendline"),
    ):
        manifest = manifests[strategy_id]
        blueprint = manifest.blueprint
        parameters = manifest.spec.parameters

        for attribute, key in (
            ("entry_trigger_wait_seconds", f"{prefix}_entry_trigger_wait_seconds"),
            ("ladder_add_wait_seconds", f"{prefix}_ladder_add_wait_seconds"),
        ):
            declared = float(parameters[key])
            assert declared.is_integer(), f"{strategy_id}:{key} is truncated at construction"
            assert getattr(blueprint, attribute) == declared


def test_every_construction_bound_manifest_has_a_byte_equivalent_default_factory() -> None:
    manifests = {
        item.strategy_id: item
        for item in discover_weapon_manifests()
        if item.construction_bound_parameters
    }
    for strategy_id, manifest in manifests.items():
        rebuilt = manifest.rebuild_blueprint(manifest.spec)
        assert type(rebuilt) is type(manifest.blueprint), strategy_id
        assert rebuilt.__dict__ == manifest.blueprint.__dict__, strategy_id


# ── 접근자 도메인(범위) 인구조사 — S09 §2-3 ───────────────────────────────────────
def test_every_accessor_site_declares_a_resolvable_lower_and_upper_bound() -> None:
    """모든 판독 지점이 **범위를 선언**하고 그 범위가 정적으로 읽히는지 (조립 검사의 전제).

    한 지점이라도 범위를 정적으로 못 읽으면 그 다이얼의 오버라이드는 조립을 통과해 런
    중간에 ``DetectorConfigurationError`` 로 죽는다 — 그 눈먼 자리를 여기서 센다.
    """
    blind = [
        (item.strategy_id, item.name, item.site)
        for strategy_id in sorted(
            manifest.strategy_id for manifest in discover_weapon_manifests()
        )
        for item in weapon_parameter_accessors(strategy_id)
        if item.lower is None or item.upper is None
    ]

    assert blind == []


def test_every_declared_spec_value_passes_its_own_accessor_domain() -> None:
    """무기가 선언한 값 자체가 그 무기 detector 의 범위 안에 있는지 (선언↔소비 정합).

    어긋나면 오버라이드 없이 도는 라이브 런이 그 detector 에서 죽는다 — 조립 검사보다 먼저
    성립해야 하는 사실이다.
    """
    violations = {
        manifest.strategy_id: parameter_bound_violations(
            manifest.strategy_id, dict(manifest.spec.parameters)
        )
        for manifest in discover_weapon_manifests()
    }

    assert {key: value for key, value in violations.items() if value} == {}


def test_the_bound_checker_reproduces_the_runtime_accessor_inequalities() -> None:
    """범위 판정식이 런타임 접근자와 **같은 부등호**인지 — 두 규칙의 이원화 금지.

    각 지점의 하한/상한 경계값을 실제 접근자에 먹여 같은 판정이 나오는지 대조한다(하한 배타
    다이얼의 하한값, 정수 다이얼의 비정수, 상한 초과).
    """
    from auto_trade.strategies.detector import DetectorConfigurationError
    from auto_trade.strategies.primitives import integer_parameter, parameter

    class _Spec:
        def __init__(self, parameters) -> None:
            self.parameters = parameters

    class _Context:
        """``parameter``/``integer_parameter`` 가 실제로 만지는 것만 든 최소 컨텍스트.

        진짜 ``StrategySpec`` 을 쓰면 창·organ 계약이 먼저 거절해 **접근자 부등호**를 못
        본다 — 여기서 재는 것은 그 부등호 하나다.
        """

        def __init__(self, parameters) -> None:
            self.strategy = _Spec(parameters)

    checked = 0
    for manifest in discover_weapon_manifests():
        for accessor in weapon_parameter_accessors(manifest.strategy_id):
            if accessor.lower is None or accessor.upper is None:
                continue
            probes = (
                accessor.lower,
                accessor.upper,
                accessor.upper + 1.0,
                accessor.lower - 1.0,
                accessor.lower + 0.5,
            )
            for probe in probes:
                context = _Context({accessor.name: probe})
                try:
                    if accessor.integer:
                        integer_parameter(
                            context,
                            accessor.name,
                            int(accessor.lower),
                            lower=int(accessor.lower),
                            upper=int(accessor.upper),
                        )
                    else:
                        parameter(
                            context,
                            accessor.name,
                            accessor.lower,
                            lower=accessor.lower,
                            upper=accessor.upper,
                            lower_inclusive=accessor.lower_inclusive,
                        )
                except DetectorConfigurationError:
                    runtime_rejects = True
                else:
                    runtime_rejects = False
                assert runtime_rejects == (
                    accessor.violation(probe) is not None
                ), f"{accessor.site} {accessor.name}={probe}"
                checked += 1

    assert checked > 1000  # 인구조사가 조용히 비지 않았다는 하한


# ── 미해석 판독 지점 = fail-closed (Codex astra S2, 2026-09-09) ────────────────────
def _fake_arsenal(monkeypatch, tmp_path, sources: dict[str, str]) -> None:
    """AST 인구조사가 볼 임시 무기고 — 각 항목은 ``strategy_id → detectors.py 소스``."""
    for strategy_id, source in sources.items():
        directory = tmp_path / strategy_id
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "detectors.py").write_text(source, encoding="utf-8")
    monkeypatch.setattr(
        promoted_module, "_weapon_directory", lambda strategy_id: tmp_path / strategy_id
    )


_ALIASED_AND_KEYWORD_SOURCE = '''
from auto_trade.strategies.primitives import parameter as dial


def _floor():
    return 1.0


def build(context):
    return (
        dial(context, "aliased_key", 1.0, lower=0.0, upper=2.0),
        parameter(context, name="keyword_key", default=1.0, lower=0.0, upper=2.0),
        parameter(context, "loose_key", 1.0, lower=_floor(), upper=2.0),
    )
'''

_OPAQUE_KEY_SOURCE = '''
KEY_NAME = "hidden_key"


def build(context):
    return parameter(context, KEY_NAME, 1.0, lower=0.0, upper=2.0)
'''


def test_an_aliased_or_keyword_accessor_call_is_still_seen_by_the_census(
    tmp_path, monkeypatch
) -> None:
    """별칭 import 와 키워드 호출도 판독 지점이다 — 놓치면 도메인 밖 값이 조용히 통과한다."""
    _fake_arsenal(monkeypatch, tmp_path, {"FAKE_readable": _ALIASED_AND_KEYWORD_SOURCE})

    names = {item.name for item in weapon_parameter_accessors("FAKE_readable")}

    assert {"aliased_key", "keyword_key", "loose_key"} <= names
    assert parameter_bound_violations("FAKE_readable", {"aliased_key": 1.5}) == ()
    assert parameter_bound_violations("FAKE_readable", {"keyword_key": 1.5}) == ()
    for key in ("aliased_key", "keyword_key"):
        assert any(
            "above the detector bound" in message
            for message in parameter_bound_violations("FAKE_readable", {key: 3.0})
        ), key


def test_an_unreadable_bound_refuses_the_override_instead_of_passing_it(
    tmp_path, monkeypatch
) -> None:
    """하한을 정적으로 못 읽으면 그 키는 **거절**이다 — 없는 제약을 통과로 읽지 않는다."""
    _fake_arsenal(monkeypatch, tmp_path, {"FAKE_readable": _ALIASED_AND_KEYWORD_SOURCE})

    messages = parameter_bound_violations("FAKE_readable", {"loose_key": 1.5})

    assert messages and all("accessor_unresolved" in item for item in messages)


def test_a_dial_name_the_census_cannot_read_refuses_every_override_of_that_weapon(
    tmp_path, monkeypatch
) -> None:
    """다이얼 **이름**을 정적으로 못 읽는 지점이 하나라도 있으면 그 무기의 오버라이드는 전부 거절.

    그 지점이 어떤 키를 읽는지 모르므로, 어떤 키의 오버라이드도 "범위 안"이라 말할 수 없다.
    """
    _fake_arsenal(monkeypatch, tmp_path, {"FAKE_opaque": _OPAQUE_KEY_SOURCE})

    assert promoted_module.weapon_unresolved_accessor_sites("FAKE_opaque")
    messages = parameter_bound_violations("FAKE_opaque", {"any_key": 1.0})

    assert messages and all("accessor_unresolved" in item for item in messages)


def test_the_live_arsenal_has_no_unreadable_accessor_site() -> None:
    """실 무기고(19)는 판독 지점을 전부 해석한다 — fail-closed 가 라이브를 막지 않는다."""
    blind = {
        manifest.strategy_id: promoted_module.weapon_unresolved_accessor_sites(
            manifest.strategy_id
        )
        for manifest in discover_weapon_manifests()
    }

    assert {key: value for key, value in blind.items() if value} == {}
