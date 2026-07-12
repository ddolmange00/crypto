"""engine/execute/execution/price_divergence.py — 하이브리드 H1: testnet↔mainnet 가격 괴리 관측.

주인님 관측: testnet 가격이 mainnet 과 괴리·튐(특히 변동성 순간, ETH 등) → testnet 기준
trigger/valuation 시 SL/TP 오발화·거짓 익절 위험. 역으로 mainnet 기준(IMP-335)은 testnet 체결과
좌표 불일치.

H1(관측·로깅, no-op): 종목별 괴리 bps 를 측정·JSONL 로깅만 한다(기존 trigger/SL/TP 동작 불변).
→ 데이터 축적 → 종목별 임계 정밀화 → H2(TP skip)/H3(SL bounded defer)에서 이 임계로 '튐' 필터.

종목별 임계 기본값: codex 권고(2026-06-04) + 실측 평소 0~10.5bps(BTC 2.4/ETH 5.6/FIL 10.5/ADA 0)
+ 주인님 지적(0.5%=50bps 는 BTC 엔 과함, 레버리지로 0.2~0.3%도 큼). default 40bps,
BTC 30, ETH 35, BNB/ADA 30, FIL/DOGE 45. env CRYPTO_PRICE_DIVERGENCE_BPS_<SYMBOL>/_DEFAULT override.
"""
from __future__ import annotations

import json
import logging
import math
import os
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

logger = logging.getLogger(__name__)

# codex 권고 + 실측 평소 괴리 기반 종목별 기본 임계(bps). 로깅 데이터로 정밀화.
_DEFAULT_THRESHOLDS_BPS = {
    "BTCUSDT": 30.0,
    "ETHUSDT": 35.0,
    "BNBUSDT": 30.0,
    "ADAUSDT": 30.0,
    "FILUSDT": 45.0,
    "DOGEUSDT": 45.0,
}
_FALLBACK_BPS = 40.0  # 미등록 종목 기본
_LOG_PATH = Path("reports/price_divergence_events.jsonl")


def log_enabled() -> bool:
    return os.getenv("CRYPTO_PRICE_DIVERGENCE_LOG_ENABLED", "1").strip().lower() \
        not in ("0", "", "false", "no", "off")


def invalid_log_enabled() -> bool:
    """invalid(mainnet 비교 불가) 이벤트 로깅 + 빈도 alert 활성화(codex S2 2026-06-04).

    OFF 시 기존 동작(invalid → 무로깅·무카운트)으로 롤백. 정합/관측 추가라 기본 ON
    (testnet=검증환경). log_enabled() 가 OFF 면 이 플래그와 무관하게 전체 무로깅.
    """
    return os.getenv("CRYPTO_PRICE_DIVERGENCE_INVALID_LOG_ENABLED", "1").strip().lower() \
        not in ("0", "", "false", "no", "off")


def _invalid_alert_window() -> int:
    """invalid 빈도 판정 rolling window(최근 N틱). 'mainnet 비교 불가가 얼마나 잦은지' 분모."""
    try:
        return max(1, int(os.getenv("CRYPTO_PRICE_DIVERGENCE_INVALID_WINDOW", "20")))
    except (TypeError, ValueError):
        return 20


def _invalid_alert_count() -> int:
    """window 내 invalid 횟수 이 값 이상 → 경고(H2 fail-closed 장기화 감시)."""
    try:
        return max(1, int(os.getenv("CRYPTO_PRICE_DIVERGENCE_INVALID_ALERT_COUNT", "10")))
    except (TypeError, ValueError):
        return 10


def _invalid_alert_cooldown_sec() -> float:
    """경고 rate-limit(초). 동일 symbol 연속 경고 도배 방지(기본 5분)."""
    try:
        return max(0.0, float(os.getenv("CRYPTO_PRICE_DIVERGENCE_INVALID_ALERT_COOLDOWN_SEC", "300")))
    except (TypeError, ValueError):
        return 300.0


def sl_confirm_ticks() -> int:
    """H3 SL bounded defer 확인 틱(codex: 1~2 clamp, 기본 2; 3+ 는 SL 지연 위험).
    1=defer 없음(즉시 발화), 2=1회 확인 후 발화(튐 방어 + bounded ~1 monitor interval)."""
    try:
        v = int(os.getenv("CRYPTO_PRICE_DIVERGENCE_SL_CONFIRM_TICKS", "2"))
    except (TypeError, ValueError):
        return 2
    return max(1, min(2, v))


def symbol_threshold_bps(symbol: str) -> float:
    """종목별 '튐' 판정 임계(bps). 우선순위: env 종목별 → 종목별 기본 → env default → fallback."""
    sym = (symbol or "").upper()
    env = os.getenv(f"CRYPTO_PRICE_DIVERGENCE_BPS_{sym}")
    if env:
        try:
            v = float(env)
            if v > 0:
                return v
        except (TypeError, ValueError):
            pass
    if sym in _DEFAULT_THRESHOLDS_BPS:
        return _DEFAULT_THRESHOLDS_BPS[sym]
    env_def = os.getenv("CRYPTO_PRICE_DIVERGENCE_BPS_DEFAULT")
    if env_def:
        try:
            v = float(env_def)
            if v > 0:
                return v
        except (TypeError, ValueError):
            pass
    return _FALLBACK_BPS


def divergence_bps(testnet_price: Optional[float], mainnet_price: Optional[float]) -> Optional[float]:
    """|testnet − mainnet| / mainnet × 10000 (절대 괴리 bps). 입력 이상 시 None."""
    try:
        tn, mn = float(testnet_price), float(mainnet_price)
    except (TypeError, ValueError):
        return None
    # codex S1(방어): NaN/Inf 는 NaN<=0==False 로 아래 가드를 통과 → finite 먼저 검증(0-C).
    if not math.isfinite(tn) or not math.isfinite(mn):
        return None
    if mn <= 0 or tn <= 0:
        return None
    return abs(tn - mn) / mn * 10000.0


def signed_divergence_bps(testnet_price: Optional[float], mainnet_price: Optional[float]) -> Optional[float]:
    """(testnet − mainnet) / mainnet × 10000 — 부호 포함(testnet 이 위/아래로 튀는지)."""
    try:
        tn, mn = float(testnet_price), float(mainnet_price)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(tn) or not math.isfinite(mn):
        return None
    if mn <= 0 or tn <= 0:
        return None
    return (tn - mn) / mn * 10000.0


def _nullable_float(x: Optional[float]) -> Optional[float]:
    """float 변환 가능 & finite 면 float, 아니면 None(invalid 이벤트 진단용 원값 보존).
    NaN/Inf 는 None 처리 — divergence_bps 유효성 기준과 일치(codex S1)."""
    try:
        v = float(x)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def invalid_reason(testnet_price: Optional[float], mainnet_price: Optional[float]) -> Optional[str]:
    """valid=False 사유 라벨. divergence_bps 유효성(둘 다 변환가능 & >0)과 동일 기준. valid 면 None.

    'mainnet_unavailable'(REST/WS 실패·None·비양수) 가 잦으면 H2 fail-closed(TP skip + freeze)
    장기화로 포지션 관리 liveness 저하 가능 → 빈도 감시 대상.
    """
    tn = _nullable_float(testnet_price)
    mn = _nullable_float(mainnet_price)
    tn_ok = tn is not None and tn > 0
    mn_ok = mn is not None and mn > 0
    if tn_ok and mn_ok:
        return None
    if not tn_ok and not mn_ok:
        return "both_unavailable"
    if not mn_ok:
        return "mainnet_unavailable"
    return "testnet_unavailable"


def is_divergent(symbol: str, testnet_price: Optional[float], mainnet_price: Optional[float]) -> bool:
    """절대 괴리가 종목별 임계 초과인가('튐' 후보). H2/H3 필터의 판정 함수."""
    abps = divergence_bps(testnet_price, mainnet_price)
    if abps is None:
        return False
    return abps > symbol_threshold_bps(symbol)


@dataclass(frozen=True)
class PriceDivergenceState:
    """H2/H3 hybrid: monitor → check_and_act 전달용 괴리 상태(codex 설계).

    check_and_act 가 이 state 로 TP skip(testnet_tp_hit and is_divergent and not mainnet_tp_hit) /
    SL bounded defer(testnet_sl_hit and is_divergent and not mainnet_sl_hit and consecutive<confirm) /
    mutation freeze(is_divergent unconfirmed → mark 기반 변경 보류)를 판정한다.
    """
    testnet_price: Optional[float]
    mainnet_price: Optional[float]
    abs_bps: Optional[float]
    signed_bps: Optional[float]
    threshold_bps: float
    is_divergent: bool
    consecutive: int   # 연속 divergent 횟수(SL bounded defer 용)
    valid: bool        # testnet+mainnet 둘 다 유효(없으면 cross 판정 불가)


def build_divergence_state(
    symbol: str,
    testnet_price: Optional[float],
    mainnet_price: Optional[float],
    prev_consecutive: int = 0,
) -> PriceDivergenceState:
    """monitor 가 매 틱 구성. consecutive: divergent → +1 / 정상 → 0 / invalid(가격없음) → 0(끊김)."""
    abps = divergence_bps(testnet_price, mainnet_price)
    thr = symbol_threshold_bps(symbol)
    valid = abps is not None
    div = bool(valid and abps > thr)
    if not valid:
        cons = 0
    elif div:
        cons = int(prev_consecutive) + 1
    else:
        cons = 0
    return PriceDivergenceState(
        testnet_price=testnet_price,
        mainnet_price=mainnet_price,
        abs_bps=abps,
        signed_bps=signed_divergence_bps(testnet_price, mainnet_price),
        threshold_bps=thr,
        is_divergent=div,
        consecutive=cons,
        valid=valid,
    )


# ── invalid(mainnet 비교 불가) 빈도 추적 — codex S2(2026-06-04) ──────────────────
# build_divergence_state 가 valid=False 면 position_monitor 는 fail-closed(TP skip +
# mutation freeze). invalid 가 잦으면(mainnet REST/WS 잦은 실패) TP 영구 skip + ratchet
# 영구 freeze 로 포지션 관리 liveness 저하 가능(SL/reduce-only 는 freeze 밖 → 손실 보호 유지).
# → 매 틱 valid/invalid 를 rolling window 에 기록, invalid 가 임계 빈도 초과 시 rate-limited 경고.
_invalid_history: Dict[str, deque] = {}        # symbol → deque[bool] (True=invalid), maxlen=window
_invalid_last_alert_ts: Dict[str, float] = {}  # symbol → 마지막 경고 ts(쿨다운)


def _reset_invalid_tracker() -> None:
    """테스트/재초기화용 — rolling window + 쿨다운 상태 초기화."""
    _invalid_history.clear()
    _invalid_last_alert_ts.clear()


def _record_invalid_outcome(symbol: str, is_invalid: bool, reason: Optional[str]) -> bool:
    """rolling window 에 outcome 기록. invalid 빈도 임계 초과 시 경고 1회(쿨다운) → True 반환.

    valid 틱도 기록해야 '최근 N틱 중 invalid 비율'이 정확. 경고 평가는 invalid 틱에서만.
    """
    if not invalid_log_enabled():
        return False
    sym = (symbol or "").upper()
    win = _invalid_alert_window()
    dq = _invalid_history.get(sym)
    if dq is None or dq.maxlen != win:
        dq = deque(dq or (), maxlen=win)  # window 변경(env) 대응 — 기존 내용 best-effort 보존
        _invalid_history[sym] = dq
    dq.append(bool(is_invalid))
    if not is_invalid:
        return False
    cnt = sum(1 for v in dq if v)
    if len(dq) < win or cnt < _invalid_alert_count():
        return False
    now = time.time()
    if now - _invalid_last_alert_ts.get(sym, 0.0) < _invalid_alert_cooldown_sec():
        return False
    _invalid_last_alert_ts[sym] = now
    logger.warning(
        "[price_divergence] %s mainnet 비교 불가 빈발 — 최근 %d틱 중 %d invalid(reason=%s). "
        "H2 fail-closed(TP skip + mutation freeze) 장기화 → 포지션 관리 liveness 저하 가능 "
        "(SL/reduce-only 는 정상). mainnet REST/WS 가용성 점검 요망.",
        sym, len(dq), cnt, reason,
    )
    return True


def log_divergence_event(
    symbol: str,
    testnet_price: Optional[float],
    mainnet_price: Optional[float],
    *,
    position_side: Optional[str] = None,
    extra: Optional[dict] = None,
) -> None:
    """H1 관측: 괴리 이벤트 JSONL append (no-op 관측 — trigger/SL/TP 동작 불변).

    valid(둘 다 유효): would_skip(임계 초과) 라벨 기록 — 실제 skip/defer 는 H2/H3.
    invalid(mainnet 비교 불가, codex S2): valid=False + reason 라벨 기록 + 빈도 counter/alert
    (H2 fail-closed 장기화 감시). CRYPTO_PRICE_DIVERGENCE_INVALID_LOG_ENABLED=0 으로 롤백.
    """
    if not log_enabled():
        return
    thr = symbol_threshold_bps(symbol)
    abps = divergence_bps(testnet_price, mainnet_price)
    if abps is None:
        # invalid: mainnet/testnet 비교 불가 → valid=False 이벤트 로깅 + 빈도 alert
        if not invalid_log_enabled():
            return
        reason = invalid_reason(testnet_price, mainnet_price)
        _record_invalid_outcome(symbol, True, reason)
        event = {
            "ts": time.time(),
            "symbol": (symbol or "").upper(),
            "testnet": _nullable_float(testnet_price),
            "mainnet": _nullable_float(mainnet_price),
            "signed_bps": None,
            "abs_bps": None,
            "threshold_bps": thr,
            "would_skip": None,
            "valid": False,
            "reason": reason,
            "position_side": position_side,
        }
    else:
        _record_invalid_outcome(symbol, False, None)
        event = {
            "ts": time.time(),
            "symbol": (symbol or "").upper(),
            "testnet": float(testnet_price),
            "mainnet": float(mainnet_price),
            "signed_bps": signed_divergence_bps(testnet_price, mainnet_price),
            "abs_bps": abps,
            "threshold_bps": thr,
            "would_skip": abps > thr,
            "valid": True,
            "reason": None,
            "position_side": position_side,
        }
    if extra:
        event.update(extra)
    try:
        _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        logger.debug("price divergence log fail: %s", exc)
