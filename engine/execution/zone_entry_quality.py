"""engine/execution/zone_entry_quality.py — B5C: zone fire-time 보조 진입게이트 (observe v1, 2026-06-15).

ENTRY_CORE_REBUILD §B5C. zone-entry(단일 라이브 경로)가 scan-loop 진입 품질게이트(alt/micro/adx)를
*우회*하던 선재결함 보강. 이 게이트들은 scan-loop 즉시진입(legacy, zone-style서 dead)에만 걸렸고
enqueue 는 상류라 zone 엔 미적용이었다. 본 모듈이 **fire-시점**(execute_signal 직전, fresh snapshot)
에서 per-gate 평가한다.

설계(4-에이전트 패널 task wp33g4olm, verdict=implement_with_caveats):
- **approach=hybrid**: 통합 single-score(ZEQS) 거부(per-gate attribution 손실=학습 §6 오염), legacy
  hard-port 거부(곱연산 pass-rate 붕괴). → 기존 모듈 재사용한 *per-gate attribution* 게이트.
- **observe-first 필수(v1=byte-identical)**: 보유한 게이트 net-EV 데이터는 전부 scan-loop *chase*
  population(project_low_freq_root_cause) — zone(되돌아옴 진입)은 정반대 셋업이라 chase -EV 가 zone
  에 성립한다는 증거 0. enforce 는 zone-cohort(would-block × forward net-R, reconstructor SSOT/paper,
  n≥30) + 음수 net-R + /codex-quant 후 per-gate 승격(0-A wrong-cohort 학습 차단). v1 은 journal 만.
- **polarity 면제(최대 빈도보존)**: adx/micro hard-block 은 reversal/지지반등/contrarian(역추세) zone
  면제 — 이들은 ADX 낮음이 *정상*(저-ADX 차단이 zone 핵심 thesis 사멸). `_is_trend_following(source_engine)`
  SSOT 재사용. ⚠️ **source_engine** 사용(zone signal 은 engine_name='ZoneScenario'·source_engine=원엔진;
  engine_name 넘기면 _TREND_FOLLOWING 미스→전 zone 거짓면제=게이트 무력화).
- **SR 게이트는 본 모듈 밖**: 이미 executor.execute_signal._apply_sr_gate(enforce, .env)로 zone fire 에
  적용 중(대표님 ① HTF unit-trap 충족) — 중복배선 안 함.
- **fail-OPEN**: 게이트 오류는 no-block + loud error(게이트 버그가 전 진입 정지 금지). 차단은 enforce
  모드 게이트의 하드블록일 때만.

순수 read-only(주문 X). 임계 신설 0(기존 모듈 상수 재사용, 0-A).
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict

logger = logging.getLogger(__name__)


def _gate_mode(name: str) -> str:
    """off | observe | enforce. default observe(v1 byte-identical — journal 만, 차단 0)."""
    raw = os.environ.get(name, "observe").strip().lower()
    return raw if raw in ("off", "observe", "enforce") else "observe"


def _is_trend_following(engine: str) -> bool:
    """G2 SSOT 재사용(regime_side_gate._TREND_FOLLOWING). 추세추종 엔진만 adx/micro 대상 —
    reversal/지지반등/contrarian 면제(저-ADX 정상). import 실패→면제(과차단 금지)."""
    try:
        from engine.execution.regime_side_gate import _TREND_FOLLOWING
        return str(engine or "") in _TREND_FOLLOWING
    except Exception:  # noqa: BLE001 — import 드리프트 시 면제(보수)
        return False


def evaluate_zone_aux_gates(signal: Any, snapshot: Any, btc_snapshot: Any) -> Dict[str, Any]:
    """zone fire-시점 alt/micro/adx 보조게이트 평가. v1 observe=byte-identical(차단 0).

    반환 {"block": bool, "block_reason": str, "observe": [{gate,would_block,kind,reason,mode}],
          "source_engine","tier","trend_follow"}. block=True 는 *enforce 모드* 게이트가 하드블록일
    때만(v1 전부 observe → 항상 False). observe 리스트는 cohort/journal 용 would-block 기록.
    """
    side = str(getattr(signal, "side", "") or "").lower()
    symbol = str(getattr(signal, "symbol", "") or "")
    # ⚠️ source_engine (engine_name='ZoneScenario' 아님) — polarity SSOT lookup 정합.
    source_engine = str(getattr(signal, "source_engine", "") or getattr(signal, "engine_name", "") or "")
    observe = []
    enforced_block = False
    enforced_reason = ""

    try:
        from engine.signal.tier_classifier import classify_symbol_tier
        tier = classify_symbol_tier(symbol)
    except Exception:  # noqa: BLE001 — tier 미상은 게이트 graceful(small-alt 정책으로 흡수)
        tier = ""
    trend_follow = _is_trend_following(source_engine)

    # ── alt gate (polarity 무관 — 방향/구조 리스크. BTC tier 는 alt_gate 내부서 auto no-op) ──
    _m = _gate_mode("CRYPTO_ZONE_ALT_GATE_MODE")
    if _m != "off":
        try:
            from engine.signal.alt_gate import evaluate_alt_gate
            _ar = evaluate_alt_gate(signal, snapshot, btc_snapshot)
            _wb = not bool(getattr(_ar, "passed", True))
            _kind = str(getattr(_ar, "block_kind", "") or "")
            observe.append({"gate": "alt", "would_block": _wb, "kind": _kind,
                            "reason": str(getattr(_ar, "block_reason", "") or ""), "mode": _m})
            if _m == "enforce" and _wb:
                enforced_block = True
                enforced_reason = "alt:" + (str(getattr(_ar, "block_reason", "") or _kind))
        except Exception as _e:  # noqa: BLE001 — fail-OPEN(loud)
            logger.error("[zone_aux_gate] alt fail-open %s: %s", symbol, _e)

    # ── micro gate (reversal/지지반등 면제) ──
    _m = _gate_mode("CRYPTO_ZONE_MICRO_GATE_MODE")
    if _m != "off":
        if not trend_follow:
            observe.append({"gate": "micro", "would_block": False, "kind": "",
                            "reason": "exempt:counter_trend", "mode": _m})
        else:
            try:
                from engine.signal.tiered_micro_scorer import check_micro_hard_block
                _micro = getattr(snapshot, "microstructure", None)
                _wb = bool(check_micro_hard_block(_micro, tier, side)) if _micro is not None else False
                observe.append({"gate": "micro", "would_block": _wb, "kind": "micro_hard_block",
                                "reason": "micro_hard_block" if _wb else "", "mode": _m})
                if _m == "enforce" and _wb:
                    enforced_block = True
                    enforced_reason = "micro_hard_block"
            except Exception as _e:  # noqa: BLE001 — fail-OPEN(loud)
                logger.error("[zone_aux_gate] micro fail-open %s: %s", symbol, _e)

    # ── adx gate (reversal/지지반등 면제 — 저-ADX 가 정상인 역추세 zone 보호) ──
    _m = _gate_mode("CRYPTO_ZONE_ADX_GATE_MODE")
    if _m != "off":
        if not trend_follow:
            observe.append({"gate": "adx", "would_block": False, "kind": "",
                            "reason": "exempt:counter_trend", "mode": _m})
        else:
            try:
                from engine.signal.tier_entry_filter import check_adx_tier
                _hb, _sd, _reason = check_adx_tier(snapshot, tier)
                _wb = bool(_hb)
                observe.append({"gate": "adx", "would_block": _wb, "kind": "adx_hard_block",
                                "reason": str(_reason or ""), "mode": _m})
                if _m == "enforce" and _wb:
                    enforced_block = True
                    enforced_reason = str(_reason or "adx_hard_block")
            except Exception as _e:  # noqa: BLE001 — fail-OPEN(loud)
                logger.error("[zone_aux_gate] adx fail-open %s: %s", symbol, _e)

    return {"block": enforced_block, "block_reason": enforced_reason, "observe": observe,
            "source_engine": source_engine, "tier": tier, "trend_follow": trend_follow}


__all__ = ["evaluate_zone_aux_gates"]
