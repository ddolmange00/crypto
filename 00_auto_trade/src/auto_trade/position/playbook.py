"""ManagementPlaybook — 전략별 사전 선언 포지션관리 매뉴얼 (대표님 확정 2026-08-01).

> "포지션관리는 그냥 정해진 시나리오 안에서 돌아가게 — 따로 도는게 아니라 그 전략에 맞는
> 메뉴얼을 받아서. 너무 동적인거 조기청산 조기익절 이딴거 다 가져다 버리고." (Goal §0)

계약:
* 매뉴얼 = **선언**이다. 스텝은 전부 진입 시점에 확정되며, 시장을 다시 판정하는 동적 개입
  (조기청산·조기익절·상황 분류)은 존재하지 않는다. 실행기는 가격이 선언된 R 좌표에 닿았는지만 본다.
* 스텝 어휘 2개뿐: 도달 R에서 ①일부 청산(`PARTIAL_EXIT`) ②스톱 이동(`MOVE_STOP`, 이익 방향만 —
  no-retreat는 여기서도 불변식). 최종 TP/SL 좌표는 시나리오(도면) 소유 — 매뉴얼은 그 안에서의
  중간 규칙만 선언한다.
* 소유 = 프로덕션 08 계층. Replay Lab은 이 모듈을 **import만** 한다(관리자 이원화 금지 —
  R0-1 판정 D1'). 라이브 이식 시 같은 실행기가 08 동적 격자를 대체한다(백테스트 검증 후).

실행기(:func:`overlay_playbook`, R1-6)의 계약 — 매뉴얼이 **플랜을 오버레이**한다:

* 진입점은 하나다. 08 순수 틱(:func:`~auto_trade.position.service.run_manage_tick`)이 플랜을
  확정한 직후, 그 플랜을 받아 새 플랜을 돌려준다. 판정 격자·리스크·집행 경로는 그대로다 —
  이 함수가 만드는 것은 **기존 지시 조립기가 만드는 것과 같은 타입의 지시**뿐이다
  (``build_reduce_directive`` / ``build_tighten_directive``를 그대로 부른다 = 조립기 이원화 0).
* **안전 단조성**: 08이 이미 무언가를 elect한 틱(지시·ADD·rung 회수)에는 오버레이하지 않는다.
  선언 스텝은 08이 아무것도 하지 않은 틱에만 액션을 *추가*할 수 있고, 08의 액션을 약화·대체·
  중복 실행할 수 없다. kill 청산 요구 틱도 손대지 않는다(P0 경로 불가침).
* **no-retreat**: MOVE_STOP은 ``build_tighten_directive``(→ ``stops.apply_stop_update``)를 통과
  하므로 후퇴 스톱은 구조적으로 통과할 수 없다. 매뉴얼 자체의 단조 불변식(생성 시점)과 합쳐
  두 겹이다.
* **발화 1회**: 스텝은 상태를 durable하게 들고 다니지 않는다 — PARTIAL_EXIT는 "원 수량 대비
  누적 목표"로, MOVE_STOP은 "현재 스톱이 이미 그 좌표 너머인가"로 **포지션 사실에서 재도출**
  한다. 재기동·크래시 후에도 같은 답이 나오는 형태(별도 원장 없음)이며, 누적 목표가 절대량이라
  같은 스텝이 두 번 체결될 수 없다.
* 좌표계는 08의 R 하나뿐이다: 트리거는 호출자가 이미 계산한 ``max_favorable_r``(첨두 도달),
  R 단위 가격거리는 ``favorable_r``의 역산(같은 mark·entry로 만든 같은 수) — 이 모듈은
  리스크 분모를 **다시 정의하지 않는다**.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, fields as dataclass_fields, replace
from datetime import datetime
from enum import Enum
from typing import Optional, Tuple

from auto_trade.position.intent import (
    DUST_RESIDUAL_FRACTION,
    build_reduce_directive,
    build_tighten_directive,
)
from auto_trade.position.models import (
    DownstreamRoute,
    ManageAction,
    ManageDecision,
    Priority,
    ProposedGeometry,
    proposed_geometry_digest,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.service import ManageJournalEntry, ManageTickPlan
from auto_trade.strategies.models import Side


class PlaybookAction(str, Enum):
    PARTIAL_EXIT = "partial_exit"
    MOVE_STOP = "move_stop"


@dataclass(frozen=True)
class PlaybookStep:
    """도달 R 좌표에서의 선언 액션 하나.

    ``trigger_r``: 진입 대비 이익 R(양수)이 이 값에 닿으면 발동. ``fraction``은 PARTIAL_EXIT
    전용(원 수량 대비 비율). ``stop_to_r``은 MOVE_STOP 전용 — 스톱을 "진입 대비 이 R 좌표"로
    이동(0.0 = 본절). 두 액션의 무관 필드는 0으로 고정한다(모호한 겸용 금지).
    """

    trigger_r: float
    action: PlaybookAction
    fraction: float = 0.0
    stop_to_r: float = 0.0

    def __post_init__(self) -> None:
        for name in ("trigger_r", "fraction", "stop_to_r"):
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                raise ValueError(f"{name} must be a finite number")
        if self.trigger_r <= 0:
            raise ValueError("trigger_r must be positive (선언은 이익 좌표에서만)")
        if self.action is PlaybookAction.PARTIAL_EXIT:
            if not 0 < self.fraction < 1:
                raise ValueError("partial_exit fraction must be in (0, 1)")
            if self.stop_to_r != 0.0:
                raise ValueError("partial_exit step must not carry stop_to_r")
        else:  # MOVE_STOP
            if self.fraction != 0.0:
                raise ValueError("move_stop step must not carry fraction")
            if self.stop_to_r >= self.trigger_r:
                raise ValueError("stop_to_r must sit below its trigger (스톱이 트리거를 넘을 수 없음)")


@dataclass(frozen=True)
class ManagementPlaybook:
    """전략 1개에 딸린 사전 선언 관리 매뉴얼 — StrategyBundle의 3번째 요소.

    불변식(생성 시점 강제 — 실행기는 검증하지 않는다):
    * 스텝은 trigger_r 순 오름차순·중복 없음(같은 좌표에 두 선언 금지 — 모호성 제거).
    * PARTIAL_EXIT fraction 합 < 1 (전량은 시나리오의 최종 TP/SL 소유).
    * MOVE_STOP의 stop_to_r 단조 증가(no-retreat — 뒤 스텝이 스톱을 후퇴시킬 수 없음).
    """

    playbook_id: str
    steps: Tuple[PlaybookStep, ...] = ()

    def __post_init__(self) -> None:
        if not self.playbook_id.strip():
            raise ValueError("playbook_id must be non-empty")
        steps = tuple(self.steps)
        triggers = [s.trigger_r for s in steps]
        if triggers != sorted(triggers):
            raise ValueError("steps must be ascending by trigger_r")
        if len(set(triggers)) != len(triggers):
            raise ValueError("duplicate trigger_r (같은 좌표에 두 선언 금지)")
        total_fraction = sum(s.fraction for s in steps if s.action is PlaybookAction.PARTIAL_EXIT)
        if total_fraction >= 1:
            raise ValueError("partial_exit fractions must sum below 1 (잔량은 시나리오 종결 소유)")
        last_stop = -math.inf
        for step in steps:
            if step.action is PlaybookAction.MOVE_STOP:
                if step.stop_to_r <= last_stop:
                    raise ValueError("move_stop must be monotonic (no-retreat)")
                last_stop = step.stop_to_r
        object.__setattr__(self, "steps", steps)

    @property
    def digest(self) -> str:
        payload = json.dumps(
            {
                "playbook_id": self.playbook_id,
                "steps": [
                    {
                        "trigger_r": s.trigger_r,
                        "action": s.action.value,
                        "fraction": s.fraction,
                        "stop_to_r": s.stop_to_r,
                    }
                    for s in self.steps
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    @classmethod
    def hold_to_scenario(cls) -> "ManagementPlaybook":
        """스텝 0개 = 시나리오의 SL/TP가 전부인 가장 단순한 매뉴얼(기본값)."""
        return cls(playbook_id="hold_to_scenario_v1")


# ── 실행기 (선언 스텝 → 08 틱 플랜 오버레이) ────────────────────────────────────────
#: 매뉴얼이 만든 결정의 provenance. 격자(``models.MANAGE_POLICY_VERSION`` — 버전이 오르는 문자열이라
#: 여기 사본을 두지 않는다)와 **다른 생산자**임을 저널·원장에
#: 남기고, 아래 :func:`is_playbook_decision` 의 판별 근거가 된다(문자열 비교가 아니라 이 상수 하나).
PLAYBOOK_POLICY_VERSION = "manage:playbook:v1"

#: 저널 사유 어휘(모든 결과가 한 줄을 남긴다 — 조용한 무발화 금지).
REASON_PLAYBOOK_PARTIAL = "playbook_partial_exit"
REASON_PLAYBOOK_MOVE_STOP = "playbook_move_stop"
REASON_PLAYBOOK_UNMEASURABLE_R = "playbook_r_unmeasurable"
REASON_PLAYBOOK_PARTIAL_UNASSEMBLABLE = "playbook_partial_unassemblable"
REASON_PLAYBOOK_STOP_UNASSEMBLABLE = "playbook_move_stop_unassemblable"
#: ADD 체결 후 매뉴얼 partial 유예(선언 분수의 기준 수량이 흐려짐 — 선언-보수이지 리스크-보수가
#: 아니다: 노출은 더 남는다). 침묵 금지 계약(2렌즈 S3-D)의 저널 어휘.
REASON_PLAYBOOK_ADD_SUSPENDED = "playbook_partial_suspended_after_add"
#: combined 틱에서 MOVE_STOP 이 partial 의 residual_stop 으로 접목(graft)되어 실렸다는 자체 기록.
REASON_PLAYBOOK_STOP_GRAFTED = "playbook_move_stop_grafted"

# 수량 비교 허용오차(원 수량 대비). 체결은 거래소 step-size로 반올림되므로 "이미 목표까지 줄었다"는
# 정확히 같은 부동소수를 뜻할 수 없다 — 이 폭 안이면 그 스텝은 이미 집행된 것으로 본다.
_QUANTITY_TOLERANCE_FRACTION = 1e-9

#: 오버레이가 얹혀도 되는 격자 elect — 유휴(HOLD)와, 조립이 좌초한 TIGHTEN_STOP 뿐
#: (directive 가 실린 TIGHTEN 은 상위 조건이 먼저 잡는다). 그 외 elect(보호부채·청산·ADD)는
#: 격자의 미완 액션이 살아 있는 틱이라 오버레이 금지 — 가드 주석(overlay_playbook) 참조.
_OVERLAYABLE_LATTICE_ACTIONS = frozenset(
    {ManageAction.HOLD, ManageAction.TIGHTEN_STOP}
)


@dataclass(frozen=True)
class PlaybookDecision(ManageDecision):
    """매뉴얼이 만든 결정 — **타입이 곧 provenance** (필드 추가 없음).

    ``policy_version`` 문자열만으로 판별하면 미래의 ``replace(decision, policy_version=…)``
    한 줄이나 저널 재수화 경로가 Zeno 에피소드 상한 우회를 조용히 열 수 있다(2렌즈 S3-G,
    latent_coupling). 이 서브클래스는 생산자가 :func:`_playbook_decision` 하나뿐이므로
    isinstance 판별이 구조적으로 위조 불가다. 직렬화는 필드 기반이라 저널·원장 스키마는 불변.
    """


def is_playbook_decision(decision: ManageDecision) -> bool:
    """이 결정을 선언 매뉴얼이 만들었는가 (격자가 아니라).

    판별 = **타입**(:class:`PlaybookDecision`) — 자유 문자열 비교가 아니다. ``policy_version``
    상수는 저널·원장에 남기는 표기이고, 판별 근거는 생산자만 만들 수 있는 타입이다.

    소비자는 하나다: 08 실행 레인의 **partial 에피소드 상한**(Zeno 가드). 그 가드는 "같은 분수를
    현재 잔량에 매 틱 다시 곱하는" 격자형 partial 을 위한 것이라, 원 수량 대비 **절대 누적 목표**로
    한 번씩만 줄이는 매뉴얼 partial 에는 적용되면 안 된다(적용하면 2번째 선언 스텝이 조용히
    소멸한다). 매뉴얼 쪽 종결성은 매뉴얼 자신이 보증한다: 스텝 유한·오름차순·fraction 합 < 1 이라
    누적 목표가 원 수량을 넘을 수 없고, 발화 판정이 잔량에서 재도출되므로 같은 스텝이 두 번
    체결되지 않는다(``SIGNAL_DECAY`` 예외와 같은 성질, 같은 이유).
    """
    return isinstance(decision, PlaybookDecision)


def _finite(value: Optional[float]) -> Optional[float]:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _r_unit(frame: ManageFrame, favorable_r: Optional[float]) -> Optional[float]:
    """1R의 가격거리 — 호출자가 준 ``favorable_r``의 역산(같은 mark·entry, 같은 수).

    08의 R 단위는 ``favorable_r = sign·(mark − entry) / stop_distance``(진입 시점 단위 리스크,
    ``app/manage_execution._favorable_r``)이다. 여기서 분모를 다시 정의하면 좌표계가 둘이 되므로
    (§3-J), **같은 두 입력으로 그 식을 역으로 푼다**: ``stop_distance = sign·(mark − entry) /
    favorable_r``. 프레임의 mark·entry 는 호출자가 그 R 을 계산할 때 쓴 바로 그 값이라 결과는
    대수적으로 동일하다.

    ``favorable_r`` 이 0 근방(가격이 진입가)이면 상쇄로 의미를 잃으므로 ``None``(판정 불가)을
    돌려주고, 그 틱의 MOVE_STOP 은 발화하지 않는다 — 어차피 진입가 근처에서는 이익 방향 스톱이
    마크의 손실 쪽에 설 수 없다.
    """
    measured = _finite(favorable_r)
    if measured is None or measured <= 0.0:
        return None
    position = frame.position
    sign = 1.0 if position.side is Side.LONG else -1.0
    distance = sign * (frame.mark_price - position.entry_price) / measured
    if not math.isfinite(distance) or distance <= 0.0:
        return None
    return distance


def _stop_at_r(position: PositionSnapshot, r_unit: float, stop_to_r: float) -> float:
    """진입 대비 ``stop_to_r`` R 좌표의 가격(0.0 = 본절)."""
    sign = 1.0 if position.side is Side.LONG else -1.0
    return position.entry_price + sign * stop_to_r * r_unit


def _partial_already_applied(
    position: PositionSnapshot, cumulative_fraction: float
) -> bool:
    """원 수량 대비 누적 목표까지 이미 줄어 있는가(스텝 1회 발화의 무상태 판정).

    단위 정직성(§3-J): ``initial_quantity`` 는 진입 주문의 **요청** 수량이고 ``open_quantity`` 는
    체결 수량이다(``PositionSnapshot`` 이 그 비대칭을 이미 문서화한다). 부분체결로 열린 포지션은
    시작부터 목표 아래에 있어 그 스텝이 발화하지 않는다 — 방향은 보수적(덜 줄임)이고, 08 의 다른
    분수 소비자들과 같은 단위 규약이다.
    """
    initial = _finite(position.initial_quantity)
    if initial is None or initial <= 0.0:
        return True  # 원 수량을 모르면 분수를 걸 기준이 없다 = 발화하지 않는다
    target_open = initial * (1.0 - cumulative_fraction)
    return position.open_quantity <= target_open * (
        1.0 + _QUANTITY_TOLERANCE_FRACTION
    ) + initial * _QUANTITY_TOLERANCE_FRACTION


def _stop_already_at(position: PositionSnapshot, target_stop: float) -> bool:
    current = _finite(position.current_stop)
    if current is None:
        return False
    return current >= target_stop if position.side is Side.LONG else current <= target_stop


def _due_partial(
    playbook: ManagementPlaybook, position: PositionSnapshot, reached_r: float
) -> Optional[Tuple[PlaybookStep, float]]:
    """도달한 PARTIAL_EXIT 스텝 중 **가장 높은 좌표**의 것과 그 누적 분수.

    누적으로 보는 이유: 한 틱 사이에 여러 좌표를 지나갔으면(갭·저해상도 스텝) 그 스텝들의 목표는
    모두 유효하다. 목표가 절대량(원 수량 대비 누적)이라 한 번의 축소로 정확히 그 지점에 닿는다 —
    스텝마다 따로 체결해 잔량에 분수를 거듭 곱하는 형태가 아니다.
    """
    cumulative = 0.0
    found: Optional[Tuple[PlaybookStep, float]] = None
    for step in playbook.steps:
        if step.action is not PlaybookAction.PARTIAL_EXIT:
            continue
        cumulative += step.fraction
        if step.trigger_r <= reached_r:
            found = (step, cumulative)
    if found is None or _partial_already_applied(position, found[1]):
        return None
    return found


def _due_move_stop(
    playbook: ManagementPlaybook,
    position: PositionSnapshot,
    reached_r: float,
    r_unit: Optional[float],
) -> Optional[Tuple[PlaybookStep, float]]:
    """도달한 MOVE_STOP 스텝 중 가장 높은 좌표의 것과 그 목표 가격(매뉴얼 단조 = 가장 강한 스톱)."""
    if r_unit is None:
        return None
    for step in reversed(playbook.steps):
        if step.action is not PlaybookAction.MOVE_STOP or step.trigger_r > reached_r:
            continue
        target = _stop_at_r(position, r_unit, step.stop_to_r)
        if not math.isfinite(target) or target <= 0.0:
            return None
        if _stop_already_at(position, target):
            return None
        return step, target
    return None


def _loss_side_of_mark(frame: ManageFrame, stop_price: float) -> bool:
    """스톱이 마크의 손실 쪽에 서는가 — 지시 조립기(F5)가 raise 하기 전에 여기서 판정한다.

    되돌림 중이라 선언 좌표가 이미 마크를 지나쳤을 수 있다(스텝은 첨두 R 로 발화하므로). 그 경우는
    결함이 아니라 "이 틱에는 못 건다"이므로, 예외가 아니라 저널에 남는 기권이 되어야 한다.
    """
    if frame.position.side is Side.LONG:
        return stop_price < frame.mark_price
    return stop_price > frame.mark_price


def _journal(
    plan: ManageTickPlan,
    decision: ManageDecision,
    action: ManageAction,
    route: DownstreamRoute,
    reason: str,
) -> ManageJournalEntry:
    return ManageJournalEntry(
        position_id=plan.position_id,
        decision_id=decision.decision_id,
        situation=decision.situation.value,
        action=action.value,
        route=route.value,
        reason=reason,
    )


def _playbook_decision(
    plan: ManageTickPlan,
    *,
    playbook: ManagementPlaybook,
    step: PlaybookStep,
    action: ManageAction,
    geometry: ProposedGeometry,
) -> ManageDecision:
    """격자의 결정 위에 매뉴얼의 액션·기하를 얹은 결정.

    ``situation`` 은 격자가 이 틱을 무엇으로 읽었는지를 **그대로 보존**한다(새 어휘를 만들지도,
    없는 좌표 도달을 지어내지도 않는다 — 저널은 "격자는 X 라 봤고 매뉴얼이 이 좌표에서 이 액션을
    선언했다"를 그대로 말한다). ``policy_version`` 이 생산자를 바꿔 적고, ``idempotency_key`` 는
    매뉴얼 digest 와 스텝 좌표까지 접어 격자 키와 절대 겹치지 않는다(정확히-한-번 경계 보존).
    """
    route = DownstreamRoute.RISK_REDUCE
    identity = "|".join(
        (
            plan.decision.decision_id,
            action.value,
            route.value,
            proposed_geometry_digest(geometry),
            f"playbook:{playbook.digest}",
            f"step:{step.trigger_r!r}:{step.action.value}",
        )
    )
    # replace() 는 원 타입(ManageDecision)을 유지하므로, provenance 타입으로 재구성한다
    # (:class:`PlaybookDecision` — is_playbook_decision 의 판별 근거).
    values = {
        item.name: getattr(plan.decision, item.name)
        for item in dataclass_fields(ManageDecision)
    }
    values.update(
        action=action,
        priority=Priority.P3_PROFIT_PROTECT,
        required_downstream_route=route,
        proposed_geometry=geometry,
        idempotency_key=f"mng-{hashlib.sha256(identity.encode()).hexdigest()[:24]}",
        policy_version=PLAYBOOK_POLICY_VERSION,
    )
    return PlaybookDecision(**values)


def overlay_playbook(
    plan: ManageTickPlan,
    frame: ManageFrame,
    playbook: ManagementPlaybook,
    *,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    now: datetime,
    directive_ttl_sec: float,
) -> ManageTickPlan:
    """선언 매뉴얼의 도달 스텝을 이 틱의 플랜에 오버레이한다(모듈 docstring = 계약).

    돌려주는 것은 항상 유효한 :class:`~auto_trade.position.service.ManageTickPlan` 이다: 발화하면
    액션·지시·저널이 얹힌 새 플랜, 아니면 사유가 한 줄 붙은(또는 스텝이 없어 손대지 않은) 원 플랜.

    PARTIAL 과 MOVE_STOP 이 같은 틱에 함께 도달하면 **둘 다** 집행된다 — 축소를 먼저 하고, 이동
    스톱은 잔량 재무장의 ``residual_stop_price`` 로 실린다(프로덕션 TP1∩BE 경로 그대로, 앱이 기록된
    스톱과 비교해 더 보호적인 쪽을 건다). 지시는 하나뿐인데 두 선언을 버리지 않기 위한 것이고,
    새 경로가 아니라 이미 있는 경로다.
    """
    if not playbook.steps:
        return plan
    if (
        plan.directive is not None
        or plan.add_intent is not None
        or plan.cancel_resting is not None
        or frame.kill_exit_required
        # 조립 산출물이 비어도 격자가 **보호부채·청산·ADD 급**을 elect 한 틱이면 물러난다 —
        # REARM_PROTECTION(no_stop_source, 42h P0 에스컬레이션 계약)·PROTECT_OR_EXIT(stale)·
        # add-lane 유예(ADD_PARTIAL)·청산류 좌초는 격자의 미완 액션이 살아 있는 틱이라, 매뉴얼이
        # 덮으면 그 계약·사유가 원장에서 사라진다(2렌즈 S2-A ①③, 2026-08-02). 단 TIGHTEN_STOP
        # 좌초(no_stop_candidate — BREAKEVEN_EARNED 등 지속 상황에서 흔함)는 이 틱에 실행되는
        # 것이 없고 매뉴얼 발화가 안전 방향이므로 허용한다 — 전면 차단은 매뉴얼을 사실상 영구
        # 침묵시킨다(가드 확장 실측: 통합 테스트 3건이 정확히 이 틱 위에 서 있었다). 발화 시
        # 격자의 abstain 증거는 아래 dispatch 꼬리에서 저널에 병기한다(대체 금지).
        or plan.decision.action not in _OVERLAYABLE_LATTICE_ACTIONS
    ):
        return plan
    reached = _finite(max_favorable_r)
    if reached is None or reached <= 0.0:
        return plan  # 이익 좌표에 닿은 적이 없다 = 어떤 선언도 아직 유효하지 않다

    position = frame.position
    r_unit = _r_unit(frame, favorable_r)
    partial = (
        None
        if position.has_filled_add
        else _due_partial(playbook, position, reached)
    )
    move_stop = _due_move_stop(playbook, position, reached, r_unit)
    if (
        partial is None
        and position.has_filled_add
        and _due_partial(playbook, position, reached) is not None
    ):
        # due 스텝이 ADD 체결로 유예됐다 — 침묵 금지(S3-D). 이 유예는 선언-보수(잘못 정의된
        # 분수를 과집행하지 않음)이지 리스크-보수가 아니다(노출은 더 남는다) — 라벨이 그 방향을
        # 정직하게 말한다. move_stop 이 함께 있으면 아래에서 계속 진행하고, 이 저널만 남는다.
        plan = _with_journal(
            plan,
            _journal(
                plan,
                plan.decision,
                ManageAction.HOLD,
                DownstreamRoute.NONE,
                REASON_PLAYBOOK_ADD_SUSPENDED,
            ),
        )
    if partial is None and move_stop is None:
        if r_unit is None and any(
            step.action is PlaybookAction.MOVE_STOP and step.trigger_r <= reached
            for step in playbook.steps
        ):
            # 좌표는 닿았는데 R 단위를 잴 수 없다 = 판정 불가. 침묵하지 않고 남긴다.
            return _with_journal(
                plan,
                _journal(
                    plan,
                    plan.decision,
                    ManageAction.HOLD,
                    DownstreamRoute.NONE,
                    REASON_PLAYBOOK_UNMEASURABLE_R,
                ),
            )
        return plan

    if partial is not None:
        fired = _overlay_partial(
            plan,
            frame,
            playbook,
            partial=partial,
            move_stop=move_stop,
            now=now,
            directive_ttl_sec=directive_ttl_sec,
        )
    else:
        fired = _overlay_move_stop(
            plan,
            frame,
            playbook,
            move_stop=move_stop,
            now=now,
            directive_ttl_sec=directive_ttl_sec,
        )
    if fired.decision is not plan.decision and plan.decision.action is not ManageAction.HOLD:
        # 격자가 TIGHTEN_STOP 을 elect 했으나 조립이 좌초한 틱(가드가 유일하게 통과시키는
        # 비-HOLD) 위에 매뉴얼이 발화했다 — 격자의 abstain 사유는 09 의 "왜 스톱이 안
        # 움직였나" 증거이므로 **대체하지 않고 병기**한다(2렌즈 S2-A ②: reason 소실 방지).
        lattice_evidence = _journal(
            plan,
            plan.decision,
            plan.decision.action,
            DownstreamRoute.NONE,
            f"lattice_abstained:{plan.reason}",
        )
        fired = replace(
            fired, journal_entries=(lattice_evidence, *fired.journal_entries)
        )
    return fired


def _with_journal(plan: ManageTickPlan, entry: ManageJournalEntry) -> ManageTickPlan:
    return replace(plan, journal_entries=(*plan.journal_entries, entry))


def _overlay_partial(
    plan: ManageTickPlan,
    frame: ManageFrame,
    playbook: ManagementPlaybook,
    *,
    partial: Tuple[PlaybookStep, float],
    move_stop: Optional[Tuple[PlaybookStep, float]],
    now: datetime,
    directive_ttl_sec: float,
) -> ManageTickPlan:
    step, cumulative = partial
    position = frame.position
    initial = _finite(position.initial_quantity)
    open_quantity = position.open_quantity
    if initial is None or open_quantity <= 0.0:
        return _with_journal(
            plan,
            _journal(
                plan,
                plan.decision,
                ManageAction.HOLD,
                DownstreamRoute.NONE,
                REASON_PLAYBOOK_PARTIAL_UNASSEMBLABLE,
            ),
        )
    # 절대 목표: 원 수량 대비 (1 − 누적분수)만 남긴다. 조립기는 "현재 잔량의 분수"를 받으므로
    # 그 좌표계로 옮겨 넘긴다(줄일 양 자체는 두 표현이 같은 수).
    target_open = initial * (1.0 - cumulative)
    exit_fraction = (open_quantity - target_open) / open_quantity
    residual_fraction = 1.0 - exit_fraction
    if not (
        math.isfinite(exit_fraction)
        and 0.0 < exit_fraction < 1.0
        and residual_fraction >= DUST_RESIDUAL_FRACTION
    ):
        # 남는 것이 dust 면 그것은 전량 청산이고, 전량 청산은 매뉴얼이 아니라 시나리오 종결의 몫이다.
        return _with_journal(
            plan,
            _journal(
                plan,
                plan.decision,
                ManageAction.HOLD,
                DownstreamRoute.NONE,
                REASON_PLAYBOOK_PARTIAL_UNASSEMBLABLE,
            ),
        )
    graft_stop = (
        move_stop[1]
        if move_stop is not None and _loss_side_of_mark(frame, move_stop[1])
        else None
    )
    geometry = ProposedGeometry(exit_fraction=exit_fraction, stop_price=graft_stop)
    decision = _playbook_decision(
        plan,
        playbook=playbook,
        step=step,
        action=ManageAction.PARTIAL_EXIT,
        geometry=geometry,
    )
    directive = build_reduce_directive(
        decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
    )
    # combined 틱의 MOVE_STOP 은 두 결말 다 자체 저널을 남긴다(침묵 금지, S3-D): 접목 성공 =
    # STOP_GRAFTED(standalone 경로와 달리 residual_stop 으로 실린다는 사실 자체가 기록 대상),
    # 접목 불가(되돌림으로 좌표가 마크의 이익 쪽) = standalone 경로와 같은 UNASSEMBLABLE.
    graft_journal = ()
    if move_stop is not None:
        graft_journal = (
            _journal(
                plan,
                decision,
                ManageAction.TIGHTEN_STOP,
                DownstreamRoute.RISK_REDUCE if graft_stop is not None else DownstreamRoute.NONE,
                REASON_PLAYBOOK_STOP_GRAFTED
                if graft_stop is not None
                else REASON_PLAYBOOK_STOP_UNASSEMBLABLE,
            ),
        )
    return replace(
        plan,
        decision=decision,
        # The playbook has replaced the lattice's suppressed HOLD with a declared action.
        # ``suppressed_action`` describes only the original action behind a FINAL HOLD; carrying
        # it across this overlay would misattribute the durable row and violate ManageTickPlan.
        suppressed_action=None,
        directive=directive,
        reason=REASON_PLAYBOOK_PARTIAL,
        journal_entries=(
            *plan.journal_entries,
            _journal(
                plan,
                decision,
                ManageAction.PARTIAL_EXIT,
                DownstreamRoute.RISK_REDUCE,
                REASON_PLAYBOOK_PARTIAL,
            ),
            *graft_journal,
        ),
    )


def _overlay_move_stop(
    plan: ManageTickPlan,
    frame: ManageFrame,
    playbook: ManagementPlaybook,
    *,
    move_stop: Tuple[PlaybookStep, float],
    now: datetime,
    directive_ttl_sec: float,
) -> ManageTickPlan:
    step, target_stop = move_stop
    if not _loss_side_of_mark(frame, target_stop):
        # 되돌림으로 선언 좌표가 마크를 지나쳤다 — 이 틱엔 못 건다(다음 틱에 다시 본다).
        return _with_journal(
            plan,
            _journal(
                plan,
                plan.decision,
                ManageAction.HOLD,
                DownstreamRoute.NONE,
                REASON_PLAYBOOK_STOP_UNASSEMBLABLE,
            ),
        )
    decision = _playbook_decision(
        plan,
        playbook=playbook,
        step=step,
        action=ManageAction.TIGHTEN_STOP,
        geometry=ProposedGeometry(stop_price=target_stop),
    )
    outcome = build_tighten_directive(
        decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
    )
    if outcome.directive is None:
        # CAS 거절(후퇴 스톱·stale 버전) = no-retreat 불변식이 일한 것. 사유를 그대로 싣는다.
        return _with_journal(
            plan,
            _journal(
                plan,
                decision,
                ManageAction.HOLD,
                DownstreamRoute.NONE,
                f"{REASON_PLAYBOOK_STOP_UNASSEMBLABLE}:{outcome.reason}",
            ),
        )
    return replace(
        plan,
        decision=decision,
        # A successful declared stop is the final action, not the earlier lattice suppression.
        suppressed_action=None,
        directive=outcome.directive,
        reason=REASON_PLAYBOOK_MOVE_STOP,
        journal_entries=(
            *plan.journal_entries,
            _journal(
                plan,
                decision,
                ManageAction.TIGHTEN_STOP,
                DownstreamRoute.RISK_REDUCE,
                REASON_PLAYBOOK_MOVE_STOP,
            ),
        ),
    )


__all__ = [
    "PLAYBOOK_POLICY_VERSION",
    "REASON_PLAYBOOK_ADD_SUSPENDED",
    "REASON_PLAYBOOK_MOVE_STOP",
    "REASON_PLAYBOOK_PARTIAL",
    "REASON_PLAYBOOK_STOP_GRAFTED",
    "ManagementPlaybook",
    "PlaybookAction",
    "PlaybookDecision",
    "PlaybookStep",
    "is_playbook_decision",
    "overlay_playbook",
]
