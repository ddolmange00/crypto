"""IMP-204 DynamicUniverseDiscovery.

Binance USDⓈ-M perp 후보 리스트(24h vol / OI / funding / RVOL) → 룰 1차 필터 →
선택적 LLM 2차 선별 → Top-N 화이트리스트.

원칙:
- BTC/ETH 등 anchor 심볼은 **항상 포함** (override, 누락 방지)
- 진입 중 심볼은 화이트리스트에서 빠져도 봇 측에서 청산까지 유지
  (본 모듈은 화이트리스트 출력만 — 정책은 bot.py)
- 갱신 주기 15분 (env 조정 가능)
- 변경 시 `data/universe_history.jsonl` 기록 (자가진화 분석재료)
- LLM 실패 시 룰 1차 결과만 사용 (graceful)

데이터 흐름:
    1. 입력 후보 list[Candidate] (외부에서 공급 — 자체 fetch X)
    2. 룰 필터: 24h vol ≥ MIN_VOL_USDT, |funding| < EXTREME, OI 변화 acceptable
    3. 점수 산출: w1·vol_norm + w2·oi_change_abs + w3·rvol + w4·trend_score
    4. (옵션) LLM 호출 — "이 후보들 중 진입 가치 있는 N개" 보정
    5. Top-N 선택 → DynamicWhitelist + history append
"""
from __future__ import annotations

import dataclasses
import json
import logging
import math
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from trade.learn.ai_native.llm_client import ModelRole, generate_json
from trade.infra.common.time_utils import iso_now_kst
from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)

logger = logging.getLogger("crypto.engine.learn.ai_native.dynamic_universe")


# ── 환경 변수 ────────────────────────────────────────────────────────────────


def refresh_interval_min() -> int:
    """default 15. env override."""
    try:
        return max(1, int(os.environ.get("CRYPTO_AINC_UNIVERSE_REFRESH_MIN", "15")))
    except (TypeError, ValueError):
        return 15


def top_n() -> int:
    """default 15."""
    try:
        return max(1, int(os.environ.get("CRYPTO_AINC_UNIVERSE_TOP_N", "15")))
    except (TypeError, ValueError):
        return 15


def min_24h_volume_usdt() -> float:
    try:
        return float(os.environ.get("CRYPTO_AINC_UNIVERSE_MIN_VOL_USDT", "50000000"))
    except (TypeError, ValueError):
        return 50_000_000.0


def extreme_funding_threshold() -> float:
    try:
        return float(os.environ.get("CRYPTO_AINC_UNIVERSE_EXTREME_FUNDING", "0.003"))
    except (TypeError, ValueError):
        return 0.003


def llm_enabled() -> bool:
    """LLM 2차 보정 사용 여부. default OFF (룰 1차만)."""
    return os.environ.get("CRYPTO_AINC_UNIVERSE_LLM", "0").strip() not in (
        "", "0", "false", "False", "no", "off",
    )


def anchor_symbols() -> tuple[str, ...]:
    """항상 포함 (default BTC/ETH). env CSV."""
    raw = os.environ.get("CRYPTO_AINC_UNIVERSE_ANCHORS", "BTCUSDT,ETHUSDT")
    return tuple(s.strip().upper() for s in raw.split(",") if s.strip())


def history_path() -> Path:
    raw = os.environ.get(
        "CRYPTO_AINC_UNIVERSE_HISTORY",
        str(Settings.universe_history_path),
    )
    return Path(raw)


# ── 데이터 구조 ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Candidate:
    """후보 심볼 + 정량 지표."""
    symbol: str
    volume_24h_usdt: float
    funding: float = 0.0
    oi_change_pct: float = 0.0        # 5분 또는 1시간 OI 변화율
    rvol: float = 1.0                 # 최근 거래량 / 평균 거래량
    trend_score: float = 0.0          # 0~100, 외부 산출


@dataclass(frozen=True)
class ScoredSymbol:
    symbol: str
    score: float
    reason: str = ""


@dataclass(frozen=True)
class DynamicWhitelist:
    symbols: tuple[str, ...]
    scored: tuple[ScoredSymbol, ...]
    next_refresh: datetime
    llm_used: bool = False
    llm_model: str = ""
    llm_latency_ms: float = 0.0


# ── 룰 1차 필터 + 점수화 ────────────────────────────────────────────────────


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _normalize_volume(volume: float) -> float:
    """log10(vol) 정규화 → 대략 0~1 스케일.

    50M(1e7.7) → 0.43 / 500M(1e8.7) → 0.59 / 5B(1e9.7) → 0.74.
    Capped 0~1.
    """
    if volume <= 0:
        return 0.0
    return _clamp((math.log10(volume) - 6.0) / 5.0, 0.0, 1.0)


def score_candidate(c: Candidate) -> float:
    """가중 점수 (0~100). 사람 친화 단위.

    w_vol(0.45) × volume_norm + w_oi(0.20) × |oi_change_abs|/2 + w_rvol(0.20) × rvol_norm + w_trend(0.15) × trend/100
    """
    vol_n = _normalize_volume(c.volume_24h_usdt)
    oi_abs = min(abs(c.oi_change_pct) / 5.0, 1.0)   # 5% OI 변화 = 1.0 cap
    rvol_n = min(max(c.rvol - 1.0, 0.0) / 2.0, 1.0)  # rvol 3.0 = 1.0 cap
    trend_n = _clamp(c.trend_score / 100.0, 0.0, 1.0)
    score = (0.45 * vol_n + 0.20 * oi_abs + 0.20 * rvol_n + 0.15 * trend_n) * 100.0
    return round(score, 2)


def rule_filter(candidates: list[Candidate]) -> list[Candidate]:
    """1차 필터 — 거래량 임계 + 극단 펀딩 제외."""
    min_vol = min_24h_volume_usdt()
    extreme = extreme_funding_threshold()
    out = []
    for c in candidates:
        if c.volume_24h_usdt < min_vol:
            continue
        if abs(c.funding) >= extreme:
            continue
        out.append(c)
    return out


# ── LLM 2차 보정 (옵션) ─────────────────────────────────────────────────────


def _llm_rerank(scored: list[ScoredSymbol], top: int) -> tuple[Optional[list[ScoredSymbol]], dict]:
    """LLM 호출 — 점수표 보여주고 진입 가치 N개 선별. 실패 시 (None, meta)."""
    payload = [{"symbol": s.symbol, "score": s.score} for s in scored]
    prompt = (
        "You are a crypto trader. Given these symbol scores (0~100, based on volume, OI change, "
        "RVOL, trend), select the top "
        f"{top} symbols most likely to produce tradable signals in the next hour. Output strict JSON:\n"
        '{ "selected": ["BTCUSDT", "ETHUSDT", ...], "reasoning": "short note" }\n\n'
        f"INPUT:\n{json.dumps(payload, ensure_ascii=False)}\n\n"
        "RULES:\n"
        "- Output exactly the symbols from INPUT (no fabrication).\n"
        f"- Return at most {top} symbols.\n"
        "- Higher base score is generally better but you can deprioritize if it looks like a pump/dump.\n"
    )
    parsed, meta = generate_json(
        ModelRole.UNIVERSE,
        prompt,
        required_keys=("selected",),
    )
    if parsed is None:
        return None, meta
    selected_raw = parsed.get("selected") or []
    if not isinstance(selected_raw, list):
        return None, meta
    score_map = {s.symbol: s for s in scored}
    out = []
    for item in selected_raw:
        sym = str(item).strip().upper()
        if sym in score_map and sym not in [x.symbol for x in out]:
            out.append(score_map[sym])
        if len(out) >= top:
            break
    return out, meta


# ── Discovery (메인) ────────────────────────────────────────────────────────


def discover(
    candidates: list[Candidate],
    *,
    top: Optional[int] = None,
    use_llm: Optional[bool] = None,
    anchors: Optional[tuple[str, ...]] = None,
) -> DynamicWhitelist:
    """후보 list → 점수 → 화이트리스트.

    Args:
        candidates: 외부에서 공급된 후보 (자체 fetch X)
        top: Top-N (None → env)
        use_llm: LLM 2차 보정 사용 (None → env)
        anchors: 항상 포함 심볼 (None → env)

    Returns:
        DynamicWhitelist
    """
    top_count = top if top is not None else top_n()
    use_llm_flag = use_llm if use_llm is not None else llm_enabled()
    anchor_set = anchors if anchors is not None else anchor_symbols()

    # 1차 필터
    filtered = rule_filter(candidates)

    # 점수화 + 정렬
    scored: list[ScoredSymbol] = []
    for c in filtered:
        sc = score_candidate(c)
        scored.append(ScoredSymbol(symbol=c.symbol.upper(), score=sc, reason="rule"))
    scored.sort(key=lambda s: s.score, reverse=True)

    llm_used = False
    llm_model = ""
    llm_latency = 0.0

    # LLM 보정 (옵션)
    if use_llm_flag and scored:
        # LLM 에는 상위 N×2 정도만 전달 (토큰 절약)
        candidate_pool = scored[: max(top_count * 2, 20)]
        reranked, meta = _llm_rerank(candidate_pool, top_count)
        if reranked is not None:
            scored = reranked
            llm_used = True
            llm_model = str(meta.get("model", ""))
            llm_latency = float(meta.get("latency_ms", 0.0))
        else:
            logger.warning(
                "[dynamic_universe] LLM rerank fail reason=%s — keep rule scores",
                meta.get("fallback_reason"),
            )

    # Top-N
    top_scored = scored[:top_count]
    selected_symbols = [s.symbol for s in top_scored]

    # Anchor 합치기 (선두 부착, 중복 X)
    final_order: list[str] = []
    for a in anchor_set:
        if a not in final_order:
            final_order.append(a)
    for s in selected_symbols:
        if s not in final_order:
            final_order.append(s)

    next_refresh = datetime.now(timezone.utc) + timedelta(minutes=refresh_interval_min())

    return DynamicWhitelist(
        symbols=tuple(final_order),
        scored=tuple(top_scored),
        next_refresh=next_refresh,
        llm_used=llm_used,
        llm_model=llm_model,
        llm_latency_ms=llm_latency,
    )


# ── History ─────────────────────────────────────────────────────────────────


def _diff_symbols(prev: tuple[str, ...], curr: tuple[str, ...]) -> dict[str, list[str]]:
    pset, cset = set(prev), set(curr)
    return {
        "added": sorted(cset - pset),
        "removed": sorted(pset - cset),
    }


def append_history(prev: Optional[DynamicWhitelist], curr: DynamicWhitelist) -> None:
    """변경분 jsonl 기록. fail-soft."""
    try:
        prev_syms = prev.symbols if prev is not None else ()
        diff = _diff_symbols(prev_syms, curr.symbols)
        entry = {
            "ts": iso_now_kst(),
            "symbols": list(curr.symbols),
            "scored": [{"symbol": s.symbol, "score": s.score} for s in curr.scored],
            "diff": diff,
            "llm_used": curr.llm_used,
            "llm_model": curr.llm_model,
        }
        path = history_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[dynamic_universe] history append fail: %s", exc)


# ── Discoverer (캐시 + 자동 갱신) ────────────────────────────────────────────


class DynamicUniverseDiscoverer:
    """스레드 안전 캐시 + 변경 감지."""

    def __init__(self):
        self._cache: Optional[DynamicWhitelist] = None
        self._lock = threading.RLock()

    def get_current(self) -> Optional[DynamicWhitelist]:
        with self._lock:
            return self._cache

    def is_fresh(self, now: Optional[datetime] = None) -> bool:
        with self._lock:
            if self._cache is None:
                return False
            return (now or datetime.now(timezone.utc)) < self._cache.next_refresh

    def refresh(self, candidates: list[Candidate], **kwargs) -> DynamicWhitelist:
        new = discover(candidates, **kwargs)
        with self._lock:
            prev = self._cache
            self._cache = new
        append_history(prev, new)
        return new


# ── 모듈 싱글톤 ──────────────────────────────────────────────────────────────
_default: Optional[DynamicUniverseDiscoverer] = None
_singleton_lock = threading.Lock()


def get_default_discoverer() -> DynamicUniverseDiscoverer:
    global _default
    with _singleton_lock:
        if _default is None:
            _default = DynamicUniverseDiscoverer()
        return _default
