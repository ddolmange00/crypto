"""A-E1 — 시나리오 도면 메타 → 관리층 상속 (재발명 금지).

원칙 (PIPELINE_SKELETON Phase E):
  · enter/SL/TP/leg/확증 도면 권위 = 시나리오 공장 (ZoneScenario / queue rec)
  · manage = 상속·no-retreat·trail 만 — 진입 SL 을 관리가 재계산·재발명 금지
  · manage_tp/trail_profile = 이름 힌트(해석 확장 가능, 신규 주문경로 0)

본 모듈 = 순수 추출·적용. broker/executor 가 운반, position_monitor/exit_route_prior 가 소비.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping, Optional


@dataclass(frozen=True)
class ScenarioManageInherit:
    """관리층이 소비하는 시나리오 도면 스냅샷 (발주 좌표 + 힌트)."""

    structural_exit_target: Optional[float] = None   # ZoneScenario.tp
    structural_invalidation: Optional[float] = None  # ZoneScenario.structural_sl
    exit_target_density: int = 0
    scenario_basis: str = ""
    scenario_type: str = ""
    exit_archetype: str = ""
    observe_family: str = ""
    leg_policy: str = ""
    entry_mode: str = ""
    manage_tp_profile: str = ""
    manage_trail_profile: str = ""
    confirm_mode: str = ""

    def as_order_fields(self) -> dict:
        """OrderRequest / Position 생성자 kwargs (기존 필드 + A-E1 확장)."""
        return {
            "structural_exit_target": self.structural_exit_target,
            "structural_invalidation": self.structural_invalidation,
            "exit_target_density": int(self.exit_target_density or 0),
            "scenario_basis": str(self.scenario_basis or ""),
            "scenario_type": str(self.scenario_type or ""),
            "exit_archetype": str(self.exit_archetype or ""),
            "observe_family": str(self.observe_family or ""),
            "leg_policy": str(self.leg_policy or ""),
            "entry_mode": str(self.entry_mode or ""),
            "manage_tp_profile": str(self.manage_tp_profile or ""),
            "manage_trail_profile": str(self.manage_trail_profile or ""),
            "confirm_mode": str(self.confirm_mode or ""),
        }

    def as_dict(self) -> dict:
        return asdict(self)

    def is_empty(self) -> bool:
        return (
            self.structural_invalidation is None
            and self.structural_exit_target is None
            and not self.scenario_type
            and not self.scenario_basis
            and not self.leg_policy
            and not self.manage_tp_profile
            and not self.manage_trail_profile
        )


def _f(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        x = float(v)
        return x if x == x and x > 0 else None  # NaN/≤0 거절
    except (TypeError, ValueError):
        return None


def _s(v: Any) -> str:
    return str(v or "").strip()


def inherit_from_queue_rec(rec: Mapping[str, Any]) -> ScenarioManageInherit:
    """시나리오 큐 레코드(dict) → 상속 스냅샷. fire 경로 SSOT."""
    eng = _s(rec.get("engine"))
    st = _s(rec.get("scenario_type"))
    arch = _s(rec.get("exit_archetype"))
    if not arch and st is not None:
        try:
            from trade.strategy.scenario.types import archetype_for_scenario_type
            arch = archetype_for_scenario_type(st)
        except Exception:  # noqa: BLE001
            arch = ""
    return ScenarioManageInherit(
        structural_exit_target=_f(rec.get("tp")),
        structural_invalidation=_f(rec.get("structural_sl")),
        exit_target_density=int(rec.get("density") or 0),
        scenario_basis=f"zone_scenario:{eng}" if eng else "zone_scenario",
        scenario_type=st,
        exit_archetype=arch or "",
        observe_family=_s(rec.get("observe_family")),
        leg_policy=_s(rec.get("leg_policy")),
        entry_mode=_s(rec.get("entry_mode")),
        manage_tp_profile=_s(rec.get("manage_tp_profile")),
        manage_trail_profile=_s(rec.get("manage_trail_profile")),
        confirm_mode=_s(rec.get("confirm_mode")),
    )


def inherit_from_zone_scenario(scn: Any) -> ScenarioManageInherit:
    """ZoneScenario 객체 → 상속 (executor observe rebuild / ownlevel 경로)."""
    eng = _s(getattr(scn, "engine", None))
    st = _s(getattr(scn, "scenario_type", None))
    arch = _s(getattr(scn, "exit_archetype", None))
    if not arch:
        try:
            from trade.strategy.scenario.types import archetype_for_scenario_type
            arch = archetype_for_scenario_type(st)
        except Exception:  # noqa: BLE001
            arch = ""
    return ScenarioManageInherit(
        structural_exit_target=_f(getattr(scn, "tp", None)),
        structural_invalidation=_f(getattr(scn, "structural_sl", None)),
        exit_target_density=int(getattr(scn, "density", 0) or 0),
        scenario_basis=f"zone_scenario:{eng}" if eng else "zone_scenario",
        scenario_type=st,
        exit_archetype=arch or "",
        observe_family=_s(getattr(scn, "observe_family", None)),
        leg_policy=_s(getattr(scn, "leg_policy", None)),
        entry_mode=_s(getattr(scn, "entry_mode", None)),
        manage_tp_profile=_s(getattr(scn, "manage_tp_profile", None)),
        manage_trail_profile=_s(getattr(scn, "manage_trail_profile", None)),
        confirm_mode=_s(getattr(scn, "confirm_mode", None)),
    )


def inherit_from_signal(signal: Any) -> ScenarioManageInherit:
    """TradeSignal 에 실린 상속 필드 재조립 (executor 운반)."""
    return ScenarioManageInherit(
        structural_exit_target=_f(getattr(signal, "structural_exit_target", None)),
        structural_invalidation=_f(getattr(signal, "structural_invalidation", None)),
        exit_target_density=int(getattr(signal, "exit_target_density", 0) or 0),
        scenario_basis=_s(getattr(signal, "scenario_basis", None)),
        scenario_type=_s(getattr(signal, "scenario_type", None)),
        exit_archetype=_s(getattr(signal, "exit_archetype", None)),
        observe_family=_s(getattr(signal, "observe_family", None)),
        leg_policy=_s(getattr(signal, "leg_policy", None)),
        entry_mode=_s(getattr(signal, "entry_mode", None)),
        manage_tp_profile=_s(getattr(signal, "manage_tp_profile", None)),
        manage_trail_profile=_s(getattr(signal, "manage_trail_profile", None)),
        confirm_mode=_s(getattr(signal, "confirm_mode", None)),
    )


def resolve_exit_archetype(position: Any) -> str:
    """관리 출구 archetype SSOT: Position.exit_archetype 우선 · 없으면 scenario_type 유도."""
    stamped = _s(getattr(position, "exit_archetype", None))
    if stamped:
        return stamped
    try:
        from trade.strategy.scenario.types import archetype_for_scenario_type
        return archetype_for_scenario_type(getattr(position, "scenario_type", None))
    except Exception:  # noqa: BLE001
        return "mr_bounce"


def kwargs_from_request(request: Any) -> dict:
    """OrderRequest → Position 생성 kwargs (broker 첫 진입 복사 SSOT)."""
    return {
        "structural_exit_target": getattr(request, "structural_exit_target", None),
        "structural_invalidation": getattr(request, "structural_invalidation", None),
        "exit_target_density": int(getattr(request, "exit_target_density", 0) or 0),
        "scenario_basis": str(getattr(request, "scenario_basis", "") or ""),
        "scenario_type": str(getattr(request, "scenario_type", "") or ""),
        "exit_archetype": str(getattr(request, "exit_archetype", "") or ""),
        "observe_family": str(getattr(request, "observe_family", "") or ""),
        "leg_policy": str(getattr(request, "leg_policy", "") or ""),
        "entry_mode": str(getattr(request, "entry_mode", "") or ""),
        "manage_tp_profile": str(getattr(request, "manage_tp_profile", "") or ""),
        "manage_trail_profile": str(getattr(request, "manage_trail_profile", "") or ""),
        "confirm_mode": str(getattr(request, "confirm_mode", "") or ""),
    }


def kwargs_from_persist_dict(d: Mapping[str, Any]) -> dict:
    """디스크 JSON → Position kwargs (하위호환: 키 없음=default)."""
    return {
        "structural_exit_target": d.get("structural_exit_target"),
        "structural_invalidation": d.get("structural_invalidation"),
        "exit_target_density": int(d.get("exit_target_density", 0) or 0),
        "scenario_basis": str(d.get("scenario_basis", "") or ""),
        "scenario_type": str(d.get("scenario_type", "") or ""),
        "exit_archetype": str(d.get("exit_archetype", "") or ""),
        "observe_family": str(d.get("observe_family", "") or ""),
        "leg_policy": str(d.get("leg_policy", "") or ""),
        "entry_mode": str(d.get("entry_mode", "") or ""),
        "manage_tp_profile": str(d.get("manage_tp_profile", "") or ""),
        "manage_trail_profile": str(d.get("manage_trail_profile", "") or ""),
        "confirm_mode": str(d.get("confirm_mode", "") or ""),
    }


def persist_fields_from_position(p: Any) -> dict:
    """Position → JSON 스냅샷 필드."""
    return {
        "structural_exit_target": getattr(p, "structural_exit_target", None),
        "structural_invalidation": getattr(p, "structural_invalidation", None),
        "exit_target_density": getattr(p, "exit_target_density", 0),
        "scenario_basis": getattr(p, "scenario_basis", "") or "",
        "scenario_type": getattr(p, "scenario_type", "") or "",
        "exit_archetype": getattr(p, "exit_archetype", "") or "",
        "observe_family": getattr(p, "observe_family", "") or "",
        "leg_policy": getattr(p, "leg_policy", "") or "",
        "entry_mode": getattr(p, "entry_mode", "") or "",
        "manage_tp_profile": getattr(p, "manage_tp_profile", "") or "",
        "manage_trail_profile": getattr(p, "manage_trail_profile", "") or "",
        "confirm_mode": getattr(p, "confirm_mode", "") or "",
    }


__all__ = [
    "ScenarioManageInherit",
    "inherit_from_queue_rec",
    "inherit_from_zone_scenario",
    "inherit_from_signal",
    "resolve_exit_archetype",
    "kwargs_from_request",
    "kwargs_from_persist_dict",
    "persist_fields_from_position",
]
