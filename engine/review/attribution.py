"""engine/review/attribution.py — L3 채점/귀속 (매매 두뇌, 맞은/틀린 이유 분석).

⭐ 2026-05-30. TRADING_BRAIN_ARCHITECTURE.md Layer 3.

진입 기록(`entry_decisions.jsonl`, 근거·조건강도·conviction)을 실현 결과(`position_reconstructor`
정화 포지션, win/loss·net R)에 **보수적으로 링크**한 뒤:
1. **conviction → 승률 검증**: 다근거(고conviction) 진입이 실제로 더 이기나? (L2 ConvictionSizer 활성 근거)
2. **패배 2분류 귀속**:
   - **calc_error(계산실수)**: 핵심 조건은 강했는데 졌다 → 세부 수치(SL/TP/사이즈) 문제 → Loop B.
   - **wrong_match(잘못된 매칭)**: 그 유형의 핵심 조건이 약했는데 적용해 졌다 → 조건↔유형 매칭 문제 → Loop D.

원칙(§0-A 추측 금지): 링크가 **모호(0개/2개+ 후보)하면 추측하지 않고 미링크**로 둔다(잘못된 귀속 방지).
decision_id 명시 링크는 후속(robust 업그레이드); v1 은 (symbol·engine·side·entry_price≈·ts≈) 유니크 매칭.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

_WEAK_COND = 0.40        # 조건 강도 이하면 '약함'
_CALC_ERROR_MIN = 0.55   # chosen 근거 강도 이상이면 조건은 맞았다고 봄 → 계산실수


def _parse_ts(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _chosen_basis(decision: dict) -> Optional[dict]:
    eng = decision.get("chosen_engine")
    for b in decision.get("bases", []) or []:
        if b.get("engine") == eng:
            return b
    return None


def chosen_strength(decision: dict) -> Optional[float]:
    """선택된 유형의 근거 조건 가중 강도 (없으면 None)."""
    b = _chosen_basis(decision)
    return None if b is None else b.get("strength")


def _chosen_profile_verified(decision: dict) -> bool:
    """선택된 엔진이 검증 프로필(_PROFILES) 보유인지. IMP-318(#6).

    신규 레코드: chosen basis 의 ``profile_verified`` 필드 사용. 구 레코드(필드 없음):
    현재 `_PROFILES` 멤버십으로 fallback. 판정 불가 시 보수적으로 True(기존 동작 유지).
    """
    b = _chosen_basis(decision)
    if b is not None and "profile_verified" in b:
        return bool(b.get("profile_verified"))
    eng = decision.get("chosen_engine") or ""
    try:
        from engine.signal.engine_profile import _PROFILES
        return eng in _PROFILES
    except Exception:  # noqa: BLE001
        return True


def attribute_loss(decision: dict, *, calc_error_min: float = _CALC_ERROR_MIN) -> dict:
    """패배 귀속: 핵심조건 강했으면 calc_error, 약했으면 wrong_match.

    IMP-318(#6): 선택 엔진이 검증 프로필 미보유면 strength 가 DEFAULT generic 조건 산출이라
    calc_error/wrong_match 판정이 무의미 → ``unprofiled_default`` 로 분리(잘못된 조건 학습 방지).

    Returns {mode, chosen_strength, weak_conditions}.
    """
    s = chosen_strength(decision)
    b = _chosen_basis(decision)
    weak = []
    if b is not None:
        weak = [k for k, v in (b.get("conditions") or {}).items() if float(v) < _WEAK_COND]
    if s is None:
        return {"mode": "unknown", "chosen_strength": None, "weak_conditions": weak}
    if not _chosen_profile_verified(decision):
        # DEFAULT generic strength → 조건 강/약 해석 불가. 2분류 오염 차단.
        return {"mode": "unprofiled_default", "chosen_strength": round(float(s), 4),
                "weak_conditions": weak}
    mode = "calc_error" if float(s) >= calc_error_min else "wrong_match"
    return {"mode": mode, "chosen_strength": round(float(s), 4), "weak_conditions": weak}


def _matches(decision: dict, pos: Any, *, price_tol: float, ts_window_sec: float) -> bool:
    if decision.get("symbol") != getattr(pos, "symbol", None):
        return False
    if (decision.get("chosen_engine") or "") != (getattr(pos, "signal", "") or ""):
        return False
    if (decision.get("side") or "").lower() != (getattr(pos, "direction", "") or "").lower():
        return False
    dp = float(decision.get("entry_price", 0.0) or 0.0)
    pp = float(getattr(pos, "avg_entry_price", 0.0) or 0.0)
    if pp <= 0 or abs(dp - pp) / pp > price_tol:
        return False
    dts, pts = _parse_ts(decision.get("ts", "")), _parse_ts(getattr(pos, "open_ts", ""))
    if dts is None or pts is None:
        return False
    return abs((dts - pts).total_seconds()) <= ts_window_sec


def link_decisions_to_outcomes(
    decisions: List[dict],
    positions: List[Any],
    *,
    price_tol: float = 0.003,
    ts_window_sec: float = 900.0,
) -> dict:
    """보수적 유니크 매칭. 모호(0/2+)는 미링크. Returns {linked, n_unlinked_positions}."""
    linked: List[dict] = []
    unlinked = 0
    for pos in positions:
        cands = [d for d in decisions if _matches(d, pos, price_tol=price_tol, ts_window_sec=ts_window_sec)]
        if len(cands) != 1:
            unlinked += 1            # 0개 or 2개+ → 추측 안 함
            continue
        d = cands[0]
        linked.append({
            "decision": d,
            "symbol": getattr(pos, "symbol", ""),
            "engine": getattr(pos, "signal", ""),
            "conviction": float(d.get("conviction", 0.0) or 0.0),
            "outcome": getattr(pos, "outcome", ""),
            "net_pnl": float(getattr(pos, "net_pnl", 0.0) or 0.0),
            "r_multiple_net": getattr(pos, "r_multiple_net", None),
        })
    return {"linked": linked, "n_unlinked_positions": unlinked}


def conviction_outcome_stats(linked: List[dict], *, tiers=(0.6, 1.0, 1.5)) -> dict:
    """conviction 구간별 승률·평균 net R — 고conviction 이 더 이기나 검증."""
    def _bucket(c: float) -> str:
        if c < tiers[0]:
            return f"<{tiers[0]}"
        for i in range(len(tiers) - 1):
            if c < tiers[i + 1]:
                return f"{tiers[i]}-{tiers[i+1]}"
        return f">={tiers[-1]}"

    by: Dict[str, List[dict]] = {}
    for l in linked:
        by.setdefault(_bucket(l["conviction"]), []).append(l)
    out = {}
    for k, g in by.items():
        wins = sum(1 for x in g if x["outcome"] == "win")
        nrs = [x["r_multiple_net"] for x in g if x["r_multiple_net"] is not None]
        out[k] = {
            "n": len(g),
            "win_rate": round(wins / len(g) * 100, 1) if g else 0.0,
            "avg_net_r": round(sum(nrs) / len(nrs), 4) if nrs else None,
        }
    return out


def attribution_report(decisions: List[dict], positions: List[Any]) -> dict:
    """종합: conviction 검증 + 패배 2분류 + 엔진별. (자가발전 Loop C/D 입력)."""
    link = link_decisions_to_outcomes(decisions, positions)
    linked = link["linked"]
    loss_modes: Counter = Counter()
    losses_detail: List[dict] = []
    for l in linked:
        if l["outcome"] == "loss":
            attr = attribute_loss(l["decision"])
            l["attribution"] = attr
            loss_modes[attr["mode"]] += 1
            losses_detail.append({"engine": l["engine"], **attr, "net_pnl": l["net_pnl"]})
    return {
        "n_linked": len(linked),
        "n_unlinked_positions": link["n_unlinked_positions"],
        "conviction_stats": conviction_outcome_stats(linked),
        "loss_modes": dict(loss_modes),     # {calc_error: n, wrong_match: n, unknown: n}
        "losses_detail": losses_detail,
    }


def run_attribution(
    *,
    decisions_path: Optional[str] = None,
    trades_path: Optional[str] = None,
) -> dict:
    """표준 파일에서 로드 → 정화 포지션 재구성 → attribution_report (runnable entry point).

    entry_decisions.jsonl + trade_log.json(→reconstruct) 소비. 파일 없으면 빈 리포트.
    Loop C(소견 주간문서)·Loop D(매칭 학습)·L2 활성 검증의 입력.
    """
    import json
    from pathlib import Path

    from engine.review.position_reconstructor import reconstruct_positions
    from engine.review.ledger_venue import resolve_active_venue, PROJECT_ENV_PATH

    dpath = Path(decisions_path or "/Users/ljm/CRYPTO_PROJECT/data/entry_decisions.jsonl")
    tpath = Path(trades_path or "/Users/ljm/CRYPTO_PROJECT/data/trade_log.json")

    decisions: List[dict] = []
    if dpath.exists():
        for line in dpath.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    decisions.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    trades = []
    if tpath.exists():
        try:
            raw = json.loads(tpath.read_text(encoding="utf-8"))
            trades = raw if isinstance(raw, list) else []
        except (OSError, json.JSONDecodeError):
            trades = []
    positions = reconstruct_positions(trades, venue=resolve_active_venue(PROJECT_ENV_PATH)).positions

    return attribution_report(decisions, positions)


__all__ = [
    "chosen_strength", "attribute_loss", "link_decisions_to_outcomes",
    "conviction_outcome_stats", "attribution_report", "run_attribution",
]
