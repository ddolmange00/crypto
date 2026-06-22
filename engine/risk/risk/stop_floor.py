"""engine/risk/risk/stop_floor.py — 최소 스탑 거리 플로어 (P1).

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
"""

from __future__ import annotations

import dataclasses
import os
from typing import Any, Optional, Tuple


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
    # 스케일하면 안 된다. structural_stop 의 sl_basis=="zone_scenario" carve-out(executor.py:1763)과 대칭.
    # (zone SL 이 과도하게 tight 한 문제는 build_zone_scenario 거리가드에서 해결할 일 — stop_floor 우회로
    #  덮는 건 근본 아님. ADA 롱 SL 0.1728/TP 0.1915 = 이 carve-out 부재가 구조좌표 0.17319/0.1797 덮어쓴 사례.)
    if str(getattr(signal, "sl_basis", "") or "") == "zone_scenario":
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
    from engine.execute.execution.trade_style_policy import get_style_sl_geometry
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
            from engine.decide.signal.sl_basis_registry import override_basis
            _b = override_basis("floor")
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
