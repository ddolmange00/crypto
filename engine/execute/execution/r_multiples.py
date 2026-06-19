"""engine/execute/execution/r_multiples.py — IMP-297 dual-R 좌표계 (단일 출처).

학습 시스템 전체의 R 기준 좌표계. add-on(2차진입) 이후 두 R 이 갈리므로 명시적으로 분리한다.

- **strategy_r** = (mark − initial_entry) / |initial_entry − initial_sl|  (side-aware)
    "원래 셋업 아이디어가 얼마나 갔나 / 얼마나 버텼나." 진입 시점 좌표 고정(불변).
    → 학습(P8), counterfactual(P4), attribution, trade_logger/position_reconstructor.
- **execution_r** = (mark − avg_entry) / |avg_entry − initial_sl|  (side-aware)
    "현재 평균단가 기준 포지션이 얼마나 갔나." 실제 비용 기준.
    → BE 트리거, pyramiding add-on, TP 관리, orchestrator 마일스톤.

add-on 전엔 initial_entry == avg_entry 라 두 값 동일(분기 없음). **분모(1R)는 둘 다
initial_stop_loss 기준** — execution_r 도 avg_entry−initial_sl (additive: 기존 live 동작 동일,
주인님 2026-06-01 결정). 단 add-on 후 두 R 의 1R 크기가 달라지므로 평균/혼용 금지,
레코드에 r_basis 를 함께 남긴다(naked r_multiple 학습 유입 차단).

무효 입력(mark/entry<=0, initial_sl 없음, risk=0, side 불명)은 None.
순수 함수 — API 콜 없음. position 은 Position 또는 동형 duck-type(getattr) 모두 허용.
"""
from __future__ import annotations

from typing import Any, Optional

R_BASIS_VERSION = "dual_r_v1"


def _side_str(position: Any) -> str:
    side_attr = getattr(position, "side", "")
    return (side_attr.value if hasattr(side_attr, "value") else str(side_attr)).upper()


def _r_from(entry: Optional[float], initial_sl: Optional[float],
            mark: Optional[float], side: str) -> Optional[float]:
    """공통: (mark, entry, initial_sl, side) → R. 무효 시 None."""
    try:
        e = float(entry) if entry is not None else 0.0
        sl = float(initial_sl) if initial_sl is not None else 0.0
        m = float(mark) if mark is not None else 0.0
    except (TypeError, ValueError):
        return None
    if e <= 0 or m <= 0 or sl <= 0:
        return None
    if side == "LONG":
        risk = e - sl
        if risk <= 0:
            return None
        return (m - e) / risk
    if side == "SHORT":
        risk = sl - e
        if risk <= 0:
            return None
        return (e - m) / risk
    return None  # unknown side


def strategy_r(position: Any, mark: float) -> Optional[float]:
    """원래 셋업 기준 R (initial_entry + initial_sl). 학습/P4/P8/attribution 용."""
    initial_entry = getattr(position, "initial_entry_price", None)
    if initial_entry is None:  # 미설정(legacy/rehydrate) → 현재 entry_price fallback
        initial_entry = getattr(position, "entry_price", None)
    initial_sl = getattr(position, "initial_stop_loss", None)
    return _r_from(initial_entry, initial_sl, mark, _side_str(position))


def execution_r(position: Any, mark: float) -> Optional[float]:
    """현재 평균단가 기준 R (avg_entry=entry_price + initial_sl). BE/TP/pyramiding/마일스톤 용."""
    avg_entry = getattr(position, "entry_price", None)
    initial_sl = getattr(position, "initial_stop_loss", None)
    return _r_from(avg_entry, initial_sl, mark, _side_str(position))


def favorable_r(position: Any, mark: float) -> Optional[float]:
    """MFE proxy R (미실현 우호이동 / 초기리스크). pre_tp_profit_trail·stop_tighten_guard 공용 SSOT.

    ⚠️ execution_r 과 의도적 차이(기존 inline _favorable_r 동작 정확 보존 — R3 dedup, _r_from 통일 아님):
      ① initial_stop_loss 부재 시 현 stop_loss 폴백(execution_r 은 폴백 없음).
      ② risk = abs(entry − sl) + entry>0 가드만(_r_from 의 signed-risk·mark/sl≤0 strict reject 아님).
    즉 2개 verbatim copy 를 한 곳으로 모으되 edge 동작은 inline 그대로(byte-identical).
    """
    entry = getattr(position, "entry_price", None)
    init_sl = getattr(position, "initial_stop_loss", None) or getattr(position, "stop_loss", None)
    try:
        entry = float(entry); init_sl = float(init_sl); mark = float(mark)
    except (TypeError, ValueError):
        return None
    risk = abs(entry - init_sl)
    if risk <= 0 or entry <= 0:
        return None
    fav = (mark - entry) if _side_str(position) == "LONG" else (entry - mark)
    return fav / risk


def r_snapshot(position: Any, mark: float) -> dict:
    """레코드용 dual-R 스냅샷 (naked r_multiple 금지 — 항상 basis 동반)."""
    s = strategy_r(position, mark)
    e = execution_r(position, mark)
    return {
        "r_basis_version": R_BASIS_VERSION,
        "strategy_r": round(s, 4) if s is not None else None,
        "execution_r": round(e, 4) if e is not None else None,
        "initial_entry_price": getattr(position, "initial_entry_price", None),
        "avg_entry_price": getattr(position, "entry_price", None),
        "initial_stop_loss": getattr(position, "initial_stop_loss", None),
    }


__all__ = ["strategy_r", "execution_r", "favorable_r", "r_snapshot", "R_BASIS_VERSION"]
