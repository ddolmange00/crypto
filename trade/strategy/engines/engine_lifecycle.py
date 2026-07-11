"""trade/strategy/engines/engine_lifecycle.py — 엔진 정비 lifecycle 영속 store (Phase 2, 2026-06-13 재설계; W2-S4 이주).

대표님 미션: 엔진 on/off 는 *정비용* — 어떤 엔진 승률이 너무 낮으면 잠시 OFF 해서 매매가 그
엔진을 참조 안 하게 하고, 그동안 보완한 뒤 끝나면 다시 ON. 그래야 다양한 엔진을 부담 없이
계속 추가할 수 있다. 본 모듈은 엔진별 상태를 디스크 영속(atomic) — kill_switch 영속 패턴 미러.

상태(EngineState):
  ACTIVE               정상 가동(평가 + 실발주 경로 포함).
  DISABLED_MAINTENANCE 정비중 — 평가에서 제외(매매가 참조 안 함). 보완 후 ACTIVE 복귀.
  EXPERIMENTAL         실험 — 평가하되 shadow(실발주 X) 의도. 신규/복귀 엔진 검증용.
  AUTO_SUPPRESSED      net-R 자동 억제(EngineHealth) 의도. 수동 검토 후 복귀.

⚠️ 배선 현황(2026-06-13 P4 완료): **두 경로 모두 라이브 배선됨**.
   - DISABLED_MAINTENANCE: 평가에서 제외(bot.py _lifecycle_active_engines / main.py active_subset,
     trade.strategy.registry.active_subset, CRYPTO_ENGINE_LIFECYCLE_FILTER_ENABLED).
   - EXPERIMENTAL/AUTO_SUPPRESSED(is_shadow_only): *평가는 하되 실발주 제외*(shadow) — bot.py
     _shadow_only_exec_filter + main.py partition_shadow(trade.strategy.registry.partition_shadow 공용),
     CRYPTO_ENGINE_SHADOW_EXEC_BLOCK_ENABLED. shadow 신호는 shadow_runner 로 관측 기록(주문 X).
   미등록 엔진의 기본 상태 = ACTIVE → 기본 lifecycle 에서 byte-identical parity.
   영속 파일이 없거나 손상 → 전부 ACTIVE(fail-soft).
"""
from __future__ import annotations

import json
import os
import threading
from typing import Dict, List, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D-2)
from engine.infra.common.atomic_io import atomic_write_json  # R1-4: atomic write SSOT

# ── 상태 상수 ──────────────────────────────────────────────────────
ACTIVE = "ACTIVE"
DISABLED_MAINTENANCE = "DISABLED_MAINTENANCE"
EXPERIMENTAL = "EXPERIMENTAL"
AUTO_SUPPRESSED = "AUTO_SUPPRESSED"

VALID_STATES = frozenset({ACTIVE, DISABLED_MAINTENANCE, EXPERIMENTAL, AUTO_SUPPRESSED})

# 평가에서 아예 제외(인스턴스화/호출 안 함)되는 상태 — "매매가 참조 안 함".
_EXCLUDED_FROM_EVAL = frozenset({DISABLED_MAINTENANCE})
# 평가는 하되 실발주는 막는(shadow) 상태 — 복귀 검증용.
_SHADOW_ONLY = frozenset({EXPERIMENTAL, AUTO_SUPPRESSED})

_DEFAULT_PATH = str(Settings.engine_lifecycle_path)  # 경로 SSOT (DATA_LAYER §5-D-2)
_HISTORY_CAP = 50  # 엔진당 전이 이력 상한(파일 비대 방지)

_LOCK = threading.RLock()
_loaded = False
_loaded_mtime = -1.0  # 마지막 로드 시 파일 mtime — 변경 감지(무재시작 hot-reload)
_state: Dict[str, dict] = {}  # {engine_name: {"state": str, "since_utc": str, "reason": str, "history": [...]}}


def _path() -> str:
    return os.getenv("CRYPTO_ENGINE_LIFECYCLE_PATH", _DEFAULT_PATH)


def _utc_now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def _load() -> None:
    """디스크 → 메모리. 파일 mtime 변경 시 hot-reload(무재시작 정비 반영). 부재/손상 → 빈 dict(전부 ACTIVE)."""
    global _loaded, _state, _loaded_mtime
    p = _path()
    try:
        mtime = os.path.getmtime(p)
    except OSError:
        mtime = -1.0
    if _loaded and mtime == _loaded_mtime:
        return  # 이미 로드 + 파일 무변경 → skip
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            _state = {
                str(k): v for k, v in data.items()
                if isinstance(v, dict) and v.get("state") in VALID_STATES
            }
        else:
            _state = {}
    except (OSError, ValueError):
        _state = {}
    _loaded = True
    _loaded_mtime = mtime


def _persist() -> None:
    """메모리 → 디스크(atomic: .tmp → os.replace). kill_switch 패턴 미러. 자기 write 는 reload 불유발."""
    global _loaded_mtime
    p = _path()
    try:
        atomic_write_json(p, _state, indent=2)  # R1-4 SSOT (mkdir+tmp+os.replace 동일)
        try:
            _loaded_mtime = os.path.getmtime(p)  # 자기 write 를 hot-reload 트리거로 오인 안 하게
        except OSError:
            pass
    except OSError:
        pass  # 영속 실패가 런타임을 깨지 않게(fail-soft) — 메모리 상태는 유지


def get_state(engine_name: str) -> str:
    """엔진 논리명 → 현재 상태(미등록=ACTIVE)."""
    with _LOCK:
        _load()
        rec = _state.get(engine_name)
        if rec and rec.get("state") in VALID_STATES:
            return rec["state"]
    return ACTIVE


def set_state(engine_name: str, state: str, *, reason: str = "") -> bool:
    """엔진 상태 전이 + 영속 + 이력. 유효하지 않은 state 면 False(무변경)."""
    if state not in VALID_STATES or not engine_name:
        return False
    with _LOCK:
        _load()
        prev = _state.get(engine_name, {}).get("state", ACTIVE)
        rec = _state.get(engine_name) or {"history": []}
        hist: List[dict] = list(rec.get("history") or [])
        hist.append({"from": prev, "to": state, "reason": reason, "ts_utc": _utc_now_iso()})
        if len(hist) > _HISTORY_CAP:
            hist = hist[-_HISTORY_CAP:]
        _state[engine_name] = {
            "state": state,
            "since_utc": _utc_now_iso(),
            "reason": reason,
            "history": hist,
        }
        _persist()
    return True


def is_active(engine_name: str) -> bool:
    """평가+실발주 경로에 포함되는가(ACTIVE)."""
    return get_state(engine_name) == ACTIVE


def is_excluded_from_eval(engine_name: str) -> bool:
    """평가에서 아예 제외(정비중) — 매매가 이 엔진을 참조하지 않음."""
    return get_state(engine_name) in _EXCLUDED_FROM_EVAL


def is_shadow_only(engine_name: str) -> bool:
    """평가는 하되 실발주는 막힘(EXPERIMENTAL/AUTO_SUPPRESSED) — 복귀 검증."""
    return get_state(engine_name) in _SHADOW_ONLY


def all_states() -> Dict[str, str]:
    """{engine_name: state} 스냅샷(미등록 엔진 미포함 — 호출부가 ACTIVE 기본 가정)."""
    with _LOCK:
        _load()
        return {k: v.get("state", ACTIVE) for k, v in _state.items()}


def get_record(engine_name: str) -> Optional[dict]:
    """엔진 전체 레코드(state/since/reason/history) 또는 None(미등록)."""
    with _LOCK:
        _load()
        rec = _state.get(engine_name)
        return dict(rec) if rec else None


def _reset_for_test() -> None:
    """테스트 격리용 — 메모리 상태 + loaded 플래그 초기화(파일 미삭제)."""
    global _loaded, _state, _loaded_mtime
    with _LOCK:
        _loaded = False
        _loaded_mtime = -1.0
        _state = {}
