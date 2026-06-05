"""IMP-373 — 프로덕션 데이터에서 pytest 오염 행 제거 (1회성 정리, 감사용).

대상:
  1) data/ai_native_actions.jsonl — `_MockPosition(entry=67500, sl=66800)` 로 실제
     orchestrator 를 돌린 테스트가 하드코딩 fallback 으로 남긴 행 (strict predicate).
  2) data/response_log.jsonl — MagicMock join 키가 누출된 테스트 행.

안전장치:
  - 실행 전 타임스탬프 백업(data/backups/imp373_<ts>/) 생성.
  - 원자 rewrite(tmp + os.replace) — 라이브 봇이 per-call open-append 라 다음 append 는
    새 파일을 재오픈하므로 안전(rewrite 윈도우 중 append 1건만 이론상 유실 가능 → 백업 보존).
  - 보존 검증: 정리 후 (실행 후 남은 행) == (정리 전 총행 − 매칭행) 인지 확인.
  - --apply 없으면 dry-run(카운트만, 파일 무변경).

사용:
  python3 scripts/clean_imp373_contamination.py            # dry-run
  python3 scripts/clean_imp373_contamination.py --apply    # 실제 정리
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path("/Users/ljm/CRYPTO_PROJECT")
ACTION_JOURNAL = ROOT / "data" / "ai_native_actions.jsonl"
RESPONSE_LOG = ROOT / "data" / "response_log.jsonl"


def _kst_ts() -> str:
    return datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d_%H%M%S")


def _is_contaminated_action(line: str) -> bool:
    """ai_native_actions strict predicate (Codex thread 019e98fe 잠금)."""
    try:
        d = json.loads(line)
    except (ValueError, TypeError):
        return False  # 파싱 불가 행은 건드리지 않음
    if d.get("symbol") != "BTCUSDT":
        return False
    if d.get("pair_id") or d.get("decision_id"):
        return False  # 프로덕션 링크 있으면 실데이터 — 보존
    cm = d.get("context_meta") or {}
    rb = cm.get("r_basis") or {}
    rm = cm.get("regime_metadata") or {}
    def near(a, b):
        try:
            return abs(float(a) - b) < 1e-4
        except (TypeError, ValueError):
            return False
    return (
        near(rb.get("initial_entry_price"), 67500.0)
        and near(rb.get("initial_stop_loss"), 66800.0)
        and near(rb.get("strategy_r"), 1.4286)
        and cm.get("scenario") == "BASELINE_FALLBACK"
        and rm.get("current") == "unknown"
        and rm.get("source") == "derived_from_scenario"
    )


def _is_contaminated_response(line: str) -> bool:
    """response_log: MagicMock 누출 행 (실데이터엔 절대 없는 문자열)."""
    return "MagicMock" in line


def clean_file(path: Path, predicate, backup_dir: Path, apply: bool) -> tuple[int, int]:
    if not path.exists():
        print(f"  SKIP {path.name}: 파일 없음")
        return (0, 0)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    total = len(lines)
    keep = [ln for ln in lines if not predicate(ln)]
    removed = total - len(keep)
    print(f"  {path.name}: 총 {total}행, 오염 매칭 {removed}행, 보존 {len(keep)}행")
    if not apply:
        return (total, removed)
    backup_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, backup_dir / path.name)
    tmp = path.with_suffix(path.suffix + ".cleantmp")
    tmp.write_text("".join(keep), encoding="utf-8")
    os.replace(tmp, path)  # 원자 교체
    # 보존 검증
    after = len(path.read_text(encoding="utf-8").splitlines())
    expected = total - removed
    ok = "OK" if after == expected else f"⚠️ MISMATCH (after={after}, expected={expected})"
    print(f"    → 정리완료. 백업={backup_dir / path.name} | 보존검증 {ok}")
    return (total, removed)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="실제 정리 (없으면 dry-run)")
    args = ap.parse_args()

    mode = "APPLY" if args.apply else "DRY-RUN"
    backup_dir = ROOT / "data" / "backups" / f"imp373_{_kst_ts()}"
    print(f"[IMP-373 cleanup] mode={mode}")
    print("ai_native_actions.jsonl (strict 67500 fixture):")
    clean_file(ACTION_JOURNAL, _is_contaminated_action, backup_dir, args.apply)
    print("response_log.jsonl (MagicMock 누출):")
    clean_file(RESPONSE_LOG, _is_contaminated_response, backup_dir, args.apply)
    if not args.apply:
        print("\n(dry-run — 변경 없음. 실제 정리하려면 --apply)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
