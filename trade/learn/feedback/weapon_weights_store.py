"""trade/learn/feedback/weapon_weights_store.py — 학습 weapon weight 영속 + 적용 (자가발전 Step 3).

⭐ 2026-05-30 자가발전 루프 Step 3.

역할:
- **영속(store)**: 학습기(Step2 `derive_weapon_deltas_from_cells`)가 낸 델타를 절대 가중치로
  누적해 `data/weapon_weights.json` 에 atomic 저장. 가중치 = clamp(prev + delta, floor, ceil).
- **적용(apply)**: 저장된 학습 가중치를 후보 시그널 점수에 반영(`weighted_aggregator` 재사용).
  키 = **runtime engine_name** (trade_log signal) → aggregator `ctx.weapon_weights.get(engine_name)`
  lookup 과 일치. (기존 `_KNOWN_ENGINES` "...Signal" 키 불일치 no-op 버그를 학습 가중치로 해소.)

미세 포인트(설계 시 캐치):
- **tier 격리**: 적용 ctx 의 `tier_multipliers={}` (neutral=1.0) → baseline 의 alt 페널티
  (major_alt 0.8 / small_alt 0.5)가 weapon weight 적용에 누설되지 않음. 순수 weapon_weight 만.
- **직교성**: weapon_weight → 엔진 *선택*(점수 boost)만. Kelly(사이즈)는 score 미입력 → 무간섭.
- **atomic write**: 스케줄러 write ↔ 봇 read 경합 방지 (tmp + os.replace).
- **행동 변경 → default OFF**: `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED=1` 시에만 적용(Activation Board).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D-2)
from trade.infra.common.atomic_io import atomic_write_json  # R1-4: atomic write SSOT

logger = logging.getLogger("crypto.engine.learn.ai_native.weapon_weights_store")


def weapon_weights_path() -> Path:
    raw = os.environ.get(
        "CRYPTO_WEAPON_WEIGHTS_PATH",
        str(Settings.weapon_weights_path),  # 경로 SSOT (DATA_LAYER §5-D-2)
    )
    return Path(raw)


def learned_weights_enabled() -> bool:
    """학습 weapon weight **적용** 활성 여부. **default ON**.

    근거(2026-05-30 주인님 교정): testnet 전용 프로젝트라 default-OFF 의 자본보호 이득이
    없고(메모리 feedback_steady_returns: "default-OFF 반사 금지"), `weapon_weights.json` 이
    없으면 어차피 no-op 이라 ON 이 안전. 실효는 스케줄러(Step4)가 학습 파일을 생성한 뒤
    자동 발현. 롤백(효과 분리/긴급): `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED=0`.
    """
    raw = os.environ.get("CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED", "1")
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def evolve_weight_floor() -> float:
    """weapon weight 하한 (death 방지 — 0 으로 죽이지 않음)."""
    try:
        return max(0.0, float(os.environ.get("CRYPTO_AINC_EVOLVE_WEIGHT_FLOOR", "0.3")))
    except (TypeError, ValueError):
        return 0.3


def evolve_weight_ceil() -> float:
    """weapon weight 상한 (단일 엔진 과증폭 방지)."""
    try:
        return max(1.0, float(os.environ.get("CRYPTO_AINC_EVOLVE_WEIGHT_CEIL", "1.7")))
    except (TypeError, ValueError):
        return 1.7


def _weight_bounds() -> tuple[float, float]:
    """floor/ceil — weapon weight 클램프 경계 SSOT (env).

    구 위치는 self_evolution(학습기)이었으나, store(하위 계층)가 학습기를 lazy-import 하는
    역방향 순환참조를 만들었다. bounds 는 store 가 clamp 에 쓰는 도메인 값이므로 store 로
    이동(의존성 역전 — 학습기가 store 에서 import). 동일 env(CRYPTO_AINC_EVOLVE_WEIGHT_*)."""
    return evolve_weight_floor(), evolve_weight_ceil()


# ── 영속 ────────────────────────────────────────────────────────────────────


def load_weapon_weights(path: Optional[Path] = None) -> dict[str, float]:
    """저장된 절대 weapon weight 맵 반환. 없거나 손상 시 빈 dict(→ 적용 시 1.0 default)."""
    p = path or weapon_weights_path()
    if not p.exists():
        return {}
    try:
        payload = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("[weapon_weights_store] load fail %s: %s", p, exc)
        return {}
    raw = payload.get("weapon_weights") if isinstance(payload, dict) else None
    if not isinstance(raw, dict):
        return {}
    out: dict[str, float] = {}
    for k, v in raw.items():
        try:
            out[str(k)] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def load_evidence_digest(path: Optional[Path] = None) -> Optional[str]:
    """IMP-307: 마지막 mutation 의 evidence digest(없으면 None). 동일 데이터 재학습 차단용."""
    p = path or weapon_weights_path()
    if not p.exists():
        return None
    try:
        payload = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, json.JSONDecodeError):
        return None
    d = payload.get("last_evidence_digest") if isinstance(payload, dict) else None
    return str(d) if d else None


def load_learned_as_of_ts(path: Optional[Path] = None) -> Optional[str]:
    """S1-WFA: 마지막 mutation 의 학습 cutoff(=max train close_ts, 설계 §8). 없으면 None.

    이 가중치가 *어느 시점까지의* 데이터로 학습됐는지 audit/backtest-parity 용. live 적용은
    이미 forward-only(과거 진입 미적용)라 live 게이트는 아님 — 감사 stamp."""
    p = path or weapon_weights_path()
    if not p.exists():
        return None
    try:
        payload = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, json.JSONDecodeError):
        return None
    d = payload.get("learned_as_of_ts") if isinstance(payload, dict) else None
    return str(d) if d else None


def save_weapon_weights(
    weights: dict[str, float],
    *,
    n_records: int = 0,
    ts: Optional[str] = None,
    path: Optional[Path] = None,
    evidence_digest: Optional[str] = None,
    learned_as_of_ts: Optional[str] = None,
) -> None:
    """atomic 저장 (tmp + os.replace). 스케줄러 write ↔ 봇 read 경합 방지.

    IMP-307: evidence_digest 동봉(=이 가중치를 만든 closed-trade 집합 지문). 다음 학습이
    동일 digest 면 mutation skip(no_new_evidence) → 같은 데이터 compounding 차단.
    evidence_digest=None(미지정) 이면 기존 digest 보존(소비측 hook 의 무관 save 가 지우지 않게).
    S1-WFA: learned_as_of_ts 동봉(=학습 cutoff, max train close_ts). None 이면 기존 보존(동일 패턴).
    """
    p = path or weapon_weights_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    digest = evidence_digest if evidence_digest is not None else load_evidence_digest(p)
    learned = learned_as_of_ts if learned_as_of_ts is not None else load_learned_as_of_ts(p)
    payload = {
        "weapon_weights": {str(k): round(float(v), 4) for k, v in weights.items()},
        "updated_at": ts or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "n_records": int(n_records),
    }
    if digest:
        payload["last_evidence_digest"] = digest
    if learned:
        payload["learned_as_of_ts"] = learned
    atomic_write_json(p, payload, indent=2, sort_keys=True)  # R1-4 SSOT (mkdir+tmp+replace 동일)


def apply_evolution_update(
    deltas: dict[str, float],
    *,
    n_records: int = 0,
    path: Optional[Path] = None,
    evidence_digest: Optional[str] = None,
    learned_as_of_ts: Optional[str] = None,
) -> dict[str, float]:
    """학습 델타를 절대 가중치로 누적·저장. 가중치 = clamp(prev + delta, floor, ceil).

    IMP-307: evidence_digest 동봉 저장(다음 학습의 동일-데이터 skip 판정 기준).
    S1-WFA: learned_as_of_ts 동봉(학습 cutoff stamp, max train close_ts — 설계 §8).
    Returns: 갱신된 절대 가중치 맵.
    """
    floor, ceil = _weight_bounds()
    current = load_weapon_weights(path)
    updated = dict(current)
    for engine, delta in deltas.items():
        if not engine:
            continue
        try:
            d = float(delta)
        except (TypeError, ValueError):
            continue
        prev = float(current.get(engine, 1.0))
        updated[engine] = round(_clamp(prev + d, floor, ceil), 4)
    save_weapon_weights(
        updated, n_records=n_records, path=path, evidence_digest=evidence_digest,
        learned_as_of_ts=learned_as_of_ts,
    )
    return updated


# ── 적용 ────────────────────────────────────────────────────────────────────


def _build_learned_context(weights: dict[str, float]) -> Any:
    """학습 가중치를 담은 tier-중립 MarketContext.

    tier_multipliers={} → `get(tier, 1.0)`=1.0 → 순수 weapon_weight 만 적용
    (baseline alt 페널티 0.8/0.5 누설 차단).
    """
    from trade.learn.ai_native.schemas import MarketContext
    return MarketContext(
        scenario="LEARNED_WEAPON_WEIGHTS",
        confidence=1.0,
        weapon_weights=dict(weights),
        trigger_weights={},
        tier_multipliers={},  # neutral → tier_w=1.0
        style_preference="mixed",
        position_policy={},
        ttl_until=datetime.now(timezone.utc) + timedelta(days=1),
        llm_model="",
        llm_latency_ms=0.0,
        regime_metadata={},
        raw_reasoning="learned weapon weights (data/weapon_weights.json)",
    )


def boost_signals_with_weights(candidates: list, tier_for: Any, weights: dict) -> list:
    """명시 weights 로 후보 점수 boost — **env 게이트 없음** (backtest parity·grid 용).

    tier 중립(순수 weapon_weight). live `apply_learned_weights_to_candidates` 와 **동일 산식**
    공유 코어 → backtest 가 live 선택을 정확히 재현(R10-1 parity)하도록 보장.
    """
    if not candidates or not weights:
        return candidates
    from trade.learn.feedback.weighted_aggregator import apply_to_candidates
    ctx = _build_learned_context(weights)
    return apply_to_candidates(candidates, ctx, tier_for)


def apply_learned_weights_to_candidates(
    candidates: list,
    tier_for: Any,
    *,
    weights: Optional[dict[str, float]] = None,
) -> list:
    """후보 시그널에 학습 weapon weight 점수 boost (live 경로 — env 게이트 + 파일 로드).

    비활성(`learned_weights_enabled()=False`)·빈 파일 시 후보 원본 그대로 반환(no-op).
    """
    if not candidates:
        return candidates
    if not learned_weights_enabled():
        return candidates
    w = weights if weights is not None else load_weapon_weights()
    return boost_signals_with_weights(candidates, tier_for, w)


__all__ = [
    "weapon_weights_path",
    "learned_weights_enabled",
    "load_weapon_weights",
    "load_learned_as_of_ts",
    "save_weapon_weights",
    "apply_evolution_update",
    "apply_learned_weights_to_candidates",
    "boost_signals_with_weights",
]
