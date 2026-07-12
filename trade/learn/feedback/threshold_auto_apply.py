"""IMP-097 + 주인님 결정 (2026-05-24): threshold_advisor 제안을 .env에 자동 반영.

⚠️ DEAD: runtime 미배선 (apply_suggestions/rollback_last 의 소비자 0 — live·test·re-export
어디서도 호출 안 함). 자동 .env 갱신 경로는 현재 비활성. Stage-2 재평가 or 제거 대상.

설계:
- `apply_suggestions(suggestions)` — confidence ≥ threshold 제안만 .env 갱신
- `rollback_last(n=1)` — 마지막 N건 변경 되돌리기
- 모든 변경 사항 `data/env_changes.jsonl` 영구 누적 (timestamp + ts + old + new + source + applied)

안전:
- 봇 재시작 시 .env reload — 자동 적용 후 알림에 "재시작 필요" 안내
- confidence 임계 .env로 조정 가능 (`CRYPTO_AUTO_APPLY_MIN_CONFIDENCE` default 0.7)
- 화이트리스트 — 허용된 env_var 만 갱신 (모든 env 변경 X)
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D-2)
from trade.infra.common.time_utils import iso_now_kst

logger = logging.getLogger("crypto.engine.learn.ai_native.threshold_auto_apply")


_ENV_PATH = Path("/Users/ljm/CRYPTO_PROJECT/.env")
_CHANGES_PATH = Settings.env_changes_path  # 경로 SSOT (DATA_LAYER §5-D-2)

# 화이트리스트 — Ollama 가 자동 변경 가능한 env_var 만 허용.
# 안전상: 거래 모드, 키, 백테스트 옵션 등은 자동 변경 금지.
_ALLOWED_ENV_VARS: set[str] = {
    "CRYPTO_SMALL_ALT_VOL_MIN_RVOL",
    "CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED",
    "CRYPTO_VOLUME_GATE_PERCENTILE",
    "CRYPTO_REVERSE_EXIT_MIN_SCORE",
    "CRYPTO_BREAKEVEN_R_MULTIPLE",
    "CRYPTO_AINC_MIN_AGREE_CONF",
    "CRYPTO_AINC_SC_TEMPERATURE",
    # 추후 advisor 가 제안 가능한 항목 추가 시 여기 확장
}


def min_confidence() -> float:
    """자동 적용 confidence 임계 (env override)."""
    try:
        v = float(os.environ.get("CRYPTO_AUTO_APPLY_MIN_CONFIDENCE", "0.7"))
        return max(0.0, min(1.0, v))
    except (TypeError, ValueError):
        return 0.7


def _read_env_lines() -> list[str]:
    if not _ENV_PATH.exists():
        return []
    try:
        return _ENV_PATH.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError as exc:
        logger.warning("[auto_apply] .env read fail: %s", exc)
        return []


def _write_env_lines(lines: list[str]) -> bool:
    try:
        _ENV_PATH.write_text("".join(lines), encoding="utf-8")
        return True
    except OSError as exc:
        logger.warning("[auto_apply] .env write fail: %s", exc)
        return False


def _find_env_value(env_var: str, lines: list[str]) -> Optional[str]:
    """현재 .env 의 env_var 값. 주석 내 라인은 제외."""
    pattern = re.compile(rf"^\s*{re.escape(env_var)}\s*=\s*(.*?)(\s*#.*)?$")
    for line in lines:
        if line.lstrip().startswith("#"):
            continue
        m = pattern.match(line.rstrip("\n"))
        if m:
            return m.group(1).strip()
    return None


def _update_env_var(env_var: str, new_value: str, lines: list[str]) -> tuple[list[str], bool]:
    """env_var 갱신. 라인 존재 시 in-place 교체. 없으면 끝에 append.

    Returns: (new_lines, replaced_existing?)
    """
    pattern = re.compile(rf"^(\s*{re.escape(env_var)}\s*=\s*)(.*?)(\s*#.*)?$")
    out = []
    replaced = False
    for line in lines:
        # 주석 라인은 그대로
        if line.lstrip().startswith("#"):
            out.append(line)
            continue
        m = pattern.match(line.rstrip("\n"))
        if m and not replaced:
            indent = ""
            comment = m.group(3) or ""
            ending = "\n" if line.endswith("\n") else ""
            out.append(f"{m.group(1)}{new_value}{comment}{ending}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        # 끝에 append (개행 보장)
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
        out.append(f"{env_var}={new_value}  # auto-applied by threshold_advisor\n")
    return out, replaced


def _append_change(change: dict) -> None:
    try:
        _CHANGES_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _CHANGES_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(change, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        logger.warning("[auto_apply] change log fail: %s", exc)


def apply_suggestions(suggestions: list[dict], *, min_conf: Optional[float] = None) -> dict[str, Any]:
    """advisor 제안 list → .env 자동 적용.

    - confidence < min_conf: skip (logged)
    - env_var ∉ whitelist: skip (logged)
    - suggested_value parse 실패: skip
    """
    threshold = min_conf if min_conf is not None else min_confidence()
    lines = _read_env_lines()
    applied: list[dict] = []
    skipped: list[dict] = []

    for s in suggestions:
        if not isinstance(s, dict):
            continue
        env_var = s.get("env_var", "")
        new_val = s.get("suggested_value")
        try:
            conf = float(s.get("confidence", 0))
        except (TypeError, ValueError):
            conf = 0.0
        if env_var not in _ALLOWED_ENV_VARS:
            skipped.append({**s, "skip_reason": f"env_var not whitelisted: {env_var}"})
            continue
        if conf < threshold:
            skipped.append({**s, "skip_reason": f"confidence {conf} < {threshold}"})
            continue
        if new_val is None or new_val == "":
            skipped.append({**s, "skip_reason": "empty suggested_value"})
            continue
        # value 정규화
        new_str = str(new_val).strip()
        old_val = _find_env_value(env_var, lines)
        if old_val == new_str:
            skipped.append({**s, "skip_reason": "no-op (값 동일)"})
            continue
        # 적용
        lines, replaced = _update_env_var(env_var, new_str, lines)
        applied.append({
            "env_var": env_var,
            "old": old_val,
            "new": new_str,
            "confidence": conf,
            "replaced_existing": replaced,
            "reasoning": s.get("reasoning", ""),
            "evidence": s.get("evidence", ""),
        })

    if applied:
        if not _write_env_lines(lines):
            return {"ok": False, "error": "write_fail", "applied": [], "skipped": skipped}
        ts = iso_now_kst()
        for c in applied:
            _append_change({
                "ts": ts,
                "action": "apply",
                "source": "threshold_advisor",
                **c,
            })

    return {
        "ok": True,
        "applied": applied,
        "skipped": skipped,
        "restart_needed": bool(applied),
    }


def rollback_last(n: int = 1) -> dict[str, Any]:
    """마지막 N건 자동 적용 변경 되돌리기.

    이력 jsonl 에서 마지막 N건의 `action='apply'` 찾기 → .env 의 env_var를 old 값으로 복원 →
    이력에 `action='rollback'` 기록.
    """
    if not _CHANGES_PATH.exists():
        return {"ok": False, "error": "no_history"}
    history: list[dict] = []
    try:
        with _CHANGES_PATH.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    history.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        return {"ok": False, "error": f"read_fail: {exc}"}

    # 가장 최근 apply 부터 역순 — rollback 되지 않은 것
    applied_active = [
        h for h in history if h.get("action") == "apply"
    ]
    rolled_env_vars = {
        h.get("env_var") for h in history if h.get("action") == "rollback"
    }
    # 같은 env_var 가 여러 번 apply 됐으면 최신 active 만 남김
    pending: list[dict] = []
    seen: set[str] = set()
    for h in reversed(applied_active):
        ev = h.get("env_var")
        if not ev or ev in seen:
            continue
        seen.add(ev)
        if ev in rolled_env_vars:
            continue
        pending.append(h)
    if not pending:
        return {"ok": False, "error": "no_active_apply_to_rollback"}

    targets = pending[:n]
    lines = _read_env_lines()
    restored: list[dict] = []
    for t in targets:
        ev = t["env_var"]
        old = t.get("old")
        if old is None or old == "":
            # 원래 없었던 항목 — 라인 제거
            pattern = re.compile(rf"^\s*{re.escape(ev)}\s*=")
            lines = [l for l in lines if not pattern.match(l)]
            restored.append({"env_var": ev, "action": "removed"})
        else:
            lines, _r = _update_env_var(ev, str(old), lines)
            restored.append({"env_var": ev, "restored_to": old})
    if not _write_env_lines(lines):
        return {"ok": False, "error": "write_fail"}
    ts = iso_now_kst()
    for t in targets:
        _append_change({
            "ts": ts,
            "action": "rollback",
            "env_var": t["env_var"],
            "rolled_to": t.get("old"),
            "rolled_from": t.get("new"),
        })
    return {"ok": True, "restored": restored, "n": len(restored), "restart_needed": True}


def load_change_history(limit: int = 20) -> list[dict]:
    if not _CHANGES_PATH.exists():
        return []
    out: list[dict] = []
    try:
        with _CHANGES_PATH.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return out[-limit:]


def format_changes_for_telegram(history: list[dict]) -> str:
    if not history:
        return "📭 .env 자동 변경 이력 없음"
    lines = [f"📜 <b>.env 자동 변경 이력 ({len(history)}건)</b>\n"]
    for h in history:
        ts = h.get("ts", "?")[:19].replace("T", " ")
        action = h.get("action", "?")
        ev = h.get("env_var", "?")
        if action == "apply":
            lines.append(
                f"➕ {ts}  <code>{ev}</code>: {h.get('old')} → <b>{h.get('new')}</b>  (conf={h.get('confidence')})"
            )
            if h.get("reasoning"):
                lines.append(f"   💬 {h['reasoning'][:120]}")
        elif action == "rollback":
            lines.append(
                f"⏮ {ts}  <code>{ev}</code>: {h.get('rolled_from')} ⏎ <b>{h.get('rolled_to')}</b>"
            )
    return "\n".join(lines)
