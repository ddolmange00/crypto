"""engine/observe/analysis/approach_character.py — B5: 접근 성격(DIRECTION) 분류 (Layer2, 2026-06-11).

마스터플랜 §16 B5 / CONFLUENCE_ZONE_DESIGN §16-3 ②DIRECTION. B2 zone 이 *어디서* 멈출지(WHERE)는
알아도, *멈출지(hold) 뚫을지(break)*는 모른다. 그 방향엣지를 주는 게 **접근의 성격** =
가격이 zone 으로 *어떻게* 다가왔나(질서 orderly vs 패닉 panic).

실증 근거 (양측 study, 둘 다 lookahead 없음 — 피처=과거봉, 라벨=미래봉):
  - support_bounce_study.py (5y, 지지 접근): orderly(RSI≥45·완만·vol<1.3) → bounce 74% (=hold);
    panic capitulation(RSI<30·급락≤−3%/6봉·vol≥2x) → breakdown 69% (=break).
  - resistance_reject_study.py (대칭 미러, 저항 접근): orderly(RSI≤55·완만·vol<1.3) → reject (=hold);
    panic(RSI≥70·급등≥+3%/6봉·vol≥2x) → breakout (=break).

본 함수는 진입 시점 **과거 캔들만**으로 위 피처(RSI14·vol배수·6봉 접근속도)를 산출하고
character(orderly/panic/neutral) → predicts(hold/break) → thesis_aligned(진입 side 와 일치?)를 emit.
순수 read-only·observe(행동 무변경). cohort(analyze_approach_character.py)가 thesis_aligned 진입의
net-R 변별을 측정한다(B3 room 의 driftless null 을 채울 *방향 drift*).

⚠️ 정직(0-A): 임계값은 위 study 의 *실증치*(직관 아님). 그래도 라이브 cohort 가 변별력을 재확인해야
하며(과적합·체제이동 가능), enforce(접근성격 → 방향 게이트 / regime DEMOTE)는 cohort n≥30 +
/codex-quant 후에만. **uncalibrated 분류로 게이트 금지**(§16 정직평결).

방향 정의 — approaching 은 *실제 6봉 가격이동* 으로 결정(진입 side 와 독립 = 정직):
  approaching = "support" if 접근속도<0(하락) else "resistance"(상승/보합).
  | 접근     | predicts   | zone 통과 후 방향 | long_aligned | short_aligned |
  | support  | hold(반등)  | UP   | ✔ | ✘ |
  | support  | break(붕괴) | DOWN | ✘ | ✔ |
  | resist   | hold(거부)  | DOWN | ✘ | ✔ |
  | resist   | break(돌파) | UP   | ✔ | ✘ |
"""
from __future__ import annotations

from typing import Optional

from engine.observe.analysis.technical import rsi

# ── 임계값 (support_bounce_study / resistance_reject_study 실증치, 직관 하드코딩 아님) ──────────
_RSI_OVERSOLD = 30.0      # support 패닉(capitulation breakdown) — RSI<30
_RSI_OVERBOUGHT = 70.0    # resistance 패닉(breakout) — RSI≥70 (study 경계 포함, support <30 과 비대칭)
_RSI_CALM_LO = 45.0       # support 질서(bounce) — RSI≥45
_RSI_CALM_HI = 55.0       # resistance 질서(reject) — RSI≤55
_VOL_PANIC = 2.0          # vol배수 ≥2x = 패닉
_VOL_CALM = 1.3           # vol배수 <1.3x = 질서
_SPEED_SHARP_PCT = 3.0    # 6봉 |이동| ≥3% = 급격(sharp)
_APPROACH_BARS = 6        # 접근속도 산출 봉수
_VOL_LOOKBACK = 20        # vol배수 기준 직전 평균 봉수
_RSI_PERIOD = 14
_MIN_CANDLES = max(_RSI_PERIOD + 1, _APPROACH_BARS + 1, _VOL_LOOKBACK + 1)  # =21


def classify_approach_character(
    snapshot,
    side: str,
    *,
    zone_map=None,
    candles_attr: str = "candles_15m",
) -> Optional[dict]:
    """진입 시점 접근 성격 → orderly/panic·hold/break·thesis_aligned (observe). 산출 불가 시 None.

    snapshot: MarketSnapshot (candles_attr 캔들 시퀀스 필요).
    side: 진입 방향 "long"|"short" (thesis_aligned 판정용; 불명이면 thesis_aligned=None).
    zone_map: B2 ZoneMap(optional) — 접근방향 zone 존재/density 부가기록용. 분류 자체엔 불필요.
    candles_attr: 사용 캔들 TF (기본 15m — B2/B3 와 동일, 봇 scalp 그래뉼래리티).

    반환 dict: rsi_14 / vol_ratio / approach_speed_pct / approaching / character / predicts /
              thesis_aligned / approach_zone_density.
    """
    candles = tuple(getattr(snapshot, candles_attr, ()) or ())
    if len(candles) < _MIN_CANDLES:
        return None
    closes = [float(getattr(c, "close", 0.0) or 0.0) for c in candles]
    vols = [float(getattr(c, "volume", 0.0) or 0.0) for c in candles]
    # 접근속도 기준봉·현재가 양수 확인 (0/음수 가격 = 더러운 데이터 → None)
    if closes[-1] <= 0 or closes[-1 - _APPROACH_BARS] <= 0:
        return None

    rsi_val = rsi(closes, _RSI_PERIOD)
    if rsi_val is None:
        return None

    prev = closes[-1 - _APPROACH_BARS]
    approach_speed_pct = 100.0 * (closes[-1] - prev) / prev

    # vol배수: 마지막봉 / 직전 _VOL_LOOKBACK 평균(마지막봉 제외). study 와 동일(평균 0 → 1.0 정상취급).
    window = vols[-1 - _VOL_LOOKBACK:-1]
    vol_avg = (sum(window) / len(window)) if window else 0.0
    vol_ratio = (vols[-1] / vol_avg) if vol_avg > 0 else 1.0

    approaching = "support" if approach_speed_pct < 0 else "resistance"
    sharp = abs(approach_speed_pct) >= _SPEED_SHARP_PCT

    if approaching == "support":
        panic = (vol_ratio >= _VOL_PANIC) and sharp and (rsi_val < _RSI_OVERSOLD)
        orderly = (vol_ratio < _VOL_CALM) and (not sharp) and (rsi_val >= _RSI_CALM_LO)
    else:  # resistance (대칭 미러)
        # 경계 포함성도 study 와 정확히 일치: overbought=RSI>=70(resistance_reject_study:152,164),
        # oversold=RSI<30(support_bounce_study:337,356). 비대칭(>=70 vs <30)은 원본 그대로(Codex S2).
        panic = (vol_ratio >= _VOL_PANIC) and sharp and (rsi_val >= _RSI_OVERBOUGHT)
        orderly = (vol_ratio < _VOL_CALM) and (not sharp) and (rsi_val <= _RSI_CALM_HI)
    # panic(vol≥2.0) 과 orderly(vol<1.3) 는 vol 조건만으로도 상호배타 → 동시 True 불가.

    if panic:
        character, predicts = "panic", "break"
    elif orderly:
        character, predicts = "orderly", "hold"
    else:
        character, predicts = "neutral", "ambiguous"

    # zone 통과 후 예측 방향 → 진입 side 정렬
    if predicts == "hold":
        post_dir = "up" if approaching == "support" else "down"
    elif predicts == "break":
        post_dir = "down" if approaching == "support" else "up"
    else:
        post_dir = None
    side_l = str(side or "").lower()
    if post_dir is None or side_l not in ("long", "short"):
        thesis_aligned: Optional[bool] = None
    else:
        thesis_aligned = (post_dir == "up" and side_l == "long") or (
            post_dir == "down" and side_l == "short"
        )

    # 접근방향 zone density (zone_map 있을 때만 — 부가 stratify, 분류엔 무관)
    appr_density: Optional[int] = None
    if zone_map is not None:
        _z = getattr(zone_map, "nearest_support" if approaching == "support" else "nearest_resistance", None)
        if _z is not None:
            d = getattr(_z, "density", None)
            appr_density = int(d) if isinstance(d, (int, float)) else None

    return {
        "rsi_14": round(rsi_val, 1),
        "vol_ratio": round(vol_ratio, 3),
        "approach_speed_pct": round(approach_speed_pct, 3),
        "approaching": approaching,
        "character": character,
        "predicts": predicts,
        "thesis_aligned": thesis_aligned,
        "approach_zone_density": appr_density,
    }


# ── approach → zone-strength mod (R-2, 2026-06-20, SR_OBSERVE_REDESIGN.md §4) ──────────────
# compute_zone_strength 의 (1+approach_mod) 승수 입력. study 실증 hold-rate / unconditional 비율 − 1
# (= 상대 강도 조정). support_bounce_study(5y): unconditional 지지 유지 0.60(project_support_bounce_study),
# orderly→hold 0.74, panic→break(=hold 0.31). resistance 는 대칭 미러(원본 study) — forward 보정 대상(0-A).
_APPROACH_UNCOND_HOLD = 0.60   # 무조건 zone 유지율(5y study, 추세무관)
_APPROACH_MOD_ORDERLY = round(0.74 / _APPROACH_UNCOND_HOLD - 1.0, 3)   # +0.233 (질서 접근 → zone 강화)
_APPROACH_MOD_PANIC = round(0.31 / _APPROACH_UNCOND_HOLD - 1.0, 3)     # -0.483 (패닉 접근 → zone 약화)


def approach_strength_mod(appr: Optional[dict], zone_role: str) -> float:
    """approach_character dict → 그 zone 의 strength mod(approaching 일치 zone 에만 비-0).

    zone_role: 'support'|'resistance' (이 mod 를 적용할 zone). 가격이 *다가가는* zone(appr['approaching'])
    과 일치할 때만 적용 — 다가가지 않는 zone 의 strength 는 approach 와 무관(0.0). character orderly→강화 /
    panic→약화 / neutral→0. 수치=study 실증 hold-ratio(0-A, observe — forward 보정 대상).
    """
    if not appr:
        return 0.0
    if str(appr.get("approaching", "")) != str(zone_role or ""):
        return 0.0
    ch = str(appr.get("character", ""))
    if ch == "orderly":
        return _APPROACH_MOD_ORDERLY
    if ch == "panic":
        return _APPROACH_MOD_PANIC
    return 0.0


__all__ = ["classify_approach_character", "approach_strength_mod"]
