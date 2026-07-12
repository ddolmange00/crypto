"""engine/decide/signal/score_funnel.py — 진입 게이트 score-ensemble 토대 (S4a).

설계 SSOT = flow/05_scenario/structure.md §갈아엎기 설계(S4).

## 왜 신규인가
진입 경로가 ~40단 독립 hard-veto 직렬 AND(`return False`/`return None`) = 통과확률 곱붕괴(Πp→0)
+ Transfer Coefficient 파괴(IR=TC·IC·√BR, Clarke-de Silva-Thorley 2002) → fill≈0(2026-06-26 진단).
SOTA 해법(meta-labeling side/size 분리, soft rule ensemble): directional/quality 게이트를 단일
score_min 관문(`grade.classify_grade`)으로 합류 — 한 차원 약세를 다른 차원이 보상.

본 모듈은 그 *토대* 두 가지(거동 무변, S4b~ 가 소비):
1. **ScorePenaltyLedger** — 게이트가 독립 차단하는 대신 analysis_score 에서 감점할 기여를 모은다.
   S4b~ 에서 alt_gate/thesis/micro/regime veto 가 `add()` 하고, executor 가 `total()` 을
   `state.gate_score` 에서 차감해 classify_grade 단일 판정에 합류시킨다.
2. **funnel 텔레메트리** — 게이트별 outcome(block/pass/penalty)을 append-only JSONL 로 기록(#3,
   first-block-wins 로깅 갭 메우기). 어느 게이트가 실제 최다 fill-block 인지 사후 귀속. **fail-soft**
   (텔레메트리 실패가 주문경로를 절대 깨지 않음). append 단위가 작아(<PIPE_BUF) 멀티스레드(main+
   fastpath) 동시기록에도 라인 단위 원자성 유지 → read-modify-write race(증분 유실) 회피.

## 안전 경계 (설계 §hard 유지)
본 모듈은 *순수 누적/기록* 이며 안전 불변식을 강등하지 않는다. ledger 는 **directional/quality
게이트만** 받는다(예: rvol·OBI·ADX·regime). 안전 불변식(mainnet 실주문·kill_switch·심볼제한·주문
단일경로·RR<1·SL 부재/부호·risk-cap)은 별도 hard cascade 로 유지 — 절대 penalty 로 강등하지 않는다.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from config.settings import Settings as _Settings  # 경로 SSOT (DATA_LAYER_AUDIT §5-D): settings.<X>_path 단일
_DEFAULT_FUNNEL_LOG = _Settings.funnel_events_path

# W4 L-F (sim-kill-path-global-swap 봉합, 동반): 백테 격리를 프로세스-전역 스왑 대신 스레드-로컬
# override 로 국소화 — 격리 스레드(백테)만 tmp 에 funnel 을 쓰고, 미설정 스레드(라이브)는 실경로.
_FUNNEL_PATH_OVERRIDE = threading.local()


def _funnel_log_path() -> Path:
    """현 스레드의 funnel 로그 경로 — 스레드-로컬 override 우선, 없으면 모듈 전역."""
    return getattr(_FUNNEL_PATH_OVERRIDE, "log_path", None) or _DEFAULT_FUNNEL_LOG


@contextlib.contextmanager
def isolated_funnel_path(log_path):
    """현재 스레드에서만 funnel 로그 경로를 override(백테 격리 전용). 다른 스레드는 불변."""
    _prev = getattr(_FUNNEL_PATH_OVERRIDE, "log_path", None)
    _FUNNEL_PATH_OVERRIDE.log_path = Path(log_path)
    try:
        yield
    finally:
        _FUNNEL_PATH_OVERRIDE.log_path = _prev

_VALID_OUTCOMES = ("block", "pass", "penalty")
# 무한 append 가드(deep-review S3): rotation 인프라(data_rollup) 전까지 size cap 으로 디스크 폭주 차단.
# 초과 시 record 는 fail-soft skip(주문경로 무영향, 진단성만 일시 정지). 상수(env 미노출 — 필요시 후속).
_FUNNEL_MAX_BYTES = 64 * 1024 * 1024


# ── score-ensemble 강등 penalty (공유 SSOT, S4b/S4c) ────────────────────────────
# directional/quality 게이트(zone_aux alt·adx / thesis D6·D7 …)가 binary veto 대신 analysis_score 에서
# 차감할 감점 크기. 1차 equal-weight prior(연구: 단순 equal 가중이 정교 최적가중을 자주 이김 — Numin/ICAIF;
# 정교 IC가중은 forward-IC 측정 후 Stage2). default 10 ≈ 1 grade-band(cutoff~55-75, A=75/A+=85) → 강신호
# 1-miss 생존, 약신호 or 2+ miss 차단(soft-AND). env override = forward 보정 대상(직관 동결 아님, feedback_0a).
_ENTRY_QUALITY_PENALTY_DEFAULT = 10.0


def quality_penalty() -> float:
    """score-ensemble 강등 penalty(>=0, 유한). zone_aux·thesis 등 전 score 강등 게이트의 단일 SSOT.
    inf/nan/음수 = 오설정 footgun(inf 면 전건 차단) → default 폴백(fail-OPEN 보수, deep-review S3)."""
    try:
        v = float(os.getenv("CRYPTO_ENTRY_QUALITY_PENALTY", _ENTRY_QUALITY_PENALTY_DEFAULT))
    except (TypeError, ValueError):
        return _ENTRY_QUALITY_PENALTY_DEFAULT
    if not math.isfinite(v) or v < 0:
        return _ENTRY_QUALITY_PENALTY_DEFAULT
    return v


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class PenaltyContribution:
    """단일 게이트의 score 감점 기여 (양수 = 감점 크기)."""
    gate: str
    points: float
    reason: str = ""


@dataclass
class ScorePenaltyLedger:
    """directional/quality 게이트의 analysis_score 감점 누적기.

    veto 가 독립으로 `return False` 하는 대신 `add(gate, points, reason)` 로 감점을 모으고,
    호출부(executor)가 `total()` 을 gate_score 에서 차감해 단일 classify_grade 관문에 합류시킨다.
    감점은 항상 **양수 크기**(가산점은 받지 않는다 — 안전: 게이트가 score 를 올려 통과시키는 일 금지).
    """

    _items: List[PenaltyContribution] = field(default_factory=list)

    def add(self, gate: str, points: float, reason: str = "") -> bool:
        """감점 기여 추가. points<=0·비유한·비수치는 무시(no-op, False 반환)."""
        try:
            p = float(points)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(p) or p <= 0:
            return False
        self._items.append(PenaltyContribution(gate=str(gate), points=p, reason=str(reason)))
        return True

    def total(self) -> float:
        """누적 감점 합(>=0)."""
        return float(sum(i.points for i in self._items))

    def breakdown(self) -> List[PenaltyContribution]:
        return list(self._items)

    def gates(self) -> List[str]:
        return [i.gate for i in self._items]

    def __bool__(self) -> bool:
        return bool(self._items)

    def __len__(self) -> int:
        return len(self._items)


def record_funnel(
    gate: str,
    outcome: str,
    *,
    path: str = "main",
    symbol: Optional[str] = None,
    side: Optional[str] = None,
    penalty: Optional[float] = None,
    reason: Optional[str] = None,
    score: Optional[float] = None,
    cutoff: Optional[float] = None,
    ts: Optional[str] = None,
    log_path: Optional[Path] = None,
) -> bool:
    """게이트 결과 1건을 append-only JSONL 로 기록(#3 계측). **fail-soft** — 어떤 예외도 삼킨다.

    outcome ∈ {block, pass, penalty}. path = "main"(REST scan) | "fastpath"(WS) | 임의 스테이지명.
    반환 True=기록 성공. 텔레메트리는 주문 결정에 영향 없음(관측 전용).
    """
    try:
        if outcome not in _VALID_OUTCOMES:
            return False
        rec: Dict[str, object] = {
            "ts": ts or _utc_iso(),
            "gate": str(gate),
            "outcome": outcome,
            "path": str(path),
        }
        if symbol is not None:
            rec["symbol"] = str(symbol)
        if side is not None:
            rec["side"] = str(side)
        if penalty is not None:
            try:
                rec["penalty"] = float(penalty)
            except (TypeError, ValueError):
                pass
        if reason is not None:
            rec["reason"] = str(reason)
        if score is not None:
            try:
                rec["score"] = float(score)
            except (TypeError, ValueError):
                pass
        if cutoff is not None:
            try:
                rec["cutoff"] = float(cutoff)
            except (TypeError, ValueError):
                pass
        line = json.dumps(rec, ensure_ascii=False)
        p = Path(log_path) if log_path is not None else _funnel_log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        # 무한성장 가드: cap 초과면 skip(fail-soft, 진단성만 일시정지 — 주문경로 무영향).
        try:
            if p.exists() and p.stat().st_size > _FUNNEL_MAX_BYTES:
                return False
        except OSError:
            pass
        # append + 단일 write: 작은 레코드는 (POSIX) O_APPEND 라인 단위 원자성에 의존(<PIPE_BUF). 정규파일에서
        # 완벽 보장은 아니나 telemetry-only(주문 무관)라 드문 인터리브 1줄 손상 허용 — 멀티스레드 증분 유실 회피 목적.
        with open(p, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        return True
    except Exception:  # noqa: BLE001 — 텔레메트리 실패가 주문경로를 깨지 않음(fail-soft)
        return False


def aggregate_funnel(log_path: Optional[Path] = None) -> Dict[str, Dict[str, float]]:
    """funnel JSONL → 게이트별 {block, pass, penalty, penalty_sum} 집계.

    "어느 게이트가 실제 최다 fill-block 인가"를 사후 귀속(first-block-wins 로깅 갭 메우기).
    파일 부재/손상 라인은 fail-soft 로 skip. 진단/리포트용(주문경로 비호출).
    """
    p = Path(log_path) if log_path is not None else _funnel_log_path()
    out: Dict[str, Dict[str, float]] = {}
    try:
        if not p.exists():
            return out
        with open(p, "r", encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    rec = json.loads(ln)
                except (ValueError, TypeError):
                    continue
                gate = str(rec.get("gate", "")) or "?"
                outcome = rec.get("outcome")
                if outcome not in _VALID_OUTCOMES:
                    continue
                slot = out.setdefault(gate, {"block": 0.0, "pass": 0.0, "penalty": 0.0, "penalty_sum": 0.0})
                slot[outcome] += 1.0
                if outcome == "penalty":
                    try:
                        slot["penalty_sum"] += float(rec.get("penalty") or 0.0)
                    except (TypeError, ValueError):
                        pass
    except Exception:  # noqa: BLE001 — 진단 집계 실패는 빈 dict
        return out
    return out


__all__ = [
    "PenaltyContribution",
    "ScorePenaltyLedger",
    "quality_penalty",
    "record_funnel",
    "aggregate_funnel",
]
