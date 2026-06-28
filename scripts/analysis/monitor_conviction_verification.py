#!/usr/bin/env python3
"""conviction 증거품질 검증 — 축적 모니터(OFFLINE, read-only).

engine_profile 측정/게이팅 디커플(b566642) 이후 봇 재시작분부터, 4개 발화엔진
(CrowdFade/SpotPerpCVD/MaxPainPin/MTFConfluenceSwing)이 *real* key_conditions 로
strength 를 기록하는지 + conviction 변별 재측정에 필요한 closed cohort 가 얼마나 쌓였는지를
관측한다. 매매로직 무변경. 재측정 자체는 experiment_conviction_estimators.py /
analyze_confidence_calibration.py 가 수행(본 스크립트는 readiness 게이지).

사용:
    python3 scripts/monitor_conviction_verification.py
    python3 scripts/monitor_conviction_verification.py --since 2026-06-08T03:28:50

'--since' 미지정 시 봇 재시작 기본 cutoff(POST_CHANGE_DEFAULT) 사용.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원

# 봇이 새 코드(b566642)로 재시작된 시각 — 이 이후 entry_decisions 만 real-key 후보.
POST_CHANGE_DEFAULT = "2026-06-08T03:28:50"

TARGETS = ("CrowdFade", "SpotPerpCVD", "MaxPainPin", "MTFConfluenceSwing")
# 각 엔진의 real(측정프로필) condition key 시그니처 — generic 추출기 키와 구별용.
REAL_KEYS = {
    "CrowdFade": {"div_zscore_extreme", "div_magnitude", "taker_aggression"},
    "SpotPerpCVD": {"cvd_div_zscore", "spot_perp_div_magnitude", "perp_chase_imbalance"},
    "MaxPainPin": {"pin_distance", "expiry_proximity", "oi_conviction"},
    "MTFConfluenceSwing": {"pullback_tightness", "rvol_expansion", "rs_leadership"},
}
GENERIC_KEYS = {"adx_strength", "rsi_room", "trend_align", "volume_surge"}


def _iter_decisions(path: Path):
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield decode_record(json.loads(line))
            except (json.JSONDecodeError, ValueError):
                continue


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="conviction 증거품질 검증 축적 모니터 (OFFLINE)")
    ap.add_argument("--since", default=POST_CHANGE_DEFAULT,
                    help="post-change cutoff ts (이 이후만 real-key 후보)")
    ap.add_argument("--decisions", default=str(Settings.entry_decisions_path))
    args = ap.parse_args(argv)

    dec_path = ROOT / args.decisions if not Path(args.decisions).is_absolute() else Path(args.decisions)
    cutoff = args.since

    n_new = 0
    eng_all = Counter()
    tgt_appear = Counter()
    tgt_real = Counter()       # real key 시그니처 + profile_verified
    tgt_generic = Counter()    # 여전히 generic
    post_change_ids = set()    # 4엔진이 real 로 들어간 decision_id (cohort 추적용)

    for d in _iter_decisions(dec_path):
        if str(d.get("ts") or "") < cutoff:
            continue
        n_new += 1
        did = d.get("decision_id")
        for b in (d.get("bases") or []):
            name = b.get("engine") or b.get("name")
            eng_all[name] += 1
            if name in TARGETS:
                tgt_appear[name] += 1
                keys = set((b.get("conditions") or {}).keys())
                is_real = bool(b.get("profile_verified")) and keys == REAL_KEYS[name]
                if is_real:
                    tgt_real[name] += 1
                    if did:
                        post_change_ids.add(did)
                elif keys == GENERIC_KEYS:
                    tgt_generic[name] += 1

    print(f"═══ conviction 증거품질 검증 — 축적 모니터 (cutoff={cutoff}) ═══")
    print(f"post-change decisions          : {n_new}")
    print(f"engines in post-change bases   : {dict(eng_all.most_common(12))}")
    print("─ 4 발화엔진 real key_conditions 전환 현황 ─")
    print(f"  {'engine':<20}{'appear':>8}{'REAL':>8}{'generic':>9}{'verdict':>14}")
    all_clear = True
    for t in TARGETS:
        ap_n, real_n, gen_n = tgt_appear[t], tgt_real[t], tgt_generic[t]
        if ap_n == 0:
            verdict = "미발화"
        elif gen_n == 0 and real_n > 0:
            verdict = "✅ REAL"
        elif real_n > 0:
            verdict = "혼합(점검)"
            all_clear = False
        else:
            verdict = "❌ generic"
            all_clear = False
        print(f"  {t:<20}{ap_n:>8}{real_n:>8}{gen_n:>9}{verdict:>14}")

    fired = [t for t in TARGETS if tgt_appear[t] > 0]
    print("─ 판정 ─")
    if not fired:
        print("  ⏳ 4엔진 아직 미발화 — 축적 대기(라이브 발화 시 real-key 전환 확인됨).")
    elif all_clear:
        print(f"  ✅ 발화엔진({', '.join(fired)}) 전부 real key_conditions 로 기록 — 전환 검증됨.")
    else:
        print("  ⚠️ 일부 base 가 여전히 generic — 구코드 잔존/혼입 점검 필요.")
    print(f"  post-change real cohort decision_ids: {len(post_change_ids)}")
    print("  (재측정: 이 cohort 가 닫힌 trade 로 충분히 매칭되면 "
          "experiment_conviction_estimators.py / analyze_confidence_calibration.py 재실행.)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
