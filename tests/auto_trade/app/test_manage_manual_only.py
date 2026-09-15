"""매뉴얼-only 채점 배선 (11_replay A4-b): 08 레인에서 재량이 **집행되지 않고 기록된다**.

여기서 잠그는 것은 순수 판정(그건 ``tests/auto_trade/position/test_manual_only_mode.py``)이 아니라
**배선**이다: 같은 픽스처·같은 프레임을 두 모드로 돌려 (a) 격자 모드는 목표 전 스톱을 강화하고 (b)
매뉴얼-only 모드는 그 동적 강화를 억제하며 (c) 그 억제가 durable 결정 원장에 사유와 함께 남고 (d) 구조
무효화 종결은 두 모드 모두 그대로 나가는 것을 관측한다. 마지막으로 (e) 이 모드가 라이브 조립에
붙는 경로가 구조적으로 막혀 있음을 확인한다.

안전: 실거래 표면 0 — 포지션·체결은 전부 기존 섀도우 픽스처(공개 데이터 기반 시뮬)다.
"""

from __future__ import annotations

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID, build_runtime
from auto_trade.app.manage_execution import ManageExecutionPipeline
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.position.models import ManageMode
from auto_trade.position.payoff import PayoffConfig
from auto_trade.position.playbook import (
    PLAYBOOK_POLICY_VERSION,
    ManagementPlaybook,
    PlaybookAction,
    PlaybookStep,
)
from auto_trade.market_data.models import MarketRegime
from auto_trade.risk.models import RiskLimits

from tests.auto_trade.app.test_exit_execution import _open_bracketed_position
from tests.auto_trade.app.test_manage_execution import _WATERMARK, _mark_snapshot

#: 억제 사유 접두 — 원장에서 "격자가 무엇을 하려 했는가"를 세는 키.
_SUPPRESSED = "manual_only_suppressed"


def _pipeline(assembled, *, manage_mode=ManageMode.LATTICE, playbook=None):
    """프로덕션 매니지 파이프라인 — 채점 모드/매뉴얼만 다르고 나머지는 동일 배선."""
    return ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        decision_journal=assembled.decision_journal,
        event_ledger=assembled.event_ledger,
        runtime_config_digest="test-runtime-config",
        manage_mode=manage_mode,
        playbook=playbook,
    )


def test_the_lattice_mode_tightens_before_the_declared_target(tmp_path) -> None:
    """대조군: 목표 전 레짐 경고는 수량을 줄이지 않고 스톱만 강화한다."""
    assembled, intent, _coid, _proj = _open_bracketed_position(tmp_path)
    from tests.auto_trade.app.test_manage_playbook_overlay import _mark_at
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, _mark_at(assembled, 1.5), regime=MarketRegime.TREND)
    )

    report = _pipeline(assembled).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.reduced == 0 and report.rearmed == 1
    (record,) = assembled.decision_journal.records()
    assert record.situation == "breakeven_earned"
    assert record.action == "tighten_stop"
    assert record.directive_action == "protect"


def test_manual_only_records_the_tighten_it_refused_to_execute(tmp_path) -> None:
    """실험군: 같은 프레임에서 스톱 강화가 일어나지 않고 억제 사유가 남는다."""
    assembled, intent, _coid, _proj = _open_bracketed_position(tmp_path)
    from tests.auto_trade.app.test_manage_playbook_overlay import _mark_at
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    protection_before = assembled.effect_store.read_open_protective_positions()[0].protective_legs
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, _mark_at(assembled, 1.5), regime=MarketRegime.TREND)
    )

    report = _pipeline(assembled, manage_mode=ManageMode.PLAYBOOK_ONLY).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.reduced == 0
    assert report.rearmed == 0                      # 스톱 강화 집행 0
    assert assembled.effect_store.read_shadow_account().open_positions[0].quantity == (
        open_before                                  # 수량은 손대지 않았다
    )
    assert assembled.effect_store.read_open_protective_positions()[0].protective_legs == (
        protection_before
    )
    # 조용히 사라지지 않는다: 같은 상황·같은 증거가 HOLD 로 강등된 채 durable 원장에 남는다.
    (record,) = assembled.decision_journal.records()
    assert record.situation == "breakeven_earned"    # 격자가 무엇을 봤는가
    assert record.action == "hold"                   # 무엇이 집행됐는가 (= 아무것도)
    assert record.route == "none"
    assert record.reason == f"{_SUPPRESSED}:tighten_stop"  # 무엇을 하려 했는가
    assert record.directive_action is None


def test_manual_only_never_submits_an_add_through_the_lane(tmp_path) -> None:
    """리스크 증가는 이 모드에서 레인 자체가 닫혀 있다 — 06 재승인까지 갈 인텐트가 없다."""
    assembled, intent, _coid, _proj = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )
    captured = []
    pipeline = _pipeline(assembled, manage_mode=ManageMode.PLAYBOOK_ONLY)
    original = pipeline._execute_plan

    def _spy(plan, *args, **kwargs):
        captured.append(plan)
        return original(plan, *args, **kwargs)

    pipeline._execute_plan = _spy
    report = pipeline.run_once(_WATERMARK)

    assert report.position_errors == ()
    assert captured and all(plan.add_intent is None for plan in captured)
    assert all(plan.add_lane_deferred is False for plan in captured)


def test_manual_only_keeps_the_structural_invalidation_exit(tmp_path) -> None:
    """무효화는 시나리오 자신의 사망 조건 — 매뉴얼-only 에서도 그대로 종결한다."""
    assembled, intent, _coid, _proj = _open_bracketed_position(tmp_path)
    # 04 무효화 아래로 마크가 내려간 프레임(기존 M9 테스트와 같은 좌표).
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))

    report = _pipeline(assembled, manage_mode=ManageMode.PLAYBOOK_ONLY).run_once(_WATERMARK)

    assert report.flattened == 1
    (record,) = assembled.decision_journal.records()
    assert record.situation == "structural_invalidation"
    assert record.action == "full_exit"
    assert record.directive_full_close is True


def test_the_declared_manual_still_fires_while_the_lattice_is_suppressed(tmp_path) -> None:
    """억제는 매뉴얼을 막지 않는다 — 선언 스텝은 매뉴얼-only 모드에서도 그대로 집행된다."""
    from tests.auto_trade.app.test_manage_playbook_overlay import _mark_at

    assembled, intent, _coid, _proj = _open_bracketed_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    manual = ManagementPlaybook(
        playbook_id="manual-only-v1",
        steps=(PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),),
    )
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, _mark_at(assembled, 1.1), regime=MarketRegime.TREND)
    )

    report = _pipeline(
        assembled, manage_mode=ManageMode.PLAYBOOK_ONLY, playbook=manual
    ).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.reduced == 1  # 선언 스텝은 집행된다
    assert assembled.effect_store.read_shadow_account().open_positions[
        0
    ].quantity == pytest.approx(open_before * 0.7, abs=0.001)
    (record,) = assembled.decision_journal.records()
    assert record.reason == "playbook_partial_exit"
    assert record.suppressed_action is None  # declared action replaced the lattice's suppressed HOLD


def test_a_live_assembly_cannot_carry_the_scoring_mode(tmp_path) -> None:
    """리플레이 전용은 관례가 아니라 조립 게이트다 — transport·clock **둘 다** 주입해야 통과한다.

    하네스의 구조적 지문이 그 둘이다(과거를 서빙하는 transport + 그 과거를 가리키는 가상 시계).
    하나만 있는 조립은 라이브(또는 라이브 시계 위의 스크립트)이므로 거부된다.
    """
    config = RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",))
    with pytest.raises(ValueError, match="replay-only"):
        build_runtime(
            config,
            base_path=tmp_path / "live",
            manage_mode=ManageMode.PLAYBOOK_ONLY,
        )
    # transport 만 주입한 조립도 거부된다(시계가 라이브면 하네스가 아니다).
    with pytest.raises(ValueError, match="replay-only"):
        build_runtime(
            config,
            base_path=tmp_path / "half",
            transport=object(),
            manage_mode=ManageMode.PLAYBOOK_ONLY,
        )


def test_the_live_entrypoint_never_passes_the_scoring_mode() -> None:
    """앱 진입점·틱 배선 어디에도 채점 모드 주입이 없다(주입 지점은 조립 seam 2곳뿐)."""
    from pathlib import Path

    root = Path("00_auto_trade/src/auto_trade")
    owners = {
        root / "app" / "bootstrap.py",           # seam 선언 + 라이브 거부 게이트
        root / "app" / "manage_execution.py",    # 08 레인 주입 지점
        root / "position" / "models.py",           # 어휘 SSOT
        root / "position" / "service.py",          # 순수 판정층
        root / "position" / "priority.py",         # 분류 SSOT
        root / "position" / "evaluations.py",      # 저장되는 resolver 입력(schema 2)
        root / "position" / "journal.py",          # 그 입력의 직렬화/재수화
        root / "research" / "learn" / "semantic_replay.py",   # 저장된 입력으로 억제를 재현
    }
    # ``replay/**`` 은 하네스 자체다(프로덕션이 replay 를 import 하지 못하는 것은 기존 아키텍처
    # 테스트가 이미 0 으로 잠근다), 그 밖의 라이브 모듈이 이 축을 언급하면 배선 누수다.
    offenders = sorted(
        str(path)
        for path in root.rglob("*.py")
        if path not in owners
        and path.parent.name != "replay"
        and "manage_mode" in path.read_text(encoding="utf-8")
    )
    assert offenders == [], f"manage_mode leaked outside the replay seam: {offenders}"
    assert "manage_mode" not in (root / "app" / "__main__.py").read_text(encoding="utf-8")
    # 그리고 ``manage_mode=`` 를 실제로 **주입**하는 호출부는 셋뿐이다: 리플레이 드라이버(유일한
    # 매뉴얼-only 선택자)와 그것을 아래로 흘리는 조립 2단(bootstrap -> 08 레인). 문자열이 아니라
    # 호출 인자를 AST 로 세므로 주석·docstring 언급은 잡히지 않는다.
    import ast

    # **런타임**에 모드를 주입하는 호출부만 센다(저장 레코드 ``ResolverReplayInputsV1(manage_mode=…)``
    # 는 증거 기록이지 배선이 아니다). 셋뿐이어야 한다: 드라이버 -> 조립 -> 08 레인.
    runtime_callees = {"build_runtime", "ManageExecutionPipeline", "run_manage_tick"}
    injectors = set()
    splat_pipelines = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            callee_name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if callee_name in runtime_callees and any(
                keyword.arg == "manage_mode" for keyword in node.keywords
            ):
                injectors.add(path)
            # ``ManageExecutionPipeline(**kwargs)`` 형태는 위 AST 검사(그리고 사람의 눈)를 통째로
            # 우회한다 — 채점 모드가 어디서 들어오는지 알 수 없는 호출부는 존재 자체를 금지한다.
            callee = node.func
            name = getattr(callee, "id", None) or getattr(callee, "attr", None)
            if name == "ManageExecutionPipeline" and any(
                keyword.arg is None for keyword in node.keywords
            ):
                splat_pipelines.append(str(path))
    assert injectors == {
        root / "research" / "replay" / "driver.py",
        root / "app" / "bootstrap.py",
        root / "app" / "manage_execution.py",
    }, sorted(str(item) for item in injectors)
    assert splat_pipelines == [], f"opaque **kwargs pipeline construction: {splat_pipelines}"


def test_the_playbook_producer_is_unchanged_by_the_mode(tmp_path) -> None:
    """매뉴얼이 만든 결정의 provenance 는 모드와 무관하게 매뉴얼이다(생산자 혼동 금지)."""
    from tests.auto_trade.app.test_manage_playbook_overlay import _mark_at

    assembled, intent, _coid, _proj = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, _mark_at(assembled, 1.1), regime=MarketRegime.TREND)
    )
    manual = ManagementPlaybook(
        playbook_id="manual-only-v1",
        steps=(PlaybookStep(trigger_r=1.0, action=PlaybookAction.PARTIAL_EXIT, fraction=0.3),),
    )
    captured = []
    pipeline = _pipeline(assembled, manage_mode=ManageMode.PLAYBOOK_ONLY, playbook=manual)
    original = pipeline._execute_plan

    def _spy(plan, *args, **kwargs):
        captured.append(plan)
        return original(plan, *args, **kwargs)

    pipeline._execute_plan = _spy
    pipeline.run_once(_WATERMARK)

    assert captured
    assert captured[0].decision.policy_version == PLAYBOOK_POLICY_VERSION
    assert captured[0].suppressed_action is None
