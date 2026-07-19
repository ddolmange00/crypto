"""trade/levels/stops.py — SL 확장 계층: stop_floor + structural_stop 통합 (Wave1 S5 2026-07-11).

구 `stop_floor.py`(P1, 구 risk 층) + `engine/execute/execution/structural_stop.py`(IMP-284) 에서
**로직 무변경 이동**(도리 B — 구파일 2종 삭제). 함수 시그니처·수식·임계·분기 전량 보존.

executor 스테이지 순서(structural → floor)는 executor 호출측이 소유 — 본 모듈은 계산 primitive 만
제공하며 순서 배치는 변경 대상이 아니다. scenario-entry carve-out(sl_basis ∈ SCENARIO_SL_BASIS → no-op)은
**모듈 내부 + executor 호출측 이중 방어**다(Wave1 S5, deep-review): apply_stop_floor(:141)·
apply_structural_stop 서두가 자체 carve-out 하고, structural 경로는 executor 호출부
(_apply_structural_stop_stage:1930 부근)도 별도 가드한다(stop_floor 경로는 내부 carve-out 단일).

══════════════════════════════════════════════════════════════════════════════
SECTION 1 — stop_floor (최소 스탑 거리 플로어, P1)
══════════════════════════════════════════════════════════════════════════════

⭐ 2026-05-29 P1 — binance_virtual paper 데이터 + 멀티에이전트 교차검증 결과 도출.

검증된 원인 (정정된 진단)
- 타이트 스탑(median 0.28%, 전부 1% 미만)의 범인은 tier1 고정-% 도 아니고
  volatility quiet 0.85× 압축도 아니다(둘 다 이 데이터에서 발화 0건). 실제 범인은
  **저타임프레임 scalp/day 엔진의 작은 ATR × 작은 배수**:
    · Scalp1m  `_ATR_SL_MULT=1.0` → SL median 0.059%, min 0.012% (왕복수수료 0.08%의 1/6)
    · Scalp3m  ×1.5 → 0.25% · Day15m `swing_low − 0.5×ATR` → 0.20%
  1m/3m 캔들의 절대 ATR 이 작아 스탑이 노이즈 플로어 아래로 떨어져 '노이즈 사망'.

설계
- `stop_dist = max(original_stop_dist, floor_pct × entry [, atr_mult × atr])`.
- 엔진 무관 단일 적용 — scalp 엔진들은 스탑을 직접 생성(apply_sltp_multiplier 우회)하므로
  executor 단일 chokepoint 에서만 전 엔진을 잡을 수 있다.
- SL 확장 시 TP 도 동일 배율로 확장 → RR 보존 (CRYPTO_STOP_FLOOR_SCALE_TP, default ON).
  RR 보존 후 IMP-220 fee_edge_gate 가 최종 EV 심판 (음수기대면 skip).
- floor 적용 순서: 신호 생성(volatility multiplier 포함) → **stop floor** → fee_edge_gate.

ATR 항에 대한 주의 (v1 기본 비활성)
- executor 는 15m 캔들만 보유 → 1m/3m scalp 에 15m ATR×k 를 쓰면 잘못된 TF 로 과확장된다.
  따라서 `CRYPTO_STOP_FLOOR_ATR_MULT` default 0.0 (percent floor 만 작동). per-TF ATR
  하이브리드는 향후 작업. percent floor 만으로도 자살 스탑(0.059%)은 직접 교정된다.

토글
- env CRYPTO_STOP_FLOOR_ENABLED (default 1 = 활성; "0" 으로 두면 no-op)
- env CRYPTO_STOP_FLOOR_PCT (default 0.0035 = 0.35%, 왕복수수료 0.08%의 ~4배; 0<x<0.1)
- env CRYPTO_STOP_FLOOR_ATR_MULT (default 0.0 = ATR 항 비활성; x>=0)
- env CRYPTO_STOP_FLOOR_SCALE_TP (default 1 = TP 동일배율 확장으로 RR 보존)

회귀 안전 / fail-safe
- disabled / entry≤0 / sl≤0 / original_stop_dist≤0 / floor≤original → (signal, None) no-op.
- frozen TradeSignal 은 dataclasses.replace 로 새 객체 생성 (원본 불변).

══════════════════════════════════════════════════════════════════════════════
SECTION 2 — structural_stop (IMP-284 MVP① — 구조적 SL)
══════════════════════════════════════════════════════════════════════════════

배경(2026-06-01): HARD_SL 0%WR 의 근본은 타이트 고정%/ATR 스탑이 노이즈밴드 안에 있어
정상 눌림에 털리는 것(타점은 양호). 해법: 스탑을 **구조 무효화 지점(최근 스윙 저/고점) 너머**로
넓혀 노이즈 밖에 둔다. executor 가 넓어진 SL 기준으로 qty 를 재계산하므로 **risk%는 자동 보존**
(단발 MVP — 2-leg 없음). 이미 충분히 넓은(구조형) 엔진은 no-op.

정책:
- **widen-only**: 구조 SL 이 현재 SL 보다 *넓을 때만* 적용(절대 조이지 않음 — early-SL-guard 와 정합).
- 구조 레벨: candles 마지막 N봉 스윙(롱=min low / 숏=max high) ∓ ATR 버퍼.
- TP R:R 보존(stop_floor 와 동일 — 넓힌 배율로 TP 동일 확장). 미보존 옵션 가능.
- 거리 cap(max_pct)으로 비정상 광폭 스탑 방지.
- 적용 시 sl_basis="structural" 라벨(IMP-280 3d 정합).

플래그: CRYPTO_STRUCTURAL_STOP_ENABLED(default ON) / _LOOKBACK(10) / _ATR_BUFFER(0.25)
        / _MAX_PCT(0.03) / _SCALE_TP(1).
fee_edge/stop_floor 와 충돌 없음: 구조 SL 이 넓으면 stop_floor 는 no-op(보조 floor 로 남음).
`_swing_extreme` 는 apply_structural_stop(진입)과 compute_structural_trail_candidate(보유 트레일)의
공용 SSOT — 이원화 방지(대표님 도리 ③).
"""

from __future__ import annotations

import dataclasses
import os
from typing import Any, Optional, Tuple


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 1 — stop_floor
# ══════════════════════════════════════════════════════════════════════════════


def is_stop_floor_enabled() -> bool:
    # 2026-05-29 주인님 지시 — 기존 출혈문제 해결 IMP 는 default ON 반영.
    raw = os.getenv("CRYPTO_STOP_FLOOR_ENABLED", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _floor_pct() -> float:
    """최소 스탑 거리 비율 (entry 대비). 범위 밖이면 default 0.0035."""
    try:
        value = float(os.getenv("CRYPTO_STOP_FLOOR_PCT", "0.0035"))
    except (TypeError, ValueError):
        return 0.0035
    if not 0.0 < value < 0.1:
        return 0.0035
    return value


def _atr_mult() -> float:
    """ATR 항 배수. default 0.0 (percent floor 만). 음수면 0.0."""
    try:
        value = float(os.getenv("CRYPTO_STOP_FLOOR_ATR_MULT", "0.0"))
    except (TypeError, ValueError):
        return 0.0
    return value if value >= 0.0 else 0.0


def _scale_tp_enabled() -> bool:
    raw = os.getenv("CRYPTO_STOP_FLOOR_SCALE_TP", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _coerce_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def apply_stop_floor(
    signal: Any, *, atr: Optional[float] = None
) -> Tuple[Any, Optional[str]]:
    """스탑 거리를 최소 플로어까지 확장 (+ RR 보존 TP 확장).

    Args:
        signal: entry_price/stop_loss/take_profit_1/take_profit_2 보유 frozen 신호.
        atr: 동일 통화단위(가격) ATR. None 이거나 atr_mult=0 이면 percent floor 만.

    Returns:
        (signal, detail)
          · (원본, None)       → 변경 없음 (disabled / 데이터불완전 / 이미 충분히 넓음).
          · (새 신호, detail)  → 플로어 적용됨. detail 은 로깅/journal 용.
    """
    if not is_stop_floor_enabled():
        return signal, None

    # Phase 1-1 (2026-06-14, SYSTEM_REBUILD): zone scenario 진입은 *구조(zone)가 SL/TP 좌표를 정한다*는
    # 설계 전제다 → 노이즈 % floor 가 구조 SL 을 덮어쓰거나(structural invalidation 상실) TP 를 구조 너머로
    # 스케일하면 안 된다. structural_stop 의 SCENARIO_SL_BASIS carve-out(executor.py:1930)과 대칭.
    # (zone SL 이 과도하게 tight 한 문제는 build_zone_scenario 거리가드에서 해결할 일 — stop_floor 우회로
    #  덮는 건 근본 아님. ADA 롱 SL 0.1728/TP 0.1915 = 이 carve-out 부재가 구조좌표 0.17319/0.1797 덮어쓴 사례.)
    # 2026-07-19: 라벨 SSOT — fire.py 가 zone-funnel 폐기 후 own_level/scenario_structural 로 방출(구 "zone_scenario").
    from trade.strategy.scenario.types import SCENARIO_SL_BASIS
    if str(getattr(signal, "sl_basis", "") or "") in SCENARIO_SL_BASIS:
        return signal, None

    entry = _coerce_float(getattr(signal, "entry_price", None))
    sl = _coerce_float(getattr(signal, "stop_loss", None))
    if entry <= 0 or sl <= 0:
        return signal, None

    orig_stop_dist = abs(entry - sl)
    if orig_stop_dist <= 0:
        return signal, None

    # S3: 최소 스탑거리 floor 를 style-aware 로 (STYLE_SEPARATION_DESIGN). scalp-native 0.35% floor 가
    # swing 의 타이트 SL 을 충분히 넓히지 못함(스윙 조기청산). signal.trade_style(SSOT carry)로 width_mult
    # 적용 — scalp ×1.0 = byte-identical, swing 은 더 큰 최소거리. widen-only·RR보존·fee_edge 심판 불변.
    # 미상/None → scalp(가장 타이트 = fail-safe). (StyleSpec.sl_basis 소비 = 설계 근본원인 #1 배선.)
    from trade.entry.trade_style_policy import get_style_sl_geometry
    _geo = get_style_sl_geometry(getattr(signal, "trade_style", None))

    floor_dist = _floor_pct() * _geo.width_mult * entry
    atr_mult = _atr_mult()
    atr_f = _coerce_float(atr)
    if atr_mult > 0.0 and atr_f > 0.0:
        floor_dist = max(floor_dist, atr_mult * atr_f)

    if floor_dist <= orig_stop_dist:
        return signal, None  # 이미 충분히 넓음 — no-op

    factor = floor_dist / orig_stop_dist
    # signed 스케일: long(sl<entry)/short(sl>entry) 모두 entry 기준 거리 × factor.
    new_sl = entry + (sl - entry) * factor

    fields = {"stop_loss": new_sl}
    detail = (
        f"stop_floor applied: dist {orig_stop_dist / entry:.4f}→{floor_dist / entry:.4f} "
        f"(×{factor:.2f})"
    )
    if _scale_tp_enabled():
        for tp_field in ("take_profit_1", "take_profit_2"):
            tp = _coerce_float(getattr(signal, tp_field, None))
            if tp > 0:
                fields[tp_field] = entry + (tp - entry) * factor
        detail += " +TP scaled (RR preserved)"
    else:
        detail += " (TP fixed — RR degraded)"

    # IMP-280 (3d): 스탑이 min-distance 플로어(pct)로 클램프됨 → sl_basis 재스탬프(last writer).
    # signal 이 sl_basis 필드를 가질 때만 (없으면 floor 자체가 깨지지 않게 skip). fail-soft.
    try:
        if hasattr(signal, "sl_basis"):
            from trade.levels.basis import override_basis
            _b = override_basis("stop_floor")  # L-E: 두 floor 메커니즘 분리(executor 구조 플로어)
            if _b:
                fields["sl_basis"] = _b
    except Exception:  # noqa: BLE001
        pass

    try:
        new_signal = dataclasses.replace(signal, **fields)
    except (TypeError, ValueError):
        # frozen dataclass 아니거나 필드 불일치 → 안전하게 원본 유지.
        return signal, None
    return new_signal, detail


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 2 — structural_stop
# ══════════════════════════════════════════════════════════════════════════════


def is_structural_stop_enabled() -> bool:
    return os.getenv("CRYPTO_STRUCTURAL_STOP_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _lookback() -> int:
    try:
        return max(2, int(os.getenv("CRYPTO_STRUCTURAL_STOP_LOOKBACK", "10")))
    except (TypeError, ValueError):
        return 10


def _atr_buffer() -> float:
    return max(0.0, _f("CRYPTO_STRUCTURAL_STOP_ATR_BUFFER", 0.25))


def _max_pct() -> float:
    v = _f("CRYPTO_STRUCTURAL_STOP_MAX_PCT", 0.03)
    return v if 0.0 < v < 0.5 else 0.03


def _scale_tp() -> bool:
    return os.getenv("CRYPTO_STRUCTURAL_STOP_SCALE_TP", "1").strip().lower() not in ("0", "false", "no", "off")


def _coerce(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _swing_extreme(candles: Any, n: int, is_long: bool) -> Optional[float]:
    """최근 n봉 스윙 극값 — long=min(low)(지지선), short=max(high)(저항선). 부족/이상 시 None.

    apply_structural_stop(진입 시점)과 compute_structural_trail_candidate(보유 중 트레일)의
    공용 스윙 탐지 SSOT — 이원화 방지(대표님 도리 ③).
    """
    cs = list(candles or ())
    if len(cs) < n:
        return None
    window = cs[-n:]
    try:
        if is_long:
            return min(_coerce(c.low) for c in window)
        return max(_coerce(c.high) for c in window)
    except (AttributeError, ValueError):
        return None


def apply_structural_stop(
    signal: Any, candles: Any, atr: Optional[float],
) -> Tuple[Any, Optional[str]]:
    """구조적 SL 적용 (widen-only). (signal[변경시 새 객체], detail|None) 반환.

    candles: 스윙 산출용 캔들 시퀀스(.high/.low). atr: 버퍼용(없으면 0).
    """
    if not is_structural_stop_enabled():
        return signal, None
    # scenario/own-level 진입은 구조(zone/자기좌표)가 SL/TP 좌표를 이미 확정 → structural widen 이 그 좌표를
    # 덮으면 안 됨. apply_stop_floor(:141) 의 carve-out 과 대칭인 모듈 내부 방어(executor 호출측 가드와 이중).
    # 2026-07-19: 라벨 SSOT(SCENARIO_SL_BASIS) — 구 단일 라벨 "zone_scenario" → own_level/scenario_structural.
    from trade.strategy.scenario.types import SCENARIO_SL_BASIS
    if str(getattr(signal, "sl_basis", "") or "") in SCENARIO_SL_BASIS:
        return signal, None
    side = str(getattr(signal, "side", "") or "").lower()
    is_long = side == "long"
    if side not in ("long", "short"):
        return signal, None
    entry = _coerce(getattr(signal, "entry_price", None))
    sl = _coerce(getattr(signal, "stop_loss", None))
    if entry <= 0 or sl <= 0:
        return signal, None
    # wrong-side 가드(deep-review S2): long 인데 sl≥entry / short 인데 sl≤entry = 잘못된 방향의 SL.
    # 뒤집지 않고 무변경 반환 — 하류 _position_size 의 risk_per_unit≤0 → 0-qty 차단이 원래 방어선이므로
    # 여기서 SL 을 재계산해 부호를 "고쳐" 넣으면 그 방어선을 우회(진입이 새는) 위험. 원 신호 그대로 통과.
    if (is_long and sl >= entry) or ((not is_long) and sl <= entry):
        return signal, None

    # S3: SL geometry style-aware (STYLE_SEPARATION_DESIGN). signal.trade_style 가 SSOT carry 로
    # 이미 신호에 실려 있음(executor resolve_trade_style 와 동일 소스) → SL 스테이지(executor:569)가
    # style 결정(:810) 前이어도 여기서 직접 읽어 적용 가능(executor 순서 재배치 불요 = SL 좌표 S0 회귀 회피).
    # 미상/None → scalp 배수(1.0) = byte-identical. swing 은 더 깊은 lookback·넓은 buffer/cap.
    from trade.entry.trade_style_policy import get_style_sl_geometry
    _geo = get_style_sl_geometry(getattr(signal, "trade_style", None))

    n = max(2, int(round(_lookback() * _geo.lookback_mult)))  # S3: scalp ×1.0 → 무변
    swing = _swing_extreme(candles, n, is_long)  # 공용 SSOT (거동보존 추출)
    if swing is None or swing <= 0:
        return signal, None

    buf = max(0.0, _coerce(atr)) * _atr_buffer() * _geo.width_mult  # S3: scalp ×1.0 → 무변
    struct_sl = (swing - buf) if is_long else (swing + buf)

    # widen-only: 롱은 더 낮을 때, 숏은 더 높을 때만 (현재보다 넓음)
    if is_long and struct_sl >= sl:
        return signal, None
    if (not is_long) and struct_sl <= sl:
        return signal, None

    # 거리 cap (비정상 광폭 방지). S3: swing 은 더 넓은 구조 SL 허용(cap ×width_mult).
    # scalp(×1.0)은 _max_pct()(이미 <0.5) 그대로 = byte-identical. 스케일 결과가 0.5 이상으로
    # 폭주할 때만 안전상한(0.49) 적용 — 미스케일(scalp) 값은 절대 조이지 않음(Codex S3).
    _max_pct_eff = _max_pct() * _geo.width_mult
    if _max_pct_eff >= 0.5:
        _max_pct_eff = 0.49
    max_dist = entry * _max_pct_eff
    if abs(entry - struct_sl) > max_dist:
        struct_sl = (entry - max_dist) if is_long else (entry + max_dist)
        # cap 후에도 현재보다 넓지 않으면 no-op
        if is_long and struct_sl >= sl:
            return signal, None
        if (not is_long) and struct_sl <= sl:
            return signal, None

    old_risk = abs(entry - sl)
    new_risk = abs(entry - struct_sl)
    if new_risk <= 0 or old_risk <= 0:
        return signal, None
    factor = new_risk / old_risk

    fields = {"stop_loss": struct_sl, "sl_basis": "structural"}
    detail = f"structural_stop: SL {sl:.6f}→{struct_sl:.6f} (dist {old_risk/entry:.4f}→{new_risk/entry:.4f}, ×{factor:.2f})"
    if _scale_tp():
        for tp_field in ("take_profit_1", "take_profit_2"):
            tp = _coerce(getattr(signal, tp_field, None))
            if tp > 0:
                fields[tp_field] = entry + (tp - entry) * factor
        detail += " +TP scaled (RR preserved)"
    else:
        detail += " (TP fixed — RR 악화 주의: SL만 넓힘)"

    try:
        new_signal = dataclasses.replace(signal, **fields)
    except (TypeError, ValueError):
        return signal, None
    return new_signal, detail


def compute_structural_trail_candidate(
    position: Any, candles: Any, atr: Optional[float],
) -> Optional[float]:
    """보유 중 구조 트레일 SL candidate — 최근 스윙 극값 ∓ ATR버퍼 (ratchet 은 호출자 몫).

    대표님 2026-07-08: ATR mark-추종 트레일("팍 쪼임") 대신 **새 지지선(스윙로우)** 기반 트레일.
    "밑에서 횡보하다 기존 손절선보다 위에 새 지지선 생기면 그 위로 적당한 버퍼 두고 끌어올림."
    apply_structural_stop(진입)과 동일 스윙 SSOT(_swing_extreme)·style geometry 재사용 — 이원화 X.
    진입 시점 structural_stop 이 초기 넓은 스톱을 잡고, 이 함수가 보유 중 새 스윙 형성 시 상향.

    Returns: candidate SL(호출자가 ratchet-only 로 적용). 산출 불가 시 None.
    wider-of-two 결합 = :func:`select_wider_of_two_trail` · ATR peak 후보 =
    :func:`compute_atr_peak_trail_candidate` (B-WOT).
    """
    from trade.execute.base import PositionSide
    side = str(getattr(position, "side", "") or "")
    _sv = getattr(position, "side", None)
    is_long = (_sv == PositionSide.LONG) or side.lower().endswith("long")
    if not (is_long or (_sv == PositionSide.SHORT) or side.lower().endswith("short")):
        return None
    a = max(0.0, _coerce(atr))
    if a <= 0:
        return None
    from trade.entry.trade_style_policy import get_style_sl_geometry
    _geo = get_style_sl_geometry(getattr(position, "trade_style", None))
    n = max(2, int(round(_lookback() * _geo.lookback_mult)))
    swing = _swing_extreme(candles, n, is_long)
    if swing is None or swing <= 0:
        return None
    buf = a * _atr_buffer() * _geo.width_mult
    cand = (swing - buf) if is_long else (swing + buf)
    return cand if cand > 0 else None


def compute_atr_peak_trail_candidate(
    *,
    is_long: bool,
    peak: float,
    atr: Optional[float],
    mult: float = 2.0,
) -> Optional[float]:
    """B-WOT: peak-anchored ATR 트레일 후보 (**mark-추종 아님**).

    long  SL = peak − mult×ATR · short = peak + mult×ATR.
    구 pre-TP ``mark∓ATR×mult``("팍 쪼임") 와 다름 — peak 앵커라 정상 눌림 room 이 더 큼.
    peak≤0 / atr≤0 / mult≤0 → None.
    """
    try:
        p = float(peak)
        a = float(atr) if atr is not None else 0.0
        m = float(mult)
    except (TypeError, ValueError):
        return None
    if not (p > 0 and a > 0 and m > 0):
        return None
    if p != p or a != a or m != m:  # NaN
        return None
    cand = (p - a * m) if is_long else (p + a * m)
    return cand if cand > 0 else None


def select_wider_of_two_trail(
    *,
    is_long: bool,
    structural: Optional[float],
    atr_cand: Optional[float],
) -> Optional[float]:
    """B-WOT: 구조·ATR 후보 중 **wider-of-two**(눌림 room 더 큰 쪽).

    · long: lower SL = wider → ``min`` of available positives
    · short: higher SL = wider → ``max`` of available positives
    · 한쪽만 유효 → 그 값(구조 불명확 시 ATR 백업 / ATR 불가 시 구조 only)
    · 둘 다 None → None

    효과: 구조 스윙이 너무 조이면 ATR peak 가 하한으로 막고, 구조가 이미 넓으면 구조 유지.
    mark-only ATR 단독 트레일(B-0 삭제분) 재도입 아님.
    """
    cands: list = []
    for v in (structural, atr_cand):
        if v is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f > 0 and f == f:
            cands.append(f)
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0]
    return min(cands) if is_long else max(cands)


def compute_wider_of_two_trail_candidate(
    position: Any,
    candles: Any,
    atr: Optional[float],
    mark: float,
    *,
    atr_mult: float = 2.0,
    peak: Optional[float] = None,
) -> Optional[float]:
    """B-WOT 결합 후보 = wider(structure, peak-ATR). ratchet 은 호출자.

    peak 미제공 시 position.recent_high/low 또는 mark 로 근사(호출자 peak 갱신 권장).
    """
    from trade.execute.base import PositionSide
    side = str(getattr(position, "side", "") or "")
    _sv = getattr(position, "side", None)
    is_long = (_sv == PositionSide.LONG) or side.lower().endswith("long")
    if not (is_long or (_sv == PositionSide.SHORT) or side.lower().endswith("short")):
        return None
    structural = compute_structural_trail_candidate(position, candles, atr)
    pk = peak
    if pk is None:
        if is_long:
            pk = getattr(position, "recent_high", None)
        else:
            pk = getattr(position, "recent_low", None)
    if pk is None:
        try:
            pk = float(mark)
        except (TypeError, ValueError):
            pk = None
    atr_c = None
    if pk is not None:
        atr_c = compute_atr_peak_trail_candidate(
            is_long=is_long, peak=float(pk), atr=atr, mult=atr_mult,
        )
    return select_wider_of_two_trail(
        is_long=is_long, structural=structural, atr_cand=atr_c,
    )
