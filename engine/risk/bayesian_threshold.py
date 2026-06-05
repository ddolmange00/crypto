"""IMP-C4 (2026-05-25) — Bayesian grade-cutoff threshold advisor.

Posterior beta(α, β) 업데이트로 grade 별 win-rate 추정. 표본 누적 후 가장
보수적인 grade cutoff 자동 제안. **default OFF** — paper monitoring 후 활성.

설계 원칙 (CLAUDE.md Phase 6 BLOCKED — 30+거래 누적 후만 사용):
    - prior α=β=1 (Beta(1,1) = Uniform[0,1])
    - 각 grade("A+", "A", "B", "C") 독립 추적
    - 거래 결과 (win/loss) 입력 시 α (win) / β (loss) +1
    - 사후 평균 winrate = α / (α + β)
    - lower confidence bound = Beta.ppf(1 - confidence_level) — 표준 정규 근사
    - suggest_grade_cutoff(): lower bound >= target_winrate 인 가장 낮은 grade

저장: data/bayesian_threshold.json (재시작 후 상태 보존).

env:
    CRYPTO_BAYESIAN_THRESHOLD_ENABLED (default 0)
    CRYPTO_BAYESIAN_MIN_SAMPLES       (default 30)
    CRYPTO_BAYESIAN_TARGET_WINRATE    (default 0.50)
    CRYPTO_BAYESIAN_CONFIDENCE        (default 0.90)
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_PATH = PROJECT_ROOT / "data" / "bayesian_threshold.json"

# Grade 순서 (높음 → 낮음). suggest_grade_cutoff 가 이 순서대로 검사.
GRADE_ORDER: Tuple[str, ...] = ("A+", "A", "B", "C")


def is_enabled() -> bool:
    """IMP-C4: Bayesian threshold advisor 활성. default OFF (Phase 6 BLOCKED)."""
    raw = os.getenv("CRYPTO_BAYESIAN_THRESHOLD_ENABLED", "0")
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        v = int(raw)
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        v = float(raw)
        return v if 0 < v < 1 else default
    except (TypeError, ValueError):
        return default


def get_min_samples() -> int:
    return _env_int("CRYPTO_BAYESIAN_MIN_SAMPLES", 30)


def get_target_winrate() -> float:
    return _env_float("CRYPTO_BAYESIAN_TARGET_WINRATE", 0.50)


def get_confidence_level() -> float:
    return _env_float("CRYPTO_BAYESIAN_CONFIDENCE", 0.90)


@dataclass
class BetaPosterior:
    """Beta(α, β) posterior — 단일 grade 의 누적 거래 결과."""
    alpha: float = 1.0     # prior + wins
    beta: float = 1.0      # prior + losses
    samples: int = 0       # wins + losses (prior 제외)

    def update(self, win: bool) -> None:
        if win:
            self.alpha += 1.0
        else:
            self.beta += 1.0
        self.samples += 1

    def mean(self) -> float:
        return self.alpha / (self.alpha + self.beta)

    def variance(self) -> float:
        n = self.alpha + self.beta
        return (self.alpha * self.beta) / (n * n * (n + 1.0))

    def stddev(self) -> float:
        return math.sqrt(self.variance())

    def lower_confidence_bound(self, confidence: float = 0.90) -> float:
        """Beta CDF^-1(1 - confidence) — 정규 근사 (Wilson interval 단순화).

        confidence=0.90 → z=1.282
        confidence=0.95 → z=1.645
        confidence=0.99 → z=2.326
        """
        z_map = {0.80: 0.842, 0.90: 1.282, 0.95: 1.645, 0.99: 2.326}
        z = z_map.get(round(confidence, 2))
        if z is None:
            # interpolate 비 표준 confidence — closest map
            z = 1.282 if confidence >= 0.85 else 0.842
        mean = self.mean()
        std = self.stddev()
        lb = mean - z * std
        return max(0.0, min(1.0, lb))

    def to_dict(self) -> Dict[str, float]:
        return {"alpha": self.alpha, "beta": self.beta, "samples": self.samples}

    @classmethod
    def from_dict(cls, d: Dict) -> "BetaPosterior":
        return cls(
            alpha=float(d.get("alpha", 1.0)),
            beta=float(d.get("beta", 1.0)),
            samples=int(d.get("samples", 0)),
        )


class BayesianThresholdAdvisor:
    """Grade-level posterior + cutoff 제안. Thread-safe.

    사용 예:
        adv = BayesianThresholdAdvisor()
        adv.record_trade_outcome(grade="A", win=True)
        ...
        cutoff = adv.suggest_grade_cutoff()  # 권장 최소 grade
    """

    def __init__(
        self,
        *,
        state_path: Optional[Path] = None,
        min_samples: Optional[int] = None,
        target_winrate: Optional[float] = None,
        confidence_level: Optional[float] = None,
        autoload: bool = True,
    ) -> None:
        self._lock = threading.Lock()
        self._state_path = state_path or DEFAULT_STATE_PATH
        self._min_samples = min_samples if min_samples is not None else get_min_samples()
        self._target = target_winrate if target_winrate is not None else get_target_winrate()
        self._confidence = (
            confidence_level if confidence_level is not None else get_confidence_level()
        )
        self._posteriors: Dict[str, BetaPosterior] = {
            g: BetaPosterior() for g in GRADE_ORDER
        }
        if autoload:
            self._load()

    def record_trade_outcome(self, grade: str, win: bool) -> None:
        grade = (grade or "").strip().upper()
        if grade not in self._posteriors:
            return
        with self._lock:
            self._posteriors[grade].update(win)
            self._save_locked()

    def posterior_winrate(self, grade: str) -> Optional[float]:
        grade = (grade or "").strip().upper()
        if grade not in self._posteriors:
            return None
        with self._lock:
            return self._posteriors[grade].mean()

    def posterior_summary(self, grade: str) -> Optional[Dict[str, float]]:
        grade = (grade or "").strip().upper()
        if grade not in self._posteriors:
            return None
        with self._lock:
            p = self._posteriors[grade]
            return {
                "mean": p.mean(),
                "lower_bound": p.lower_confidence_bound(self._confidence),
                "samples": p.samples,
                "alpha": p.alpha,
                "beta": p.beta,
            }

    def suggest_grade_cutoff(self) -> Optional[str]:
        """가장 낮은 grade 중 lower bound >= target_winrate 인 것.

        조건:
            - 해당 grade samples >= min_samples (표본 부족 시 검사 X)
            - lower bound (default 90% 신뢰) >= target_winrate (default 50%)

        Returns:
            'A+'/'A'/'B'/'C' 또는 None (모든 grade 미달 또는 표본 부족).
            None 반환 시 cutoff 변경 권장 안함.
        """
        if not is_enabled():
            return None
        with self._lock:
            qualified: List[str] = []
            for g in GRADE_ORDER:
                p = self._posteriors[g]
                if p.samples < self._min_samples:
                    continue
                lb = p.lower_confidence_bound(self._confidence)
                if lb >= self._target:
                    qualified.append(g)
        if not qualified:
            return None
        # GRADE_ORDER 는 높음→낮음 이므로 마지막 qualified = 가장 낮은 grade
        return qualified[-1]

    def all_summaries(self) -> Dict[str, Dict[str, float]]:
        with self._lock:
            return {
                g: {
                    "mean": p.mean(),
                    "lower_bound": p.lower_confidence_bound(self._confidence),
                    "samples": p.samples,
                    "alpha": p.alpha,
                    "beta": p.beta,
                }
                for g, p in self._posteriors.items()
            }

    def reset(self) -> None:
        with self._lock:
            for g in GRADE_ORDER:
                self._posteriors[g] = BetaPosterior()
            self._save_locked()

    # ── persistence ───────────────────────────────────────────────

    def _save_locked(self) -> None:
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {g: p.to_dict() for g, p in self._posteriors.items()}
            tmp = str(self._state_path) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._state_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[bayesian] save failed: %s", exc)

    def _load(self) -> None:
        if not self._state_path.exists():
            return
        try:
            with open(self._state_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            with self._lock:
                for g in GRADE_ORDER:
                    if g in payload and isinstance(payload[g], dict):
                        self._posteriors[g] = BetaPosterior.from_dict(payload[g])
        except Exception as exc:  # noqa: BLE001
            logger.warning("[bayesian] load failed: %s", exc)


# ── module-level singleton (bot.py 단일 인스턴스) ────────────────────────

_default_advisor: Optional[BayesianThresholdAdvisor] = None
_default_lock = threading.Lock()


def get_default_advisor() -> BayesianThresholdAdvisor:
    global _default_advisor
    if _default_advisor is None:
        with _default_lock:
            if _default_advisor is None:
                _default_advisor = BayesianThresholdAdvisor()
    return _default_advisor


__all__ = (
    "BetaPosterior",
    "BayesianThresholdAdvisor",
    "GRADE_ORDER",
    "is_enabled",
    "get_min_samples",
    "get_target_winrate",
    "get_confidence_level",
    "get_default_advisor",
)
