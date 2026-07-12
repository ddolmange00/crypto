"""engine/learn/review/a5_positioning_observe.py — A5 포지셔닝 괴리 observe 로거 + baseline 생산자.

매 스캔 호출되어 (1) 괴리 baseline 을 누적(record→z-score history 생산) (2) would-action 관측
로깅(나중 net-R cohort 검증용). **순수 관측** — 주문/리스크/진입 무접촉. CrowdFade 엔진이
이 baseline 을 읽어 동적 z 임계를 쓴다(엔진 자신은 record 안 함 → lookahead 차단은 호출 순서로:
관측 record 는 신호생성 **후** 호출).

배선(bot.py 스캔 루프): 신호 생성 **후** 심볼별 `observe_positioning(snapshot)` 1회.
gate: `CRYPTO_A5_OBSERVE`(default ON — 검증된 비간섭 관측, [[feedback_verified_features_default_on]]).
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from engine.observe.analysis.cvd_imbalance import net_taker_imbalance, spot_perp_divergence
from engine.observe.analysis.divergence_baseline import get_cvd_provider, get_default_provider
from engine.observe.analysis.positioning import classify_taker_flow, compute_divergence
from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)

logger = logging.getLogger(__name__)

_Z_FADE = 2.0  # CrowdFade 엔진 default 와 동일(통계 컷) — would-action parity.

# would-action 전이 dedup — z≥2σ 가 ~5분(LSR 캐시) 유지되면 매 스캔 동일 would 반복 →
# 전이(none→fade 또는 fade 변경)에만 저널(중복 카운트 차단). (engine, symbol) → 직전 would.
_last_would: Dict[tuple, str] = {}
_would_lock = threading.RLock()


def _journal_path() -> str:
    return os.environ.get("CRYPTO_EDGE_OBSERVE_JOURNAL", str(Settings.edge_observe_path))


def _maybe_journal_would(engine: str, symbol: str, would: str, z: Optional[float]) -> None:
    """would-action 전이 시에만 내구 저널(reports/edge_observe.jsonl). 대시보드 카운트·후속
    net-R outcome 검증의 원천. would='none' 은 미기록. fail-soft."""
    key = (engine, symbol)
    with _would_lock:
        prev = _last_would.get(key, "none")
        _last_would[key] = would
        if would == "none" or would == prev:
            return  # 무발화 또는 동일 would 지속 → 미기록(전이만)
    try:
        path = _journal_path()
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        rec = {
            "ts": datetime.now(timezone.utc).isoformat(), "type": "would",
            "engine": engine, "symbol": symbol, "would": would,
            "z": round(z, 3) if z is not None else None,
        }
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001 — 관측 저널이 스캔 깨지 않게
        logger.debug("edge_observe journal failed %s %s: %s", engine, symbol, exc)


# §3 cross-engine confluence 전이 dedup — 같은 (symbol, side, grade) 합의가 지속되면 1회만 기록.
_last_confluence: Dict[str, str] = {}


def journal_confluence(symbol: str, side: str, grade: str, n_groups: int,
                       groups: Any = (), engines: Any = ()) -> None:
    """§3 다엣지 합의(직교 그룹 n_groups≥2)를 내구 저널 → 대시보드 카운트 + §3 enforce 근거.
    (symbol, side, grade) 전이 시에만 기록(중복 카운트 차단). fail-soft."""
    if n_groups < 2 or side not in ("long", "short"):
        return
    sig = f"{side}:{grade}"
    with _would_lock:
        if _last_confluence.get(symbol) == sig:
            return
        _last_confluence[symbol] = sig
    try:
        path = _journal_path()
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        rec = {
            "ts": datetime.now(timezone.utc).isoformat(), "type": "confluence",
            "symbol": symbol, "side": side, "grade": grade, "n_groups": int(n_groups),
            "groups": list(groups), "engines": list(engines),
        }
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        logger.debug("confluence journal failed %s: %s", symbol, exc)


def _cvd_lookback() -> int:
    # SpotPerpCVD 엔진과 **동일 env** → producer(observe)와 consumer(engine) 의 div metric 정합.
    try:
        return max(5, int(os.environ.get("CRYPTO_SPOT_PERP_CVD_LOOKBACK", "20")))
    except (TypeError, ValueError):
        return 20


def _observe_cvd(symbol: str) -> None:
    """A2: spot-perp CVD 괴리 baseline 누적(SpotPerpCVD 엔진 동적 z 생산). fail-soft."""
    try:
        from engine.observe.scanner.taker_flow_client import get_default_taker_client
        prov = get_cvd_provider()
        # ①-갭2: 스캔 시작 시 심볼 캐시 무효화(Codex S2) — 이번 스캔 fetch/산출 실패 시 이전 스캔 값이
        # stale 로 남아 market_state G3 를 오염시키지 않게(미관측 → G3 폴백). 성공 시 아래에서 재설정.
        prov.set_last_signed(symbol, None, None)
        lb = _cvd_lookback()
        client = get_default_taker_client()
        perp = client.get_perp_taker_bars(symbol, "15m", max(60, lb * 2))
        spot = client.get_spot_taker_bars(symbol, "15m", max(60, lb * 2))
        if not perp or not spot:
            return
        p_imb = net_taker_imbalance(perp, lb)
        s_imb = net_taker_imbalance(spot, lb)
        div = spot_perp_divergence(s_imb, p_imb)
        if div is None:
            return
        z = prov.zscore(symbol, div)   # record 전 read(lookahead 0)
        prov.set_last_signed(symbol, div, z)  # ①-갭2: G3 가 재fetch 없이 읽을 (div,z); z None 이면 무효화
        prov.record(symbol, div)
        # would-action(SpotPerpCVD 엔진 parity): div·z 동부호 + perp 반대추격. div 부호로 방향.
        would = "none"
        if z is not None and abs(z) >= _Z_FADE and p_imb is not None:
            if div > 0 and z > 0 and p_imb < 0:
                would = "fade_long"    # spot 흡수 극단 + perp 매도청산
            elif div < 0 and z < 0 and p_imb > 0:
                would = "fade_short"
        _maybe_journal_would("SpotPerpCVD", symbol, would, z)
        logger.info(
            "a5_cvd_observe symbol=%s cvd_div=%.4f z=%s would=%s n=%d",
            symbol, div, (f"{z:+.2f}" if z is not None else "na"), would, prov.sample_count(symbol),
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("a5_cvd_observe failed %s: %s", symbol, exc)


def _observe_enabled() -> bool:
    return os.environ.get("CRYPTO_A5_OBSERVE", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _price_change(candles: Any) -> Optional[float]:
    """마지막 closed 15m 종가 변화율(%) — taker flow 4분면 price 축."""
    try:
        if not candles or len(candles) < 2:
            return None
        prev = float(candles[-2].close)
        cur = float(candles[-1].close)
        if prev <= 0:
            return None
        return (cur - prev) / prev * 100.0
    except (AttributeError, TypeError, ValueError):
        return None


def observe_positioning(snapshot: Any) -> None:
    """괴리 baseline 누적 + would-action 관측 로깅. 실패는 절대 스캔으로 전파 안 함."""
    if not _observe_enabled():
        return
    try:
        sym = getattr(snapshot, "symbol", "?")
        _observe_cvd(sym)  # A2 CVD baseline 누적(LSR 데이터 유무와 독립 — 먼저 호출)
        crowd = _num(getattr(snapshot, "long_short_ratio", None))
        top = _num(getattr(snapshot, "top_long_short_ratio", None))
        taker = _num(getattr(snapshot, "taker_buy_sell_ratio", None))
        div = compute_divergence(crowd, top)
        if div is None:
            return

        provider = get_default_provider()
        # z 는 record **전** 읽음(과거 history 만 → 현재 div 미포함, lookahead 0).
        z = provider.zscore(sym, div)
        provider.record(sym, div)  # 누적(autoflush 영속). 다음 스캔부터 history 반영.

        # taker flow 4분면(부호) — oi=open_interest_change_pct, price=15m 종가변화.
        oi = _num(getattr(snapshot, "open_interest_change_pct", None))
        pchg = _price_change(getattr(snapshot, "candles_15m", None))
        flow = classify_taker_flow(
            taker, oi, pchg,
            oi_significant=oi is not None and abs(oi) > 0.0,
            price_significant=pchg is not None and abs(pchg) > 0.0,
        )

        # would-action(CrowdFade 엔진 parity): div·z **동부호**(방향=div) + |z|≥thr + taker fade측.
        # ⚠️ z 부호 단독으로 방향 잡으면 median≠0 시 뒤집힘(엔진 S1 수정과 동일) → div 부호 사용.
        would = "none"
        if z is not None and abs(z) >= _Z_FADE and taker is not None and taker > 0:
            if div > 0 and z > 0 and taker < 1.0:
                would = "fade_short"   # 군중 과매수 극단 + 능동매도 → 숏 fade 후보
            elif div < 0 and z < 0 and taker > 1.0:
                would = "fade_long"
        _maybe_journal_would("CrowdFade", sym, would, z)

        logger.info(
            "a5_positioning_observe symbol=%s div=%.4f z=%s crowd=%s top=%s taker=%s "
            "flow=%s/%s would=%s n=%d",
            sym, div, (f"{z:+.2f}" if z is not None else "na"),
            (f"{crowd:.2f}" if crowd is not None else "na"),
            (f"{top:.2f}" if top is not None else "na"),
            (f"{taker:.2f}" if taker is not None else "na"),
            flow.quadrant.value, ("conf" if flow.taker_confirms else "unconf"),
            would, provider.sample_count(sym),
        )
    except Exception as exc:  # noqa: BLE001 — 관측이 스캔/매매를 절대 깨지 않게
        logger.debug("a5_positioning_observe failed %s: %s", getattr(snapshot, "symbol", "?"), exc)


__all__ = ["observe_positioning", "journal_confluence"]
