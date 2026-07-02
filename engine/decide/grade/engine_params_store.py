"""engine/decide/grade/engine_params_store.py — Loop B 채택 파라미터 영속 + 소비 (자가발전 R10-4).

⭐ 2026-05-30. R10-3(param_optimizer)가 walk-forward holdout 으로 **채택(accept)** 한 threshold
파라미터를 `data/engine_params.json` 에 영속하고, `threshold_resolver` 가 런타임에 소비한다.
이로써 "엉터리 수치 → backtest 정교화 → 다음날 엔진이 정교화된 수치 사용" 폐회로가 닫힌다.

우선순위 (threshold_resolver._override_from_env):
  env `CRYPTO_TH__<KEY>` (grid·수동, 최우선) > **engine_params.json (학습)** > YAML cell > baseline.

설계:
- **엔트리 geometry(SL/TP·임계) 변경 = 고영향** → `CRYPTO_ENGINE_PARAMS_ENABLED` **default OFF**.
  파일이 없으면 어차피 no-op. 검증 후 Activation Board 로 명시 활성. (weapon_weight=선택보다 고영향이라 보수적.)
- atomic write(tmp+os.replace) — 스케줄러 write ↔ 봇 resolve read 경합 방지.
- **mtime 캐시** — resolve hot-path 에서 매번 파일 read 회피하되, 파일 변경(스케줄러 write) 시
  자동 재로드(cross-process 안전). 봇 재시작 불필요.
- granularity v1: 글로벌 threshold 키 (tier/style/regime 셀 공유). per-cell 은 후속.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D-2)
from engine.infra.common.atomic_io import atomic_write_json  # R1-4: atomic write SSOT

logger = logging.getLogger("crypto.engine.decide.grade.engine_params_store")


def engine_params_path() -> Path:
    return Path(os.environ.get(
        "CRYPTO_ENGINE_PARAMS_PATH",
        str(Settings.engine_params_path),  # 경로 SSOT (DATA_LAYER §5-D-2)
    ))


def engine_params_enabled() -> bool:
    """학습 파라미터 **소비** 활성. 엔트리 geometry 변경 고영향 → default ON (2026-07-02 도리 — 파일 부재 시 no-op, env=0 rollback)."""
    raw = os.environ.get("CRYPTO_ENGINE_PARAMS_ENABLED", "1")  # 2026-07-02 도리: ON(파일 부재=no-op — 생산 배선은 P3)
    if raw is None:
        return False
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _read(p: Path) -> dict:
    if not p.exists():
        return {}
    try:
        payload = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("[engine_params_store] read fail %s: %s", p, exc)
        return {}
    raw = payload.get("params") if isinstance(payload, dict) else None
    return raw if isinstance(raw, dict) else {}


# mtime 캐시 (resolve hot-path 용; 파일 변경 시 자동 재로드)
_cache: dict = {"path": None, "mtime": None, "params": {}}


def _read_cached(p: Path) -> dict:
    try:
        mtime = p.stat().st_mtime if p.exists() else None
    except OSError:
        mtime = None
    if _cache["path"] == str(p) and _cache["mtime"] == mtime:
        return _cache["params"]
    params = _read(p)
    _cache.update(path=str(p), mtime=mtime, params=params)
    return params


def load_engine_params(*, path: Optional[Path] = None) -> dict:
    """현 영속 파라미터 맵 (mtime 캐시). 없으면 빈 dict."""
    return _read_cached(path or engine_params_path())


def save_engine_params(
    params: dict,
    *,
    meta: Optional[dict] = None,
    path: Optional[Path] = None,
) -> None:
    """atomic 저장 (tmp + os.replace)."""
    p = path or engine_params_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "params": {str(k): v for k, v in params.items()},
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "meta": meta or {},
    }
    atomic_write_json(p, payload, indent=2, sort_keys=True)  # R1-4 SSOT (mkdir+tmp+replace 동일)


def get_override(key: str) -> Optional[Any]:
    """학습된 threshold override (enabled 시). 없거나 비활성이면 None.

    threshold_resolver 가 env override 다음 순위로 호출. None 이면 YAML/baseline 사용.
    """
    if not engine_params_enabled():
        return None
    return load_engine_params().get(key)


def _merge_persist(new_params: dict, *, meta: Optional[dict], path: Optional[Path]) -> None:
    p = path or engine_params_path()
    current = _read(p)
    updated = dict(current)
    updated.update(new_params)
    save_engine_params(updated, meta=meta, path=path)


def persist_accepted(result: Any, *, path: Optional[Path] = None) -> bool:
    """단일 OptimizeResult 가 accept 면 best_value 영속(기존값 merge). 미채택 no-op."""
    if not getattr(result, "accepted", False) or getattr(result, "best_value", None) is None:
        return False
    _merge_persist({result.key: result.best_value},
                   meta={"last_key": result.key, "reason": getattr(result, "reason", "")},
                   path=path)
    return True


def persist_accepted_combo(result: Any, *, path: Optional[Path] = None) -> bool:
    """멀티 MultiOptimizeResult 가 accept 면 best_combo(dict) 전체 영속(merge). 미채택 no-op."""
    combo = getattr(result, "best_combo", None)
    if not getattr(result, "accepted", False) or not combo:
        return False
    _merge_persist(dict(combo),
                   meta={"keys": list(getattr(result, "keys", ())), "reason": getattr(result, "reason", "")},
                   path=path)
    return True


__all__ = [
    "engine_params_path",
    "engine_params_enabled",
    "load_engine_params",
    "save_engine_params",
    "get_override",
    "persist_accepted",
    "persist_accepted_combo",
]
