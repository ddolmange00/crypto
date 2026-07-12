"""trade/learn/engine_health.py — 엔진 net-R 건강도 평가 (Phase 4, 2026-06-13 재설계).

대표님 미션의 "엔진 승률이 너무 낮으면 잠시 OFF → 보완 → 다시 ON"의 *증거 산출* 층. 엔진별
reconstructor net-R(fill-artifact·stale·external-close 제외 SSOT)을 집계해 정비 권고(suppress/
watch/keep)를 낸다. 운영자(또는 scripts/engine_health_report.py --apply)가 engine_lifecycle 에
반영 → bot 이 다음 스캔부터 평가 제외(P2 배선). **여기서 직접 봇 상태를 바꾸지 않는다**(read-only
평가 — 자동 kill 금지, 운영자 확인 후 적용 = observe→enforce 도리).

⚠️ net-R SSOT = build_learning_positions(r_multiple_net). get_stats_by_engine(IMP-305로 reconstructor
   SSOT 경유하나 **gross avg_r 반환**)와 *다름* — 정비 결정은 반드시 net-R([[feedback_cohort_stats_use_reconstructor]]). MFE 는 CleanPosition
   미보유라 본 층은 net-R+승률+표본으로 판정(MFE 게이트는 후속).
"""
from __future__ import annotations

import logging
import math
import os
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)

logger = logging.getLogger(__name__)

_TRADE_LOG = Settings.trade_log_path  # 경로 SSOT (byte-id)


def _net_r_floor() -> float:
    """suppress 권고 임계(엔진 평균 net-R/trade). env CRYPTO_ENGINE_HEALTH_NETR_FLOOR(기본 -0.10)."""
    try:
        return float(os.getenv("CRYPTO_ENGINE_HEALTH_NETR_FLOOR", "-0.10"))
    except (TypeError, ValueError):
        return -0.10


def _min_n() -> int:
    """suppress 권고 최소 표본. env CRYPTO_ENGINE_HEALTH_MIN_N(기본 20)."""
    try:
        v = int(os.getenv("CRYPTO_ENGINE_HEALTH_MIN_N", "20"))
        return v if v >= 1 else 20
    except (TypeError, ValueError):
        return 20


def _load_trades() -> List[dict]:
    # R3 (2026-06-13): raw 읽기 SSOT 위임(과거 dict 'trades' 폴백은 dead — trade_logger 는 항상 list).
    from trade.learn.trade_log_reader import load_raw_trades
    return load_raw_trades(_TRADE_LOG)


def compute_engine_health(
    venue: str = "paper",
    *,
    min_n: Optional[int] = None,
    net_r_floor: Optional[float] = None,
    trades: Optional[List[dict]] = None,
) -> Dict[str, dict]:
    """엔진 논리명 → {n, net_r_sum, net_r_mean, win_rate, recommendation}.

    recommendation: 'suppress'(n>=min_n ∧ mean<floor) / 'watch'(mean<0 이나 표본부족) / 'keep'.
    net-R 미보유 포지션은 제외. 데이터 없으면 빈 dict.
    """
    mn = _min_n() if min_n is None else min_n
    floor = _net_r_floor() if net_r_floor is None else net_r_floor
    try:
        from trade.learn.position_reconstructor import build_learning_positions
    except ImportError:
        logger.warning("[engine_health] build_learning_positions import 실패 — p_win prior 강등({})")
        return {}
    rows = trades if trades is not None else _load_trades()
    if not rows:
        return {}
    try:
        positions = build_learning_positions(rows, venue=venue, apply_fill_guard=True)
    except Exception as exc:  # noqa: BLE001
        # fail-soft 폴백은 설계(win_prior 가 prior 서빙)지만 침묵 강등은 관측 불가 → warning 1줄
        # (2026-07-12 deep-review eh-silent-exception-swallow-blinds-pwin). '입력 전량 소실'과 '표본 0'을
        # 구분하는 신호 — 오염 row/소비 회귀가 전 엔진 p_win 을 prior 로 강등시킬 때 로그로 가시화.
        logger.warning(
            "[engine_health] build_learning_positions 실패(venue=%s, rows=%d) — p_win prior 강등: %s",
            venue, len(rows), exc,
        )
        return {}

    # W4 L-D keying 정합(2026-07-12, 오프라인 분석 확정): keying = source_engine or signal —
    # data_rollup(:308)·소비자 3점(enqueue/fire/thesis 전부 원엔진 조회)과 동형. 구 pos.signal 단독
    # keying 은 시나리오 발화 실측을 "ZoneScenario" 버킷에 가둬 소비자가 영구 미조회(p̂ 미반영 +
    # 억제층 엔진 특정 불가). S8 단일경로 확정 후 realized=시나리오 경유 성과가 EV 게이트의 추정
    # 타깃 그 자체라 원엔진 귀속이 정합(구 G20 "consumer 자동 분리" 주석은 소비자가 source_engine
    # 조회로 전환된 뒤 거짓이 됨 — 정정). source_engine 미보존 레거시(orphan)는 signal 폴백 잔존(무해).
    by_engine: Dict[str, List[float]] = defaultdict(list)
    for pos in positions:
        nr = getattr(pos, "r_multiple_net", None)
        eng = str(
            getattr(pos, "source_engine", "") or getattr(pos, "signal", "") or ""
        )
        if eng and nr is not None and math.isfinite(nr):
            by_engine[eng].append(float(nr))

    out: Dict[str, dict] = {}
    for eng, nrs in by_engine.items():
        n = len(nrs)
        s = sum(nrs)
        mean = s / n if n else 0.0
        wins = sum(1 for r in nrs if r > 0)
        if n >= mn and mean < floor:
            rec = "suppress"
        elif mean < 0:
            rec = "watch"
        else:
            rec = "keep"
        out[eng] = {
            "n": n,
            "net_r_sum": round(s, 3),
            "net_r_mean": round(mean, 4),
            # ⚠️ 단위 계약(win-rate-unit-mismatch-trap, 2026-07-12): 여기 win_rate = **0..1 분수**.
            # 같은 학습층 clean_stats(position_reconstructor)의 win_rate 는 **0..100 퍼센트** —
            # shrunk_p_win 은 raw∉[0,1] 이면 조용히 prior 폴백하므로 퍼센트 값을 오배선하면
            # 무증상으로 전 엔진 p_win 이 prior 균질화된다. 소비자는 소스별 단위를 혼용 금지.
            "win_rate": round(wins / n, 3) if n else None,
            "recommendation": rec,
        }
    return out


def suppress_candidates(venue: str = "paper", **kw) -> List[str]:
    """recommendation == 'suppress' 인 엔진 논리명(net-R sum 오름차순 = 출혈 큰 순)."""
    health = compute_engine_health(venue, **kw)
    cands = [(e, h) for e, h in health.items() if h["recommendation"] == "suppress"]
    cands.sort(key=lambda x: x[1]["net_r_sum"])
    return [e for e, _ in cands]
