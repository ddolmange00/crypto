#!/usr/bin/env python3
"""엔진 페어 상관(ρ̂) 추정 맵 빌더 — honest-consensus N_eff 의 선결조건 (B6 consensus design).

근본(왜 필요한가):
  honest-consensus(다근거 합의) 의 "유효 N" 공식
      N_eff = N / (1 + (N-1)·ρ̄)
  은 엔진 페어별 상관 ρ̂ 를 입력으로 요구한다. 현재 ρ̂ 추정기가 *전무*(no
  ``data/engine_corr_map.json``, no estimator) → B6 consensus sizing 이 이 선결조건에
  막혀 있다. 본 빌더가 그 0-coverage 갭을 메운다.

데이터(SSOT):
  ``data/entry_decisions.jsonl`` (대용량 ~360MB) 의 진입 결정마다 ``bases`` =
  ``[{engine, tf, side, score, conditions, strength}, ...]`` (그 결정에 동시 발화한 후보
  엔진 집합)을 기록한다. 본 빌더는 파일을 **스트리밍**(라인 단위 — 360MB 를 메모리에 통째로
  올리지 않음)하며 엔진 *페어* 별로:
    (a) 동시발화 빈도   = 같은 결정의 bases 에 두 엔진이 함께 등장한 횟수
    (b) 동시발화 시 방향(side)-일치율 = 함께 발화했을 때 같은 side(long/short)인 비율
  를 집계한다. 페어 수 = 엔진 17개 → ≤136 → 집계 메모리는 파일 크기와 무관(상수).

방출 지표(per pair) — 서로 *다른 양*이므로 혼동 금지(Codex /codex-quant 2026-06-15 S1):
    side_corr   = 2·side_agreement − 1                          ∈ [-1, 1]
        = *조건부* 방향 상관(동시발화 전제). consensus N_eff 의 **올바른 페어 상관 입력**
          (vote 안에선 co-fire 는 이미 조건 → 남는 건 '방향 일치=중복').  ← .consumption.n_eff_input
    phi         = (n_ab·n − n_a·n_b)/√(n_a·n_b·(n−n_a)·(n−n_b))  ∈ [-1, 1]
        = *무조건* 동시발화 상관(base-rate 보정). ⚠️ Breakdown(57% 발화) 처럼 흔한 엔진은
          base-rate 지배 → 同 side 라도 phi 음수 가능(예: Breakdown+LSR phi≈-0.38). N_eff 입력 부적합.
    cofire_norm = n_ab / min(n_a, n_b)                          ∈ [0, 1]
        = overlap/containment 계수(Szymkiewicz–Simpson). **상관 아님** — 희소 엔진이 흔한 엔진에
          nested 면 1. 한 엔진의 다른 엔진 내 포함도.
    rho_hat     = cofire_norm × side_agreement                  ∈ [0, 1]  ← task-명세 headline proxy
    rho_signed  = cofire_norm × side_corr                       ∈ [-1, 1] ← proxy(containment-shrunk)
  ⚠️ rho_hat/rho_signed 는 task 명세 proxy(containment 로 shrink)지 textbook 상관이 아니다.
     N_eff 에 *상관*이 필요하면 side_corr 를 쓰고, phi 는 base-rate 진단용으로만 본다(.consumption 참조).

⚠️ N_eff 폭발 위험(소비자 필수 가드):
    N_eff = N/(1+(N-1)·ρ̄) 의 분모는 ρ̄ = -1/(N-1) 에서 0 → N_eff 폭발/음수. ρ̄(클러스터 평균)가
    음수(엔진 반대방향)면 소비자는 ρ̄ 를 [0,1) 또는 max(ρ̄, -1/(N-1)+ε) 로 **반드시 클램프**할 것.
    본 빌더는 ρ̂ 만 산출(N_eff 미계산). rho_bar* 는 *느슨한 요약*(min_cofire=5 Bernoulli 불안정) —
    사이징은 per-pair lookup + min_cofire≥20~30 권장.

검증(known prior, 직접 관측):
  day×scalp bearish-fade 클러스터 — Breakdown + (LongShortRatio*/LiquidityGap/AlBrooks2nd) 가
  수백회 동시발화 + ~100% 同 short → cofire_norm≈1, side_agreement≈1 → rho_hat≈1 (redundant,
  분산효과 0). 희소 엔진이 거의 항상 Breakdown 과 함께만 발화하므로 cofire_norm=n_ab/min(n_a,n_b)≈1.
    --tail 5000 실측: LiquidityGap 0.968 / LongShortRatioFlatFunding 0.808 / AlBrooks2nd 1.000 → 고-ρ 재현.

⚠️ window-sensitivity(중요 — B6 가 반드시 인지):
  cofire_norm = n_ab/min(n_a,n_b) 는 *집계 window* 에 의존한다. 같은 LSR-fade 페어라도
  최근 tail(LSR 이 거의 Breakdown 과만 발화)에서는 ≈1, 전체 history(LSR 이 53k 회 독립 발화)
  에서는 ≈0.23 으로 떨어진다 — 둘 다 *맞다*(window 별 진짜 containment). side_agreement 는
  양쪽 모두 1.0(방향은 항상 일치). 따라서 consensus N_eff 는 *관련 window*(보통 최근/forward)
  로 빌드한 맵을 써야 한다 → ``scope`` 메타로 어떤 window 인지 표기. enforce 전 window 선택은
  /codex-quant 에서 확정.

⚠️ 정직(이게 *Pearson ρ* 가 아닌 이유 — /codex-quant 대비):
  · 미발화를 0 이 아닌 "부재"로 취급 → 전체 시계열 Pearson 이 아닌 *동시발화 조건부* proxy.
  · co-fire 모집단 = "이미 결정의 후보(bases)로 진입한" 엔진들 → upstream selection 에
    조건부(약한 conditioning). lookahead-free(동시점 bases 만 사용, 미래 미참조).
  · 희소 페어는 표본부족 → ``--min-cofire`` 게이트 미만은 ``low_confidence=true`` 표식 +
    ρ̄ 집계 제외. enforce(consensus sizing) 는 본 맵 freeze 후 별도 검증 + /codex-quant 후.

Read-only(봇 로직·.env 무변경 — 순수 산출물). build_eligibility_map.py 스타일.
Usage:
  python3 scripts/build_engine_corr_map.py                 # 전체 스트리밍
  python3 scripts/build_engine_corr_map.py --tail 5000     # 최근 N 결정만 (bounded mem)
  python3 scripts/build_engine_corr_map.py --min-cofire 10 --json --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
from engine.learn.review.entry_decision_codec import decode_record  # noqa: E402  E: 슬림 context 복원

ENTRY_DECISIONS = Settings.entry_decisions_path
_OUT_PATH = ROOT / "data" / "engine_corr_map.json"

_PAIR_SEP = "+"  # 엔진명은 CamelCase alnum → '+' 충돌 없음 (prior 표기 "Breakdown+LSR" 정합)


def _iter_lines(path: Path, tail: int = 0, limit: int = 0):
    """파일을 스트리밍 — 360MB 를 통째로 올리지 않는다.

    tail>0  : 마지막 N 라인만 (deque(maxlen) = 파일은 스트리밍, 메모리는 O(N)).
    limit>0 : 앞에서 N 라인 처리 후 조기 종료.
    그 외   : 전체를 라인 단위로 흘려보냄.
    """
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        if tail and tail > 0:
            yield from deque(f, maxlen=tail)
            return
        for i, line in enumerate(f):
            if limit and i >= limit:
                return
            yield line


def _phi(n_ab: int, n_a: int, n_b: int, n: int):
    """이진 발화 indicator(X_a∈{0,1}, X_b∈{0,1})의 Pearson 상관(= φ 계수) ∈[-1,1].

    φ = (n_ab·n − n_a·n_b) / sqrt(n_a·n_b·(n−n_a)·(n−n_b)).
    = "두 엔진이 *우연 기대치보다* 더/덜 함께 발화하는가"의 *무조건* 상관(base-rate 보정).
    ⚠️ Breakdown(발화율 57%) 처럼 흔한 엔진은 동시발화가 base-rate → φ 가 음수로 나올 수 있다
       (예: Breakdown+LSR φ≈-0.38, 同 side 라도). 한 엔진이 모든 결정에서 발화(n_a==n)하면 분모 0 → None.
    """
    if n <= 0:
        return None
    denom_sq = n_a * n_b * (n - n_a) * (n - n_b)
    if denom_sq <= 0:
        return None
    return (n_ab * n - n_a * n_b) / (denom_sq ** 0.5)


def _engines_in_decision(bases) -> dict:
    """결정의 bases → {engine: {"side": .., "tf": ..}} (결정 내 엔진 중복 제거).

    페어는 결정당 1회 카운트 → 엔진 발화수/tf/side 모두 *결정당 deduped* 로 일관 집계.
    같은 결정에서 한 엔진이 상충 side 로 두 번 등장하면 *첫* 발화 유지(관측상 0건이나 방어적).
    side 미상('' / None)은 그대로 보존 → side_agreement 분모에서만 제외.
    """
    seen: dict = {}
    if not isinstance(bases, list):
        return seen
    for el in bases:
        if not isinstance(el, dict):
            continue
        eng = el.get("engine")
        if not eng or eng in seen:
            continue
        seen[eng] = {"side": el.get("side"), "tf": el.get("tf")}
    return seen


def build(path: Path = ENTRY_DECISIONS, min_cofire: int = 5,
          tail: int = 0, limit: int = 0) -> dict:
    """entry_decisions.jsonl 스트리밍 → 엔진 페어 ρ̂ 맵."""
    eng_fires: Counter = Counter()                 # 엔진 단독 발화수 n_a
    eng_tf: dict = defaultdict(Counter)            # 엔진별 tf 분포(맥락)
    eng_side: dict = defaultdict(Counter)          # 엔진별 side 분포(맥락)
    pair_cofire: Counter = Counter()               # n_ab (결정당 1회)
    pair_side_known: Counter = Counter()           # 두 side 모두 알려진 동시발화수
    pair_same_side: Counter = Counter()            # 그 중 같은 side
    pair_side_mode: dict = defaultdict(Counter)    # 같은 side 일 때의 side 분포(dominant_side)

    n_lines = 0
    n_parsed = 0
    n_with_bases = 0
    n_with_cofire = 0
    first_ts = None   # 소비된 window 의 watermark(첫 결정 ts) — entry_decisions 는 append 순서.
    last_ts = None    # 마지막 결정 ts. tail/limit 면 그 window 의 경계.

    for line in _iter_lines(path, tail=tail, limit=limit):
        n_lines += 1
        line = line.strip()
        if not line:
            continue
        try:
            rec = decode_record(json.loads(line))
        except json.JSONDecodeError:
            continue
        n_parsed += 1
        present = _engines_in_decision(rec.get("bases"))
        if not present:
            continue
        n_with_bases += 1
        ts = rec.get("ts")
        if ts:
            if first_ts is None:
                first_ts = ts
            last_ts = ts
        # 결정당 deduped 로 발화수/tf/side 일괄 집계 (페어 카운트와 동일 모집단).
        for eng, meta in present.items():
            eng_fires[eng] += 1
            eng_tf[eng][meta["tf"]] += 1
            eng_side[eng][meta["side"]] += 1

        engs = sorted(present)
        if len(engs) >= 2:
            n_with_cofire += 1
            for i in range(len(engs)):
                for j in range(i + 1, len(engs)):
                    a, b = engs[i], engs[j]
                    key = (a, b)
                    pair_cofire[key] += 1
                    sa, sb = present[a]["side"], present[b]["side"]
                    if sa and sb:
                        pair_side_known[key] += 1
                        if sa == sb:
                            pair_same_side[key] += 1
                            pair_side_mode[key][sa] += 1

    pairs: dict = {}
    dropped = 0
    rho_vals = []
    rho_signed_vals = []
    side_corr_vals = []
    for key, n_ab in pair_cofire.items():
        a, b = key
        n_a, n_b = eng_fires[a], eng_fires[b]
        denom_min = min(n_a, n_b)
        cofire_norm = (n_ab / denom_min) if denom_min > 0 else 0.0
        denom_union = n_a + n_b - n_ab
        jaccard = (n_ab / denom_union) if denom_union > 0 else 0.0
        known = pair_side_known[key]
        same = pair_same_side[key]
        side_agreement = (same / known) if known > 0 else None
        # φ = 무조건 동시발화 상관(base-rate 보정, [-1,1]). 모집단 = bases 보유 결정.
        phi = _phi(n_ab, n_a, n_b, n_with_bases)
        if side_agreement is None:
            # side 정보가 전혀 없는 페어(관측상 없음) → ρ̂/side_corr 산출 불가, 보수적 None.
            rho_hat = None
            rho_signed = None
            side_corr = None
        else:
            # side_corr = *조건부* 방향 상관(동시발화 전제, [-1,1]) = consensus N_eff 의 올바른 입력.
            # rho_hat/rho_signed 모두 *raw* side_agreement 로 산출(rounding-order 일관 — round 는 표시값만).
            side_corr = round(2.0 * side_agreement - 1.0, 4)
            rho_hat = round(cofire_norm * side_agreement, 4)
            rho_signed = round(cofire_norm * (2.0 * side_agreement - 1.0), 4)
        dominant = pair_side_mode[key].most_common(1)[0][0] if pair_side_mode[key] else None
        low_conf = n_ab < min_cofire
        if low_conf:
            dropped += 1
        elif rho_hat is not None:
            rho_vals.append(rho_hat)
            rho_signed_vals.append(rho_signed)
            side_corr_vals.append(side_corr)
        pairs[f"{a}{_PAIR_SEP}{b}"] = {
            "a": a,
            "b": b,
            "cofire": n_ab,
            "a_fires": n_a,
            "b_fires": n_b,
            "cofire_norm": round(cofire_norm, 4),      # containment(n_ab/min) ∈[0,1] — *상관 아님*
            "cofire_jaccard": round(jaccard, 4),        # base-rate 대칭 overlap(정보용)
            "phi": round(phi, 4) if phi is not None else None,   # 무조건 동시발화 상관 ∈[-1,1]
            "side_known": known,
            "same_side": same,
            "side_agreement": round(side_agreement, 4) if side_agreement is not None else None,
            "side_corr": side_corr,                     # 조건부 방향 상관 2·agree−1 ∈[-1,1] ← N_eff 입력
            "dominant_side": dominant,
            "rho_hat": rho_hat,                         # ∈[0,1] task-명세 proxy(containment×agree)
            "rho_signed": rho_signed,                   # ∈[-1,1] proxy(containment×side_corr)
            "low_confidence": low_conf,                 # cofire<min_cofire → ρ̄ 집계 제외
        }

    # ρ̄ = qualifying(고신뢰, cofire≥min_cofire) 페어 평균. ⚠️ rho_bar* 는 *느슨한 요약*이지
    # 사이징 입력이 아니다(min_cofire=5 의 Bernoulli rate 는 불안정 — sample_size). consensus 는
    # 그 결정에 *실제 동시발화한* 엔진들의 *per-pair* 값을 lookup 해 N_eff 를 계산해야 한다.
    rho_bar = round(sum(rho_vals) / len(rho_vals), 4) if rho_vals else None
    rho_bar_signed = round(sum(rho_signed_vals) / len(rho_signed_vals), 4) if rho_signed_vals else None
    rho_bar_side_corr = round(sum(side_corr_vals) / len(side_corr_vals), 4) if side_corr_vals else None

    engines = {
        eng: {
            "n_fires": cnt,
            "tf": (eng_tf[eng].most_common(1)[0][0] if eng_tf[eng] else None),
            "sides": dict(eng_side[eng]),
        }
        for eng, cnt in sorted(eng_fires.items(), key=lambda kv: -kv[1])
    }

    try:
        src_mtime = datetime.fromtimestamp(os.stat(path).st_mtime, timezone.utc).isoformat()
        src_size = os.stat(path).st_size
    except OSError:
        src_mtime, src_size = None, None

    scope = "tail" if tail else ("limit" if limit else "all")
    return {
        "venue": "all",  # entry_decisions 는 venue-split 아님 — schema parity 용 라벨(필터 미적용)
        "built_at": datetime.now(timezone.utc).isoformat(),
        "source": "entry_decisions.jsonl bases — co-fire(n_ab/min) × side-agreement",
        # provenance(staleness 탐지 — 입력이 빌드 후 성장하면 mtime/size/last_ts 로 감지).
        "source_path": str(path),
        "source_mtime": src_mtime,
        "source_size_bytes": src_size,
        "window_first_ts": first_ts,       # 소비된 window 경계(watermark)
        "window_last_ts": last_ts,
        "scope": scope,
        "min_cofire": min_cofire,
        "n_rows": n_with_bases,            # bases 보유 결정 수(φ 모집단 = 집계 모집단)
        "n_lines": n_lines,
        "n_parsed": n_parsed,
        "n_cofire_decisions": n_with_cofire,
        "n_pairs": len(pairs),
        "n_pairs_low_confidence": dropped,
        # --- 요약 ρ̄ (느슨 — 사이징 직접입력 금지, per-pair lookup 사용) ---
        "rho_bar": rho_bar,                       # mean rho_hat (proxy ∈[0,1])
        "rho_bar_signed": rho_bar_signed,         # mean rho_signed (proxy ∈[-1,1])
        "rho_bar_side_corr": rho_bar_side_corr,   # mean side_corr (조건부 방향상관 ∈[-1,1])
        "formula": "rho_hat = (n_ab/min(n_a,n_b)) * (same_side/side_known)",
        # --- consumption 가이드 (Codex /codex-quant 2026-06-15 S1 — 하류 오용 차단) ---
        "consumption": {
            "n_eff_input": "side_corr",  # consensus N_eff 의 페어 상관 = *조건부 방향* 상관(2·agree−1).
            "why": ("동시발화 vote 에선 co-fire 는 이미 조건(주어짐)이고 남는 건 '방향 일치=중복'. "
                    "phi(무조건 동시발화 상관)는 base-rate 지배(Breakdown 57% 발화 → 同 side 라도 "
                    "phi 음수) → N_eff 입력 부적합. rho_hat/rho_signed 는 containment 로 shrink 된 "
                    "proxy(상관 아님). cofire_norm 은 overlap(containment) 계수일 뿐 상관 아님."),
            "n_eff_formula": "N_eff = N / (1 + (N-1)*rho_bar_cluster)",
            "n_eff_hazard": ("⚠️ 분모 1+(N-1)·ρ̄ 는 ρ̄ = -1/(N-1) 에서 0 (N=3→-0.50, N=5→-0.25, "
                             "N=17→-0.0625). ρ̄ 음수(엔진 반대방향)면 N_eff 폭발/음수 가능 → "
                             "소비자는 ρ̄ 를 [0, 1) 또는 max(ρ̄, -1/(N-1)+ε) 로 *반드시* 클램프할 것. "
                             "본 빌더는 N_eff 를 계산하지 않음(ρ̂ 만 산출)."),
            "sizing_min_cofire": ("사이징 집계는 min_cofire≥20~30 권장(n=5 Bernoulli 불안정). "
                                  "per-pair 신뢰는 cofire/side_known 으로 직접 판단."),
            "window": ("cofire_norm/φ 는 window 의존(window_first_ts~window_last_ts). consensus 는 "
                       "live horizon 에 맞는 window(보통 최근/frozen-forward)로 빌드한 맵을 쓸 것."),
        },
        "engines": engines,
        "pairs": pairs,
    }


def _print_summary(cm: dict, top: int = 20) -> None:
    print(f"engine corr map — scope={cm.get('scope')} rows={cm.get('n_rows')} "
          f"cofire_decisions={cm.get('n_cofire_decisions')} pairs={cm.get('n_pairs')} "
          f"min_cofire={cm.get('min_cofire')}")
    print(f"  rho_bar(proxy)={cm.get('rho_bar')}  rho_bar_signed={cm.get('rho_bar_signed')}  "
          f"rho_bar_side_corr={cm.get('rho_bar_side_corr')}  "
          f"(low_confidence excluded={cm.get('n_pairs_low_confidence')})")
    print(f"  window={cm.get('window_first_ts')} ~ {cm.get('window_last_ts')}  "
          f"N_eff input=side_corr (proxy rho_hat≠correlation — see .consumption)")
    pairs = cm.get("pairs", {})
    ranked = sorted(
        (p for p in pairs.values() if not p["low_confidence"] and p["rho_hat"] is not None),
        key=lambda p: -p["rho_hat"],
    )
    print(f"  top {min(top, len(ranked))} pairs by rho_hat:")
    for p in ranked[:top]:
        phi_s = f"{p['phi']:+.3f}" if p.get("phi") is not None else "  n/a"
        print(f"    {p['a']:24s} {_PAIR_SEP} {p['b']:24s} "
              f"cofire={p['cofire']:5d} norm={p['cofire_norm']:.3f} "
              f"agree={p['side_agreement']:.3f} side_corr={p['side_corr']:+.3f} "
              f"phi={phi_s} rho_hat={p['rho_hat']:+.3f} [{p['dominant_side']}]")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--path", default=str(ENTRY_DECISIONS))
    ap.add_argument("--out", default=str(_OUT_PATH))
    ap.add_argument("--min-cofire", type=int, default=5,
                    help="이 미만 동시발화 페어는 low_confidence + ρ̄ 집계 제외 (기본 5)")
    ap.add_argument("--tail", type=int, default=0,
                    help="마지막 N 결정만 분석 (bounded memory, 파일은 스트리밍)")
    ap.add_argument("--limit", type=int, default=0,
                    help="앞 N 라인만 처리 후 종료 (빠른 확인용)")
    ap.add_argument("--top", type=int, default=20, help="요약에 표기할 상위 페어 수")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="파일 미기록 — 요약만")
    args = ap.parse_args(argv)

    path = Path(args.path)
    if not path.exists():
        print(f"입력 없음: {path}", file=sys.stderr)
        return 1

    cm = build(path, min_cofire=args.min_cofire, tail=args.tail, limit=args.limit)

    if args.json:
        print(json.dumps(cm, ensure_ascii=False, indent=2, default=str))
    else:
        _print_summary(cm, top=args.top)

    if not args.dry_run:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cm, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        tmp.replace(out)
        if not args.json:
            print(f"\n→ wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
