"""Phase 2-1 (재설계) — engine plug-in 토대(base.py Protocol + EngineLifecycleStore) 단위 테스트.

신규 모듈이 소비자 없이도 정확·fail-soft·atomic 인지 검증(아직 행동 무영향).
"""
import importlib
import os

import pytest

from engine.decide.signal import base as eng_base


# ── base.py — Protocol & 논리명 resolution ─────────────────────────
class _StubSignalEngine:
    engine_name = "StubLogical"

    def evaluate(self, snapshot):  # noqa: ARG002
        return None


class _NoNameEngine:
    def evaluate(self, snapshot):  # noqa: ARG002
        return None


def test_signal_engine_protocol_runtime_conformance():
    assert isinstance(_StubSignalEngine(), eng_base.SignalEngineProtocol)
    # evaluate 없는 객체는 비적합
    assert not isinstance(object(), eng_base.SignalEngineProtocol)


def test_engine_logical_name_priority():
    # 인스턴스 engine_name 우선
    assert eng_base.engine_logical_name(_StubSignalEngine()) == "StubLogical"
    # 속성 없으면 클래스명 fallback
    assert eng_base.engine_logical_name(_NoNameEngine()) == "_NoNameEngine"


def test_real_engine_conforms_protocol():
    # 실제 엔진(수정 없이) 구조적 적합 — 상속 불요(PEP 544)
    from engine.decide.signal.fear_greed_signal import FearGreedExtremeEngine
    assert isinstance(FearGreedExtremeEngine(), eng_base.SignalEngineProtocol)
    # ⚠️ 현실: 대다수 엔진은 인스턴스/모듈에 engine_name 을 안 노출(논리명은 TradeSignal 에만).
    # → helper 는 안정적 식별자인 클래스명 fallback. 논리명(FearGreedExtreme) 매핑은 registry(P2-2)
    #   의 explicit 등록이 SSOT. (class 속성 engine_name 을 둔 엔진은 그게 우선 — 아래 stub 검증.)
    assert eng_base.engine_logical_name(FearGreedExtremeEngine()) == "FearGreedExtremeEngine"


# ── engine_lifecycle.py — 상태 store ───────────────────────────────
@pytest.fixture()
def lifecycle(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_ENGINE_LIFECYCLE_PATH", str(tmp_path / "lc.json"))
    import engine.decide.signal.engine_lifecycle as lc
    importlib.reload(lc)
    lc._reset_for_test()
    yield lc
    lc._reset_for_test()


def test_default_state_active(lifecycle):
    lc = lifecycle
    assert lc.get_state("AnyUnregistered") == lc.ACTIVE
    assert lc.is_active("AnyUnregistered") is True
    assert lc.is_excluded_from_eval("AnyUnregistered") is False
    assert lc.is_shadow_only("AnyUnregistered") is False


def test_set_state_maintenance_excludes_eval(lifecycle):
    lc = lifecycle
    assert lc.set_state("FearGreedExtreme", lc.DISABLED_MAINTENANCE, reason="low WR") is True
    assert lc.get_state("FearGreedExtreme") == lc.DISABLED_MAINTENANCE
    assert lc.is_active("FearGreedExtreme") is False
    assert lc.is_excluded_from_eval("FearGreedExtreme") is True
    assert lc.is_shadow_only("FearGreedExtreme") is False


def test_experimental_is_shadow_only(lifecycle):
    lc = lifecycle
    lc.set_state("NewEngine", lc.EXPERIMENTAL)
    assert lc.is_shadow_only("NewEngine") is True
    assert lc.is_excluded_from_eval("NewEngine") is False
    assert lc.is_active("NewEngine") is False


def test_invalid_state_rejected(lifecycle):
    lc = lifecycle
    assert lc.set_state("X", "NONSENSE") is False
    assert lc.set_state("", lc.ACTIVE) is False
    assert lc.get_state("X") == lc.ACTIVE


def test_persistence_atomic_and_reload(lifecycle, tmp_path):
    lc = lifecycle
    lc.set_state("Breakdown", lc.AUTO_SUPPRESSED, reason="net-R<0")
    assert os.path.exists(str(tmp_path / "lc.json"))
    # reload(=새 프로세스 모사) 후에도 상태 보존
    lc._reset_for_test()
    assert lc.get_state("Breakdown") == lc.AUTO_SUPPRESSED


def test_history_recorded_and_capped(lifecycle):
    lc = lifecycle
    for i in range(60):
        lc.set_state("Churn", lc.DISABLED_MAINTENANCE if i % 2 else lc.ACTIVE)
    rec = lc.get_record("Churn")
    assert rec is not None
    assert len(rec["history"]) <= lc._HISTORY_CAP
    assert rec["history"][-1]["to"] in lc.VALID_STATES


def test_corrupt_file_failsoft_active(lifecycle, tmp_path):
    lc = lifecycle
    (tmp_path / "lc.json").write_text("{ not json ", encoding="utf-8")
    lc._reset_for_test()
    assert lc.get_state("Whatever") == lc.ACTIVE  # 손상 → 전부 ACTIVE


def test_hot_reload_on_external_change(lifecycle, tmp_path):
    """CLI/외부가 파일을 바꾸면 _reset 없이도(=봇 재시작 없이) get_state 가 반영(mtime hot-reload)."""
    import json
    lc = lifecycle
    p = str(tmp_path / "lc.json")
    lc.set_state("HotEngine", lc.ACTIVE)
    assert lc.get_state("HotEngine") == lc.ACTIVE
    # 외부 프로세스(admin CLI) 가 파일 교체 + 미래 mtime 강제
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"HotEngine": {"state": "DISABLED_MAINTENANCE"}}, f)
    os.utime(p, (9_999_999_999, 9_999_999_999))
    assert lc.get_state("HotEngine") == lc.DISABLED_MAINTENANCE  # 무재시작 반영


# ── engine_registry.py ─────────────────────────────────────────────
def test_resolve_logical_name_suffix_strip():
    from engine.decide.signal.engine_registry import resolve_logical_name
    assert resolve_logical_name(_StubSignalEngine()) == "StubLogical"  # 속성 우선
    assert resolve_logical_name(_NoNameEngine()) == "_NoName"          # "Engine" strip


def test_resolve_logical_name_real_engines():
    """suffix-strip 이 실제 엔진의 논리명(signal engine_name)과 일치하는지 현실 검증."""
    from engine.decide.signal.engine_registry import resolve_logical_name
    from engine.decide.signal.fear_greed_signal import FearGreedExtremeEngine
    from engine.decide.signal.long_short_ratio_signal import LongShortRatioExtremeEngine
    from engine.decide.signal.trend_pullback import TrendPullbackSignalEngine
    from engine.decide.signal.breakdown_signal import BreakdownSignalEngine
    assert resolve_logical_name(FearGreedExtremeEngine()) == "FearGreedExtreme"
    assert resolve_logical_name(LongShortRatioExtremeEngine()) == "LongShortRatioExtreme"
    assert resolve_logical_name(TrendPullbackSignalEngine()) == "TrendPullback"
    assert resolve_logical_name(BreakdownSignalEngine()) == "Breakdown"


def test_resolve_logical_name_irregular_overrides():
    """suffix-strip 이 틀리는 irregular 엔진은 override map 으로 실제 논리명 보장(Codex S2)."""
    from engine.decide.signal.engine_registry import resolve_logical_name
    from engine.decide.signal.fvg_signal import FVGSignalEngine
    from engine.decide.signal.al_brooks_second_entry_signal import AlBrooksSecondEntryEngine
    assert resolve_logical_name(FVGSignalEngine()) == "FVGSignal"            # strip→FVG 교정
    assert resolve_logical_name(AlBrooksSecondEntryEngine()) == "AlBrooks2ndEntry"  # 교정


def test_registry_default_parity(lifecycle):
    """기본 lifecycle(전부 ACTIVE) → active_instances == 등록 전체(parity)."""
    from engine.decide.signal.engine_registry import EngineRegistry
    reg = EngineRegistry()
    a, b, c = _StubSignalEngine(), _NoNameEngine(), _StubSignalEngine()
    reg.register(a, logical_name="A")
    reg.register(b, logical_name="B")
    reg.register(c, logical_name="C")
    assert reg.all_names() == ["A", "B", "C"]
    assert len(reg.active_instances()) == 3  # 전부 ACTIVE


def test_registry_maintenance_excludes(lifecycle):
    from engine.decide.signal.engine_registry import EngineRegistry
    lc = lifecycle
    reg = EngineRegistry()
    reg.register(_StubSignalEngine(), logical_name="Keep")
    reg.register(_NoNameEngine(), logical_name="Fixme")
    lc.set_state("Fixme", lc.DISABLED_MAINTENANCE, reason="low WR")
    active = reg.active_instances()
    assert len(active) == 1
    assert reg.states_summary() == {"Keep": "ACTIVE", "Fixme": "DISABLED_MAINTENANCE"}
    # EXPERIMENTAL 은 평가에는 남지만 shadow_only 로 표시
    lc.set_state("Keep", lc.EXPERIMENTAL)
    assert "Keep" in reg.shadow_only_names()
    assert len(reg.active_instances()) == 1  # Keep 은 EXPERIMENTAL=평가 포함, Fixme 만 제외


class _BoomEngine:
    def evaluate(self, snapshot):  # noqa: ARG002
        raise RuntimeError("boom")


class _NeedsCandlesEngine:
    data_requirements = frozenset({"candles_1w"})

    def evaluate(self, snapshot):  # noqa: ARG002
        return "FIRED"


def test_safe_evaluate_isolates_exception():
    from engine.decide.signal.engine_registry import EngineRegistry
    assert EngineRegistry.safe_evaluate(_BoomEngine(), object()) is None  # 예외 격리


def test_safe_evaluate_data_requirements_skip():
    from engine.decide.signal.engine_registry import EngineRegistry
    from types import SimpleNamespace
    snap_empty = SimpleNamespace(candles_1w=())
    snap_full = SimpleNamespace(candles_1w=[1, 2, 3])
    assert EngineRegistry.safe_evaluate(_NeedsCandlesEngine(), snap_empty) is None  # 빈 → skip
    assert EngineRegistry.safe_evaluate(_NeedsCandlesEngine(), snap_full) == "FIRED"


# ── active_subset (bot.py + main.py 공용 필터) ─────────────────────
class _NamedEngine:
    def __init__(self, name):
        self.engine_name = name

    def evaluate(self, snapshot):  # noqa: ARG002
        return None


def test_active_subset_parity_default(lifecycle):
    from engine.decide.signal.engine_registry import active_subset
    engines = [_NamedEngine("E1"), _NamedEngine("E2"), _NamedEngine("E3")]
    kept, excluded = active_subset(engines)
    assert kept == engines and excluded == []  # 기본=parity, 순서·동일성 보존


def test_active_subset_excludes_maintenance(lifecycle):
    from engine.decide.signal.engine_registry import active_subset
    lc = lifecycle
    engines = [_NamedEngine("Keep1"), _NamedEngine("Fixme"), _NamedEngine("Keep2")]
    lc.set_state("Fixme", lc.DISABLED_MAINTENANCE)
    kept, excluded = active_subset(engines)
    assert [e.engine_name for e in kept] == ["Keep1", "Keep2"]
    assert excluded == ["Fixme"]


def test_active_subset_flag_off_returns_all(lifecycle, monkeypatch):
    from engine.decide.signal.engine_registry import active_subset
    lc = lifecycle
    lc.set_state("Fixme", lc.DISABLED_MAINTENANCE)
    monkeypatch.setenv("CRYPTO_ENGINE_LIFECYCLE_FILTER_ENABLED", "0")
    engines = [_NamedEngine("Keep1"), _NamedEngine("Fixme")]
    kept, excluded = active_subset(engines)
    assert len(kept) == 2 and excluded == []  # flag OFF → 강제 parity


def test_plugin_wrapper_resolves_canonical_name_and_excludable(lifecycle):
    """2026-07-07 버그fix 회귀: EntrySignalPlugin 래퍼가 suffix 미제거 클래스명을 반환해
    플러그인 엔진 전체가 정식 논리명으로 정비 OFF 불가였다(FearGreedExtreme 억제 실집행에서 발견).
    래퍼 engine_name = 정식 resolve 규칙과 동일해야 하고, active_subset 이 정식 키로 제외해야 한다."""
    from engine.execute.entry.plugins import EntrySignalPlugin
    from engine.decide.signal.engine_registry import active_subset, resolve_logical_name
    from engine.decide.signal.fear_greed_signal import FearGreedExtremeEngine
    lc = lifecycle
    wrapper = EntrySignalPlugin(
        plugin_id="FearGreedExtremeEngine",
        env_key="CRYPTO_FEAR_GREED_ENABLED",
        engine=FearGreedExtremeEngine(),
    )
    # 래퍼 논리명 == 정식 논리명(suffix-strip) — 키공간 단일화
    assert wrapper.engine_name == "FearGreedExtreme"
    assert resolve_logical_name(wrapper) == "FearGreedExtreme"
    # 정식 키로 정비 OFF → 래퍼도 제외
    lc.set_state("FearGreedExtreme", lc.DISABLED_MAINTENANCE, reason="test")
    kept, excluded = active_subset([wrapper])
    assert kept == [] and excluded == ["FearGreedExtreme"]
