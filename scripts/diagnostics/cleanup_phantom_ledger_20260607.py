#!/usr/bin/env python3
"""phantom/orphan ledger cleanup (2026-06-07).

대상: data/trade_log.json 의 pair_id=null 18행을 **id exact-match** 로만 제거.
  - 1행: ef0a5960 = paper venue 테스트 phantom opener(signal=TestEngine). ledger-audit
    유일 orphan_position + 유일 차트 phantom marker.
  - 17행: 2026-05-24/25 binance_virtual close-side 고아 레그(note=partial/full_close,
    opener 링크 유실). reconstructor 가 pair_id=None 으로 skip → 학습/KPI inert.

근거(검증됨): position_reconstructor.reconstruct_positions 는 pair_id=None closer(line 240-242)
와 pair_id=None opener(line 256-291)를 closed/학습 cohort 에서 제외 → 18행 전부 SSOT inert.
삭제 효과 = (a) phantom orphan_position 경고 제거 (b) TestEngine raw chart/stat 제거 + 사소한
raw 진단값(n_total 442→424) 변동. 학습/KPI/Kelly/risk/gate/suppression/self_evolution/
calibration/attribution 불변(전후 reconstructor stats assert 로 강제).

봇 라이브 동시-write 안전: repair_trade_log_*.py 와 동일 race-guard(read 후 mtime 변경 시 abort)
+ atomic tmp.replace. 기존행 순서·내용·포맷(indent=2, ensure_ascii=False = trade_logger 와 동일)
완전 보존(18행 제거 외 무변경).

DRY-RUN 기본. 적용은 --apply.
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from engine.learn.review.position_reconstructor import reconstruct_positions, clean_stats  # noqa: E402

PATH = Path(__file__).resolve().parent.parent.parent / "data" / "trade_log.json"

# 제거 대상 18 id (전부 pair_id=null — 직접 검증된 집합)
TARGET_IDS = [
    "7d2ae32b", "b2e43ff2", "922dca46", "7d241ea7", "29ba67f8", "1048e14d",
    "ec86f0db", "581db6c1", "cc050422", "b1dcce63", "d13e3489", "1438b2a9",
    "d04de07a", "df37fbe1", "7fca8daf", "069697d0", "8020256d", "ef0a5960",
]


def _recon_fingerprint(trades: list) -> dict:
    """학습/KPI SSOT 의 불변 지문(전후 동일해야 함)."""
    fp = {}
    for venue in (None, "paper", "binance_virtual"):
        r = reconstruct_positions(trades, venue=venue)
        st = clean_stats(r.positions)
        key = venue or "all"
        fp[key] = {
            "n_closed": r.n_closed(),
            "n_quarantined": len(r.quarantined),
            "n_open_partials": len(r.open_partials),
            "sum_open_partials_net": round(sum(p.net_realized for p in r.open_partials), 8),
            "total_net_pnl": st.get("total_net_pnl"),
            "avg_net_r": st.get("avg_net_r"),
            "win_rate": st.get("win_rate"),
            "profit_factor": st.get("profit_factor"),
        }
        # closed cohort engine 귀속(attribution surface)도 지문에 포함
        fp[key]["closed_engine_counts"] = dict(Counter(p.signal for p in r.positions))
    return fp


def main(apply: bool) -> None:
    if not PATH.exists():
        sys.exit(f"ABORT: {PATH} 없음")
    mtime0 = PATH.stat().st_mtime
    rows = json.loads(PATH.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        sys.exit("ABORT: trade_log.json 이 list 가 아님")

    target_set = set(TARGET_IDS)
    if len(target_set) != len(TARGET_IDS):
        sys.exit("ABORT: TARGET_IDS 내부 중복")

    # by_id + 중복 id 탐지
    id_counts = Counter(str(r.get("id")) for r in rows if isinstance(r, dict))
    dup_targets = [tid for tid in TARGET_IDS if id_counts.get(tid, 0) > 1]
    if dup_targets:
        sys.exit(f"ABORT: 대상 id 중복 존재 {dup_targets} — 수동 확인 필요")

    # GUARD 1: 18개 모두 존재
    missing = [tid for tid in TARGET_IDS if id_counts.get(tid, 0) == 0]
    if missing:
        sys.exit(f"ABORT: 대상 id 누락 {missing} — 봇이 변경했거나 이미 정리됨")

    # GUARD 2: 대상 18행 전부 pair_id=null (paired 행은 절대 삭제 안 함)
    by_id = {str(r.get("id")): r for r in rows if isinstance(r, dict)}
    not_null = [tid for tid in TARGET_IDS if by_id[tid].get("pair_id") is not None]
    if not_null:
        sys.exit(f"ABORT: 대상 중 pair_id!=null 존재 {not_null} — paired 행, 삭제 거부")

    # GUARD 3: 다른 어떤 행도 18 id 를 pair_id 로 참조하지 않음(고아 closer 끊김 확인)
    referencing = sorted({
        str(r.get("id")) for r in rows
        if isinstance(r, dict) and str(r.get("pair_id")) in target_set
    })
    if referencing:
        sys.exit(f"ABORT: {referencing} 가 대상 id 를 pair_id 로 참조 — 삭제 시 페어 깨짐")

    # 전 reconstructor 지문
    fp_before = _recon_fingerprint(rows)

    # 18행 제거(순서/내용/포맷 보존, 그 외 무변경)
    new_rows = [r for r in rows if not (isinstance(r, dict) and str(r.get("id")) in target_set)]
    removed = len(rows) - len(new_rows)

    # GUARD 4: 정확히 18행만 제거
    if removed != len(TARGET_IDS):
        sys.exit(f"ABORT: 제거 {removed} != 기대 {len(TARGET_IDS)}")
    if any(isinstance(r, dict) and str(r.get("id")) in target_set for r in new_rows):
        sys.exit("ABORT: 제거 후에도 대상 id 잔존")

    # 후 reconstructor 지문
    fp_after = _recon_fingerprint(new_rows)

    # GUARD 5: 학습/KPI SSOT 불변 (핵심 안전 불변식)
    if fp_before != fp_after:
        diff = {k: (fp_before[k], fp_after[k]) for k in fp_before if fp_before[k] != fp_after[k]}
        sys.exit(f"ABORT: reconstructor SSOT 가 변동됨(학습/KPI 오염 위험) — diff={json.dumps(diff, ensure_ascii=False)}")

    print(f"rows: {len(rows)} -> {len(new_rows)} (제거 {removed})")
    print(f"pair_id=null 잔존: {sum(1 for r in new_rows if isinstance(r, dict) and r.get('pair_id') is None)}")
    print(f"ef0a5960 잔존: {any(isinstance(r, dict) and r.get('id')=='ef0a5960' for r in new_rows)}")
    print("reconstructor SSOT 불변 확인: OK (all/paper/binance_virtual n_closed·net_pnl·engine_counts 동일)")
    print(f"  all      n_closed={fp_after['all']['n_closed']} net_pnl={fp_after['all']['total_net_pnl']}")
    print(f"  paper    n_closed={fp_after['paper']['n_closed']} net_pnl={fp_after['paper']['total_net_pnl']}")
    print(f"  bvirtual n_closed={fp_after['binance_virtual']['n_closed']} net_pnl={fp_after['binance_virtual']['total_net_pnl']}")

    if not apply:
        print("\n[DRY-RUN] --apply 로 실제 기록.")
        return

    # 적용 직전 백업(타임스탬프)
    ts = time.strftime("%Y%m%dT%H%M%S")
    backup = PATH.with_name(f"trade_log.bak_phantom_cleanup_apply_{ts}.json")
    backup.write_text(PATH.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"\n백업: {backup}")

    # race guard: read 이후 봇이 trade_log 를 건드렸으면 abort(덮어쓰기 방지)
    if PATH.stat().st_mtime != mtime0:
        sys.exit("ABORT: trade_log.json 이 read 이후 변경됨(봇 동시 write) — 재실행 필요")

    tmp = PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(new_rows, ensure_ascii=False, indent=2), encoding="utf-8")
    # 최종 원자 교체 직전 한 번 더 race 확인(TOCTOU 최소화)
    if PATH.stat().st_mtime != mtime0:
        tmp.unlink(missing_ok=True)
        sys.exit("ABORT: race(write 직전 변경) — 재실행 필요")
    tmp.replace(PATH)
    print(f"✅ APPLIED → {PATH}")


if __name__ == "__main__":
    main(apply="--apply" in sys.argv)
