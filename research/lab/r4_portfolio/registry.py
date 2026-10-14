"""Pre-registered allocation rules (과적합 방지 동결 명세).

규칙: 과거 수익률을 보고 규칙을 추가·변경하지 않는다. 파라미터 변경 시 새 ID로
등록하고 이전 규칙의 결과는 유지한다. B0만 ACTIVE, B1/B2는 REGISTERED(미평가).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AllocationRule:
    rule_id: str
    status: str  # ACTIVE | REGISTERED
    hypothesis: str
    max_open_positions: int
    asset_conflict: str  # "skip_opposite" (동일 자산 반대방향 skip)
    per_asset_cap: int | None  # None = cap 없음(B0), 1 = 자산당 1개(B1)
    correlation_guard: str  # "none" | "rho0.7_train_skip_overlap"
    train_only: str
    version: str = "r4-reg-v1"


REGISTRY: tuple[AllocationRule, ...] = (
    AllocationRule(
        rule_id="B0",
        status="ACTIVE",
        hypothesis="공유 현금에서 동시 오픈 수 상한과 자산 충돌 skip만으로 "
                   "합산 EV의 허상을 제거한다. 상관·꼬리는 측정만 하고 배분에 반영하지 않는다.",
        max_open_positions=6,
        asset_conflict="skip_opposite",
        per_asset_cap=None,
        correlation_guard="none",
        train_only="n/a (수익률 무관 구조 규칙)",
    ),
    AllocationRule(
        rule_id="B1",
        status="REGISTERED",
        hypothesis="자산당 1개 cap이 자산 집중(HHI)을 낮추는지 B0와 paired 비교로 검증한다.",
        max_open_positions=6,
        asset_conflict="skip_opposite",
        per_asset_cap=1,
        correlation_guard="none",
        train_only="TRAIN에서만 임계 동결, TEST 1회 적용",
    ),
    AllocationRule(
        rule_id="B2",
        status="REGISTERED",
        hypothesis="TRAIN 일별 PnL rho>0.7 쌍의 겹침 구간을 TEST에서 skip하면 "
                   "꼬리 동시손실이 주는지 검증한다. 임계 0.7은 사전 고정, 사후 변경 금지.",
        max_open_positions=6,
        asset_conflict="skip_opposite",
        per_asset_cap=None,
        correlation_guard="rho0.7_train_skip_overlap",
        train_only="rho는 TRAIN에서만 추정, TEST에 1회 적용",
    ),
)


def get(rule_id: str) -> AllocationRule:
    for r in REGISTRY:
        if r.rule_id == rule_id:
            return r
    raise KeyError(rule_id)
