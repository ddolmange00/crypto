"""Over-Extension (FOMO-tail) Entry Gate — 2-factor veto (데이터-반증 비활성무기, default OFF).

주인님 2026-06-08: 현 진입이 추세 *끝자락*(FOMO)에서 들어가 잠깐 꺾일 때 손절·시간청산. 목표 =
"끝자락 회피" 하되 **진짜 추세 시작은 막지 않기**. ~175 시나리오(wf w9c0pta77) + 검증게이트 종합 결론:

  ⭐ 가격 geometry(σ위치·ATR거리·연속봉·6봉4ATR·RSI극단)는 *추세시작과 FOMO 끝자락에서 동일*하다.
     → geometry 만으로 막으면(OR 하드캡) 진짜 추세시작도 막힌다(주인님 악몽). geometry=필요, FLOW=충분.

  ⇒ **2-factor veto**: ext_score(geometry, 0..1, 방향성) × flow_confirm(CVD기울기·signed OI·RVOL·TFI·HTF, -1..+1)
     ext<0.55              → pass(안 늘어남)
     0.55~0.80             → flow 강하면 pass(size1.0) / 약하면 size_down + queue_pullback
     ext≥0.80(or hardcap)  → flow 강확인(독립 3패밀리: CVD up AND TFI 같은편 AND RVOL≥2; OI 는 CVD부호로
                             sign 되어 circular → strict AND 제외, flow_confirm 평균엔 잔류)
                             → queue_pullback + downsize (**하드블록 X** — first-expansion-bar 추세시작 보존)
                             else → block (확장 AND flow 다이버전스 AND N연속 = 끝자락)

anti-false-block 3종(데이터 검증):
  ①σ위치는 절대 ATR floor 동반 시만(스퀴즈서 σ붕괴→사소 움직임 above_2σ 오탐 차단)
  ②6봉/ATR 분모 floor(deep squeeze 직후 trivial 움직임 과확장 오탐)
  ③RSI 극단 veto 는 position≥above_1σ AND non-trend-regime 일 때만(강추세는 RSI 핀)

⚠️ **데이터 반증(2026-06-12, [[project_over_extension_enforce_refuted]])**: paper net-R(joined 57) cohort 에서
   enforce 정당성 3중 반증 — block(끝물 would-veto) cohort net-R −0.05 > pass −0.28(block=*least-bad*),
   ext↑→net-R↑(0.0-0.2 −0.31 worst vs 0.6-0.8 +0.11 best, 전제 역전), 진짜 손실원=저-ext chop(레짐 게이트 소관).
R9(2026-06-23, 대표님 도리): observe 중간상태 제거 + 반증된 설계는 live 강제 금지 → **mode() 폐기 + is_enabled
   default OFF(비활성무기)**. 검증된 방식만 live = 반증된 over_ext veto 는 dormant. opt-in(CRYPTO_OVER_EXTENSION_GATE
   _ENABLED=1) 시에만 veto 적용(미래 재검토 트리거: block n≥30 AND block 이 pass 보다 유의하게 나쁨 = 현재 반대).
   2-factor 기계(geometry×flow)는 레짐-의존이라 보존(삭제 아님) — 데이터 뒤집히면 재활성.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    return val if math.isfinite(val) else default


def is_enabled() -> bool:
    """게이트 veto 활성. **default OFF**(데이터-반증 비활성무기, R9 2026-06-23 대표님 도리: mode 폐기 —
    반증된 설계 live 강제 금지). on(env CRYPTO_OVER_EXTENSION_GATE_ENABLED=1)=2-factor veto 적용(opt-in,
    재검토 트리거 시). default off=평가/veto 안 함(반증 결론 정합)."""
    return _env_bool("CRYPTO_OVER_EXTENSION_GATE_ENABLED", False)


def _thresholds() -> Tuple[float, float, float, float]:
    """(ext_block, ext_mid, flow_strong, size_down_mult) — placeholder, cohort 보정 전 enforce 금지.

    ext_block≥ext_mid≥0 정합 아니면 default 복구. size_down_mult (0,1] 클램프."""
    ext_block = _env_float("CRYPTO_OVER_EXT_EXT_BLOCK", 0.80)
    ext_mid = _env_float("CRYPTO_OVER_EXT_EXT_MID", 0.55)
    flow_strong = _env_float("CRYPTO_OVER_EXT_FLOW_STRONG", 0.50)
    mult = _env_float("CRYPTO_OVER_EXT_SIZE_DOWN_MULT", 0.5)
    if not (ext_block >= ext_mid >= 0.0):
        ext_block, ext_mid = 0.80, 0.55
    if not (0.0 < mult <= 1.0):
        mult = 1.0
    return ext_block, ext_mid, flow_strong, mult


def _atr_floor() -> float:
    """σ/VWAP-거리 컴포넌트가 유효하려면 필요한 최소 atr_pct(스퀴즈 σ붕괴 오탐 차단)."""
    return _env_float("CRYPTO_OVER_EXT_ATR_PCT_FLOOR", 0.0015)  # 0.15%


def _clamp01(x: float) -> float:
    if not math.isfinite(x):
        return 0.0
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


# ── geometry (price-only, 방향성) ────────────────────────────────────────────
def compute_geometry_extension(
    *, side: str, entry: float, vwap: Optional[float], atr: float, atr_pct: Optional[float],
    move_6bar_atr: Optional[float], consec: int, rsi: Optional[float],
    position_band: str = "", trend_regime: bool = False, consec_up: Optional[bool] = None,
) -> Tuple[float, Dict[str, float], bool]:
    """ext_score(0..1) + 컴포넌트 + hardcap 여부. 방향성: long=위로/short=아래로 늘어난 것만 카운트.

    direction = +1(long)/-1(short). 모든 컴포넌트는 *진입 방향으로* 과확장된 정도."""
    direction = 1.0 if side == "long" else -1.0
    comps: Dict[str, float] = {}
    hardcap = False

    # 1) VWAP/ATR 거리 (절대 ATR floor 동반 시만 — anti-false-block #1)
    if vwap and vwap > 0 and atr > 0 and (atr_pct is None or atr_pct >= _atr_floor()):
        d = direction * (entry - vwap) / atr
        comps["vwap_atr_dist"] = _clamp01(d / 2.5)
        if d >= 2.5:
            hardcap = True
    # 2) 6봉 ATR 이동 (분모 floor 는 호출부 atr 가 pre-squeeze 반영 가정)
    if move_6bar_atr is not None and math.isfinite(move_6bar_atr):
        m = direction * move_6bar_atr
        comps["move_6bar"] = _clamp01(m / 4.0)
        if m >= 4.0:
            hardcap = True
    # 3) 연속 동방향 봉 — Codex S2: *진입 방향*의 연속만 카운트(consec_up==(long)). 방향 불명(None)은
    #    보수적으로 미카운트(0) — 과거 방향무시 버그(consec=5 면 long/short 둘 다 block) 차단.
    if consec is not None and consec >= 0:
        aligned = (consec_up is not None) and (consec_up == (side == "long"))
        c = consec if aligned else 0
        comps["consec"] = _clamp01(c / 5.0)
        if c >= 4:
            hardcap = True
    # 4) RSI 극단 — anti-false-block #3: position 이 σ밴드(above/below 1σ·2σ) AND non-trend-regime 일 때만.
    #    Codex S2: vwap.py position 은 "above_2σ" 포맷(σ 기호) — 과거 "1sigma" 매칭 실패 버그 수정.
    if rsi is not None and math.isfinite(rsi):
        extreme = (side == "long" and rsi >= 85.0) or (side == "short" and rsi <= 15.0)
        gated = extreme and (not trend_regime) and ("σ" in (position_band or ""))
        comps["rsi_extreme"] = 1.0 if gated else (0.5 if extreme else 0.0)
        if gated:
            hardcap = True

    ext_score = (sum(comps.values()) / len(comps)) if comps else 0.0
    return ext_score, comps, hardcap


# ── flow_confirm (-1 다이버전스 .. +1 확인) ──────────────────────────────────
def compute_flow_confirm(
    *, side: str, cvd_slope: Optional[float], oi_signed_side: Optional[str],
    rvol: Optional[float], tfi_side: Optional[str], htf_aligned: Optional[bool],
) -> Tuple[float, Dict[str, float], bool]:
    """flow_confirm(-1..+1) + 컴포넌트 + strong 여부.

    strong = CVD 같은편 AND signed-OI 같은편 AND TFI 같은편 AND RVOL≥2 (synthesis 의 strict AND)."""
    comps: Dict[str, float] = {}
    sign = 1.0 if side == "long" else -1.0

    f_cvd = None
    if cvd_slope is not None and math.isfinite(cvd_slope):
        f_cvd = 1.0 if cvd_slope * sign > 0 else (-1.0 if cvd_slope * sign < 0 else 0.0)
        comps["cvd"] = f_cvd
    f_oi = None
    if oi_signed_side in ("long", "short"):
        f_oi = 1.0 if oi_signed_side == side else -1.0
        comps["oi"] = f_oi
    f_rvol = None
    if rvol is not None and math.isfinite(rvol):
        f_rvol = 1.0 if rvol >= 2.0 else (-1.0 if rvol < 1.0 else 0.0)
        comps["rvol"] = f_rvol
    f_tfi = None
    if tfi_side in ("long", "short"):
        f_tfi = 1.0 if tfi_side == side else -1.0
        comps["tfi"] = f_tfi
    if htf_aligned is not None:
        comps["htf"] = 1.0 if htf_aligned else -1.0

    flow_confirm = (sum(comps.values()) / len(comps)) if comps else 0.0
    # Codex S2 quant: signed-OI 는 CVD 부호로 sign 됨(독립 아님 — circular) → strict AND 에서 제외.
    # strong = *독립 3패밀리* CVD(flow) AND TFI(book) AND RVOL(volume) 동시 확인. OI 는 flow_confirm
    # 평균엔 잔류(약한 힌트)지만 strong 게이트는 비순환 3-leg.
    strong = bool(
        f_cvd is not None and f_cvd > 0
        and f_tfi is not None and f_tfi > 0
        and f_rvol is not None and f_rvol > 0
    )
    return flow_confirm, comps, strong


@dataclass(frozen=True)
class OverExtensionVerdict:
    """over-extension 판정. action 은 would-action(observe 면 미적용)."""
    action: str                       # "pass" | "block" | "size_down" | "queue_pullback"
    size_mult: float
    ext_score: float
    flow_confirm: float
    hardcap: bool
    flow_strong: bool
    geometry_components: Dict[str, float] = field(default_factory=dict)
    flow_components: Dict[str, float] = field(default_factory=dict)
    reason: str = ""


def evaluate_over_extension(
    *, side: str,
    ext_score: float, ext_components: Dict[str, float], hardcap: bool,
    flow_confirm: float, flow_components: Dict[str, float], flow_strong: bool,
) -> OverExtensionVerdict:
    """2-factor veto 결정. action 산출(적용은 호출부 is_enabled() opt-in — R9: mode 폐기)."""
    ext_block, ext_mid, flow_strong_thr, size_mult = _thresholds()
    action = "pass"
    sm = 1.0
    # Codex S2: hardcap 은 ext_score 와 무관하게 *확장* 분기로 강제(과거 ext<mid 면 hardcap 무시 버그).
    extended = (ext_score >= ext_block) or hardcap
    if extended:
        # 확장 또는 hardcap: flow STRONG 이면 추세시작 → 눌림목+축소(하드블록 X). 아니면 끝자락 → block.
        if flow_strong:
            action = "queue_pullback"
            sm = size_mult
        else:
            action = "block"
    elif ext_score >= ext_mid:
        # 중간대: flow 강하면 통과, 약하면 축소+눌림목
        if flow_confirm >= flow_strong_thr or flow_strong:
            action = "pass"
        else:
            action = "size_down"
            sm = size_mult
    else:
        action = "pass"  # 안 늘어남
    reason = (
        f"ext={ext_score:.2f} flow={flow_confirm:+.2f} strong={flow_strong} hardcap={hardcap} → {action}"
    )
    return OverExtensionVerdict(
        action=action, size_mult=sm, ext_score=ext_score, flow_confirm=flow_confirm,
        hardcap=hardcap, flow_strong=flow_strong,
        geometry_components=dict(ext_components), flow_components=dict(flow_components), reason=reason,
    )


# ── snapshot/signal 추출 wrapper (관측 배선용) ───────────────────────────────
def _consec_same_dir(closes: List[float]) -> Tuple[int, Optional[bool]]:
    """마지막 동방향 연속 봉 수 + 방향(up=True/down=False/None)."""
    if len(closes) < 2:
        return 0, None
    up = closes[-1] >= closes[-2]
    n = 0
    for i in range(len(closes) - 1, 0, -1):
        if (closes[i] >= closes[i - 1]) == up:
            n += 1
        else:
            break
    return n, up


def evaluate_from_signal(signal: Any, snapshot: Any) -> Optional[OverExtensionVerdict]:
    """signal+snapshot 에서 primitives 추출 → 판정. 데이터 부족/실패 시 None(=관측 skip).

    fail-soft: 어떤 추출 실패도 raise 안 함(게이트는 additive). 호출부가 observe/enforce 결정."""
    try:
        side = str(getattr(signal, "side", "") or "").lower()
        if side not in ("long", "short"):
            return None
        entry = float(getattr(signal, "entry_price", 0.0) or 0.0)
        candles = getattr(snapshot, "candles_1m", None) or getattr(snapshot, "candles_15m", None) or ()
        candles = list(candles)
        if entry <= 0 or len(candles) < 30:
            return None
        closes = [float(getattr(c, "close", 0) or 0) for c in candles]
        vols = [float(getattr(c, "volume", 0) or 0) for c in candles]

        from engine.observe.analysis.technical import wilder_atr, rsi as _rsi
        atr = wilder_atr(candles, 14) or 0.0
        atr_pct = (atr / entry) if entry > 0 and atr > 0 else None
        rsi_val = _rsi(closes, 14)

        # VWAP
        vwap = None
        position_band = ""
        try:
            from engine.observe.analysis.vwap import compute_vwap
            vw = compute_vwap(candles)
            vwap = float(getattr(vw, "vwap", 0.0) or 0.0) or None
            position_band = str(getattr(vw, "position", "") or "")
        except Exception:  # noqa: BLE001
            pass

        move_6bar_atr = None
        if len(closes) >= 7 and atr > 0:
            move_6bar_atr = (closes[-1] - closes[-7]) / atr
        consec, consec_up = _consec_same_dir(closes)

        # CVD slope (use_ws False = candle-approx; tick CVD 는 P3 후속)
        cvd_slope = None
        try:
            from engine.observe.analysis.order_flow import compute_cvd_series
            cvd = compute_cvd_series(candles)
            if cvd and len(cvd) >= 7:
                cvals = [float(getattr(p, "cumulative", getattr(p, "value", 0.0)) or 0.0) for p in cvd]
                cvd_slope = cvals[-1] - cvals[-7]
        except Exception:  # noqa: BLE001
            pass

        # RVOL
        rvol = None
        if len(vols) >= 6:
            base = sum(vols[-6:-1]) / 5.0
            rvol = (vols[-1] / base) if base > 0 else None

        # microstructure: OI(signed by CVD), TFI, HTF EMA
        micro = getattr(snapshot, "microstructure", None) or {}
        oi_signed_side = None
        oi = micro.get("open_interest") if isinstance(micro, dict) else None
        if isinstance(oi, dict) and oi.get("is_surge"):
            # OI signal_side 는 'neutral' 하드코딩 → CVD 부호로 sign (P2 의 caller-sign)
            if cvd_slope is not None and cvd_slope != 0:
                oi_signed_side = "long" if cvd_slope > 0 else "short"
        tfi_side = None
        tfi = micro.get("tfi") if isinstance(micro, dict) else None
        if isinstance(tfi, dict):
            ts = str(tfi.get("signal_side", "") or "").lower()
            if ts in ("long", "short"):
                tfi_side = ts
        # HTF EMA(1h EMA20/50) 정렬
        htf_aligned = None
        try:
            from engine.observe.analysis.technical import ema_series
            c1h = getattr(snapshot, "candles_1h", None) or ()
            c1h = [float(getattr(c, "close", 0) or 0) for c in c1h]
            if len(c1h) >= 50:
                e20 = ema_series(c1h, 20)
                e50 = ema_series(c1h, 50)
                if e20 and e50:
                    bull = e20[-1] > e50[-1]
                    htf_aligned = (bull and side == "long") or ((not bull) and side == "short")
        except Exception:  # noqa: BLE001
            pass

        trend_regime = bool(htf_aligned)  # HTF 정렬이면 추세 regime 으로 간주(RSI veto 면제)

        ext_score, ext_comps, hardcap = compute_geometry_extension(
            side=side, entry=entry, vwap=vwap, atr=atr, atr_pct=atr_pct,
            move_6bar_atr=move_6bar_atr, consec=consec, consec_up=consec_up, rsi=rsi_val,
            position_band=position_band, trend_regime=trend_regime,
        )
        flow_confirm, flow_comps, flow_strong = compute_flow_confirm(
            side=side, cvd_slope=cvd_slope, oi_signed_side=oi_signed_side,
            rvol=rvol, tfi_side=tfi_side, htf_aligned=htf_aligned,
        )
        return evaluate_over_extension(
            side=side, ext_score=ext_score, ext_components=ext_comps, hardcap=hardcap,
            flow_confirm=flow_confirm, flow_components=flow_comps, flow_strong=flow_strong,
        )
    except Exception:  # noqa: BLE001 — additive 게이트: 추출 실패는 관측 skip(진입 흐름 무영향)
        return None


__all__ = [
    "is_enabled", "OverExtensionVerdict",
    "compute_geometry_extension", "compute_flow_confirm",
    "evaluate_over_extension", "evaluate_from_signal",
]
