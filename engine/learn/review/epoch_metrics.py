"""Epoch 성과 귀속 (PnL 개편 Phase 4) — "어느 업데이트 이후 발전/퇴보인가".

epoch = 성과 비교 단위. **기존 동작을 제자리에서 바꾸는(in-place)** 변경만 새 epoch 를 끊는다.
새 엔진/심볼(분리형)·표시(cosmetic)는 epoch 를 안 끊는다. **분리형/cosmetic 으로 명시 분류된
것만 비-절단** — 미인식(unknown) 플래그는 실제 동작변경일 위험이 커 epoch 를 끊는다
(boundary 누락=false negative 가 fragmentation 보다 치명적, Codex S0).

판정은 **이전 epoch 대비 net-R 변화(delta)** 로 한다(절대 vs 0 아님 — Codex S0). 즉
"이 업데이트가 직전 대비 개선/퇴보시켰나". 두-표본 평균차 신뢰구간 + 다중비교(Bonferroni
양측) 보정 + 표본 게이트. net-R = r_multiple_net(fee 반영, gross 금지).

⚠️ 관측(observational) 비교라 epoch 간 **시장 regime 차이로 교란**될 수 있다(인과 아님).
인과적 분리는 Phase 5 shadow paired challenger 의 몫. flag 분류 근거: CLAUDE.md §4.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

MIN_SAMPLE = 30  # 이 미만이면 판정 보류

# 새 진입 엔진 ON = 분리형(새 signal 값 → 필드로 측정, epoch 안 끊음). CLAUDE.md §4.
_ENGINE_ENABLE = ("SCALP_1M_ENABLED", "SCALP_3M_ENABLED", "DAY_5M_ENABLED",
                  "DAY_15M_ENABLED", "MULTI_TF_ENABLED")
# 심볼/유니버스 확장 = 분리형(새 symbol 값). ⚠️ bare "TIER" 금지 — RSI_TIER_FILTER/
# ADX_TIER_FILTER(기존 진입 변경=in_place) 를 오분류함(Codex S0). "UNIVERSE" 가 universe tier 커버.
_SYMBOL = ("SYMBOLS", "UNIVERSE", "CUSTOM_SYMBOLS", "MIN_24H_VOLUME", "EXTREME_FUNDING")
# 표시/운영 전용 = 매매결과 무관. ⚠️ bare "LOG" 금지 — AINC_TRADE_LOG(학습입력) 오매칭(Codex S0).
# 행동무관 로깅 토글만 명시(과절단 감소). TRADE_LOG/AINC 학습경로는 _IN_PLACE 우선 아님 —
# cosmetic 이 먼저 검사되므로 여기 토큰은 "학습입력 아닌 순수 로그"만 둔다.
_COSMETIC = ("TELEGRAM", "DASHBOARD", "LOG_FILE", "LOG_LEVEL", "LOGGING", "NOTIFY",
             "ENTRY_DECISION_LOG", "RESPONSE_LOG", "LLM_LOG", "RUNTIME_LOG")
# 기존 동작 제자리 변경 = in-place(epoch 끊음). risk/사이징·게이트·기존엔진튜닝·SL/TP·preset·학습.
_IN_PLACE = ("KELLY", "RISK_PER_TRADE", "LEVERAGE", "NOTIONAL", "SINGLE_SYMBOL",
             "PORTFOLIO_HEAT", "CORRELATION", "CONCURRENT", "OPEN_POSITIONS",
             "DAILY_LOSS", "CONSECUTIVE", "FREQ_KILL", "GATE", "DUPLICATE", "GUARD",
             "SEQ", "RSI", "VOL_MULT", "SUPERTREND", "ST_PERIOD", "ST_MULT",
             "PULLBACK", "CONFLUENCE", "RR_", "TP1", "TP2", "PYRAMID", "_SL",
             "STOP", "BREAKEVEN", "TRAIL", "PRESET", "FEE", "SLIPPAGE", "SCAN_INTERVAL",
             "PROMOTION", "PERSONA", "RVOL", "TRADING_MODE", "ADOPTION",
             "TIER_FILTER", "ADX", "FILTER",   # tier/score 필터 = 기존 진입 변경(Codex S0)
             # 학습루프 변경(주문보다 위험 — 전 엔진 오염). 무조건 절단.
             "TRADE_LOG", "AINC", "AI_NATIVE", "EVOLUTION", "LEARN", "ATTRIBUTION",
             "CONVICTION", "SUPPRESSION")


def classify_flag(flag: str, engine_enable_flags: Sequence[str] = ()) -> str:
    """flags_changed 항목 1개 → separable | cosmetic | in_place | unknown.

    분리형: 새 엔진 ON(내장 _ENGINE_ENABLE + caller 가 주입한 optional 엔진목록) / 심볼·유니버스.
    게이트 ENABLE(SEQ/KELLY/GUARD 등)은 엔진ENABLE 이 아니라 in_place(기존 흐름 변경).
    인식된 전략플래그 = in_place. **미인식 = unknown**(호출부서 절단하되 "미분류"로 노출).
    engine_enable_flags 는 SSOT(trade.strategy.registry._CRYPTO_ENTRY_PLUGIN_FLAGS)에서 주입 —
    여기 하드코딩 안 함(드리프트·순환import 방지).
    """
    f = str(flag or "").upper()
    if not f:
        return "cosmetic"   # 빈 값은 무시(절단 안 함)
    extra = tuple(str(x).upper() for x in (engine_enable_flags or ()))
    if any(s in f for s in _ENGINE_ENABLE) or (extra and any(s in f for s in extra)):
        return "separable"
    if any(s in f for s in _SYMBOL):
        return "separable"
    if any(s in f for s in _COSMETIC):
        return "cosmetic"
    if any(s in f for s in _IN_PLACE):
        return "in_place"
    return "unknown"        # 미인식 → 절단(false-negative 차단) + 노출


def _cut_flags(flags: Sequence[str], engine_enable_flags: Sequence[str] = ()):
    """epoch 를 끊는 flag 분류. 반환 (in_place 리스트, unknown 리스트).

    in_place(인식) + unknown(미인식) 둘 다 절단. unknown 은 별도 반환해 "미분류 — 재분류 필요"
    로 노출(잘못된 절단인지 owner 가 판단). 분리형/cosmetic 은 절단 안 함.
    """
    in_place, unknown = [], []
    for f in (flags or []):
        if not str(f).strip():
            continue
        cls = classify_flag(f, engine_enable_flags)
        if cls == "in_place":
            in_place.append(str(f))
        elif cls == "unknown":
            unknown.append(str(f))
    return in_place, unknown


def _walk_epochs(
    version_log: Sequence[Mapping[str, Any]],
    engine_enable_flags: Sequence[str] = (),
) -> Tuple[Dict[str, int], List[dict]]:
    """단일 패스로 build_id→epoch 맵 + epoch 경계를 산출(DRY — assign/build 공용).

    - ts(없으면 date) 기준 시간순 정렬 → 파일 순서가 어긋나도 안전(Codex S0).
    - 동일 build_id 재등장 시 **첫 epoch 유지**(나중 epoch 로 과거매매 오귀속 차단, Codex S0).
    """
    entries = sorted(version_log, key=lambda e: str(e.get("ts") or e.get("date") or ""))
    epoch = 0
    emap: Dict[str, int] = {}
    boundaries: List[dict] = []
    for entry in entries:
        in_place, unknown = _cut_flags(entry.get("flags_changed") or [], engine_enable_flags)
        if in_place or unknown:   # 인식된 전략변경 또는 미인식 → 절단
            epoch += 1
            boundaries.append({
                "epoch": epoch,
                "build_id": entry.get("build_id"),
                "date": entry.get("date"),
                "note": entry.get("note"),
                "cut_flags": in_place,
                "unclassified_flags": unknown,   # 미인식 절단 → owner 재분류 신호
            })
        bid = str(entry.get("build_id") or "")
        if bid and bid not in emap:   # 첫 등장 epoch 고정
            emap[bid] = epoch
    return emap, boundaries


def assign_epochs(
    version_log: Sequence[Mapping[str, Any]],
    engine_enable_flags: Sequence[str] = (),
) -> Dict[str, int]:
    """build_id → epoch_id. v-unset/미등록 → epoch 0(베이스라인)."""
    return _walk_epochs(version_log, engine_enable_flags)[0]


# 신뢰구간 통계는 ci_stats 공용 모듈로 이관(gate A/B 와 공유, 중복 제거).
# 기존 import/test 호환 위해 별칭 유지(_norm_ppf/_ci_z).
from engine.learn.review.ci_stats import ci_z_bonferroni as _ci_z  # noqa: E402
from engine.learn.review.ci_stats import norm_ppf as _norm_ppf      # noqa: E402


def epoch_stats(
    positions: Sequence[Any],
    epoch_map: Mapping[str, int],
    *,
    min_sample: int = MIN_SAMPLE,
) -> Dict[str, Any]:
    """epoch 별 net-R + **이전 epoch 대비 delta** 판정(표본게이트 + 다중비교 보정).

    verdict: baseline(epoch0) / accumulating(N<min) / improving(delta_lcb>0) /
    degrading(delta_ucb<0) / inconclusive. delta = mean[ep] − mean[prev].
    """
    by_epoch: Dict[int, List[float]] = {}
    for p in positions:
        nr = getattr(p, "r_multiple_net", None)
        if not isinstance(nr, (int, float)) or not math.isfinite(nr):
            # nan-divzero sweep (2026-06-07): isinstance(nan,float)==True 라 NaN/Inf 가 통과해
            # mean/std/se 를 NaN 오염(→ epoch verdict silent 'inconclusive') 하던 것 차단.
            # self_evolution(isfinite 가드 보유)과 대칭.
            continue
        bid = str(getattr(p, "build_id", "") or "")
        ep = epoch_map.get(bid, 0)
        by_epoch.setdefault(ep, []).append(float(nr))

    eps = sorted(by_epoch)
    # 각 epoch 기초통계
    base: Dict[int, Tuple[int, float, float, Optional[float]]] = {}
    for ep in eps:
        v = by_epoch[ep]
        n = len(v)
        mean = sum(v) / n
        if n >= 2:
            std = math.sqrt(sum((x - mean) ** 2 for x in v) / (n - 1))
            se: Optional[float] = std / math.sqrt(n)
        else:
            std, se = 0.0, None
        base[ep] = (n, mean, std, se)

    # 비교쌍 = 연속 epoch 둘 다 N>=min (Bonferroni family 크기)
    comparisons = sum(
        1 for i, ep in enumerate(eps)
        if i > 0 and base[ep][0] >= min_sample and base[eps[i - 1]][0] >= min_sample
    )
    z = _ci_z(comparisons)

    epochs: List[dict] = []
    for i, ep in enumerate(eps):
        n, mean, std, se = base[ep]
        row: Dict[str, Any] = {
            "epoch": ep, "n": n, "avg_net_r": round(mean, 4), "std": round(std, 4),
            "delta_vs_prev": None, "delta_lcb": None, "delta_ucb": None,
            "prev_epoch": None, "verdict": "baseline",
        }
        if i > 0:
            prev = eps[i - 1]
            pn, pmean, pstd, pse = base[prev]
            delta = mean - pmean
            row["prev_epoch"] = prev
            row["delta_vs_prev"] = round(delta, 4)
            if n < min_sample or pn < min_sample:
                row["verdict"] = "accumulating"
            else:
                se_delta = math.sqrt((se or 0.0) ** 2 + (pse or 0.0) ** 2)
                lcb, ucb = delta - z * se_delta, delta + z * se_delta
                row["delta_lcb"], row["delta_ucb"] = round(lcb, 4), round(ucb, 4)
                if lcb > 0:
                    row["verdict"] = "improving"
                elif ucb < 0:
                    row["verdict"] = "degrading"
                else:
                    row["verdict"] = "inconclusive"
        epochs.append(row)

    return {
        "epochs": epochs,
        "n_epochs": len(epochs),
        "n_compared": comparisons,
        "min_sample": min_sample,
        "ci_z": round(z, 4),
        "multiple_comparison_adjusted": comparisons > 1,
        "ci_method": "wald_normal_bonferroni_2sided",  # S2: fat-tail 시 과신 가능(t/bootstrap 미적용)
        "regime_confounded": True,  # 관측 비교 — 인과는 Phase 5 shadow
    }


def build_epochs(
    positions: Sequence[Any],
    version_log: Sequence[Mapping[str, Any]],
    *,
    engine_enable_flags: Sequence[str] = (),
    min_sample: int = MIN_SAMPLE,
) -> Dict[str, Any]:
    """대시보드용 통합 빌더: version_log → (epoch_map, boundaries) → epoch_stats.

    engine_enable_flags: 새 엔진 ON 플래그(분리형)의 SSOT — caller 가 주입(드리프트 방지).
    """
    epoch_map, boundaries = _walk_epochs(version_log, engine_enable_flags)
    stats = epoch_stats(positions, epoch_map, min_sample=min_sample)
    stats["boundaries"] = boundaries
    return stats
