"""engine/observe/analysis/btc_multitf_state.py — 통합 BTC 다중TF 컨텍스트 코어 (Phase 3, 2026-06-13 재설계).

대표님 미션: "1순위는 비트코인의 움직임·방향성" — 단 *예측/하드게이트*가 아니라 **전 타임프레임의
BTC 추세·구조를 한 번에 파악해 소프트 프라이어(가중치)로 공급**한다. 알트는 BTC 베타라 이 앵커가
모든 심볼의 방향 *맥락*이 된다.

핵심 불변(블루프린트):
  - 출력은 **연속 float(trend_confidence ∈ [-1,+1]) + 구조 zone** 이다. 절대 verdict 문자열도,
    binary on/off 게이트도 아니다. "하락장이니 숏만" 같은 하드 방향차단을 만들지 않는다
    (FOMO 재발 = 이전 교훈). 소비자는 이걸 *가중치*로만 쓴다.
  - trend_direction_from_candles(봇 표준 EMA 정배열) 재사용 — 재계산 아님. 월봉(history<51)은
    단기 EMA(8/21)로 산출(정직 표기).
  - 순수 read-only. observe-first(P3 단계엔 어떤 진입결정·사이징도 이 state 를 안 읽음).

스캔당 BTC 스냅샷에서 1회 산출 → dataclasses.replace 로 각 심볼 snapshot.btc_multitf_state 주입
(RS 주입 패턴과 동형). 반환 None 은 technical 모듈 로드 실패(하드)뿐 — 캔들 부족은 해당 TF
라벨 None + confidence 0 인 state 로 표현(소비자는 None 필드와 0-confidence 둘 다 핸들).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, Optional

# trend_confidence 가중치(상위TF 가중↑ = 구조 맥락 우선). ⚠️ 소프트 confidence 집계용 *설계값*이지
# 최적화 산물 아님(0-A) — 게이트가 아니라 가중치라 정밀도 비민감. env 로 일괄 스케일 가능.
_TF_SPECS = (
    # (key, snapshot_attr, ema_fast, ema_slow, weight)
    ("15m", "candles_15m", 20, 50, 0.5),
    ("30m", "candles_30m", 20, 50, 0.7),
    ("1h", "candles_1h", 20, 50, 1.0),
    ("4h", "candles_4h", 20, 50, 1.5),
    ("1d", "candles_1d", 20, 50, 2.0),
    ("1w", "candles_1w", 20, 50, 2.5),
    ("1mo", "candles_1mo", 8, 21, 2.0),  # 월봉 history<51 → 단기 EMA(정직 표기)
)
# htf_align_score 에 쓰는 상위TF 집합(±1 합, [-4,+4]).
_HTF_ALIGN_KEYS = ("1h", "4h", "1d", "1w")


def _rs_lookback() -> int:
    """per-TF RS 수익률 lookback 봉 수. env CRYPTO_RS_LOOKBACK_BARS(기본 24 — 기존
    relative_strength.rs_lookback_bars() 와 동일 기본값으로 정렬, 의미 드리프트 방지[Codex S3])."""
    try:
        v = int(os.getenv("CRYPTO_RS_LOOKBACK_BARS", "24"))
        return v if v >= 1 else 24
    except (TypeError, ValueError):
        return 24


def pct_change_over(candles, lookback: int):
    """최근 lookback 봉 % 수익률 = (close[-1] − close[-1-lookback]) / close[-1-lookback]. 부족/불가 → None.

    알트·BTC 가 동일 lookback·동일 TF 를 쓰면 같은 wall-clock 윈도우(Binance klines 경계 정렬) →
    rs = alt_pct − btc_pct 가 BTC 대비 상대강도(기존 relative_strength.vs_btc_pct 규약 동형)."""
    try:
        n = len(candles)
        if n < lookback + 1:
            return None
        c_now = float(getattr(candles[-1], "close", 0.0) or 0.0)
        c_then = float(getattr(candles[-1 - lookback], "close", 0.0) or 0.0)
        if c_then <= 0 or c_now <= 0:   # 둘 다 양수일 때만(가짜 -1.0 수익률 차단, Codex S3)
            return None
        return (c_now - c_then) / c_then
    except Exception:  # noqa: BLE001
        return None


@dataclass(frozen=True)
class BtcMultiTFState:
    """BTC 전 TF 추세/구조 스냅샷. 소프트 프라이어(가중치) 전용 — 게이트 아님."""

    mark_price: float
    per_tf_trend: Dict[str, Optional[str]]   # {"15m":"bullish"/"bearish"/None, ...}
    trend_confidence: float                  # [-1,+1] 가중합. +1=전TF 강세, -1=전TF 약세, 0=혼조/미상
    htf_align_score: int                     # {1h,4h,1d,1w} bull(+1)/bear(-1)/None(0) 합 [-4,+4]
    per_tf_return: Optional[Dict[str, Optional[float]]] = None  # BTC TF별 % 수익률(per-TF RS 기준). None=미산출
    nearest_support: Optional[float] = None  # build_zone_map nearest support zone center
    nearest_resistance: Optional[float] = None
    support_dist_atr: Optional[float] = None
    resist_dist_atr: Optional[float] = None
    n_zones: int = 0

    def is_uptrend_biased(self) -> bool:
        """trend_confidence > 0 (소프트 — 진입 차단용 아님, 가중/표시용)."""
        return self.trend_confidence > 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mark_price": self.mark_price,
            "per_tf_trend": dict(self.per_tf_trend),
            "trend_confidence": self.trend_confidence,
            "htf_align_score": self.htf_align_score,
            "per_tf_return": dict(self.per_tf_return) if self.per_tf_return else None,
            "nearest_support": self.nearest_support,
            "nearest_resistance": self.nearest_resistance,
            "support_dist_atr": self.support_dist_atr,
            "resist_dist_atr": self.resist_dist_atr,
            "n_zones": self.n_zones,
        }


def _confidence_scale() -> float:
    """env CRYPTO_BTC_TREND_CONFIDENCE_SCALE — confidence 일괄 스케일(기본 1.0, [0,1] 클램프)."""
    try:
        v = float(os.getenv("CRYPTO_BTC_TREND_CONFIDENCE_SCALE", "1.0"))
        if v != v:
            return 1.0
        return max(0.0, min(1.0, v))
    except (TypeError, ValueError):
        return 1.0


def build_btc_multitf_state(snapshot: Any) -> Optional[BtcMultiTFState]:
    """BTC 스냅샷 → BtcMultiTFState. fail-soft.

    snapshot 은 BTC(앵커) 스냅샷. candles_30m/1w/1mo 는 Phase 1 에서 적재됨.
    반환 None = technical 모듈 로드 실패(하드 실패)뿐. **캔들 부족/한 TF 실패는 None 으로 비교가
    아니라 해당 TF per_tf_trend=None + confidence 분모 미포함**(전 TF 부족이면 confidence 0 인 state).
    """
    try:
        from engine.observe.analysis.technical import trend_direction_from_candles as _tdc
    except Exception:  # noqa: BLE001
        return None

    mark = 0.0
    try:
        mark = float(getattr(snapshot, "mark_price", 0.0) or 0.0)
    except (TypeError, ValueError):
        mark = 0.0

    per_tf: Dict[str, Optional[str]] = {}
    per_tf_ret: Dict[str, Optional[float]] = {}
    _lb = _rs_lookback()
    num = 0.0
    den = 0.0
    for key, attr, fast, slow, weight in _TF_SPECS:
        label: Optional[str] = None
        ret: Optional[float] = None
        try:
            cs = tuple(getattr(snapshot, attr, ()) or ())
            if len(cs) >= slow:
                label = _tdc(cs, fast=fast, slow=slow)
            ret = pct_change_over(cs, _lb)
        except Exception:  # noqa: BLE001 — 한 TF(접근/산출) 실패가 전체를 깨지 않게
            label = None
            ret = None
        per_tf[key] = label
        per_tf_ret[key] = ret
        if label == "bullish":
            num += weight
            den += weight
        elif label == "bearish":
            num -= weight
            den += weight
        # None → 가중 미반영(분모에도 미포함 = "미상"을 0 으로 오인하지 않음)

    confidence = (num / den) if den > 0 else 0.0
    confidence = round(confidence * _confidence_scale(), 4)

    align = 0
    for k in _HTF_ALIGN_KEYS:
        t = per_tf.get(k)
        if t == "bullish":
            align += 1
        elif t == "bearish":
            align -= 1

    # 구조 zone(nearest support/resistance) — B5: build_zone_map 폐기, sr_levels 단일 SSOT.
    # BTC HTF(1h/4h/1d) 구조 컨텍스트. 방향성 선택(지지<mark<저항, 역전/겹침 차단). 실패해도 추세 유효(None).
    nearest_support = nearest_resistance = None
    support_dist = resist_dist = None
    n_zones = 0
    try:
        from engine.observe.analysis.sr_levels import build_sr_map, select_directional_sr
        _btf = ("1h", "4h", "1d")
        srmap = build_sr_map(snapshot, tfs=_btf)
        if srmap is not None and srmap.by_tf and float(mark) > 0:
            n_zones = sum(len(t.supports) + len(t.resistances) for t in srmap.by_tf.values())
            _d = select_directional_sr(srmap, _btf, float(mark))

            def _atr_of(_z):
                _t = srmap.by_tf.get(getattr(_z, "tf", "")) if _z is not None else None
                _a = float(_t.atr) if _t is not None else 0.0
                return _a if _a > 0 else 0.0
            if _d.nearest_support is not None:
                nearest_support = float(_d.nearest_support.center)
                _sa = _atr_of(_d.nearest_support)
                support_dist = round((float(mark) - nearest_support) / _sa, 3) if _sa > 0 else None
            if _d.nearest_resistance is not None:
                nearest_resistance = float(_d.nearest_resistance.center)
                _ra = _atr_of(_d.nearest_resistance)
                resist_dist = round((nearest_resistance - float(mark)) / _ra, 3) if _ra > 0 else None
    except Exception:  # noqa: BLE001 — zone 실패해도 추세 state 는 유효
        pass

    return BtcMultiTFState(
        mark_price=mark,
        per_tf_trend=per_tf,
        trend_confidence=confidence,
        htf_align_score=align,
        per_tf_return=per_tf_ret,
        nearest_support=nearest_support,
        nearest_resistance=nearest_resistance,
        support_dist_atr=support_dist,
        resist_dist_atr=resist_dist,
        n_zones=n_zones,
    )
