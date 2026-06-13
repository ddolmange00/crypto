"""engine/analysis/confluence_zone_map.py — B2: Confluence Zone Map (Layer1 "WHERE", 2026-06-11).

마스터플랜 §16 B2 / CONFLUENCE_ZONE_DESIGN §1·§8. 흩어진 가격레벨 생산자(key_levels·fibonacci·
volume_profile …)를 **하나의 가격축에 투영**하고, ATR 허용오차로 **band(구간)** 로 클러스터링한다.
"지지선" → "지지구간". 진입의 WHERE 토대(이 위에 break/hold·expected_net_R·사다리가 얹힌다).

설계 원칙(불가침):
- **레벨 수식 재작성 금지** — 기존 생산자 출력만 ingest(중복구현 회피).
- **강도 = source-family 다양성(density)이지 raw count 아님 (GPT §8-1, 0-A)** — 피보·스윙·이평이 같은
  OHLC서 파생 → "독립 4표" 아님. band 의 *서로 다른 family 개수* 로 신뢰도. **가중치 하드코딩 금지** —
  family/density 를 raw emit 하고, 어느 family·density 가 hold/break·net-R 변별력 있는지는 cohort 가 측정.
- **role = 가격상대(price-relative)** — 현재가 아래=support 후보, 위=resistance 후보(보편·견고).
- 순수 read-only. 행동 무변경(observe). expected_net_R(B3)·break/hold(B5)가 이 map 을 소비.

미포함(후속): MA/VWAP 레벨, liquidation-map(날조 가능성 → family down-weight 후 추가, §16 G22).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from engine.analysis.fibonacci import detect_fib_levels
from engine.analysis.key_levels import analyze_key_levels
from engine.analysis.technical import wilder_atr
from engine.analysis.volume_profile import compute_volume_profile

# source-family 분류(중복 레벨이 같은 family 면 density 1 로만 카운트 = 독립증거 과대평가 차단)
_FAMILY = {
    "pdh": "pdhl", "pdl": "pdhl", "pwh": "pdhl", "pwl": "pdhl",
    "swing_high": "swing", "swing_low": "swing",
    "round_number": "round",
}


@dataclass(frozen=True)
class Zone:
    center: float
    lo: float
    hi: float
    families: Tuple[str, ...]   # band 에 기여한 *서로 다른* source family (정렬)
    density: int                # len(families) — 신뢰도 1차 근사(가중치는 cohort 가 결정)
    role: str                   # "support" | "resistance" (현재가 상대)
    n_levels: int               # raw 레벨 수(투명성 — density 와 별개)


@dataclass(frozen=True)
class ZoneMap:
    current_price: float
    atr: float
    zones: Tuple[Zone, ...]              # center 오름차순
    nearest_support: Optional[Zone]      # 현재가 바로 아래 band
    nearest_resistance: Optional[Zone]   # 현재가 바로 위 band

    def dist_to_support_atr(self) -> Optional[float]:
        if self.nearest_support is None or self.atr <= 0:
            return None
        return round((self.current_price - self.nearest_support.hi) / self.atr, 3)

    def dist_to_resistance_atr(self) -> Optional[float]:
        if self.nearest_resistance is None or self.atr <= 0:
            return None
        return round((self.nearest_resistance.lo - self.current_price) / self.atr, 3)


def _collect_levels(snapshot, current_price: float) -> List[Tuple[float, str]]:
    """기존 생산자 → [(price, family)]. 레벨 수식 재작성 없음."""
    out: List[Tuple[float, str]] = []
    c15 = tuple(getattr(snapshot, "candles_15m", ()) or ())
    c1h = tuple(getattr(snapshot, "candles_1h", ()) or ())
    c1d = tuple(getattr(snapshot, "candles_1d", ()) or ())

    # key_levels (pdh/pdl/pwh/pwl/swing/round) — 1d 필요
    if c1d:
        try:
            kl = analyze_key_levels(current_price, c1d, c1h or None)
            for lv in kl.levels:
                fam = _FAMILY.get(getattr(lv, "level_type", ""), "other")
                p = float(getattr(lv, "price", 0.0) or 0.0)
                if p > 0:
                    out.append((p, fam))
        except Exception:  # noqa: BLE001 — 한 소스 실패가 map 전체를 깨지 않게
            pass

    # fibonacci golden pocket (15m swing 기준)
    if c15:
        try:
            fib = detect_fib_levels(c15)
            if fib is not None:
                for p in (fib.golden_pocket_low(), fib.golden_pocket_high()):
                    if isinstance(p, (int, float)) and p > 0:
                        out.append((float(p), "fib"))
        except Exception:  # noqa: BLE001
            pass

    # volume profile POC/VAH/VAL (1h 기준)
    if c1h:
        try:
            vp = compute_volume_profile(c1h, buckets=20)
            if vp is not None:
                for p in (vp.poc, vp.vah, vp.val):
                    if isinstance(p, (int, float)) and p > 0:
                        out.append((float(p), "vpvr"))
        except Exception:  # noqa: BLE001
            pass

    # Phase 1 (2026-06-13, 매매시스템 재설계 §다중TF 구조맵) — 주봉/월봉 swing high/low =
    # 상위TF 주요 지지/저항을 구조맵에 합류(대표님 미션 "각 TF별 지지/저항 구간"). LTF 레벨과
    # 겹치면 density↑(진짜 confluence). ⚠️ build_zone_map 소비자는 observe 둘뿐(zone_scenario·
    # engine_profile B2 ctx) = live 진입 경로 0 → 행동변화 0(observe enrichment). find_swing_highs/
    # lows(2,2) 재사용. ±30% 근접만(ancient far level 제외). rollback=CRYPTO_HTF_ZONE_LEVELS_ENABLED=0.
    import os as _os_hz
    if _os_hz.getenv("CRYPTO_HTF_ZONE_LEVELS_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", ""
    ) and current_price > 0:
        try:
            from engine.analysis.indicators import find_swing_highs, find_swing_lows
            for _attr, _fam in (("candles_1w", "htf_w"), ("candles_1mo", "htf_mo")):
                _cs = tuple(getattr(snapshot, _attr, ()) or ())
                if len(_cs) < 5:
                    continue
                _hi = [float(getattr(c, "high", 0.0) or 0.0) for c in _cs]
                _lo = [float(getattr(c, "low", 0.0) or 0.0) for c in _cs]
                for _i in find_swing_highs(_hi, 2, 2):
                    _p = _hi[_i]
                    if _p > 0 and abs(_p - current_price) / current_price <= 0.30:
                        out.append((_p, _fam))
                for _i in find_swing_lows(_lo, 2, 2):
                    _p = _lo[_i]
                    if _p > 0 and abs(_p - current_price) / current_price <= 0.30:
                        out.append((_p, _fam))
        except Exception:  # noqa: BLE001 — 한 소스 실패가 map 전체를 깨지 않게
            pass

    return out


def _cluster(levels: List[Tuple[float, str]], tol: float) -> List[Tuple[float, float, List[str], int]]:
    """가격 정렬 후 tol(절대가격) 이내 인접 레벨을 band 로 병합.
    반환 [(lo, hi, families_raw, n_levels)] — families_raw 는 중복포함(상위서 set 화)."""
    if not levels:
        return []
    ordered = sorted(levels, key=lambda x: x[0])
    bands: List[Tuple[float, float, List[str], int]] = []
    lo, hi = ordered[0][0], ordered[0][0]
    fams = [ordered[0][1]]
    n = 1
    for price, fam in ordered[1:]:
        if price - hi <= tol:                # 직전 band hi 와 tol 이내 → 병합
            hi = price
            fams.append(fam)
            n += 1
        else:
            bands.append((lo, hi, fams, n))
            lo, hi, fams, n = price, price, [fam], 1
    bands.append((lo, hi, fams, n))
    return bands


def build_zone_map(snapshot, *, tol_atr_mult: float = 0.5) -> Optional[ZoneMap]:
    """snapshot → ConfluenceZoneMap. 레벨 부족/ATR 불가 시 None.

    tol_atr_mult: band 병합 허용오차 = tol_atr_mult × ATR(15m). 작을수록 좁은 band.
    """
    price = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    if price <= 0:
        return None
    c15 = tuple(getattr(snapshot, "candles_15m", ()) or ())
    atr = 0.0
    if len(c15) >= 15:
        try:
            atr = float(wilder_atr(c15, 14) or 0.0)
        except Exception:  # noqa: BLE001
            atr = 0.0
    if atr <= 0:
        return None

    levels = _collect_levels(snapshot, price)
    if not levels:
        return ZoneMap(price, atr, (), None, None)

    tol = tol_atr_mult * atr
    raw_bands = _cluster(levels, tol)
    zones: List[Zone] = []
    for lo, hi, fams_raw, n in raw_bands:
        fams = tuple(sorted(set(fams_raw)))
        center = (lo + hi) / 2.0
        role = "support" if center < price else "resistance"
        zones.append(Zone(center=center, lo=lo, hi=hi, families=fams,
                          density=len(fams), role=role, n_levels=n))
    zones.sort(key=lambda z: z.center)

    supports = [z for z in zones if z.hi < price]
    resistances = [z for z in zones if z.lo > price]
    nearest_support = max(supports, key=lambda z: z.hi) if supports else None
    nearest_resistance = min(resistances, key=lambda z: z.lo) if resistances else None
    return ZoneMap(price, atr, tuple(zones), nearest_support, nearest_resistance)


__all__ = ["Zone", "ZoneMap", "build_zone_map"]
