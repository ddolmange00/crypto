"""Fail-closed strategy registry and strategy-blueprint bijection."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Tuple

from auto_trade.strategies.spec import StrategyFamily, StrategySpec, StrategyState


@dataclass(frozen=True)
class StrategyRegistry:
    specs: Tuple[StrategySpec, ...]
    blueprint_ids: frozenset[str]
    revision: int

    def __post_init__(self) -> None:
        if self.revision < 0:
            raise ValueError("registry revision must be non-negative")
        specs = tuple(self.specs)
        if not specs:
            raise ValueError("strategy registry must be non-empty")
        by_strategy = {}
        by_blueprint = {}
        detector_owners = {}
        for spec in specs:
            if spec.strategy_id in by_strategy:
                raise ValueError("duplicate strategy_id")
            if spec.blueprint_id in by_blueprint:
                raise ValueError("duplicate blueprint owner")
            by_strategy[spec.strategy_id] = spec
            by_blueprint[spec.blueprint_id] = spec.strategy_id
            for detector_id in spec.detector_ids:
                if detector_id in detector_owners:
                    raise ValueError("detector_id has multiple strategy owners")
                detector_owners[detector_id] = spec.strategy_id

        declared = frozenset(value.strip() for value in self.blueprint_ids if value.strip())
        owned = frozenset(by_blueprint)
        if declared != owned:
            if declared - owned:
                raise ValueError("blueprint exists without a strategy owner")
            raise ValueError("strategy references an undeclared blueprint")

        object.__setattr__(self, "specs", specs)
        object.__setattr__(self, "blueprint_ids", declared)
        object.__setattr__(self, "_by_strategy", MappingProxyType(by_strategy))
        object.__setattr__(self, "_by_blueprint", MappingProxyType(by_blueprint))

    @property
    def active_specs(self) -> Tuple[StrategySpec, ...]:
        """이번 스캔에서 **실행되는** roster — ``ACTIVE`` + ``PASSIVE_OBSERVE``.

        ⚠️ 이름은 그대로지만 뜻은 "진입 후보를 만드는 무기"가 아니라 "**detector 가 돌고 원장
        셀을 남기는 무기**"다(``StrategyState.runs_detectors``). 스캔 분모(``app/scan.py`` 의
        ``expected_cells_per_frame`` · 캔들/EMA 수요 · frame-error 셀)는 전부 "관측되는 무기"를
        물어보는 자리이므로 이 집합이 맞다 — PASSIVE 를 여기서 빼면 강등된 무기의 표본이 즉시
        끊겨 캘리브레이션 졸업이 영구 불가가 된다(C8, ``StrategyState`` docstring).

        진입 권한을 묻는 자리는 :attr:`entering_specs` 를 쓴다. 두 집합을 혼동하면 PASSIVE 가
        조용히 시나리오를 만들므로, 04 경계는 별도로 ``StrategyState.may_materialize`` 를
        재확인한다(``scenario/materializer.py``).
        """
        return tuple(spec for spec in self.specs if spec.state.runs_detectors)

    @property
    def entering_specs(self) -> Tuple[StrategySpec, ...]:
        """04 시나리오(=진입 후보)를 만들 권한이 있는 roster — ``ACTIVE`` 만."""
        return tuple(spec for spec in self.specs if spec.state.may_materialize)

    @property
    def passive_specs(self) -> Tuple[StrategySpec, ...]:
        """관측만 하는 roster — ``PASSIVE_OBSERVE`` (탐지·원장 O, materialize X)."""
        return tuple(
            spec for spec in self.specs if spec.state is StrategyState.PASSIVE_OBSERVE
        )

    @property
    def disabled_specs(self) -> Tuple[StrategySpec, ...]:
        return tuple(
            spec for spec in self.specs if spec.state is StrategyState.DISABLED_MAINTENANCE
        )

    def specs_in_family(self, family: StrategyFamily | str) -> Tuple[StrategySpec, ...]:
        """이 패밀리에 속한 spec 전부 — 상태 무관, 선언 순서 그대로 (S08).

        패밀리는 "무엇을 노리는 무기인가"의 분류축이므로 상태(ACTIVE/PASSIVE)로 미리 거르지
        않는다. 진입 권한을 묻는 자리는 :attr:`entering_specs` 와 교집합을 취한다 — 여기서
        상태를 섞으면 패밀리 단위 실험이 관측 중인 무기를 조용히 빠뜨린다(C8 와 같은 함정).

        빈 튜플은 정상이다(``CROSS_SYMBOL_RELATIVE`` 는 현재 무기 0). 반대로 도메인 밖 값은
        조용한 빈 결과가 아니라 즉시 실패다 — 오타 하나가 "그 패밀리엔 무기가 없다"로 둔갑하면
        패밀리 감사가 통째로 거짓이 된다.
        """
        if isinstance(family, StrategyFamily):
            resolved = family
        else:
            try:
                resolved = StrategyFamily(str(family).strip())
            except ValueError:
                raise KeyError(
                    f"unknown strategy family: {str(family).strip()!r}"
                ) from None
        # ``spec.family`` 는 타입이다(S09 §2-5) — 도메인 밖 값은 승격되지 않으므로 멤버
        # 동일성 비교가 곧 도메인 검사다.
        return tuple(spec for spec in self.specs if spec.family is resolved)

    def require(self, strategy_id: str) -> StrategySpec:
        try:
            return self._by_strategy[strategy_id]
        except KeyError:
            raise KeyError(f"unknown strategy_id: {strategy_id}") from None

    def owner_for_blueprint(self, blueprint_id: str) -> str:
        try:
            return self._by_blueprint[blueprint_id]
        except KeyError:
            raise KeyError(f"unknown blueprint_id: {blueprint_id}") from None


__all__ = ["StrategyRegistry"]
