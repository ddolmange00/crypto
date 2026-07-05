"""engine/observe/analysis/sr_levels.py — TF-aware strength-graded S/R 단일 생산자 (B1, 2026-06-14).

ENTRY_CORE_REBUILD §2. 기존 두 S/R 생산자
  (A) engine_profile._nearest_sr   = per-TF micro-pivot(±2봉, 강도 미측정)
  (B) confluence_zone_map.build_zone_map = 전 TF 한 축 병합 + 단일 tol=0.5×ATR(15m), role-by-center
를 **하나**로 대체한다. 진입좌표·진입게이트·대시보드·2차소비자가 이 단일 SSOT 만 소비(B2~에서 배선).

설계 원칙(ENTRY_CORE_REBUILD §2.1, 불가침):
- **레벨 수식 재작성 금지** — 기존 생산자(find_swing·volume_profile·fibonacci·key_levels) 출력만 ingest.
  본 모듈이 더하는 것 = (a) TF별 분리 (b) multi-scale 후보 (c) 강도 raw feature 측정 (d) TF별 tol
  (e) straddle/price-relative role. 새 "레벨 공식"이 아니다.
- **강도 = raw emit, 가중치 하드코딩 금지(0-A)** — prominence_atr·touch_count·volume_at_level·
  family_density·age_bars·width_atr 를 *별도 raw 필드*로 낸다. 단일 strength score 합성·게이팅은
  cohort(P5) 검증 후. 기존 key_levels.strength(타입별 하드코딩 1-5)는 무시(raw feature 가 대체).
- **TF별 tol = k×ATR_of_that_TF** + chain-merge 차단(width-cap) — 전 TF 단일 15m ATR 폐기 + 사슬병합
  megaband 폐기(대시보드 겹침·과병합 근원, P0 2026-06-15).
- **center 단일 라우팅(P0b 2026-06-15)** — 한 zone 은 supports·resistances 중 center 기준 *한쪽만*.
  구 straddle 이중계상(lo<mark→지지 ∧ hi>mark→저항 양쪽)이 select_style_sr 를 SUP==RES 로 퇴화시키던
  것 폐기. role 라벨(support/resistance/straddle)은 lo/hi 기준 유지(zone_scenario D1·deeper 가드용).

순수 read-only. None-safe·div0/NaN 가드(0-C). 캔들 부족 TF 는 graceful skip.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from math import isfinite
from typing import Dict, List, Optional, Sequence, Tuple

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows
from engine.observe.analysis.technical import wilder_atr

# snapshot TF → 캔들 속성 (market_data.MarketSnapshot 와 정합)
_TF_ATTR = {
    "1m": "candles_1m", "3m": "candles_3m", "5m": "candles_5m", "15m": "candles_15m",
    "30m": "candles_30m", "1h": "candles_1h", "4h": "candles_4h", "1d": "candles_1d",
    "1w": "candles_1w", "1mo": "candles_1mo",
}

# multi-scale swing 후보 폭 (±N봉). micro-pivot(±2) 편향 완화 — 컷이 아니라 후보 확장.
_SWING_SCALES: Tuple[int, ...] = (2, 3, 5)
# band 병합 허용오차 계수 (×ATR_of_TF). 잠정 — 데이터-도출 대상(0-A, 직관 아님).
_TOL_ATR_MULT = 0.5
# MERGE_TOL %-상한 (×price). 고-ATR TF(1d/1w)에서 0.5×ATR 가 가격의 6~11%로 폭발 → 인접레벨 무한
# 사슬병합(megaband)을 일으키던 것 차단. min(0.5×ATR, _TOL_PCT×price)로 HTF 는 %캡이 지배.
# 잠정값 — forward 검증(P6) 대상(0-A, 직관 아님). 라이브 실측: LTF 1ATR=0.2~0.4%, 1w ATR=11~23%.
_TOL_PCT = 0.004
# 단일 밴드 폭 상한 (×ATR_TF). chain-merge 무한확장 차단(누적폭이 이를 넘으면 새 밴드). 잠정 — P6 검증.
# 라이브: 정상 분리밴드 0.16~0.86ATR vs megaband 1.5~3.5+ATR → 1.0 이 정상/병합 경계.
_MAX_BAND_WIDTH_ATR = 1.0
# aux key_levels/round 거리캡 |p-mark|/mark. 무캡 시 저가코인 라운드(1.0/1.3 등)가 가격의 8~10배로
# emit 돼 '비상식 major'(대표님 지적) 유발 → 이 비율 초과 레벨 drop. 잠정 — P6 검증.
_AUX_DIST_CAP_PCT = 0.15
# prominence 측정 윈도(봉). swing 봉 양옆으로 이 폭 내 반대 극값 대비 솟은 정도.
_PROM_WINDOW = 10
# touch 판정: 레벨 band 를 이 비율(×ATR)만큼 확장해 봉 range 와 교차 검사.
_TOUCH_TOL_ATR_MULT = 0.25
_ATR_PERIOD = 14


# [squeeze fee-relative 2026-06-16, 박사패널 w7str21ii] 구 _TOL_PCT(0.4%×mark 고정)는 TF-blind + 하류
# room_sufficient floor(0.16%=4×fee_rate×entry)보다 2.5× strict → scalp(gap<0.4%) 100% 사멸(diagnose_zone_supply
# no_sr 50%=모든 scalp). squeeze gap = nearest_res.lo−nearest_sup.hi = 진입(target.hi)~TP(opposite.lo) gross
# reward(zone_scenario.py:114,127). 교정: squeeze 를 room 과 동일 fee-EV 의미축으로 통일.
def _squeeze_env(key: str, default: float) -> float:
    try:
        v = float(os.getenv(key, str(default)))
        return v if v >= 0 else default
    except (TypeError, ValueError):
        return default


def _squeeze_tol(mark: float) -> float:
    """무공간(squeeze) 판정 절대거리 = **fee_floor**(fee 후 -EV gross reward). gap(=진입~TP gross reward)이
    이 이하면 무공간(양방향 후보 박탈).
    fee_floor = K_FEE × 왕복taker fee × mark = (기본)2.0×(2×fee_rate)×mark = 0.0016×mark = 0.16%(기본)
      = entry_quality.room_sufficient floor(4×fee_rate×entry) 동일 의미축 → squeeze 가 room 보다 strict
      하던 것(구 0.4% TF-blind) 교정. squeeze=좌표 산출 前 조기 fee-EV cut, 진짜 거부권위는 room/RR.
    fee_rate = entry_quality.resolve_taker_fee_rate()(FEE_RATE env SSOT, room 과 동일 소스 → drift 0, Codex S1).
    ⚠️ atr_floor(M_ATR×ATR_TF) 제거: swing TF ATR(8~30%)에 0.5× 면 swing gap(1.5~4.5%)까지 과대거부
      (라이브 no_sr 61% 악화 적발) → fee_floor 단일(swing gap≫0.16% 라 통과, scalp 정당분리)이 옳음.
    env(도리#6): CRYPTO_SR_SQUEEZE_FEE_K(기본2.0). 구 CRYPTO_SR_SQUEEZE_TOL_PCT(%-of-mark, TF-blind) 폐기."""
    m = float(mark) if mark else 0.0
    if m <= 0:
        return 0.0
    from engine.observe.analysis.entry_quality import resolve_taker_fee_rate
    return _squeeze_env("CRYPTO_SR_SQUEEZE_FEE_K", 2.0) * (2.0 * resolve_taker_fee_rate()) * m


@dataclass(frozen=True)
class GradedZone:
    """한 TF 의 S/R band + 강도 raw feature (가중치 미적용 — cohort 가 변별)."""
    tf: str
    center: float
    lo: float
    hi: float
    role: str                  # "support" | "resistance" | "straddle"(현재가 관통)
    prominence_atr: float      # 주변 윈도 반대극값 대비 솟은 폭 / ATR_TF (swing 기여 max)
    touch_count: int           # 가격이 band±tol 안으로 들어온 봉 수(재테스트 횟수)
    volume_at_level: float     # touch 봉 거래량 합
    family_density: int        # 서로 다른 source family 수(swing/vpvr/fib/key/round)
    age_bars: int              # 마지막 touch 이후 경과 봉 수(작을수록 신선)
    width_atr: float           # (hi-lo)/ATR_TF
    families: Tuple[str, ...]
    n_levels: int              # raw 기여 레벨 수

    @property
    def density(self) -> int:
        """ZoneMap.Zone duck-type 소비자(compute_expected_net_r getattr(zone,'density',0)) 호환 별칭.
        GradedZone 의 1차 신뢰도 = family_density. silent 0 degrade 차단(B3b S3)."""
        return self.family_density


@dataclass(frozen=True)
class TFLevels:
    tf: str
    atr: float
    supports: Tuple[GradedZone, ...]      # center 내림차순(가까운 순 아님 — 선택은 build 에서)
    resistances: Tuple[GradedZone, ...]


@dataclass(frozen=True)
class SRLevelMap:
    current_price: float
    by_tf: Dict[str, TFLevels] = field(default_factory=dict)


@dataclass(frozen=True)
class StyleSR:
    """스타일 참조 TF 들에서 고른 최근접 S/R (진입좌표·카드 SSOT)."""
    tfs: Tuple[str, ...]
    nearest_support: Optional[GradedZone]
    nearest_resistance: Optional[GradedZone]


def _f(x, default: float = 0.0) -> float:
    try:
        v = float(x)
        return v if isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _candles(snapshot, tf: str) -> List[object]:
    attr = _TF_ATTR.get(tf)
    if not attr:
        return []
    return list(getattr(snapshot, attr, ()) or ())


def _raw_swing_levels(highs: Sequence[float], lows: Sequence[float], atr: float
                      ) -> List[Tuple[float, str, float]]:
    """multi-scale fractal swing → [(price, family, prominence_atr)]. 레벨 수식 재작성 아님(find_swing 재사용)."""
    out: List[Tuple[float, str, float]] = []
    n = len(highs)
    if n < 5 or atr <= 0:
        return out
    for scale in _SWING_SCALES:
        for i in find_swing_highs(highs, scale, scale):
            lo_w = max(0, i - _PROM_WINDOW)
            hi_w = min(n, i + _PROM_WINDOW + 1)
            base = min(lows[lo_w:hi_w]) if hi_w > lo_w else lows[i]
            prom = max(0.0, (highs[i] - base) / atr)
            if highs[i] > 0:
                out.append((float(highs[i]), "swing", prom))
        for i in find_swing_lows(lows, scale, scale):
            lo_w = max(0, i - _PROM_WINDOW)
            hi_w = min(n, i + _PROM_WINDOW + 1)
            base = max(highs[lo_w:hi_w]) if hi_w > lo_w else highs[i]
            prom = max(0.0, (base - lows[i]) / atr)
            if lows[i] > 0:
                out.append((float(lows[i]), "swing", prom))
    return out


def _raw_aux_levels(candles: Sequence[object], tf: str, mark: float
                    ) -> List[Tuple[float, str, float]]:
    """vpvr(POC/VAH/VAL)·fib(golden pocket)·(1d/1w 한정)key_levels(pdh/pdl/pwh/pwl/round).
    전부 기존 생산자 재사용. prominence=0.0(swing 전용 측정; 강도는 touch/density 가 보완)."""
    out: List[Tuple[float, str, float]] = []
    # volume profile (그 TF 거래량 노드)
    try:
        from engine.observe.analysis.volume_profile import compute_volume_profile
        vp = compute_volume_profile(candles, buckets=20)
        if vp is not None:
            for p in (vp.poc, vp.vah, vp.val):
                if isinstance(p, (int, float)) and p > 0:
                    out.append((float(p), "vpvr", 0.0))
    except Exception:  # noqa: BLE001 — 한 소스 실패가 map 을 깨지 않게
        pass
    # fibonacci golden pocket (그 TF swing)
    try:
        from engine.observe.analysis.fibonacci import detect_fib_levels
        lb = min(60, len(candles))
        fib = detect_fib_levels(candles, lookback=lb) if lb >= 10 else None
        if fib is not None:
            # golden_pocket_low/high 는 @property (fibonacci.py:47,51) — 호출 아님.
            # 구판 fib.golden_pocket_low() 는 float 을 호출해 TypeError → except:pass 에 삼켜져
            # fib 계열이 SR aux 에 영영 미기여하던 silent 결함(1-e 봉합, 2026-07-05).
            for p in (fib.golden_pocket_low, fib.golden_pocket_high):
                if isinstance(p, (int, float)) and p > 0:
                    out.append((float(p), "fib", 0.0))
    except Exception:  # noqa: BLE001
        pass
    # key_levels (일·주봉 구조 + round) — 1d/1w 에서만 의미
    if tf in ("1d", "1w"):
        try:
            from engine.observe.analysis.key_levels import analyze_key_levels
            kl = analyze_key_levels(mark, candles, None)
            for lv in kl.levels:
                p = _f(getattr(lv, "price", 0.0))
                lt = str(getattr(lv, "level_type", ""))
                fam = "round" if lt == "round_number" else "key"
                # P2 거리캡: key_levels/round 는 거리제한이 없어 저가코인서 가격의 8~10배 라운드를
                # emit(비상식 major). |p-mark|/mark 초과분 drop(진입 nearest 엔 무관하나 표시 비상식 차단).
                if p > 0 and mark > 0 and abs(p - mark) / mark <= _AUX_DIST_CAP_PCT:
                    out.append((p, fam, 0.0))
        except Exception:  # noqa: BLE001
            pass
    return out


def _measure_touch(center: float, lo: float, hi: float, candles: Sequence[object],
                   tol: float) -> Tuple[int, float, int]:
    """band±tol 와 봉 range 교차 = touch. 반환 (touch_count, volume_sum, age_bars)."""
    lo_b, hi_b = lo - tol, hi + tol
    touches = 0
    vol = 0.0
    last_idx = -1
    n = len(candles)
    for idx, c in enumerate(candles):
        c_lo = _f(getattr(c, "low", 0.0))
        c_hi = _f(getattr(c, "high", 0.0))
        if c_hi <= 0 or c_lo <= 0:
            continue
        if c_lo <= hi_b and c_hi >= lo_b:        # range 교차
            touches += 1
            vol += _f(getattr(c, "volume", 0.0))
            last_idx = idx
    age = (n - 1 - last_idx) if last_idx >= 0 else n
    return touches, vol, age


def _cluster(levels: List[Tuple[float, str, float]], merge_tol: float, max_width: float
             ) -> List[Tuple[float, float, List[str], int, float]]:
    """가격정렬 후 병합 → [(lo, hi, families_raw, n_levels, prominence_max)].

    chain-merge 차단(핵심 결함 교정): 인접 레벨은 ① 직전 hi 와의 gap ≤ merge_tol *그리고*
    ② 누적 밴드폭(price-lo) ≤ max_width 둘 다 만족할 때만 병합. 구 single-linkage(`price-hi<=tol`
    단독)는 각 gap 만 tol 이내면 무한 사슬병합돼 고-ATR TF 에서 가격의 60~120% 광폭 megaband 를
    만들었다(166레벨→1밴드). width 하드캡이 사슬 길이를 물리적으로 제한 → megaband 생성 불가.
    """
    if not levels:
        return []
    ordered = sorted(levels, key=lambda x: x[0])
    bands: List[Tuple[float, float, List[str], int, float]] = []
    lo, hi, fams, n, prom = ordered[0][0], ordered[0][0], [ordered[0][1]], 1, ordered[0][2]
    for price, fam, p in ordered[1:]:
        if (price - hi <= merge_tol) and (price - lo <= max_width):
            hi = price
            fams.append(fam)
            n += 1
            prom = max(prom, p)
        else:
            bands.append((lo, hi, fams, n, prom))
            lo, hi, fams, n, prom = price, price, [fam], 1, p
    bands.append((lo, hi, fams, n, prom))
    return bands


def build_tf_levels(candles: Sequence[object], tf: str, mark: float) -> Optional[TFLevels]:
    """단일 TF → TFLevels(강도 raw feature 부착). 캔들/ATR 부족 시 None."""
    cc = list(candles or [])
    if len(cc) < 15 or mark <= 0:
        return None
    atr = _f(wilder_atr(cc, _ATR_PERIOD))
    if atr <= 0:
        return None
    highs = [_f(getattr(c, "high", 0.0)) for c in cc]
    lows = [_f(getattr(c, "low", 0.0)) for c in cc]

    raw = _raw_swing_levels(highs, lows, atr) + _raw_aux_levels(cc, tf, mark)
    raw = [(p, f, pr) for (p, f, pr) in raw if p > 0]
    if not raw:
        return None

    # MERGE_TOL: LTF 는 0.5×ATR, HTF 는 %캡(_TOL_PCT×price)이 지배 — 고-ATR TF chain-merge 폭발 차단.
    merge_tol = min(_TOL_ATR_MULT * atr, _TOL_PCT * mark)
    max_width = _MAX_BAND_WIDTH_ATR * atr
    touch_tol = _TOUCH_TOL_ATR_MULT * atr
    supports: List[GradedZone] = []
    resistances: List[GradedZone] = []
    for lo, hi, fams_raw, n, prom in _cluster(raw, merge_tol, max_width):
        center = (lo + hi) / 2.0
        fams = tuple(sorted(set(fams_raw)))
        tc, vol, age = _measure_touch(center, lo, hi, cc, touch_tol)
        # price-relative role 라벨(straddle = 현재가 관통 band — 표시·진입가드용).
        if hi < mark:
            role = "support"
        elif lo > mark:
            role = "resistance"
        else:
            role = "straddle"
        z = GradedZone(
            tf=tf, center=center, lo=lo, hi=hi, role=role,
            prominence_atr=round(prom, 4), touch_count=tc, volume_at_level=round(vol, 2),
            family_density=len(fams), age_bars=age, width_atr=round((hi - lo) / atr, 4),
            families=fams, n_levels=n,
        )
        # P0b(2026-06-15): center 단일 라우팅 — 한 zone 은 한 리스트만. 구 straddle 이중계상
        # (z.lo<mark→supports ∧ z.hi>mark→resistances)이 한 band 를 지지·저항 양쪽에 넣어
        # select_style_sr 가 SUP==RES 로 퇴화하던 것(진입좌표 마비) 폐기. center<mark=지지/이상=저항
        # (select_directional_sr 와 동일 규칙 → 표시·진입 selector 정합). straddle(lo<mark<hi)은
        # center 가 기우는 쪽 1개 리스트로(role='straddle' 라벨은 zone_scenario D1·deeper-pool 가드가 소비).
        if z.center < mark:
            supports.append(z)
        else:
            resistances.append(z)

    supports.sort(key=lambda z: z.hi, reverse=True)     # 위에서부터(가까운 지지 우선; 진입 enter1=target.hi)
    resistances.sort(key=lambda z: z.lo)                # 아래에서부터(가까운 저항 우선)
    return TFLevels(tf=tf, atr=atr, supports=tuple(supports), resistances=tuple(resistances))


def build_sr_map(snapshot, tfs: Optional[Sequence[str]] = None) -> Optional[SRLevelMap]:
    """snapshot → 전(또는 지정) TF 의 SRLevelMap. mark 불가 시 None. TF별 graceful skip."""
    mark = _f(getattr(snapshot, "mark_price", 0.0))
    if mark <= 0:
        return None
    use_tfs = tuple(tfs) if tfs else tuple(_TF_ATTR.keys())
    by_tf: Dict[str, TFLevels] = {}
    for tf in use_tfs:
        tl = build_tf_levels(_candles(snapshot, tf), tf, mark)
        if tl is not None:
            by_tf[tf] = tl
    return SRLevelMap(current_price=mark, by_tf=by_tf)


def select_style_sr(srmap: SRLevelMap, sr_tfs: Sequence[str], mark: float) -> StyleSR:
    """스타일 참조 TF 들에서 최근접 S/R — 진입 경계(지지 hi / 저항 lo) 기준(enter1=target.hi 에 적합).

    P0b(2026-06-15) 이후 build_tf_levels 가 center 단일 라우팅 → supports(center<mark)·resistances
    (center>=mark)가 disjoint → nearest_support 와 nearest_resistance 가 같은 객체일 수 없음(구 straddle
    이중계상 SUP==RES 퇴화 폐기). straddle 이 nearest 로 뽑혀도 zone_scenario born_pct·D1·불변식이 reject.

    [squeeze-reject 2026-06-16 fee-relative] nearest_support.hi 와 nearest_resistance.lo 의 gap(=진입~TP
    gross reward)이 _squeeze_tol(=fee_floor, fee 후 -EV) 이하 = **무공간**(TP 공간 fee 후 0). 이 셋업은 진입해도
    즉시 tp_room_blocked → churn → 진입 0. 무공간이면 *양방향* 진입후보 자격 박탈(둘 다 None →
    build_zone_scenario 흡수, 큐 미적재). ⚠️ 구 임계 _TOL_PCT(0.4%×mark 고정, TF-blind)는 scalp(gap<0.4%)
    100% 사멸(diagnose_zone_supply no_sr 50%) → **fee_floor(room_sufficient 와 동일 의미축, _squeeze_tol 참조)**로
    교체. env=CRYPTO_SR_SQUEEZE_FEE_K(수치만, 도리#6). display selector(select_directional/significant)는
    불변(대시보드 S/R 표시 유지) — 진입 selector 만 무공간 거부.
    """
    tfs = tuple(t for t in sr_tfs if t in (srmap.by_tf or {}))
    sup_cands: List[GradedZone] = []
    res_cands: List[GradedZone] = []
    for t in tfs:
        tl = srmap.by_tf[t]
        sup_cands.extend(tl.supports)
        res_cands.extend(tl.resistances)
    # RC1(2026-06-29): 진입경계 *비교차* 선택 — support 는 hi<mark(되돌아옴 target; zone_scenario born_pct
    # enter1=target.hi<mark 와 정합), resistance 는 lo>mark(위 TP 공간). straddle(mark 관통: hi>mark/lo<mark)
    # band 를 nearest 후보에서 제외한다. 구 로직(전체 풀 max-hi sup / min-lo res)은 mark 주변 straddle 쌍을
    # 뽑아 nearest_support.hi > nearest_resistance.lo 로 **교차(gap<0)** → fine-TF(scalp 1m/5m/15m)에서 100%
    # squeeze-reject(단타 진입 0건, session_20260629_p_entry_fill_zero_rootcause 실측 ADA −0.069%/XRP −0.200%).
    # 교차 straddle 은 어차피 born_pct/D1 가 하류 reject(손실 0). 비교차 선택 후 squeeze 는 *진짜* 무공간만 거른다
    # (probe 검증: ADA −0.139%→+0.208%·XRP→+0.219%·NEAR→+0.396%·FIL→+0.164% PASS / DOGE +0.069% 정당 REJ 유지).
    sup_below = [z for z in sup_cands if float(z.hi) < mark]
    res_above = [z for z in res_cands if float(z.lo) > mark]
    nearest_support = max(sup_below, key=lambda z: z.hi) if sup_below else None
    nearest_resistance = min(res_above, key=lambda z: z.lo) if res_above else None
    # squeeze-reject: 진입(지지hi)과 반대(저항lo) gap(=진입~TP gross reward)이 fee 후 -EV(fee_floor 0.16%)
    # 이하면 무공간 → 양방향 후보 박탈. 구 0.4%-of-mark(TF-blind, scalp 100% 사멸) 폐기 → room floor 통일.
    if nearest_support is not None and nearest_resistance is not None:
        gap = float(nearest_resistance.lo) - float(nearest_support.hi)
        if gap <= _squeeze_tol(mark):
            return StyleSR(tfs=tfs, nearest_support=None, nearest_resistance=None)
    return StyleSR(tfs=tfs, nearest_support=nearest_support, nearest_resistance=nearest_resistance)


def select_directional_sr(srmap: SRLevelMap, sr_tfs: Sequence[str], mark: float) -> StyleSR:
    """표시/room 용 **방향성** 최근접 — 지지=center<mark 중 최고, 저항=center>mark 중 최저.

    select_style_sr(경계 hi/lo 기준=진입용)와 달리 center 로 방향 분리(지지는 항상 현재가 아래·저항은
    항상 위)해 표시/room 에 쓴다. room(compute_expected_net_r)도 '다음 반대 구조'가 방향성이라 이걸 쓴다.
    P0b 이후 build_tf_levels 가 이미 center 단일 라우팅이라 한 zone 은 한 리스트에만 있으나, id dedup 은
    수동 구성 map(테스트) 방어로 유지. straddle 은 center 가 기우는 쪽으로 분류(역전·겹침 구조적 불가).
    """
    tfs = tuple(t for t in sr_tfs if t in (srmap.by_tf or {}))
    sup_c: List[GradedZone] = []
    res_c: List[GradedZone] = []
    seen = set()
    for t in tfs:
        tl = srmap.by_tf[t]
        for z in (tuple(tl.supports) + tuple(tl.resistances)):
            if id(z) in seen:
                continue
            seen.add(id(z))
            (sup_c if z.center < mark else res_c).append(z)
    nearest_support = max(sup_c, key=lambda z: z.center) if sup_c else None
    nearest_resistance = min(res_c, key=lambda z: z.center) if res_c else None
    return StyleSR(tfs=tfs, nearest_support=nearest_support, nearest_resistance=nearest_resistance)


# ── R-5 (SR_OBSERVE_REDESIGN.md §4): cross-TF 동가격 zone 합류 → mtf_zone_mult ──────────────────
# 멀티-TF S/R 합류(같은 가격대가 여러 TF서 동시에 S/R) = 강한 구조(established TA). target zone 의 strength
# 승수(compute_zone_strength mtf_zone_mult, placeholder 1.0 치료). 수치=문헌 prior(0-A, IC-reweightable).
_MTF_TOL_ATR = 0.5     # |z.center − target.center| ≤ 0.5×target_ATR = '동가격'(target TF 변동성 스케일)
_MTF_MULT_PER_TF = 0.15  # 합류 TF 당 +15%
_MTF_MULT_CAP = 1.6    # 최대 +60%(무한증폭 차단)


def mtf_confluence_mult(srmap: SRLevelMap, center: float, role: str, target_tf: str) -> float:
    """target zone(center, role, target_tf) 과 *다른 TF* 의 동-방향 리스트 동가격 zone 합류 수 → strength 승수(≥1).

    멀티-TF 합류 = 강한 S/R(established). 매칭 = role-routed 리스트(supports/resistances, P0b center 라우팅
    — straddle 도 center 기준 포함 = 그 가격의 실 구조레벨이라 합류로 보는 게 정확, Codex S3 확인). target_tf
    의 ATR 로 '동가격' 허용폭 산출(변동성 스케일). srmap read-only(detection/좌표 불변, observe-safe).
    무효 입력/단일 TF → 1.0(no-op)."""
    if srmap is None or not getattr(srmap, "by_tf", None) or center <= 0:
        return 1.0
    by_tf = srmap.by_tf
    tgt = by_tf.get(str(target_tf or ""))
    atr = _f(getattr(tgt, "atr", 0.0)) if tgt is not None else 0.0
    if atr <= 0:
        return 1.0
    tol = _MTF_TOL_ATR * atr
    same = "support" if str(role) == "support" else "resistance"
    n_conf = 0
    for tf, tl in by_tf.items():
        if tf == target_tf:
            continue
        zones = tl.supports if same == "support" else tl.resistances
        if any(abs(_f(z.center) - center) <= tol for z in zones):
            n_conf += 1
    return min(_MTF_MULT_CAP, 1.0 + _MTF_MULT_PER_TF * n_conf)


# 표시용 significant 레벨 reach(×ATR_TF) — nearest 가 종종 minor swing 이라(prominence 0~25%ile) 진짜
# 강한 구조를 숨김(대표님 지적). reach 안에서 prominence 상위를 뽑되 1d 연중 극단(+98%)은 제외.
# ATR-비례 = TF별 자연 간격(15m~1.5%·1h~2.7%·4h~8%·1d~30%, 직관 아닌 변동성 스케일). 잠정 — forward 검증 대상.
_SIG_REACH_ATR_MULT = 8.0


def select_significant_sr(srmap: SRLevelMap, sr_tfs: Sequence[str], mark: float,
                          top_n: int = 2, reach_atr_mult: float = _SIG_REACH_ATR_MULT
                          ) -> dict:
    """표시 전용 — 각 방향에서 *prominence 상위* 구조 레벨 top_n(nearest 미세스윙 아님).

    대표님 지적: 표시가 select_directional_sr 의 nearest(현재가 최근접=종종 가장 약한 minor swing)만
    그려 전 TF 가 현재가에 뭉치고 진짜 강한 HTF 구조를 숨김(실측: 4h nearest_sup prominence 0%ile 인데
    같은 풀에 -3.91%/12.89ATR 강지지 존재). 여기선 reach(=reach_atr_mult×ATR_TF) 내에서 prominence_atr
    내림차순(동률 touch_count→family_density)으로 강한 레벨을 뽑는다. **진입(select_style_sr nearest)과
    무관 = 표시 전용**(거울: nearest 는 호출부가 별도로 같이 그림). center 기준 방향 분리(지지<mark<저항).
    반환 {"supports": (top_n,), "resistances": (top_n,)} — prominence 강→약 순.
    """
    tfs = tuple(t for t in sr_tfs if t in (srmap.by_tf or {}))
    sup: List[GradedZone] = []
    res: List[GradedZone] = []
    seen = set()
    for t in tfs:
        tl = srmap.by_tf[t]
        reach = reach_atr_mult * float(tl.atr) if (tl.atr and tl.atr > 0) else None
        for z in (tuple(tl.supports) + tuple(tl.resistances)):
            if id(z) in seen:
                continue
            seen.add(id(z))
            if reach is not None and abs(float(z.center) - mark) > reach:
                continue            # 연중 극단(1d +98% 등) 제외 — 도달권 밖
            (sup if z.center < mark else res).append(z)

    def _key(z):  # prominence 1차, 동률 재테스트(touch)·family 다양성
        return (float(z.prominence_atr), int(z.touch_count), int(z.family_density))
    sup.sort(key=_key, reverse=True)
    res.sort(key=_key, reverse=True)
    return {"supports": tuple(sup[:max(0, top_n)]), "resistances": tuple(res[:max(0, top_n)])}


__all__ = [
    "GradedZone", "TFLevels", "SRLevelMap", "StyleSR",
    "build_tf_levels", "build_sr_map", "select_style_sr", "select_directional_sr",
    "select_significant_sr",
]
