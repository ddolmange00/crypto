"""trade/learn/trials_ledger.py — 다중검정 시도(trial) 원장 (Wave 4 L-G, 2026-07-12).

**READ-ONLY 판정 보조 — 라이브 소비 0.** 이 원장을 소비하는 라이브 경로는 존재하지 않는다
(suppression 자동 OFF 배선은 페이퍼 성적 축적 후 별도 판정 — flow_V2/07_learn/plan.md L-G).
원장의 유일한 소비자 = ``trade/learn/suppression_report.py`` 의 DSR 근사(시도 수 N 정직 집계).

배경(research §C-3): 다수 엔진·전략을 동시 운용하면 "가장 좋아 보이는" 엔진은 selection bias 로
Sharpe 가 부풀려진다. DSR(Deflated Sharpe Ratio)은 시도 수 N 을 흡수해 이 부풀림을 감액하는데,
그 N 을 정직하게 세야 한다. Harvey-Liu-Zhu(2016)는 **연구자가 N 을 구조적으로 과소평가**한다고
보고한다(발표되지 않은·폐기된 시도 누락). 따라서:
  - **명시 시도(explicit)** = 현 로스터에서 자동 유도(엔진 논리명 + 전략) → N 하한.
  - **암묵 시도(implicit)** = Wave 2~3 파라미터 변경·폐기된 변형 등 미기록 시도 → 명시 N 에
    보수 배수(``CRYPTO_TRIALS_IMPLICIT_MULT``, 기본 2.0)를 곱해 정직화. 이 배수는 **튜닝값이
    아니라 prior**(load-bearing 소비 없음 — 리포트 표기 전용)이며, DSR 임계는 N 에 대해
    √(2·lnN) 로 매우 완만하게 증가하므로(research §C-3) 배수 2~3x 차이는 판정을 거의 바꾸지 않는다.

원장 파일 = ``data/learning/trials_ledger.json`` (append-only). 라이브 봇은 이 파일을 읽지도 쓰지도
않는다 — **리포트 실행 시에만 lazy 생성**(``seed_if_missing``). pytest 는 tmp_path 를 주입한다.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)
from engine.infra.common.atomic_io import atomic_write_json  # atomic write SSOT (R1-4)

_ROSTER_SEED_NOTE = "roster-seed (auto-derived from live_engine_logical_names + STRATEGIES)"
_DEFAULT_IMPLICIT_MULT = 2.0  # HLZ: 미발표·폐기 시도 ≥ 발표 시도(보수 doubling). prior — 튜닝값 아님.


@dataclass(frozen=True)
class TrialRecord:
    """다중검정 시도 1건. 스키마 최소(계약: trial_id·kind·name·registered_at·note)."""
    trial_id: str          # f"{kind}:{name}" — 원장 내 유일 키
    kind: str              # "engine" | "strategy" | "param"
    name: str              # 엔진 논리명 / 전략 id / 파라미터 라벨
    registered_at: str     # ISO8601 UTC (최초 등록 시각)
    note: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def default_ledger_path() -> Path:
    """원장 파일 경로 SSOT = data/learning/trials_ledger.json."""
    return Path(Settings.learning_dir) / "trials_ledger.json"


def implicit_trial_multiplier() -> float:
    """암묵 시도 보수 배수(HLZ). env ``CRYPTO_TRIALS_IMPLICIT_MULT``, 기본 2.0. <1 → 1.0(클램프).

    prior — load-bearing 소비 없음(리포트 표기 전용). ≥1 강제(명시 시도보다 적을 수 없다)."""
    raw = os.getenv("CRYPTO_TRIALS_IMPLICIT_MULT")
    if raw is None or raw == "":
        return _DEFAULT_IMPLICIT_MULT
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return _DEFAULT_IMPLICIT_MULT
    return v if v >= 1.0 else 1.0


def _roster_trials(now_iso: str) -> List[TrialRecord]:
    """현 로스터 → 명시 시도 하한. 엔진 논리명(kind=engine) + 전략 id(kind=strategy).

    Wave 2~3 파라미터 변경은 개별 시딩하지 않는다(암묵 배수로 흡수 — docstring 참조)."""
    out: List[TrialRecord] = []
    try:
        from trade.strategy.registry import live_engine_logical_names
        for name in sorted(live_engine_logical_names()):
            if not name:
                continue
            out.append(TrialRecord(
                trial_id=f"engine:{name}", kind="engine", name=name,
                registered_at=now_iso, note=_ROSTER_SEED_NOTE,
            ))
    except ImportError:
        pass
    try:
        from trade.strategy.strategies import STRATEGIES
        for name in sorted(STRATEGIES.keys()):
            if not name:
                continue
            out.append(TrialRecord(
                trial_id=f"strategy:{name}", kind="strategy", name=name,
                registered_at=now_iso, note=_ROSTER_SEED_NOTE,
            ))
    except ImportError:
        pass
    return out


def load_trials(path: Optional[Path] = None) -> List[dict]:
    """원장 로드(부재 → 빈 리스트, 생성 안 함). append-only JSON 배열."""
    p = Path(path) if path else default_ledger_path()
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    return list(data) if isinstance(data, list) else []


def seed_if_missing(path: Optional[Path] = None, *, now: Optional[datetime] = None) -> List[dict]:
    """원장 lazy 생성/보강(append-only, idempotent). 리포트 실행 시에만 호출된다.

    - 파일 부재 → 현 로스터로 신규 생성.
    - 파일 존재 → 로스터 중 **아직 없는 trial_id 만** append(registered_at 는 최초 등록 시각 보존).
    반환 = 갱신 후 전체 원장(dict 리스트). 라이브 상태 파일 아님(read-only 판정 보조)."""
    p = Path(path) if path else default_ledger_path()
    ts = (now or datetime.now(timezone.utc)).isoformat()
    existing = load_trials(p)
    existing_ids = {str(t.get("trial_id")) for t in existing if isinstance(t, dict)}
    appended = [
        r.as_dict() for r in _roster_trials(ts)
        if r.trial_id not in existing_ids
    ]
    if not existing or appended:
        merged = existing + appended
        # atomic write(tmp+os.replace) SSOT 위임(2026-07-12 deep-review tl-trials-ledger-nonatomic-write).
        # 구 p.write_text 는 비원자 — write 도중 크래시 시 truncated JSON → load_trials 가 [] 반환 →
        # 다음 seed 가 전 로스터를 새 registered_at 으로 재생성('최초 등록 시각 보존' 계약 침묵 소실).
        # atomic_write_json 인자(indent=2·ensure_ascii=False·no trailing newline) = 구 출력 byte-identical.
        atomic_write_json(p, merged, indent=2, ensure_ascii=False)
        return merged
    return existing


def trial_counts(path: Optional[Path] = None) -> Dict[str, object]:
    """DSR 근사가 소비하는 시도 수 집계(정직 표기).

    반환 {explicit, implicit_mult, with_implicit, by_kind}. explicit = 원장 항목 수(로스터 하한),
    with_implicit = round(explicit × implicit_mult)(HLZ 암묵 흡수). ρ̂ 상관 할인은 여기서 하지 않는다
    (엔진 집합·corr map 이 필요 → suppression_report 가 적용)."""
    trials = load_trials(path)
    explicit = len(trials)
    mult = implicit_trial_multiplier()
    by_kind: Dict[str, int] = {}
    for t in trials:
        if isinstance(t, dict):
            k = str(t.get("kind") or "?")
            by_kind[k] = by_kind.get(k, 0) + 1
    return {
        "explicit": explicit,
        "implicit_mult": mult,
        "with_implicit": int(round(explicit * mult)),
        "by_kind": by_kind,
    }
