"""trade/learn/attribution.py — L3 채점/귀속 (매매 두뇌, 맞은/틀린 이유 분석).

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
        from trade.strategy.engine_profile import _PROFILES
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


def _matches(
    decision: dict, pos: Any, *,
    price_tol: float, ts_lookback_sec: float, ts_future_grace_sec: float,
) -> bool:
    if decision.get("symbol") != getattr(pos, "symbol", None):
        return False
    # W4 L-D keying 정합(2026-07-12): 원엔진 = source_engine or signal. 시나리오 단일경로(S8) 이후
    # pos.signal 은 "ZoneScenario" 로 붕괴하고 원엔진은 source_engine 에만 잔존 — decision.chosen_engine
    # (원엔진명)과 비교하려면 source_engine 우선 해소해야 fuzzy 링크가 성립(engine_health/data_rollup 동형).
    pos_engine = getattr(pos, "source_engine", "") or getattr(pos, "signal", "") or ""
    if (decision.get("chosen_engine") or "") != pos_engine:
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
    # 인과창(asymmetric): decision 은 체결 *이전*(또는 clock-skew grace 내)이어야 매칭.
    # signed = (open_ts - decision_ts) > 0 → decision 이 체결 이전(정상). 체결 後 로깅된 미래
    # decision(signed < -grace) 매칭 = 측정 lookahead → 차단(confidence_calibration 와 동일 가드).
    signed = (pts - dts).total_seconds()
    return -ts_future_grace_sec <= signed <= ts_lookback_sec


def _build_link(decision: dict, pos: Any) -> dict:
    return {
        "decision": decision,
        "symbol": getattr(pos, "symbol", ""),
        # W4 L-D keying 정합(2026-07-12): engine 축 = source_engine or signal(원엔진). engine_health·
        # data_rollup·suppression 소비자와 동형 — 시나리오 "ZoneScenario" 붕괴를 원엔진으로 해소.
        "engine": getattr(pos, "source_engine", "") or getattr(pos, "signal", "") or "",
        "conviction": float(decision.get("conviction", 0.0) or 0.0),
        "outcome": getattr(pos, "outcome", ""),
        "net_pnl": float(getattr(pos, "net_pnl", 0.0) or 0.0),
        "r_multiple_net": getattr(pos, "r_multiple_net", None),
    }


# #14 (Codex thread 019eec66): 인과창 미래-grace 단일 상수(2.0s clock-skew). 과거 120s 누설(체결後
# 로깅 decision 을 미래 매칭=측정 lookahead) 방지. confidence_calibration.py 와 값 공유(drift 차단).
_TS_FUTURE_GRACE_SEC = 2.0


def link_decisions_to_outcomes(
    decisions: List[dict],
    positions: List[Any],
    *,
    price_tol: float = 0.003,
    ts_lookback_sec: float = 900.0,
    ts_future_grace_sec: float = _TS_FUTURE_GRACE_SEC,
    opener_decision_ids: Optional[Dict[str, str]] = None,
) -> dict:
    """EXACT(decision_id) 우선 + FUZZY(인과창) fallback. 모호(0/2+)는 미링크.

    confidence_calibration.join_predictions_to_outcomes 의 2-pass 패턴 이식(learning_loop §6):
    ① **측정 lookahead 차단** — fuzzy 가 대칭 abs() 대신 인과창(decision 은 체결 이전만) 사용.
    ② **권위키(decision_id) 우선** — opener_id→decision_id 가 있으면 EXACT 만 시도, 실패해도
       fuzzy 로 *다른* decision 에 오배정하지 않고 미링크(audit S1: 오배정 차단).
    Returns {linked, n_unlinked_positions}.
    """
    omap = opener_decision_ids or {}
    by_id: Dict[str, dict] = {}
    for d in decisions:
        did = d.get("decision_id")
        if did and str(did) not in by_id:
            by_id[str(did)] = d

    linked: List[dict] = []
    unlinked = 0
    used_ids: set = set()
    pending: List[Any] = []

    # ── pass 1: EXACT (opener_id → decision_id) ──
    for pos in positions:
        did = omap.get(str(getattr(pos, "opener_id", "") or ""))
        if did:
            # 권위키 보유 opener: EXACT 만(by_id 부재/중복소비면 미링크 — fuzzy 오배정 금지).
            if did in by_id and did not in used_ids:
                used_ids.add(did)
                linked.append(_build_link(by_id[did], pos))
            else:
                unlinked += 1
        else:
            pending.append(pos)   # decision_id 없는 레거시(IMP-280 이전) opener → fuzzy 후보

    # ── pass 2: FUZZY fallback (레거시 opener 만, 보수적 유니크 매칭 + 1:1 소비) ──
    # 1:1 소비(used_fuzzy): 한 decision 이 여러 legacy position 에 재링크되어 conviction 통계가
    # 이중카운트되는 것 차단(confidence_calibration 패턴, Codex S2). 입력순=reconstruct 결정론.
    used_fuzzy: set = set()
    for pos in pending:
        cands = [
            d for d in decisions
            if str(d.get("decision_id") or "") not in used_ids   # exact 에 이미 소비된 decision 제외
            and id(d) not in used_fuzzy                           # fuzzy 에 이미 소비된 decision 제외
            and _matches(d, pos, price_tol=price_tol,
                         ts_lookback_sec=ts_lookback_sec,
                         ts_future_grace_sec=ts_future_grace_sec)
        ]
        if len(cands) != 1:
            unlinked += 1            # 0개 or 2개+ → 추측 안 함
            continue
        linked.append(_build_link(cands[0], pos))
        used_fuzzy.add(id(cands[0]))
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


def _band_fill_quality(decision: dict, pos: Any) -> Optional[dict]:
    """OWNER E2: band fill quality — 체결가가 band 안 어디에 있었는지.

    quality 1.0 = best 체결, 0.0 = worst(마지노선). band 없으면 None.
    """
    band = (decision.get("entry_band1") or decision.get("context", {}) or {}).get("entry_band1") \
        if isinstance(decision.get("context"), dict) else decision.get("entry_band1")
    if not isinstance(band, dict):
        ctx = decision.get("context") if isinstance(decision.get("context"), dict) else {}
        band = ctx.get("entry_band1") or decision.get("entry_band1")
    if not isinstance(band, dict):
        return None
    try:
        best = float(band["best"])
        worst = float(band["worst"])
        fill = float(getattr(pos, "entry_price", None) or getattr(pos, "avg_entry", None) or 0)
    except (TypeError, ValueError, KeyError):
        return None
    if fill <= 0 or best <= 0 or worst <= 0:
        return None
    width = abs(worst - best)
    if width < 1e-12:
        return {"quality": 1.0, "fill": fill, "best": best, "worst": worst}
    # long: lower=better; short: higher=better — side from decision
    side = str(decision.get("side") or getattr(pos, "side", "") or "").lower()
    if side in ("short", "sell"):
        # best > worst typically for short; quality = proximity to best
        quality = 1.0 - min(1.0, abs(fill - best) / width)
    else:
        quality = 1.0 - min(1.0, abs(fill - best) / width)
        if best < worst:  # long normal
            # fill at best → 1, at worst → 0
            quality = max(0.0, min(1.0, (worst - fill) / width))
    return {
        "quality": round(float(quality), 4),
        "fill": fill,
        "best": best,
        "worst": worst,
    }


def attribution_report(
    decisions: List[dict], positions: List[Any], *,
    opener_decision_ids: Optional[Dict[str, str]] = None,
) -> dict:
    """종합: conviction 검증 + 패배 2분류 + 엔진별 + 시나리오 단위(E2)."""
    link = link_decisions_to_outcomes(
        decisions, positions, opener_decision_ids=opener_decision_ids,
    )
    linked = link["linked"]
    loss_modes: Counter = Counter()
    losses_detail: List[dict] = []
    by_strategy: Counter = Counter()
    by_scenario: Counter = Counter()
    band_qualities: List[float] = []
    for l in linked:
        dec = l["decision"]
        pos = l.get("position")
        sid = dec.get("strategy_id") or getattr(pos, "strategy_id", None) if pos is not None else dec.get("strategy_id")
        scn = dec.get("scenario_id") or getattr(pos, "scenario_id", None) if pos is not None else dec.get("scenario_id")
        if sid:
            by_strategy[str(sid)] += 1
        if scn:
            by_scenario[str(scn)] += 1
        if pos is not None:
            bq = _band_fill_quality(dec, pos)
            if bq is not None:
                l["band_fill_quality"] = bq
                band_qualities.append(bq["quality"])
        if l["outcome"] == "loss":
            attr = attribute_loss(dec)
            l["attribution"] = attr
            loss_modes[attr["mode"]] += 1
            losses_detail.append({
                "engine": l["engine"],
                "strategy_id": sid,
                "scenario_id": scn,
                **attr,
                "net_pnl": l["net_pnl"],
            })
    avg_band_q = (
        round(sum(band_qualities) / len(band_qualities), 4) if band_qualities else None
    )
    return {
        "n_linked": len(linked),
        "n_unlinked_positions": link["n_unlinked_positions"],
        "conviction_stats": conviction_outcome_stats(linked),
        "loss_modes": dict(loss_modes),     # {calc_error: n, wrong_match: n, unknown: n}
        "losses_detail": losses_detail,
        # OWNER E2: strategy_id + scenario_id + band fill quality
        "by_strategy_id": dict(by_strategy),
        "by_scenario_id": dict(by_scenario),
        "avg_band_fill_quality": avg_band_q,
        "n_band_quality": len(band_qualities),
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
    from pathlib import Path

    from trade.learn.position_reconstructor import build_learning_positions
    from trade.learn.confidence_calibration import build_opener_decision_ids
    from trade.learn.ledger_venue import resolve_learning_venue, PROJECT_ENV_PATH
    from trade.learn.entry_decision_codec import load_entry_decisions
    from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)

    dpath = Path(decisions_path or Settings.entry_decisions_path)  # 경로 SSOT (byte-id)
    tpath = Path(trades_path or Settings.trade_log_path)  # 경로 SSOT (byte-id)

    # entry_decisions 소비는 codec 경계 계약(entry_decision_codec.py:18) 경유 — raw json.loads 우회 금지
    # (2026-07-12 deep-review attribution-bypasses-codec). load_entry_decisions 가 v2 인코딩 context 를
    # full-key 로 복원(top-level/bases 는 byte-identical) → 미래 context 피처 소비 시 silent None 결손 차단.
    decisions: List[dict] = load_entry_decisions(dpath)

    # R3 (2026-06-13): raw 읽기 SSOT 위임(byte-identical list-or-[]; build_learning_positions
    # 입력 trades 불변 — 학습경로 무영향, §6 Codex 확인).
    from trade.learn.trade_log_reader import load_raw_trades
    trades = load_raw_trades(tpath)
    # 학습 SSOT(IMP-347/337/372): venue 필터 + fill-artifact guard(entry-stale fake-win·
    # fill-divergence 제외) 경유 — bare reconstruct 가 우회하던 학습오염 차단(learning_loop §6).
    venue = resolve_learning_venue(PROJECT_ENV_PATH)
    positions = build_learning_positions(trades, venue=venue, apply_fill_guard=True)

    return attribution_report(
        decisions, positions, opener_decision_ids=build_opener_decision_ids(trades),
    )


__all__ = [
    "chosen_strength", "attribute_loss", "link_decisions_to_outcomes",
    "conviction_outcome_stats", "attribution_report", "run_attribution",
]
